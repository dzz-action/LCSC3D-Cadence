# -*- coding: utf-8 -*-
"""LCSC3D Cadence 版：一次导入多个器件，一个 Allegro 进程出全部封装三件套。

示例（在 lcsc3d\\LCSC3D\\app 目录下）：

    python cadence_batch.py --parts C8734,C2040,C20197 --fixtures tests\\fixtures ^
        --out ..\\..\\out\\cadence --lib LCSC3D --compile

不写 --compile 就只出 .olb + .il；写了才调 Allegro 批处理生成 .dra/.psm/.pad。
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


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description='LCSC3D → Cadence 批量（多个器件一次导入）')
    parser.add_argument('--parts', required=True, help='立创编号，逗号分隔，如 C8734,C2040')
    parser.add_argument('--fixtures', help='官方库 JSON 目录（文件名 <编号>.json）')
    parser.add_argument('--folder', help='EasyEDA 原始响应目录（每个编号一个子目录）')
    parser.add_argument('--out', required=True, help='输出目录')
    parser.add_argument('--lib', default='LCSC3D_Cadence', help='Cadence 库名')
    parser.add_argument('--compile', action='store_true', help='调 Allegro 一次出全部封装三件套')
    parser.add_argument('--allegro', help='allegro.exe 路径')
    parser.add_argument('--template', help='空白 Package symbol 模板 .dra')
    parser.add_argument('--timeout', type=int, default=900, help='整批 Allegro 超时秒数')
    parser.add_argument('--keep-work', action='store_true', help='保留 Allegro 临时目录')
    parser.add_argument('--clean-algipc', action='store_true',
                        help='先清掉残留的 AlgIPC.exe（Allegro 辅助进程，空转吃 CPU）；开着 Allegro 时别用')
    return parser.parse_args(argv)


def load_component(part, fixtures, folder):
    if fixtures:
        path = Path(fixtures) / (part + '.json')
        if path.exists():
            return parse_component(json.loads(path.read_text('utf-8')), part)
    if folder:
        path = Path(folder) / part / (part + '.json')
        if path.exists():
            return parse_component(json.loads(path.read_text('utf-8')), part)
    raise FileNotFoundError('找不到 %s 的官方库 JSON' % part)


def main(argv=None):
    args = parse_args(argv)
    from lcsc3d.eda.cadence import allegro_batch
    if args.clean_algipc:
        print('清掉残留 AlgIPC：%d 个' % allegro_batch.kill_orphan_algipc())
    parts = [p.strip().upper() for p in args.parts.split(',') if p.strip()]
    components, missing = [], []
    for part in parts:
        try:
            components.append(load_component(part, args.fixtures, args.folder))
        except Exception as exc:
            missing.append((part, str(exc)))

    requested = {c.part: ('CADENCE_SYMBOL', 'CADENCE_FOOTPRINT') for c in components}
    artifacts, errors = (cadence.build_library(components, requested, args.lib)
                         if components else ([], {}))

    root = Path(args.out).resolve()
    written = []
    for artifact in artifacts:
        target = root / artifact.path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(artifact.payload)
        written.append((artifact.format, target, len(artifact.payload)))

    print('器件 %d 个，符号 %d 个、封装脚本 %d 个' % (
        len(components),
        sum(1 for f, _p, _s in written if f == 'CADENCE_SYMBOL'),
        sum(1 for f, _p, _s in written if f == 'CADENCE_FOOTPRINT')))
    for fmt, path, size in written:
        print(f'  [OK] {cadence.FORMAT_LABELS[fmt]}  {path.name}  ({size:,} B)')
    for part, message in missing:
        print(f'  [SKIP] {part}: {message}')
    for (part, fmt), message in sorted(errors.items()):
        print(f'  [FAIL] {part} {cadence.FORMAT_LABELS.get(fmt, fmt)}: {message}')

    if not args.compile:
        return 0 if not errors else 1

    from lcsc3d.eda.cadence import allegro_batch
    items = [(path.stem, path.read_text('utf-8'))
             for fmt, path, _size in written if fmt == 'CADENCE_FOOTPRINT']
    if not items:
        print('没有封装脚本可编译')
        return 1
    print('— 一个 Allegro 进程跑 %d 个封装（启动只算一次）' % len(items))
    results = allegro_batch.convert_many(
        items, root / args.lib, allegro=args.allegro, template=args.template,
        timeout=args.timeout,
        keep=str(root / '_allegro_work') if args.keep_work else None)
    bad = 0
    for item in results:
        flag = '[OK]' if item.ok else '[FAIL]'
        sizes = ' '.join(f'{p.name} {p.stat().st_size:,}B'
                         for p in (item.dra, item.psm) if p)
        print(f'  {flag} {item.name}: {item.message}  {sizes}')
        for line in allegro_batch.journal_errors(item.journal)[:3]:
            print('        ! ' + line)
        bad += 0 if item.ok else 1
    print('封装成功 %d / %d' % (len(results) - bad, len(results)))
    return 0 if bad == 0 and not errors and not missing else 1


if __name__ == '__main__':
    sys.exit(main())