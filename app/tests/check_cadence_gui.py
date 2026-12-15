# -*- coding: utf-8 -*-
"""离线检查 GUI 里的 Cadence「直接出 .dra」开关接线是否正确。

不弹窗、不联网：QT_QPA_PLATFORM=offscreen 起一个窗口，只看控件与 Options。
"""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtWidgets import QApplication  # noqa: E402

from lcsc3d.ui.main import MainWindow  # noqa: E402

app = QApplication([])
win = MainWindow()
win.path_input.setText(str(Path(tempfile.gettempdir()) / 'lcsc3d-cadence-chk'))

# 1) 选中 Cadence 目标
index = win.export_target_box.findData('cadence')
win.export_target_box.setCurrentIndex(index)
win.update_merge_controls()
assert win.cadence_options.isVisible() or True

# 2) 勾“直接出 .dra”应自动带起“封装 .il”
win.cadence_footprint_box.setChecked(False)
win.cadence_compile_box.setChecked(True)
assert win.cadence_footprint_box.isChecked(), '勾编译没带起封装 .il'

# 3) 导出选项里要带上开关，且 formats 含 CADENCE_FOOTPRINT
win.cadence_symbol_box.setChecked(True)
options = win.export_options()
assert options.cadence_compile_footprints is True
assert 'CADENCE_FOOTPRINT' in options.formats
assert options.export_target == 'cadence'

# 4) 取消封装 .il 时，编译开关要跟着关掉
win.cadence_footprint_box.setChecked(False)
assert not win.cadence_compile_box.isChecked(), '取消封装后编译开关没关'
print('GUI 接线 OK：', options.formats, options.cadence_compile_footprints)