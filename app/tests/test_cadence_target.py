"""Cadence 目标的离线验收：官方 JSON → IR → .olb / .il。

不联网、不开 GUI；.olb 的编译依赖本机 SPB 的 tclsh，缺了自动 skip。
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lcsc3d.core.errors import DownloadError
from lcsc3d.eda.cadence import mapping
from lcsc3d.eda.cadence_target import FORMATS, build_library, conversion_warnings, library_name
from lcsc3d.eda.easyeda_import import parse_component

FIXTURES = Path(__file__).parent / 'fixtures'
SPB_TCLSH = Path(os.environ.get('SPB_ROOT', r'C:\Cadence\SPB_17.4')) / 'tools' / 'bin' / 'tclsh.exe'


def load(part):
    return parse_component(json.loads((FIXTURES / (part + '.json')).read_text('utf-8')), part)


class CadenceTargetTest(unittest.TestCase):
    def test_library_name_sanitised(self):
        self.assertEqual(library_name('LCSC3D Cadence/中文'), 'LCSC3DCadence中文')
        self.assertEqual(library_name('_A B_'), 'A B'.replace(' ', ''))
        with self.assertRaises(DownloadError):
            library_name('///')

    def test_footprint_script_generated(self):
        component = load('C8734')
        artifacts, errors = build_library([component], {'C8734': ('CADENCE_FOOTPRINT',)}, 'LCSC3D')
        self.assertEqual(errors, {})
        self.assertEqual(len(artifacts), 1)
        artifact = artifacts[0]
        self.assertEqual(artifact.format, 'CADENCE_FOOTPRINT')
        text = artifact.payload.decode('utf-8')
        self.assertIn('axlDBCreatePin', text)
        self.assertEqual(text.count('axlDBCreatePin'), 48)
        self.assertIn('LQFP-48', artifact.path)
        # 丝印折线（含 SVG 直线路径、圆点）必须真的落进脚本，不能只剩占地框
        self.assertIn('axlDBCreateLine', text)
        self.assertIn('PACKAGE GEOMETRY/SILKSCREEN_TOP', text)

    @unittest.skipUnless(SPB_TCLSH.exists(), '本机没有 OrCAD SPB，跳过 .olb 编译')
    def test_symbol_library_compiled(self):
        component = load('C8734')
        artifacts, errors = build_library([component], {'C8734': FORMATS}, 'LCSC3D_Test')
        self.assertEqual(errors, {})
        symbol = next(a for a in artifacts if a.format == 'CADENCE_SYMBOL')
        self.assertEqual(symbol.path, 'LCSC3D_Test.olb')
        self.assertGreater(len(symbol.payload), 2048)
        self.assertEqual(symbol.parts, ('C8734',))

    def test_multi_unit_symbol_written_as_lettered_libparts(self):
        # CI-005：FPGA 在立创按 bank 拆成 4 个 unit。Capture 库里的"多部件"就是
        # 「一个 Package 带多个 LibPart」，LibPart 名 = 器件名 + 字母、isHomogeneous=0，
        # 样本见 Gate.olb 的 MC10102A..D 与 OPAmp.olb 的 LTC1442A/B。
        import types
        from lcsc3d.eda import eda_ir
        from lcsc3d.eda.cadence import writer_olb

        def one_unit(number):
            return eda_ir.SymbolUnit(number=number, items=(
                eda_ir.Pin(number=str(number), name='P%d' % number,
                           body=eda_ir.Point(x=0, y=0),
                           connection=eda_ir.Point(x=-2.54, y=0)),
            ))

        symbol = eda_ir.Symbol(name='MU', reference='U?',
                               units=(one_unit(1), one_unit(2)))
        stub = types.SimpleNamespace(mpn='MU', part='C000000', title='MU',
                                     description='', footprint_name='', symbol=symbol)
        comp = mapping.symbol(stub, [])
        self.assertEqual(len(comp.symbol.units), 2)
        root = writer_olb.build_lib([comp], 'MU').getroot()
        packages = root.findall('Package')
        self.assertEqual(len(packages), 1)
        pkg = packages[0]
        self.assertEqual(pkg.find('Defn').get('isHomogeneous'), '0')
        libparts = pkg.findall('LibPart')
        self.assertEqual([lp.find('Defn').get('CellName') for lp in libparts],
                         ['MU_C000000A', 'MU_C000000B'])
        # 每个 unit 只装自己的图形与引脚，PhysicalPart 也只映射本单元
        for lp in libparts:
            self.assertEqual(len(lp.find('NormalView').findall('SymbolPinScalar')), 1)
            self.assertEqual(len(lp.find('PhysicalPart').findall('PinNumber')), 1)

    def test_single_unit_symbol_keeps_plain_name(self):
        # 单单元必须保持原样：Package 名即 LibPart 名、isHomogeneous=1，不能多出字母后缀
        from lcsc3d.eda.cadence.writer_olb import build_lib
        component = load('C8734')
        root = build_lib([mapping.symbol(component, [])], 'SU').getroot()
        pkg = root.find('Package')
        self.assertEqual(pkg.find('Defn').get('isHomogeneous'), '1')
        self.assertEqual(len(pkg.findall('LibPart')), 1)

    def test_warnings_are_silent_for_drawable_graphics(self):
        # C20197 的符号是折线画的：折线现在会写成 <Polyline> 落进 .olb，
        # 因此不再报"符号折线未导出"；警告只剩真正丢掉的图元（过孔、异形焊盘）。
        component = load('C20197')
        warnings = conversion_warnings(component, ('CADENCE_SYMBOL',))
        self.assertEqual(warnings, ())

    def test_symbol_polylines_persisted(self):
        # 折线必须真的进 .olb：反导后的 XML 里应有 <Polyline> + <PolylinePoint>
        from lcsc3d.eda.cadence.writer_olb import build_lib
        component = load('C20197')
        tree = build_lib([mapping.symbol(component, [])], 'PL')
        root = tree.getroot()
        ns = {'': ''}
        polylines = [e for e in root.iter('Polyline')]
        points = [e for e in root.iter('PolylinePoint')]
        self.assertEqual(len(polylines), 20)
        self.assertGreater(len(points), 40)

    def test_batch_skill_builds_every_design_in_one_run(self):
        # 多器件必须共用一次 Allegro 启动：一段 SKILL 里 N 组
        # 开模板 / 改名 / load，最后只有一个 exit。
        from lcsc3d.eda.cadence.allegro_batch import build_batch_il
        designs = [('R0603', Path('C:/w/R0603.il')), ('SOIC-8_A', Path('C:/w/SOIC-8_A.il'))]
        text = build_batch_il(designs, Path('C:/w/_pkg_template.dra'))
        self.assertEqual(text.count('axlOpenDesignForBatch'), 2)
        self.assertEqual(text.count('axlRenameDesign'), 2)
        self.assertEqual(text.count('  (load '), 2)
        self.assertEqual(text.count('axlShell "exit"'), 1)
        self.assertIn('"R0603"', text)
        self.assertIn('BATCH_END', text)

    def test_journal_errors_extracted(self):
        from lcsc3d.eda.cadence.allegro_batch import journal_errors
        journal = '\n'.join((
            '(00:00:23) *Error* eval: undefined function - GTSys_Int',
            '(00:00:31) DRC done; No DRC errors detected',
            "'X.dra' saved",
        ))
        errors = journal_errors(journal)
        self.assertEqual(len(errors), 1)
        self.assertIn('GTSys_Int', errors[0])

    def test_algipc_cleanup_never_touches_existing_ones(self):
        # Allegro 每次启动留一个 AlgIPC 空转；清理只能动"本次新增"，
        # 用户正开着的那些必须原样保留。
        from lcsc3d.eda.cadence import allegro_batch
        existing = allegro_batch.algipc_pids()
        self.assertIsInstance(existing, set)
        self.assertEqual(allegro_batch.kill_orphan_algipc(keep=existing), 0)
        self.assertEqual(allegro_batch.kill_orphan_algipc(pids=set()), 0)

    def test_round_pad_normalised_from_ellipse(self):
        # CI-001：EasyEDA 用 ellipse/oval 且宽高相等表示“圆”，本身没有 round 类型。
        # 未归一化时 writer_skill 的“宽高相等 → SQUARE”分支会把圆焊盘画成方块，
        # BGA 这类圆形焊盘阵列会整体变方。这里锁住“圆要出 CIRCLE、椭圆保持矩形”。
        import types
        from lcsc3d.eda import eda_ir
        from lcsc3d.eda.cadence import ir, writer_skill
        round_pad = eda_ir.Pad(number='1', shape='ellipse',
                               size=eda_ir.Point(x=0.5, y=0.5),
                               copper_center=eda_ir.Point(x=0.0, y=0.0))
        oval_pad = eda_ir.Pad(number='2', shape='ellipse',
                              size=eda_ir.Point(x=0.5, y=0.3),
                              copper_center=eda_ir.Point(x=1.0, y=0.0))
        source = eda_ir.Footprint(name='CHK-2', items=(round_pad, oval_pad))
        stub = types.SimpleNamespace(mpn='CHK', part='CHK',
                                     footprint_name='CHK-2', footprint=source)
        footprint = mapping.footprint(stub, [])
        self.assertEqual([p.shape for p in footprint.pads],
                         [ir.PadShape.ROUND, ir.PadShape.ELLIPSE])
        text = writer_skill.generate_il(types.SimpleNamespace(mpn='CHK', part='CHK',
                                                             lcsc='C000000',
                                                             footprint=footprint))
        self.assertIn("?figure 'CIRCLE", text)
        # CIRCLE 的 figureSize 必须宽高都写；写 "0.5:0.0000" 会被 17.4 拒绝
        # （*WARNING* Figure CIRCLE and size (5000 0)），.pad 不落盘。
        self.assertIn('?figureSize 0.5000:0.5000', text)
        self.assertNotIn("?figure 'SQUARE", text)
        self.assertIn('?figure \'RECTANGLE', text)

    def test_polygon_pad_written_as_shape_symbol(self):
        """异形（多边形）焊盘：走 shape symbol —— 先出 cw_shapes 顶点表，padstack 用 ?figure 引用。

        实测 17.4：轮廓不闭合会在编译 .ssm 时报 SPMHDB-190 / SPMHA1-273，
        padstack 随后 SPMHDB-273 加载失败，所以首点必须重复闭合。
        """
        ring = [(-0.76, -1.71), (0.76, -1.71), (0.76, -0.60), (0.30, -0.60),
                (0.30, 0.60), (-0.30, 0.60), (-0.30, -0.60), (-0.76, -0.60)]
        import types
        from lcsc3d.eda.cadence import ir, writer_skill
        pad = ir.Pad(number='1', shape=ir.PadShape.POLYGON, w=1.52, h=2.31,
                     x=0.0, y=0.0, points=[ir.Point(x, y) for x, y in ring])
        footprint = ir.Footprint(name='CHK-POLY', pads=[pad])
        comp = types.SimpleNamespace(mpn='CHK', part='CHK', lcsc='C000000',
                                     footprint=footprint)

        names = writer_skill.padstack_names(footprint.pads)
        figure = writer_skill.figure_name(names[id(pad)])
        shapes = writer_skill.shape_symbols(comp)
        self.assertEqual([s[0] for s in shapes], [figure])

        text = writer_skill.generate_il(comp)
        self.assertIn('(defun cw_shapes ()', text)
        self.assertIn(f'(list "{figure}"', text)
        self.assertIn(f'?figure "{figure}" ?figureSize 1.5200:2.3100', text)
        # 闭合：顶点表首尾同点（-0.76,-1.71 → mil）
        first = '-29.9213:-67.3228'
        self.assertEqual(text.count(first), 2)          # 首尾各一次 = 已闭合
        ring_line = next(line for line in text.splitlines() if first in line)
        self.assertTrue(ring_line.strip().startswith('(list -29.9213:-67.3228'))
        self.assertTrue(ring_line.strip().endswith('-29.9213:-67.3228)'))

    def test_padstack_has_solder_and_paste_mask(self):
        """焊盘必须显式建阻焊/助焊层，否则板厂拿到的焊盘没有开窗。

        实测：只写 TOP/BOTTOM 时，Padstack 编辑器里 SOLDERMASK_TOP / PASTEMASK_TOP 全是 None，
        做出来焊盘被阻焊盖住。阻焊按每边 0.05 mm 外扩，助焊取焊盘原尺寸，通孔不做助焊。
        """
        from lcsc3d.eda.cadence import ir, writer_skill
        import types
        smd = ir.Pad(number='1', shape=ir.PadShape.RECT, w=0.30, h=1.00, x=0.0, y=0.0)
        th = ir.Pad(number='2', shape=ir.PadShape.ROUND, w=1.20, h=1.20, x=2.0, y=0.0, drill=0.6)
        footprint = ir.Footprint(name='CHK-MASK', pads=[smd, th])
        comp = types.SimpleNamespace(mpn='CHK', part='CHK', lcsc='C000000', footprint=footprint)
        text = writer_skill.generate_il(comp)

        # 贴片盘：TOP + 阻焊 + 助焊；阻焊外扩 0.05 mm/边
        self.assertIn('?layer "TOP"', text)
        self.assertIn('?layer "SOLDERMASK_TOP"', text)
        self.assertIn('?layer "PASTEMASK_TOP"', text)
        self.assertIn('?figureSize 0.4000:1.1000', text)     # 阻焊 0.30+0.1 x 1.00+0.1
        # 通孔盘：两面阻焊，不要助焊
        self.assertIn('?layer "SOLDERMASK_BOTTOM"', text)
        self.assertNotIn('?layer "PASTEMASK_BOTTOM"', text)

    def test_polygon_same_bbox_different_outline_gets_distinct_names(self):
        """两个外框一样、轮廓不同的多边形不能撞同一个 padstack 名。"""
        from lcsc3d.eda.cadence import ir, writer_skill
        a = ir.Pad(number='1', shape=ir.PadShape.POLYGON, w=1.0, h=1.0, x=0.0, y=0.0,
                   points=[ir.Point(-0.5, -0.5), ir.Point(0.5, -0.5), ir.Point(0.0, 0.5)])
        b = ir.Pad(number='2', shape=ir.PadShape.POLYGON, w=1.0, h=1.0, x=2.0, y=0.0,
                   points=[ir.Point(1.5, -0.5), ir.Point(2.5, -0.5), ir.Point(2.0, 0.5)])
        names = writer_skill.padstack_names([a, b])
        self.assertNotEqual(names[id(a)], names[id(b)])
        self.assertEqual(names[id(a)], 'smd_p100x100')
        self.assertTrue(names[id(b)].startswith('smd_p100x100_'))

    def test_reference_and_value_hug_body(self):
        """位号/值贴本体写，且按 body 而不是 BBox 定位。

        原来写的是 `y1 - 10` / `y2 + 10`，本意是 10 个 XML 单位（0.01 inch），但那是 mm，
        结果符号上方空出 10 mm（用户反馈"位号和器件名离符号太远"）；后来又改成跟 BBox 走，
        BBox 一旦被引脚撑大，器件名又离本体一截（用户实测"器件名还有一些距离"）。
        """
        from lcsc3d.eda.cadence import ir, writer_olb
        body = ir.BodyRect(-10.0, -5.0, 10.0, 5.0, fill=0)
        pin = ir.Pin(number='1', name='A', x=-10.0, y=0.0, length=2.54,
                     orientation=ir.Orientation.LEFT)
        comp = ir.Component(mpn='GAP', lcsc='C1', symbol=ir.Symbol(
            units=[ir.SymbolUnit(body=[body], pins=[pin])]), package_name='GAP')
        tree = writer_olb.build_lib([comp], 'T')
        libpart = next(tree.getroot().iter('LibPart'))
        props = {p.find('Defn').get('name'): int(p.find('Defn').get('locY'))
                 for p in libpart.find('NormalView').findall('SymbolDisplayProp')}
        unit = ir.XML_UNIT
        self.assertAlmostEqual(props['Part Reference'] * unit, -5.0 - writer_olb.REF_GAP,
                               delta=0.13)
        self.assertAlmostEqual(props['Value'] * unit, 5.0 + writer_olb.VAL_GAP, delta=0.13)

    def test_tight_body_hides_pin_names(self):
        """本体太小放不下引脚名时，整块隐藏引脚名（Capture 无法把名字挪到本体外）。

        三角形运放是典型：本体 5 mm 见方要塞 5 个名字，Capture 又只会把名字画在
        本体内侧（BBox 撑大也没用，GCMP/GCMP_P 对照实测），只能不显示。
        """
        from lcsc3d.eda.cadence import ir, writer_olb
        tri = ir.BodyPolyline(points=[ir.Point(-2.54, -2.54), ir.Point(2.54, 0.0),
                                     ir.Point(-2.54, 2.54), ir.Point(-2.54, -2.54)],
                              line_width=0.15)
        pins = [
            ir.Pin(number='1', name='OUT', x=2.54, y=0.0, length=2.54,
                   orientation=ir.Orientation.RIGHT),
            ir.Pin(number='3', name='+IN', x=-2.54, y=-1.27, length=2.54,
                   orientation=ir.Orientation.LEFT),
            ir.Pin(number='4', name='-IN', x=-2.54, y=1.27, length=2.54,
                   orientation=ir.Orientation.LEFT),
        ]
        comp = ir.Component(mpn='TRI', lcsc='C1', symbol=ir.Symbol(
            units=[ir.SymbolUnit(body=[tri], pins=pins)]), package_name='TRI')
        root = writer_olb.build_lib([comp], 'T').getroot()
        view = next(root.iter('NormalView'))
        names = view.find('IsPinNamesVisible').find('Defn').get('val')
        numbers = view.find('IsPinNumbersVisible').find('Defn').get('val')
        self.assertEqual(names, '0')      # 名字挤不下 → 隐藏
        self.assertEqual(numbers, '1')    # 引脚号照旧
        bbox = view.find('SymbolBBox').find('Defn')
        unit = ir.XML_UNIT
        # BBox 只圈本体（±2.54 mm），圈到引脚会让右侧引脚名跑到本体外
        self.assertAlmostEqual(int(bbox.get('x1')) * unit, -2.54, places=1)
        self.assertAlmostEqual(int(bbox.get('x2')) * unit, 2.54, places=1)

    def test_compile_failure_is_visible_in_result(self):
        """A checked compile option must never silently stop after writing only .il."""
        from lcsc3d.eda.cadence.allegro_batch import FootprintResult
        from lcsc3d.eda.cadence_export import export_batch
        from lcsc3d.services.backend import Options, Result

        component = load('C8734')
        with tempfile.TemporaryDirectory() as folder:
            options = Options(Path(folder), ('CADENCE_FOOTPRINT',), export_target='cadence',
                              cadence_compile_footprints=True, bind_3d_models=False)
            result = Result('C8734', '等待合并', pending_formats=['CADENCE_FOOTPRINT'])
            def fail_compile(items, *args, **kwargs):
                return [FootprintResult(name=name, ok=False, message='缺少封装模板')
                        for name, _text in items]
            with patch('lcsc3d.eda.cadence.allegro_batch.convert_many', side_effect=fail_compile):
                export_batch([result], {'C8734': (component, None, {})}, options)
            self.assertTrue(any(file.endswith('.il') for file in result.files))
            self.assertEqual(result.export_errors,
                             ['CADENCE_FOOTPRINT：封装编译失败：缺少封装模板'])
            self.assertIn('缺少封装模板', result.message)

    def test_compiled_files_are_restored_by_output_transaction(self):
        from lcsc3d.core.app_logging import close_logging
        from lcsc3d.eda.cadence.allegro_batch import _copy_output
        from lcsc3d.services.output_transaction import OutputTransaction

        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {'LOCALAPPDATA': folder}):
            self.addCleanup(close_logging)
            root = Path(folder)
            source = root / 'source.dra'
            source.write_bytes(b'new-compiled-content')
            existing = root / 'library' / 'existing.dra'
            existing.parent.mkdir()
            existing.write_bytes(b'original-library')
            created = root / 'library' / 'created.pad'
            with OutputTransaction() as transaction:
                _copy_output(source, existing)
                _copy_output(source, created)
                self.assertEqual(existing.read_bytes(), b'new-compiled-content')
                self.assertEqual(transaction.rollback(), [])
            self.assertEqual(existing.read_bytes(), b'original-library')
            self.assertFalse(created.exists())

    def test_cadence_templates_are_declared_for_frozen_build(self):
        app = Path(__file__).resolve().parents[1]
        for name in ('_pkg_template.dra', '_shape_template.dra'):
            self.assertTrue((app / 'lcsc3d/eda/cadence/templates' / name).is_file(), name)
        spec = (app / 'LCSC3D.spec').read_text(encoding='utf-8')
        self.assertIn("lcsc3d/eda/cadence/templates'), 'lcsc3d/eda/cadence/templates'", spec)

    def test_big_body_keeps_bbox_on_body(self):
        """大本体（方框符号）：BBox 只圈本体。

        实测 17.4：BBox 一旦圈到引脚端头，右侧引脚的名与号就会左右互换
        （名字被画到本体外、编号挤进本体内侧），见 KNOWN-ISSUES.md CI-012。
        """
        from lcsc3d.eda.cadence import ir, writer_olb
        body = ir.BodyRect(-11.43, -13.97, 11.43, 13.97, fill=0)
        pins = [ir.Pin(number=str(i + 1), name='VISOOUT', x=-11.43, y=12.0 - i * 2.54,
                       length=2.54, orientation=ir.Orientation.LEFT) for i in range(10)]
        comp = ir.Component(mpn='BOX', lcsc='C1', symbol=ir.Symbol(
            units=[ir.SymbolUnit(body=[body], pins=pins)]), package_name='BOX')
        root = writer_olb.build_lib([comp], 'T').getroot()
        view = next(root.iter('NormalView'))
        bbox = view.find('SymbolBBox').find('Defn')
        unit = ir.XML_UNIT
        self.assertAlmostEqual(int(bbox.get('x1')) * unit, -11.43, places=1)
        self.assertAlmostEqual(int(bbox.get('y2')) * unit, 13.97, places=1)
        self.assertEqual(view.find('IsPinNamesVisible').find('Defn').get('val'), '1')


if __name__ == '__main__':
    unittest.main(verbosity=2)
