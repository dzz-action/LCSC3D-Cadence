# -*- coding: utf-8 -*-
"""LCSC3D Cadence 版命令行：官方库 JSON / LCSC 编号 → .olb + .il。

示例（在 lcsc3d\\LCSC3D\\app 目录下）：
    python cadence_cli.py --part C8734 --data tests\\fixtures\\C8734.json --out ..\\..\\out\\cadence
    python cadence_cli.py --part C2040 --data tests\\fixtures\\C2040.json --out ..\\..\\out\\cadence
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from lcsc3d.eda import cadence_target as cadence  # noqa: E402
from lcsc3d.eda.easyeda_import import parse_component  # noqa: E402


def main(argv=None):
    parser = argparse.ArgumentParser(description='LCSC3D → Cadence（.olb / .il）')
    parser.add_argument('--part', required=True, help='立创编号，如 C8734')
    parser.add_argument('--data', required=True, help='官方库 JSON 文件（EasyEDA 原始响应）')
    parser.add_argument('--out', required=True, help='输出目录')
    parser.add_argument('--lib', default='LCSC3D_Cadence', help='Cadence 库名')
    parser.add_argument('--symbol-only', action='store_true')
    parser.add_argument('--footprint-only', action='store_true')
    parser.add_argument('--compile', action='store_true',
                        help='调 Allegro 无界面批处理，直接把 .il 变成 .dra/.psm/.pad')
    parser.add_argument('--allegro', help='allegro.exe 路径，默认从 CDS_HOME 或 C:\\Cadence\\SPB_17.4 找')
    parser.add_argument('--template', help='空白 Package symbol 模板 .dra')
    parser.add_argument('--keep-work', action='store_true', help='保留 Allegro 临时目录便于排查')
    args = parser.parse_args(argv)

    part = args.part.upper()
    payload = json.loads(Path(args.data).read_text('utf-8'))
    component = parse_component(payload, part)
    formats = tuple(f for f, skip in (
        ('CADENCE_SYMBOL', args.footprint_only),
        ('CADENCE_FOOTPRINT', args.symbol_only)) if not skip)
    artifacts, errors = cadence.build_library([component], {part: formats}, args.lib)

    root = Path(args.out).resolve()
    written = []
    for artifact in artifacts:
        target = root / artifact.path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(artifact.payload)
        written.append((artifact.format, target, len(artifact.payload)))

    for fmt, path, size in written:
        print(f'[OK] {cadence.FORMAT_LABELS[fmt]}  {path}  ({size:,} B)')
    for (failed_part, fmt), message in sorted(errors.items()):
        print(f'[FAIL] {failed_part} {cadence.FORMAT_LABELS.get(fmt, fmt)}: {message}')

    if args.compile:
        from lcsc3d.eda.cadence import allegro_batch
        items = [(path.stem, path.read_text('utf-8'))
                 for fmt, path, _size in written if fmt == 'CADENCE_FOOTPRINT']
        if items:
            print('— 调 Allegro 批处理生成封装三件套（每个约 20~40 秒）')
            results = allegro_batch.convert_many(
                items, root / args.lib, allegro=args.allegro, template=args.template,
                keep=str(root / '_allegro_work') if args.keep_work else None)
            for item in results:
                flag = '[OK]' if item.ok else '[FAIL]'
                print(f'{flag} 封装 {item.name}: {item.message}')
                for path in (item.dra, item.psm):
                    if path:
                        print(f'      {path}  ({path.stat().st_size:,} B)')
                for pad in item.pads:
                    print(f'      {pad}')
                for line in allegro_batch.journal_errors(item.journal)[:4]:
                    print('      ! ' + line)
            if not all(item.ok for item in results):
                errors.setdefault((part, 'CADENCE_FOOTPRINT'), '批处理未生成完整三件套')
    warnings = cadence.conversion_warnings(component, formats)
    if warnings:
        print('[WARN] ' + '；'.join(warnings))
    return 0 if written and not errors else 1


if __name__ == '__main__':
    sys.exit(main())
