"""IR -> Capture Library XML（.olb 导入源）。

用法：
    python src/writer_olb.py out.xml <封装器件>      # 见 samples 里的构造示例

约定：IR 里一律 mm，本模块负责换成 XML 的 0.01 inch 单位。
"""
from __future__ import annotations

import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import List

sys.path.insert(0, str(Path(__file__).resolve().parent))

from .ir import (  # noqa: E402
    BodyEllipse, BodyPolygon, BodyPolyline, BodyRect, Component, Orientation, Pin, Point, Text,
    XML_UNIT,
)
from .naming import allegro_name  # noqa: E402

# 24 个默认字体，index 与 SymbolDisplayProp/PropFont 对应。height 单位未定（见规格书 §10.1），
# 这里照 17.4 自己的默认值分布写：0-2、5-16 为 -9；3-4、17-23 为 8。
_FONT_NEG = {0, 1, 2, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16}
_FONT_COURIER = {13}


def _u(mm: float) -> int:
    """mm -> 0.01 inch 单位。"""
    return int(round(mm / XML_UNIT))


# 位号/值离本体的距离（mm）。官方 LTC1442.olb 是"位号在上方 5.08 mm、值在下方 2.54 mm"。
# 这里两个都用 2.54：原来写的是 y1 - 10 / y2 + 10，把单位当成 0.01 inch 了，实际是 10 mm，
# 符号上方空出一大截（用户反馈"位号和器件名离符号太远"）。
REF_GAP = 2.54
VAL_GAP = 2.54

# 引脚名占位估算：1.27 mm 字高下一个字符约 0.9 mm 宽
CHAR_W = 0.9
NAME_CLEAR = 2.54


def _names_too_tight(unit, x1: float, y1: float, x2: float, y2: float) -> bool:
    """本体太小、引脚名挤不下时返回 True。

    Capture 按 SymbolBBox 决定引脚名画在本体内侧还是外侧：BBox 只圈本体时名字画在里面
    （普通方框符号正确），把引脚也圈进来时名字被挤到本体外。三角形运放这类小本体
    （2.5 mm 见方放 5 个名字）在里面必然叠字，只能靠撑大 BBox 换到外面去。
    """
    w, h = x2 - x1, y2 - y1
    for p in unit.pins:
        if not p.visible or not p.name:
            continue
        room = w if p.orientation in (Orientation.LEFT, Orientation.RIGHT) else h
        if room < len(p.name) * CHAR_W + NAME_CLEAR:
            return True
    return False


def _defn(parent, tag: str, **attrs) -> ET.Element:
    """对象层：<tag><Defn .../></tag>。"""
    e = ET.SubElement(parent, tag)
    d = ET.SubElement(e, 'Defn')
    for k, v in attrs.items():
        d.set(k.rstrip('_'), str(v))
    return e


def _bare(parent, **attrs) -> ET.Element:
    """容器层：Lib / Package / LibPart / View 的属性直接挂在 <Defn .../> 上。"""
    d = ET.SubElement(parent, 'Defn')
    for k, v in attrs.items():
        d.set(k.rstrip('_'), str(v))
    return d


def _flag(parent, tag: str, on: bool) -> None:
    _defn(parent, tag, val=1 if on else 0)


def _default_values(lib: ET.Element) -> None:
    dv = ET.SubElement(lib, 'DefaultValues')
    ET.SubElement(dv, 'Defn')
    for i in range(24):
        h = -9 if i in _FONT_NEG else 8
        _defn(dv, 'DefaultFont', charset=0, escapement=0, height=h, index=i, italic=0,
              name='Courier New' if i in _FONT_COURIER else 'Arial',
              orientation=0, weight=400, width=4 if h == -9 else 0)
    _defn(dv, 'DefaultPageRec', ANSIGridRefs=1, BorderDisplayed=1, BorderPrinted=1,
          GridRefDisplayed=1, GridRefPrinted=1, HorizontalLabelCount=5,
          HorizontalLabelIsAscending=0, HorizontalLabelIsChar=0, HorizontalLabelWidth=2540,
          IsMetric=1, PinToPin=2540, TitleBlockDisplayed=1, TitleBlockPrinted=1,
          VerticalLabelCount=4, VerticalLabelIsAscending=0, VerticalLabelIsChar=1,
          VerticalLabelWidth=2540)
    _defn(dv, 'DefaultPlacedInstIsPrimitive', val=0)
    _defn(dv, 'DefaultDrawnInstIsPrimitive', val=0)
    fields = ['1ST PART FIELD', '2ND PART FIELD', '3RD PART FIELD', '4TH PART FIELD',
              '5TH PART FIELD', '6TH PART FIELD', '7TH PART FIELD', 'PCB Footprint']
    for i, val in enumerate(fields, start=1):
        _defn(dv, 'DefaultPartFieldMapping', index=i, val=val)


def _pin_outward(pin: Pin) -> Point:
    """返回引脚外端点（= hotpt）。IR 的 x/y 是贴器件体那一端。"""
    o = pin.orientation
    if o == Orientation.LEFT:
        return Point(pin.x - pin.length, pin.y)
    if o == Orientation.RIGHT:
        return Point(pin.x + pin.length, pin.y)
    if o == Orientation.UP:
        return Point(pin.x, pin.y + pin.length)
    return Point(pin.x, pin.y - pin.length)


def _extent(units, include_pins: bool = False):
    """算 SymbolBBox 所需的四边（mm）。

    默认 False：只按本体图形算。Capture 用 SymbolBBox 判定引脚名/编号该摆在本体内侧
    还是外侧——BBox 一旦被引脚台阶撑大，右侧引脚的名字会被画到本体外面（实测 17.4，
    对照组 BOXEQ/BOXEXP 见 tests/README 里的排查记录）。官方 ShiftRegister.olb 的
    SymbolBBox 也恰好等于本体矩形。
    """
    xs: List[float] = []
    ys: List[float] = []
    for unit in units:
        for g in unit.body:
            if isinstance(g, (BodyRect, BodyEllipse)):
                xs += [g.x1, g.x2]
                ys += [g.y1, g.y2]
            elif isinstance(g, (BodyPolyline, BodyPolygon)):
                xs += [p.x for p in g.points]
                ys += [p.y for p in g.points]
        if include_pins:
            for p in unit.pins:
                if not p.visible:
                    continue
                hot = _pin_outward(p)
                xs += [p.x, hot.x]
                ys += [p.y, hot.y]
    if not xs:
        return (0.0, 0.0, 0.0, 0.0)
    return (min(xs), min(ys), max(xs), max(ys))


def _display_prop(view, name: str, x: float, y: float, font_index: int = 0) -> None:
    e = ET.SubElement(view, 'SymbolDisplayProp')
    d = ET.SubElement(e, 'Defn')
    d.set('locX', str(_u(x)))
    d.set('locY', str(_u(y)))
    d.set('name', name)
    d.set('rotation', '0')
    d.set('textJustification', '0')
    _defn(e, 'PropFont', charset=0, escapement=0, height=-9, italic=0, name='',
          orientation=0, weight=400, width=4)
    _defn(e, 'PropColor', val=48)
    _defn(e, 'PropDispType', ValueIfValueExist=0, val=1)


def _graphic(view, g) -> None:
    if isinstance(g, BodyRect):
        _defn(view, 'Rect', x1=_u(g.x1), y1=_u(g.y1), x2=_u(g.x2), y2=_u(g.y2),
              fillStyle=g.fill, hatchStyle=0, lineStyle=0, lineWidth=g.line_width)
    elif isinstance(g, BodyEllipse):
        _defn(view, 'Ellipse', x1=_u(g.x1), y1=_u(g.y1), x2=_u(g.x2), y2=_u(g.y2),
              fillStyle=g.fill, hatchStyle=0, lineStyle=0, lineWidth=g.line_width)
    elif isinstance(g, BodyPolyline):
        # 折线：Capture XML 的 Polyline + 若干 PolylinePoint（实测取自 Discrete.olb）
        e = _defn(view, 'Polyline', lineStyle=0, lineWidth=0)
        for p in g.points:
            _defn(e, 'PolylinePoint', x=_u(p.x), y=_u(p.y))
    elif isinstance(g, BodyPolygon):
        e = _defn(view, 'Polygon', fillStyle=g.fill, hatchStyle=0, lineStyle=0,
                  lineWidth=g.line_width)
        for p in g.points:
            _defn(e, 'PolygonPoint', x=_u(p.x), y=_u(p.y))
    elif isinstance(g, Text):
        _defn(view, 'CommentText', locX=_u(g.x), locY=_u(g.y), name=g.text,
              textJustification=g.justify, x1=_u(g.x), x2=_u(g.x), y1=_u(g.y), y2=_u(g.y))
    else:
        print(f'  [warn] 暂不支持的图形 {type(g).__name__}，已跳过')


def _pin(view, pin: Pin, position: int) -> None:
    hot = _pin_outward(pin)
    e = ET.SubElement(view, 'SymbolPinScalar')
    d = ET.SubElement(e, 'Defn')
    d.set('hotptX', str(_u(hot.x)))
    d.set('hotptY', str(_u(hot.y)))
    d.set('name', pin.name)
    d.set('position', str(position))
    d.set('startX', str(_u(pin.x)))
    d.set('startY', str(_u(pin.y)))
    d.set('type', str(int(pin.electrical_type)))
    d.set('visible', '1' if pin.visible else '0')
    _flag(e, 'IsLong', True)
    _flag(e, 'IsClock', pin.clock)
    _flag(e, 'IsDot', pin.dot)
    _flag(e, 'IsLeftPointing', False)
    _flag(e, 'IsRightPointing', False)
    _flag(e, 'IsNetStyle', pin.net_style)
    _flag(e, 'IsNoConnect', pin.no_connect)
    _flag(e, 'IsGlobal', pin.global_)
    _flag(e, 'IsNumberVisible', True)


def _unit_cell_name(name: str, index: int, total: int) -> str:
    """LibPart 名：单单元就是 Package 名；多单元按官方库的写法加字母（MC10102A/B/C/D）。"""
    if total <= 1:
        return name
    if index < 26:
        return f'{name}{chr(ord("A") + index)}'
    return f'{name}_U{index + 1}'


def _libpart(pkg: ET.Element, comp: Component, unit, cell_name: str,
             bbox_pins: bool, carry_props: bool) -> None:
    """一个 unit 一个 LibPart：自己的图形、引脚、BBox 与 PhysicalPart 引脚映射。"""
    libpart = ET.SubElement(pkg, 'LibPart')
    _bare(libpart, CellName=cell_name)
    view = ET.SubElement(libpart, 'NormalView')
    _bare(view, suffix='.Normal')

    body = _extent([unit], include_pins=False)
    # 小本体（三角形运放等）放不下引脚名时，把引脚一起圈进 BBox，让名字摆到本体外，
    # 否则几个名字会叠在几毫米见方的本体里（用户反馈"运放的字体重叠在一起"）。
    tight = _names_too_tight(unit, *body)
    x1, y1, x2, y2 = _extent([unit], include_pins=bbox_pins or tight)
    _display_prop(view, 'Part Reference', x1, y1 - REF_GAP)
    _display_prop(view, 'Value', x1, y2 + VAL_GAP)

    # 用户属性挂在第一个单元上即可（Capture 里它们是整个器件的属性，不是单元属性）。
    if carry_props:
        if comp.value:
            _defn(view, 'SymbolUserProp', name='Value', val=comp.value)
        if comp.manufacturer:
            _defn(view, 'SymbolUserProp', name='Manufacturer', val=comp.manufacturer)
        if comp.mpn:
            _defn(view, 'SymbolUserProp', name='MPN', val=comp.mpn)
        if comp.lcsc:
            _defn(view, 'SymbolUserProp', name='LCSC Part', val=comp.lcsc)
        if comp.datasheet:
            _defn(view, 'SymbolUserProp', name='Datasheet', val=comp.datasheet)
        if comp.description:
            _defn(view, 'SymbolUserProp', name='Description', val=comp.description)

    _defn(view, 'SymbolColor', val=48)
    _defn(view, 'SymbolBBox', x1=_u(x1), y1=_u(y1), x2=_u(x2), y2=_u(y2))
    _defn(view, 'IsPinNumbersVisible', val=1 if comp.symbol.pin_numbers_visible else 0)
    # 全部引脚都没有名字时关掉名字显示：Capture 会把空名字自动命名成 $PIN0/$PIN1，
    # 开着显示就会在符号上漏出这些占位名（实测于 17.4）。
    has_names = any(p.name for p in unit.pins)
    _defn(view, 'IsPinNamesRotated', val=1)
    _defn(view, 'IsPinNamesVisible',
          val=1 if (comp.symbol.pin_names_visible and has_names) else 0)
    _defn(view, 'ContentsLibName', name='')
    _defn(view, 'ContentsViewName', name='')
    _defn(view, 'ContentsViewType', type=0)
    _defn(view, 'PartValue', name=comp.value or comp.mpn)
    _defn(view, 'Reference', name=comp.symbol.ref_prefix)

    for g in unit.body:
        _graphic(view, g)
    for pos, p in enumerate(unit.pins):
        _pin(view, p, pos)

    # PhysicalPart 只映射本单元的引脚，position 与上面 SymbolPinScalar 的 position 一一对应。
    phys = ET.SubElement(libpart, 'PhysicalPart')
    ET.SubElement(phys, 'Defn')
    for idx, p in enumerate(unit.pins):
        _defn(phys, 'PinNumber', number=p.number, position=idx)


def _package(lib: ET.Element, comp: Component, bbox_pins: bool = False) -> None:
    """一个器件一个 Package；单单元一个 LibPart，多单元拆成 A/B/C/D 多个 LibPart。

    Capture 库里的"多部件/多 unit"就是这种结构：Package 名是器件名，各 LibPart 名 =
    器件名 + 字母，isHomogeneous=0（单单元时为 1）。样本见 Gate.olb 的 MC10102 与
    OPAmp.olb 的 LTC1442。
    """
    name = comp.xml_package_name()
    footprint = allegro_name(
        comp.footprint.name if comp.footprint else comp.package_name)
    units = comp.symbol.units
    multi = len(units) > 1

    pkg = ET.SubElement(lib, 'Package')
    _bare(pkg, alphabeticNumbering=1, isHomogeneous=0 if multi else 1, name=name,
          pcbFootprint=footprint or '', pcbLib='', refdesPrefix=comp.symbol.ref_prefix,
          timestamp=0, timezone=0)
    for index, unit in enumerate(units):
        _libpart(pkg, comp, unit,
                 _unit_cell_name(name, index, len(units)),
                 bbox_pins=bbox_pins,
                 carry_props=(index == 0))


def build_lib(components: List[Component], lib_name: str = 'Lib',
              bbox_pins: bool = False) -> ET.ElementTree:
    lib = ET.Element('Lib')
    lib.set('xmlns:xsd', 'http://www.w3.org/2001/XMLSchema')
    lib.set('xmlns:xsi', 'http://www.w3.org/2001/XMLSchema-instance')
    _bare(lib, name=lib_name if lib_name.lower().endswith('.olb') else f'{lib_name}.olb')
    _default_values(lib)
    for comp in components:
        _package(lib, comp, bbox_pins=bbox_pins)
    tree = ET.ElementTree(lib)
    ET.indent(tree, space='  ')
    return tree


def write_olb_xml(components: List[Component], out_path: Path, lib_name: str = 'Lib',
                  bbox_pins: bool = False) -> Path:
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tree = build_lib(components, lib_name, bbox_pins=bbox_pins)
    tree.write(str(out_path), encoding='utf-8', xml_declaration=True)
    return out_path


if __name__ == '__main__':
    print(__doc__)
