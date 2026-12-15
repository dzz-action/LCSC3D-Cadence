"""Offline UI-to-Allegro acceptance for the frozen Cadence delivery."""
import copy
import json
from dataclasses import replace
from pathlib import Path
import sys
import time

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication


def start(window, folder):
    from lcsc3d.ui import main
    from lcsc3d.eda.cadence.allegro_batch import shape_template_path, template_path

    destination = Path(folder).resolve()
    destination.mkdir(parents=True, exist_ok=True)
    parts = ('C8734', 'C31966')
    data = {part: json.loads((destination / 'fixtures' / (part + '.json')).read_text(encoding='utf-8'))
            for part in parts}

    class OfflineApi(main.NetworkApi):
        def get_cad_data_of_component(self, part):
            self.check_cancelled()
            return copy.deepcopy(data[part])

    main.NetworkApi = OfflineApi

    # Existing offline fixtures have no polygon pads. Derive one deterministic
    # polygon pad from C31966 so the frozen shape-template path is exercised too.
    from lcsc3d.services import backend
    from lcsc3d.eda import eda_ir
    original_parse_component = backend.parse_component

    def parse_with_polygon(data, part, check_cancelled=lambda: None, *, domains=('symbol', 'footprint')):
        component = original_parse_component(data, part, check_cancelled, domains=domains)
        if part != 'C31966' or component.footprint is None:
            return component
        items = []
        converted = False
        for item in component.footprint.items:
            if not converted and isinstance(item, eda_ir.Pad) and item.shape == 'rect':
                cx, cy = item.copper_center.x, item.copper_center.y
                left, right = cx - item.size.x / 2, cx + item.size.x / 2
                bottom, top = cy - item.size.y / 2, cy + item.size.y / 2
                item = replace(item, shape='polygon', vertices=(
                    eda_ir.Point(left, bottom), eda_ir.Point(right, bottom),
                    eda_ir.Point(right, cy), eda_ir.Point(cx, top),
                    eda_ir.Point(left, cy), eda_ir.Point(left, bottom)))
                converted = True
            items.append(item)
        if not converted:
            raise AssertionError('C31966 fixture has no rectangular pad for polygon verification')
        return replace(component, footprint=replace(component.footprint, items=tuple(items)))

    backend.parse_component = parse_with_polygon
    QApplication.instance().setQuitOnLastWindowClosed(False)
    window.request_component_info = lambda: None
    window.show_preview = lambda *args, **kwargs: None
    window.step_box.setChecked(False)
    window.obj_box.setChecked(False)
    window.pdf_box.setChecked(False)
    window.export_target_box.setCurrentIndex(window.export_target_box.findData('cadence'))
    window.cadence_symbol_box.setChecked(True)
    window.cadence_footprint_box.setChecked(True)
    window.cadence_compile_box.setChecked(True)
    window.cadence_library_input.setText('CadenceFrozenVerification')
    window.path_input.setText(str(destination / 'outputs'))
    window.input.setPlainText('\n'.join(parts))
    window.load_queue()

    report = {
        'version': main.VERSION,
        'frozen': bool(getattr(sys, 'frozen', False)),
        'parts': list(parts),
        'templates': {
            'package': str(template_path()),
            'package_exists': template_path().is_file(),
            'shape': str(shape_template_path()),
            'shape_exists': shape_template_path().is_file(),
        },
    }
    state = {'started': False, 'done': False}
    deadline = time.monotonic() + 240
    timer = QTimer(window)

    def finish(error=''):
        if state['done']:
            return
        state['done'] = True
        timer.stop()
        results = list(window.results.values())
        try:
            if not report['templates']['package_exists'] or not report['templates']['shape_exists']:
                raise AssertionError('Frozen Allegro templates are missing')
            if not error:
                if len(results) != len(parts):
                    raise AssertionError(f'Expected {len(parts)} results, got {len(results)}')
                for result in results:
                    if result.status != '成功' or result.export_errors:
                        raise AssertionError(f'{result.part}: {result.status}: {result.export_errors}')
                    suffixes = {Path(file).suffix.lower() for file in result.files}
                    required = {'.olb', '.il', '.dra', '.psm', '.pad'}
                    if not required <= suffixes:
                        raise AssertionError(f'{result.part}: missing {sorted(required - suffixes)}')
                    for file in result.files:
                        path = Path(file)
                        if not path.is_file() or path.stat().st_size == 0:
                            raise AssertionError(f'Invalid output: {path}')
                if not any(Path(file).suffix.lower() == '.ssm'
                           for result in results for file in result.files):
                    raise AssertionError('Polygon-pad shape symbol was not generated')
        except Exception as exc:
            error = str(exc) or type(exc).__name__
        report.update(
            success=not error,
            error=error,
            results=[vars(result) for result in results],
            output_files=[str(path) for path in sorted((destination / 'outputs').rglob('*')) if path.is_file()],
        )
        (destination / 'cadence-verification.json').write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        if window.worker and window.worker.isRunning():
            window.worker.cancelled.set()
        window.close()
        def exit_when_idle():
            if window.worker and window.worker.isRunning():
                QTimer.singleShot(100, exit_when_idle)
            else:
                QApplication.instance().exit(1 if error else 0)
        QTimer.singleShot(100, exit_when_idle)

    def tick():
        try:
            if time.monotonic() > deadline:
                finish('Cadence frozen acceptance timed out')
                return
            if not state['started']:
                state['started'] = True
                window.start_batch()
                if not window.batch_running and not (window.worker and window.worker.isRunning()):
                    finish('Cadence batch did not start: ' + window.run_status.text())
                return
            if not window.batch_running and not (window.worker and window.worker.isRunning()):
                finish()
        except Exception as exc:
            finish(str(exc) or type(exc).__name__)

    timer.timeout.connect(tick)
    timer.start(250)
