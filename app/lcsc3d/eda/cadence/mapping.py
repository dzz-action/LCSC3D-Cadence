# -*- coding: utf-8 -*-
"""LCSC3D 中间层（eda_ir）→ Cadence 写库器使用的 IR。

只做语义搬运，不重新解析 EasyEDA 字符串：坐标已是毫米、Y 向上，正值
直接可用；角度已是逆时针度数。源里无法在 Cadence 首版表达的图元不进
IR，改为返回 warning 交给上层写进导出结果，避免悄悄丢东西。
"""
from __future__ import annotations

import math

from lcsc3d.core.errors import EdaError
from lcsc3d.eda.eda_ir import Graphic, Pad, Pin, Via, graphic_paths

from lcsc3d.eda.cadence.ir import (
    BodyEllipse, BodyPolygon, BodyPolyline, BodyRect, Component as CadenceComponent,
    Footprint as CadenceFootprint, Orientation, Pad as CadencePad, PadShape, Pin as CadencePin,
    PinType, Point, Symbol as CadenceSymbol, SymbolUnit as CadenceUnit, Text as CadenceText,
)

ELECTRICAL = {
    'input': PinType.INPUT,
    'output': PinType.OUTPUT,
    'bidirectional': PinType.BIDIR,
    'tri_state': PinType.TRISTATE,
    'passive': PinType.PASSIVE,
    'free': PinType.PASSIVE,
    'power': PinType.POWER,
    'power_in': PinType.POWER,
    'power_out': PinType.POWER,
    'open_collector': PinType.OPEN_COLLECTOR,
    'open_emitter': PinType.OPEN_EMITTER,
    'no_connect': PinType.UNSPECIFIED,
}

PAD_SHAPES = {
    'rect': PadShape.RECT,
    'ellipse': PadShape.ELLIPSE,
    'oval': PadShape.OBLONG,
    'polygon': PadShape.POLYGON,
}


def _orientation(pin: Pin) -> Orientation:
    dx = float(pin.connection.x) - float(pin.body.x)
    dy = float(pin.connection.y) - float(pin.body.y)
    if abs(dx) >= abs(dy):
        return Orientation.RIGHT if dx > 0 else Orientation.LEFT
    return Orientation.UP if dy > 0 else Orientation.DOWN


def _pin(pin: Pin) -> CadencePin:
    length = math.hypot(float(pin.connection.x) - float(pin.body.x),
                        float(pin.connection.y) - float(pin.body.y))
    if length <= 0:
        raise EdaError('引脚长度为 0，Capture 无法建库', code='cadence_zero_pin', domain='symbol')
    return CadencePin(
        number=str(pin.number) or '0',
        name=pin.name or '',
        x=float(pin.body.x),
        y=float(pin.body.y),
        length=length,
        orientation=_orientation(pin),
        electrical_type=ELECTRICAL.get(pin.electrical, PinType.PASSIVE),
        visible=pin.visible,
        clock=pin.clock,
        dot=pin.inverted,
    )


def _flip_symbol_y(body, pins):
    """把整张图上下翻一次。

    Capture 符号编辑器画的是 Y 向下（实测：XML 里 startY=+90 的引脚落在画布
    下方，-90 落在上方），而源数据是 Y 向上；不翻的话 pin1 会跑到左下角。
    """
    for g in body:
        if isinstance(g, (BodyRect, BodyEllipse)):
            y1, y2 = -float(g.y1), -float(g.y2)
            g.y1, g.y2 = min(y1, y2), max(y1, y2)
        elif isinstance(g, (BodyPolyline, BodyPolygon)):
            for p in g.points:
                p.y = -float(p.y)
        elif isinstance(g, CadenceText):
            g.y = -float(g.y)
    for p in pins:
        p.y = -float(p.y)
        if p.orientation == Orientation.UP:
            p.orientation = Orientation.DOWN
        elif p.orientation == Orientation.DOWN:
            p.orientation = Orientation.UP


def _unit(unit, warnings):
    """把一个源单元（图元 + 引脚）翻成一块 Capture 图形。"""
    body, pins = [], []
    for item in unit.items:
        if isinstance(item, Pin):
            pins.append(_pin(item))
        elif isinstance(item, Graphic):
            if not item.visible:
                continue
            if item.kind == 'rect':
                p, size = item.points[0], item.size
                body.append(BodyRect(float(p.x), float(p.y),
                                     float(p.x + size.x), float(p.y + size.y),
                                     fill=1))
            elif item.kind == 'ellipse':
                c, r = item.points[0], item.radius
                body.append(BodyEllipse(float(c.x - r.x), float(c.y - r.y),
                                        float(c.x + r.x), float(c.y + r.y),
                                        fill=1))
            elif item.kind == 'text':
                p = item.points[0]
                body.append(CadenceText(item.text, float(p.x), float(p.y),
                                        rotation=float(item.rotation),
                                        visible=item.visible))
            elif item.kind in ('polyline', 'polygon'):
                pts = [Point(float(p.x), float(p.y)) for p in item.points]
                if len(pts) < 2:
                    continue
                if item.kind == 'polygon':
                    body.append(BodyPolygon(points=pts, fill=0))
                else:
                    body.append(BodyPolyline(points=pts))
            elif item.kind == 'path':
                # 曲线（C/S/Q/T/A）交给上游几何引擎按 0.00127 mm 容差打散成折线，
                # 这样二极管箭头、连接器轮廓这类曲线符号不会再整段丢掉。
                for sub in graphic_paths(item):
                    pts = [Point(float(x), float(y)) for x, y in sub]
                    if len(pts) >= 2:
                        body.append(BodyPolyline(points=pts))
            elif item.kind == 'region':
                pts = [Point(float(p.x), float(p.y)) for p in item.points]
                if len(pts) >= 3:
                    body.append(BodyPolygon(points=pts, fill=0))
            else:
                warnings.append('符号图元 %s 未导出' % (item.source_kind or item.kind))
    _flip_symbol_y(body, pins)
    return CadenceUnit(body=body, pins=pins)


def symbol(component, warnings):
    """每个源单元写成一个 Cadence unit（多单元 = 同一个 Package 下的 A/B/C/D 多个 LibPart）。

    Capture 库里"多部件"就是「一个 Package 带多个 LibPart」，LibPart 名 = Package 名 + 字母，
    见 Gate.olb 的 MC10102A..D、OPAmp.olb 的 LTC1442A/B。所以这里不再拒绝多单元。
    """
    source = component.symbol
    if source is None:
        raise EdaError('官方库中没有可导出的符号', code='missing_domain', domain='symbol')
    units = []
    for src_unit in source.units:
        unit = _unit(src_unit, warnings)
        if not unit.pins:
            warnings.append('第 %d 单元没有引脚，已跳过' % src_unit.number)
            continue
        units.append(unit)
    if not units:
        raise EdaError('官方符号没有可导出的引脚', code='missing_pins', domain='symbol')
    ref = (source.reference or 'U?').rstrip('?') or 'U'
    return CadenceComponent(
        mpn=component.title or component.part,
        lcsc=component.part,
        symbol=CadenceSymbol(units=units, ref_prefix=ref),
        footprint=None,
        description=component.description,
        package_name=component.footprint_name or component.part,
    )


def _stroke_width(item, default=0.15):
    try:
        value = float(getattr(item.stroke, 'width', 0) or 0)
    except (TypeError, ValueError):
        value = 0.0
    return value if value > 0 else default



def footprint(component, warnings):
    source = component.footprint
    if source is None:
        raise EdaError('官方库中没有可导出的封装', code='missing_domain', domain='footprint')
    pads, silk = [], []
    for item in source.items:
        if isinstance(item, Pad):
            width = float(item.size.x) if item.size.x else float(item.size.y)
            height = float(item.size.y) if item.size.y else float(item.size.x)
            shape = PAD_SHAPES.get(item.shape)
            if shape is None:
                if item.shape == 'octagon':
                    shape = PadShape.RECT
                    warnings.append('八角焊盘按矩形导出')
                else:
                    warnings.append('焊盘形状 %s 未导出' % item.shape)
                    continue
            # 圆形焊盘：EasyEDA 用 ellipse / oval 且宽高相等来表达“圆”，本身没有 round 类型。
            # 必须在这里归一成 ROUND，否则 writer_skill 的“宽高相等 → SQUARE”分支会把它画成方块
            # （BGA 这类圆形焊盘阵列的封装会整体变方，见 KNOWN-ISSUES CI-001）。
            if shape in (PadShape.ELLIPSE, PadShape.OBLONG) and abs(width - height) < 1e-6:
                shape = PadShape.ROUND
            if item.layer not in ('top_copper', 'multi'):
                warnings.append('非顶层焊盘未导出（%s）' % item.layer)
                continue
            points = [Point(float(p.x), float(p.y)) for p in item.vertices] if shape is PadShape.POLYGON else None
            if shape is PadShape.POLYGON and not points:
                warnings.append('多边形焊盘缺少轮廓，未导出')
                continue
            pads.append(CadencePad(
                number=str(item.number) or '0', shape=shape,
                w=width, h=height,
                x=float(item.copper_center.x), y=float(item.copper_center.y),
                rotation=float(item.rotation), drill=float(item.drill), points=points))
        elif isinstance(item, Via):
            warnings.append('封装过孔未导出')
        elif isinstance(item, Graphic):
            if not item.visible:
                continue
            layer = (item.layer or '').lower()
            silk_layer = ('silk' in layer or 'silkscreen' in layer) and 'bottom' not in layer
            if item.kind == 'rect' and silk_layer:
                p, size = item.points[0], item.size
                silk.append(BodyRect(float(p.x), float(p.y),
                                     float(p.x + size.x), float(p.y + size.y), fill=0))
            elif item.kind in ('polyline', 'polygon') and silk_layer:
                pts = [Point(float(p.x), float(p.y)) for p in item.points]
                if item.kind == 'polygon' and len(pts) >= 3 and pts[0] != pts[-1]:
                    pts.append(pts[0])
                if len(pts) < 2:
                    warnings.append('丝印折线缺少端点，未导出')
                    continue
                silk.append(BodyPolyline(points=pts, line_width=_stroke_width(item)))
            elif item.kind == 'ellipse' and silk_layer:
                cx, cy = float(item.points[0].x), float(item.points[0].y)
                rx = float(item.radius.x) if item.radius.x else float(item.size.x) / 2
                ry = float(item.radius.y) if item.radius.y else float(item.size.y) / 2
                if rx <= 0 or ry <= 0:
                    warnings.append('丝印圆缺少半径，未导出')
                    continue
                silk.append(BodyEllipse(cx - rx, cy - ry, cx + rx, cy + ry, fill=0))
            elif item.kind == 'path' and silk_layer:
                # 曲线一律打散成折线：LQFP 的缺角、器件的圆角轮廓都在这里，
                # 早先整段丢弃导致丝印缺一段。
                subs = graphic_paths(item)
                drawn = 0
                for sub in subs:
                    pts = [Point(float(x), float(y)) for x, y in sub]
                    if len(pts) >= 2:
                        silk.append(BodyPolyline(points=pts, line_width=_stroke_width(item)))
                        drawn += 1
                if subs and not drawn:
                    warnings.append('丝印路径缺少端点，未导出')
            elif item.kind in ('polyline', 'polygon', 'path', 'ellipse') and not silk_layer:
                continue  # 非丝印层图形首版不导出，不刷屏提示
    if not pads:
        raise EdaError('官方封装没有可导出的焊盘', code='missing_pads', domain='footprint')
    return CadenceFootprint(name=component.footprint_name or component.part,
                            pads=pads, silkscreen=silk, height=0.0)


def warnings_message(warnings):
    return '，'.join(dict.fromkeys(warnings))
