# -*- coding: utf-8 -*-
"""把 writer_olb 生成的库 XML 交给 Capture 的 XMATIC 原语编译成 .olb。

不依赖 Capture GUI：直接用 SPB 自带的 tclsh + orDb_Dll_Tcl64.dll。
（Capture 命令窗口里手敲 Tcl 容易丢回车，这条路更稳。）

用法：
    python -m src.olb_import samples/out/M1_C8734.xml samples/out/STM32F103C8T6_M1.olb
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

SPB = Path(os.environ.get('SPB_ROOT', r'C:\Cadence\SPB_17.4'))
TCLSH = SPB / 'tools' / 'bin' / 'tclsh.exe'
DLL = SPB / 'tools' / 'bin' / 'orDb_Dll_Tcl64.dll'

TCL = '''load "{dll}" DboTclWriteBasic
XMATIC_XML2OLB "{xml}" "{olb}" 1
'''


def xml_to_olb(xml_path: Path, olb_path: Path) -> Path:
    xml_path = Path(xml_path).resolve()
    olb_path = Path(olb_path).resolve()
    olb_path.parent.mkdir(parents=True, exist_ok=True)
    script = TCL.format(dll=DLL.as_posix(), xml=xml_path.as_posix(), olb=olb_path.as_posix())
    with tempfile.NamedTemporaryFile('w', suffix='.tcl', delete=False, encoding='ascii') as f:
        f.write(script)
        tcl_file = f.name
    env = dict(os.environ)
    env['PATH'] = ';'.join([str(SPB / 'tools' / 'bin'), str(SPB / 'tools' / 'libutil' / 'bin'), env.get('PATH', '')])
    try:
        proc = subprocess.run([str(TCLSH), tcl_file], capture_output=True, text=True, env=env, timeout=180)
    finally:
        Path(tcl_file).unlink(missing_ok=True)
    log = (proc.stdout or '') + (proc.stderr or '')
    ok = 'Saving Library' in log or 'is successful' in log
    if not ok or not olb_path.exists() or olb_path.stat().st_size == 0:
        raise RuntimeError(f'XMATIC_XML2OLB 失败：\n{log}')
    return olb_path


if __name__ == '__main__':
    if len(sys.argv) != 3:
        print(__doc__)
        raise SystemExit(2)
    out = xml_to_olb(Path(sys.argv[1]), Path(sys.argv[2]))
    print(f'OK -> {out}  ({out.stat().st_size} bytes)')
