"""Cadence 目标的批量落盘：整批一个 .olb 符号库，每器件一个 .il 封装脚本。

与 AD/KiCad 一样只负责“把已解析的器件写成文件”，重活交给
`cadence_target.build_library`，这里只管路径、进度和结果回填。
"""
from __future__ import annotations

from pathlib import Path

from lcsc3d.core.app_logging import log_event, record_error

FORMATS = ('CADENCE_SYMBOL', 'CADENCE_FOOTPRINT')


def export_batch(results, entries, options, check=lambda: None, on_progress=None):
    """entries: {part: (component, folder, model_assets)}；就地更新 results。"""
    from lcsc3d.eda.cadence_target import build_library, conversion_warnings

    root = Path(options.output_root()).expanduser()
    from lcsc3d.services.backend import atomic_write
    components = [component for component, _folder, _models in entries.values() if component is not None]
    skipped = [part for part, (component, _f, _m) in entries.items() if component is None]
    requested = {component.part: tuple(fmt for fmt in options.formats if fmt in FORMATS)
                 for component in components}
    for result in results:
        if result.part in entries:
            component = entries[result.part][0]
            warnings = conversion_warnings(component, requested.get(component.part, ()))
            if warnings:
                result.message = '；'.join(filter(None, (result.message, '；'.join(warnings))))

    artifacts, errors = build_library(components, requested, options.cadence_library_name, check)
    check()

    written = []
    for artifact in artifacts:
        path = root / artifact.path
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(path, artifact.payload)
            written.append((artifact, path))
            log_event('INFO', 'download.cadence_committed', format=artifact.format,
                      file=path.name, parts=len(artifact.parts), bytes=len(artifact.payload))
        except Exception as exc:  # 单个文件失败不影响其它器件
            record_error(exc, 'download.cadence_write_failed', format=artifact.format, file=str(path))
            for part in artifact.parts:
                errors[(part, artifact.format)] = '写入失败：' + str(exc)

    for part, result in ((r.part, r) for r in results):
        for artifact, path in written:
            if part not in artifact.parts:
                continue
            if str(path) not in result.files:
                result.files.append(str(path))
            if artifact.format not in result.completed_formats:
                result.completed_formats.append(artifact.format)
            result.folder = str(path.parent)

    if getattr(options, 'cadence_compile_footprints', False):
        _compile_footprints(options, root, written, results, errors, check)

    # Compilation errors are added by _compile_footprints; publish every error only
    # after that stage so the UI never reports a false success for a checked option.
    for part, result in ((r.part, r) for r in results):
        for (error_part, fmt), message in errors.items():
            if error_part != part:
                continue
            text = f'{fmt}：{message}'
            result.export_errors.append(text)
            result.message = '；'.join(filter(None, (result.message, text)))
            log_event('WARNING', 'download.cadence_failed', part=part, format=fmt)
        if result.part in entries:
            done = [fmt for fmt in requested.get(part, ()) if fmt in result.completed_formats]
            if done:
                result.message = '；'.join(filter(None, (result.message, '已导出 ' + '、'.join(done))))
    return results


def _compile_footprints(options, root, written, results, errors, check):
    """把刚写出的 .il 交给 Allegro 无界面批处理，一次启动出全部 .dra/.psm/.pad。"""
    from lcsc3d.eda.cadence import allegro_batch

    items, owners = [], {}
    for artifact, path in written:
        if artifact.format != 'CADENCE_FOOTPRINT':
            continue
        items.append((path.stem, path.read_text('utf-8')))
        owners[path.stem] = list(artifact.parts)
    if not items:
        return

    out_dir = root / options.cadence_library_name
    log_event('INFO', 'download.cadence_compile_started', footprints=len(items),
              library=options.cadence_library_name)
    check()
    try:
        compiled = allegro_batch.convert_many(
            items, out_dir,
            allegro=getattr(options, 'cadence_allegro', '') or None,
            timeout=getattr(options, 'cadence_compile_timeout', 900),
            check=check,
        )
    except Exception as exc:  # Allegro 缺失、启动失败等，都不该毁掉已出的 .il
        record_error(exc, 'download.cadence_compile_failed')
        for name, parts in owners.items():
            for part in parts:
                errors[(part, 'CADENCE_FOOTPRINT')] = 'Allegro 批处理失败：' + str(exc)
        return

    for item in compiled:
        parts = owners.get(item.name, ())
        if not item.ok:
            for part in parts:
                errors[(part, 'CADENCE_FOOTPRINT')] = '封装编译失败：' + item.message
            continue
        files = [path for path in (item.dra, item.psm) if path] + list(item.pads) \
            + list(getattr(item, 'figures', []) or [])
        note = '已编译 .dra/.psm/.pad' if item.drc_clean else '已编译 .dra/.psm/.pad（DRC 有报错，建议在 Allegro 里复核）'
        for part in parts:
            result = next((r for r in results if r.part == part), None)
            if result is None:
                continue
            for path in files:
                if str(path) not in result.files:
                    result.files.append(str(path))
            result.folder = str(out_dir)
            result.message = '；'.join(filter(None, (result.message, note)))
        log_event('INFO', 'download.cadence_compiled', footprint=item.name,
                  files=len(files), drc_clean=item.drc_clean)
