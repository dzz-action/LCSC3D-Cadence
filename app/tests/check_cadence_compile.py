# -*- coding: utf-8 -*-
"""端到端：走应用自己的导出流水线，勾“直接出 .dra/.psm/.pad”，看是否出三件套。

    python tests/check_cadence_compile.py C8734 C20197 C5879483 C31966
"""
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lcsc3d.eda.cadence_export import export_batch
from lcsc3d.eda.easyeda_import import parse_component
from lcsc3d.services.backend import Options, Result

APP = Path(__file__).resolve().parents[1]
FIXTURES = APP / 'tests' / 'fixtures'
OUT = Path(os.environ.get('CADENCE_OUT') or Path(tempfile.gettempdir()) / 'lcsc3d-cadence-chk')


def main(parts):
    components = [parse_component(json.loads((FIXTURES / (p + '.json')).read_text('utf-8')), p)
                  for p in parts]
    entries = {c.part: (c, None, []) for c in components}
    results = [Result(part=c.part, status='处理中') for c in components]
    options = Options(OUT, ('CADENCE_SYMBOL', 'CADENCE_FOOTPRINT'), export_target='cadence',
                      cadence_library_name='APPLIB', cadence_compile_footprints=True,
                      bind_3d_models=False)
    export_batch(results, entries, options)

    bad = 0
    for result in results:
        compiled = [f for f in result.files if Path(f).suffix.lower() in ('.dra', '.psm', '.pad')]
        ok = any(Path(f).suffix.lower() == '.dra' for f in compiled) and \
            any(Path(f).suffix.lower() == '.psm' for f in compiled)
        bad += 0 if ok else 1
        print(('[OK] ' if ok else '[FAIL] ') + result.part, '|', result.message)
        for path in compiled:
            print('       ', Path(path).name, Path(path).stat().st_size, 'B')
        for error in result.export_errors:
            print('        !', error)
    print('端到端成功 %d / %d' % (len(results) - bad, len(results)))
    return 0 if bad == 0 else 1


if __name__ == '__main__':
    sys.exit(main([p.upper() for p in sys.argv[1:]] or ['C8734']))