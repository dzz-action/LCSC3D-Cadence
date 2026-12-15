"""IR -> Allegro SKILL 脚本（.il）。

生成的脚本只调用 Cadence 公开的 axl* API，运行顺序：
  设单位 -> 建 padstack 落盘 -> 放引脚 -> 丝印/占地/位号 -> 定图纸范围 -> 存 .dra

用法：
    python src/writer_skill.py out.il        # 见 tests/test_m2_skill.py
"""
from __future__ import annotations

import sys
import zlib
from pathlib import Path
from typing import List

sys.path.insert(0, str(Path(__file__).resolve().parent))

from .ir import (  # noqa: E402
    BodyEllipse, BodyPolyline, BodyRect, Component, Pad, PadShape, Point, Text,
)
from .naming import allegro_name  # noqa: E402

# Allegro pad 图形：IR 的 shape -> SKILL 的 figure 记号
FIGURE = {
    PadShape.RECT: 'RECTANGLE',
    PadShape.ELLIPSE: 'OBLONG_X',     # 长圆，长边在 X
    PadShape.OBLONG: 'OBLONG_X',
    PadShape.ROUND: 'CIRCLE',
}

# shape symbol 的空白图纸（Allegro GUI 建的真 Shape 类型，单位 mils）。
# 见 allegro_batch.shape_template_path()：多边形焊盘必须先编译成 .ssm，
# padstack 才能用 ?figure 引用它。
SHAPE_TEMPLATE_NAME = '_shape_template.dra'

# 模板是 mils 建的，多边形顶点要换算；padstack 的尺寸仍用 mm。
MM2MIL = 39.37007874015748

# 阻焊开窗每边的外扩量（mm）。嘉立创等板厂默认 0.05 mm/边，与 Cadence 常用 4 mil 接近。
SOLDER_MASK_EXPANSION = 0.05


def _pt(x: float, y: float) -> str:
    return f'{x:.4f}:{y:.4f}'


def _pt_mil(x: float, y: float) -> str:
    return f'{x * MM2MIL:.4f}:{y * MM2MIL:.4f}'


def _padstack_name(pad: Pad) -> str:
    return pad.padstack_name()


def _geometry(pad: Pad):
    """判断两个焊盘能否共用同一个 padstack 的几何签名。

    自研命名只看"形状代号 + 外框尺寸"，所以两个外框相同、轮廓不同的多边形
    会撞名（smd_p152x342 出现两次）。撞名必须补后缀，否则后一个会静默覆盖前一个。
    """
    if pad.shape == PadShape.POLYGON:
        return ('polygon', tuple((round(p.x, 4), round(p.y, 4)) for p in pad.points or ()))
    return (pad.shape.value, round(pad.w, 4), round(pad.h, 4), round(pad.drill, 4))


def padstack_names(pads) -> dict:
    """{id(pad): padstack 名}；同名不同几何时补 4 位哈希后缀。"""
    used, out = {}, {}
    for pad in pads:
        base, sig = pad.padstack_name(), _geometry(pad)
        name = base
        if name in used and used[name] != sig:
            name = '%s_%04x' % (base, zlib.crc32(repr(sig).encode()) & 0xFFFF)
        while name in used and used[name] != sig:
            name += 'x'
        used[name] = sig
        out[id(pad)] = name
    return out


def figure_name(padstack: str) -> str:
    """shape symbol（.ssm）的名字：Allegro 符号名有 32 字符上限。"""
    name = 'fig_' + padstack
    if len(name) <= 32:
        return name
    return 'fig_%s_%04x' % (padstack[:21], zlib.crc32(padstack.encode()) & 0xFFFF)


def shape_symbols(comp: Component) -> list:
    """封装里必须借助 shape symbol 才能表达的焊盘（目前只有多边形）。

    返回 [(figure 名, [顶点(Point, mm)...], (x1, y1, x2, y2))]。同一个 figure 只出一次。
    """
    fp = comp.footprint
    if fp is None or not fp.pads:
        return []
    names = padstack_names(fp.pads)
    out, seen = [], set()
    for pad in fp.pads:
        if pad.shape != PadShape.POLYGON or not pad.points:
            continue
        fig = figure_name(names[id(pad)])
        if fig in seen:
            continue
        seen.add(fig)
        xs = [p.x for p in pad.points]
        ys = [p.y for p in pad.points]
        out.append((fig, list(pad.points), (min(xs), min(ys), max(xs), max(ys))))
    return out


def _pad_frame(pad: Pad, name: str, figure: str = '') -> str:
    """一个 padstack 的 SKILL 创建片段。

    Allegro 对图形很挑：宽高相等必须用 SQUARE，用 RECTANGLE 会在
    axlDBCreatePadStack 时报 (SPMHA1-102) Illegal figure size（实测 17.4）。

    多边形（异形）焊盘没有对应的内置 figure，只能走 shape symbol：先由
    allegro_batch 把顶点编译成 `<figure>.ssm`，这里用 ?figure "<名>" 引用，
    ?figureSize 给外框（文档要求不小于 symbol 的范围，否则 SPMHA1-68）。
    """
    w, h = pad.w, pad.h
    square = abs(w - h) < 1e-9
    if figure:
        fig_token, size = f'"{figure}"', f'{w:.4f}:{h:.4f}'
    elif pad.shape == PadShape.ROUND:
        # CIRCLE 的 figureSize 必须宽高都写。官方文档说“圆只需给直径、另一个写 0”，
        # 但 17.4 实测 (5000 0) / (0 5000) 都被拒：*WARNING* Figure CIRCLE and size (5000 0)，
        # axlDBCreatePadStack 返回 nil，.pad 压根不落盘，引脚随之引用不到 padstack。
        fig_token, size = "'CIRCLE", f'{w:.4f}:{w:.4f}'
    elif square:
        fig_token, size = "'SQUARE", f'{w:.4f}:{h:.4f}'
    else:
        # 长宽不等的焊盘一律用 RECTANGLE。
        # 原来这里用 OBLONG_X + (长:宽)，把竖向焊盘也画成横向长条，
        # LQFP 上下两排因此叠成一整条（实测 17.4）。
        fig_token, size = "'RECTANGLE", f'{w:.4f}:{h:.4f}'
    drill = 'nil' if pad.drill <= 0 else \
        f"(make_axlPadStackDrill ?drillDiameter {pad.drill:.4f} ?holeType 'CIRCLE_DRILL)"
    layers = ['TOP'] if pad.drill <= 0 else ['TOP', 'BOTTOM']
    pads = '\n'.join(
        f'        (make_axlPadStackPad ?layer "{ly}" ?type \'REGULAR ?figure {fig_token} '
        f'?figureSize {size})' for ly in layers)

    # 阻焊/助焊开窗：不显式建层，Allegro 就当作"没有开窗"，板厂照此做出来焊盘被阻焊盖死
    # （用户实测：Padstack 里 SOLDERMASK_TOP / PASTEMASK_TOP 全是 None）。
    # 阻焊按每边 SOLDER_MASK_EXPANSION 外扩；助焊（钢网）SMD 取与焊盘同尺寸，通孔不做钢网。
    if figure:
        # shape symbol 的几何是固定的，只能原样引用，开窗=焊盘轮廓（不外扩）
        mask_fig, mask_size = fig_token, size
    elif pad.shape == PadShape.ROUND:
        d = w + 2 * SOLDER_MASK_EXPANSION
        mask_fig, mask_size = "'CIRCLE", f'{d:.4f}:{d:.4f}'
    else:
        token = 'SQUARE' if abs(w - h) < 1e-9 else 'RECTANGLE'
        mask_fig = f"'{token}"
        mask_size = f'{w + 2 * SOLDER_MASK_EXPANSION:.4f}:{h + 2 * SOLDER_MASK_EXPANSION:.4f}'

    sides = ['TOP'] if pad.drill <= 0 else ['TOP', 'BOTTOM']
    pad_lines = [pads]
    for side in sides:
        pad_lines.append(
            f'        (make_axlPadStackPad ?layer "SOLDERMASK_{side}" ?type \'REGULAR '
            f'?figure {mask_fig} ?figureSize {mask_size})')
    if pad.drill <= 0:
        pad_lines.append(
            f'        (make_axlPadStackPad ?layer "PASTEMASK_TOP" ?type \'REGULAR '
            f'?figure {fig_token} ?figureSize {size})')

    return f'''  ;; padstack {name}  ({pad.shape.value} {w} x {h} mm)
  (if (null (axlDBCreatePadStack "{name}" {drill}
     (list
{chr(10).join(pad_lines)}
     ) t))
     (axlMsgPut "  WARN: padstack {name} failed")
     (progn
       (axlPadstackToDisk "{name}")
       (axlMsgPut "  padstack {name} ok")))'''


def _pin_frame(pad: Pad, idx: int, name: str) -> str:
    """一个引脚。

    注意 make_axlPinText 的 ?text 必须是 make_axlTextOrientation 造出来的对象，
    直接给字符串会被当成 text block 解析，报 (axlDBCreatePin): Invalid Text Block - "17"，
    引脚直接被丢弃（实测 48 脚只建成 14 个）。
    """
    rot = f' {pad.rotation:.4f}' if pad.rotation else ''
    return (f'  (axlDBCreatePin "{name}" {_pt(pad.x, pad.y)}\n'
            f'     (make_axlPinText ?number "{pad.number}" ?offset 0:0\n'
            f'        ?text (make_axlTextOrientation ?textBlock 1 ?rotation 0.0 '
            f'?mirrored nil ?justify "center")){rot})')


def _rect_frame(r: BodyRect, layer: str) -> str:
    fill = 't' if r.fill else 'nil'
    return (f'  (axlDBCreateRectangle (list {_pt(r.x1, r.y1)} {_pt(r.x2, r.y2)}) '
            f'{fill} "{layer}")')


def _polyline_frame(g: BodyPolyline, layer: str) -> str:
    """一条丝印折线/闭合轮廓。

    axlDBCreateLine 的官方签名是 (l_points [f_width] [t_layer] ...)：
    线宽在前、层名在后，写反了会静默失败，因此用 errset 包住兜底。
    """
    pts = ' '.join(_pt(p.x, p.y) for p in g.points)
    return (f'  (if (null (errset (axlDBCreateLine (list {pts}) '
            f'{g.line_width:.4f} "{layer}") nil))\n'
            f'     (axlMsgPut "  WARN: silk line failed"))')


def _ellipse_frame(g: BodyEllipse, layer: str, segments: int = 32) -> str:
    """丝印圆/椭圆：用闭合折线近似，避免依赖版本差异较大的建圆 API。"""
    import math
    cx, cy = (g.x1 + g.x2) / 2, (g.y1 + g.y2) / 2
    rx, ry = abs(g.x2 - g.x1) / 2, abs(g.y2 - g.y1) / 2
    pts = [Point(cx + rx * math.cos(math.tau * k / segments),
                 cy + ry * math.sin(math.tau * k / segments)) for k in range(segments + 1)]
    return _polyline_frame(BodyPolyline(points=pts, line_width=g.line_width or 0.15), layer)


def _silk_frame(g, layer: str) -> str:
    if isinstance(g, BodyRect):
        return _rect_frame(g, layer)
    if isinstance(g, BodyEllipse):
        return _ellipse_frame(g, layer)
    return _polyline_frame(g, layer)


def _text_frame(t: Text, layer: str) -> str:
    return (f'  (axlDBCreateText "{t.text}" {_pt(t.x, t.y)}\n'
            f'     (make_axlTextOrientation ?textBlock "1" ?rotation {t.rotation:.1f} '
            f'?mirrored nil ?justify "center") "{layer}")')


def _shape_data_frame(comp: Component) -> str:
    """把多边形焊盘的顶点写进脚本，供 allegro_batch 先编译 .ssm。

    坐标换成了模板单位（mil），图纸范围按外框外扩 2 mm 给足——范围太小会在
    axlDBCreateShape 时报 (SPMHA1-68) Line segments are outside of the extents。
    """
    shapes = shape_symbols(comp)
    if not shapes:
        return ';;; 没有需要 shape symbol 的焊盘\n(defun cw_shapes () nil)'
    margin = 2.0 * MM2MIL
    items = []
    for fig, pts, (x1, y1, x2, y2) in shapes:
        # 首点必须重复一遍把轮廓闭合：axlPathStart 不会自动闭合，
        # 开口轮廓编译 .ssm 时报 (SPMHDB-190) SHAPE boundary is illegal /
        # (SPMHA1-273) Shape intersects with itself（实测 17.4）。
        ring = list(pts)
        if len(ring) > 2 and (ring[0].x, ring[0].y) != (ring[-1].x, ring[-1].y):
            ring.append(ring[0])
        pt_txt = ' '.join(_pt_mil(p.x, p.y) for p in ring)
        ext = (f'(list (list {x1 * MM2MIL - margin:.4f} {y1 * MM2MIL - margin:.4f}) '
               f'(list {x2 * MM2MIL + margin:.4f} {y2 * MM2MIL + margin:.4f}))')
        items.append(f'    (list "{fig}"\n      (list {pt_txt})\n      {ext})')
    return (';;; 多边形焊盘用的 shape symbol（模板单位 mil）\n'
            '(defun cw_shapes ()\n  (list\n' + '\n'.join(items) + '))')


def generate_il(comp: Component, refdes: str = 'REF') -> str:
    fp = comp.footprint
    if fp is None or not fp.pads:
        raise ValueError(f'{comp.mpn}: 没有封装，无法生成封装脚本')

    names = padstack_names(fp.pads)
    fig_of = {names[id(pad)]: figure_name(names[id(pad)])
              for pad in fp.pads
              if pad.shape == PadShape.POLYGON and pad.points}
    # padstack 名 -> 该名字的第一个焊盘：同一名字只建一次
    seen = {}
    for pad in fp.pads:
        seen.setdefault(names[id(pad)], pad)
    pad_blocks = '\n'.join(
        _pad_frame(p, name, fig_of.get(name, '')) for name, p in seen.items())
    pin_blocks = '\n'.join(_pin_frame(p, i, names[id(p)]) for i, p in enumerate(fp.pads))

    silk = [g for g in fp.silkscreen if isinstance(g, (BodyRect, BodyPolyline, BodyEllipse))]
    silk_blocks = '\n'.join(_silk_frame(g, 'PACKAGE GEOMETRY/SILKSCREEN_TOP') for g in silk) \
        or '  ;; 无丝印'
    if fp.place_bound:
        pb = fp.place_bound
        bound_block = _rect_frame(BodyRect(pb.x1, pb.y1, pb.x2, pb.y2, fill=1),
                                  'PACKAGE GEOMETRY/PLACE_BOUND_TOP')
    else:
        xs = [p.x for p in fp.pads]
        ys = [p.y for p in fp.pads]
        bound_block = _rect_frame(BodyRect(min(xs), min(ys), max(xs), max(ys), fill=1),
                                  'PACKAGE GEOMETRY/PLACE_BOUND_TOP')

    # 位号文本：放在器件下方，必须在图纸范围内
    xs = [p.x for p in fp.pads]
    ys = [p.y for p in fp.pads]
    x1, y1, x2, y2 = min(xs), min(ys), max(xs), max(ys)
    refdes_block = _text_frame(Text(refdes, (x1 + x2) / 2, y1 - 1.0),
                               'REF DES/SILKSCREEN_TOP')

    # 图纸范围：图形外扩 2 mm。
    # 顺序很重要：必须在创建任何图形之前设好，否则新建符号图默认范围极小，
    # 落在外面的引脚/丝印/位号会在存盘时被丢弃——.dra 打开就是空白（实测 17.4）。
    ext = BodyRect(x1 - 5.0, y1 - 5.0, x2 + 5.0, y2 + 5.0)

    name = allegro_name(comp.footprint.name if comp.footprint else comp.package_name)
    shape_blocks = _shape_data_frame(comp)
    return f''';;; 由 cadence-writer 生成，不要手改
;;; 器件 {comp.mpn} / {comp.lcsc}   封装 {name}
;;; 用法：Allegro 里新建 Package symbol，命令窗执行 skill load(".../<file>.il")

{shape_blocks}

(defun cw_build ()
  (axlMsgPut "=== cw_build start")
  ;; 必须同时确认"是符号图"和"是 Package 类型"：axlDesignType(nil) 对所有 .dra
  ;; 都返回 "SYMBOL"（Shape symbol 也是），只判这一条会让本函数在 Shape 图纸里
  ;; 跑起来，往 PACKAGE GEOMETRY 上画 TEXT/SHAPE 全部报 SPMHDB-182（实测 17.4）。
  (unless (and (equal axlDesignType(nil) "SYMBOL")
               (member (axlDesignType t) '("PACKAGE" "package")))
    (axlMsgPut "ERROR: 不是 Package symbol 绘图，退出")
    (return nil))
  (axlDBChangeDesignUnits "millimeters" 4)

  ;; 图纸范围必须【先】设定：新建 symbol 的默认范围很小，对象落在范围外会在
  ;; 存盘时被丢弃（实测 s0402.dra 打开后是空的）。
  (axlMsgPut (strcat "extents -> "
     (axlDBChangeDesignExtents (list {_pt(ext.x1, ext.y1)} {_pt(ext.x2, ext.y2)}))))

  ;; 多边形焊盘的 figure 来自 .ssm（shape symbol），只在图形外框上不一致时才需要，
  ;; ; 自动导出由 allegro_batch 在会话里把 shapes 目录追加进 psmpath；
  ;; 手动 load 本脚本时，把脚本所在目录加进 psmpath 才能引用到这些 .ssm。

{pad_blocks}

{pin_blocks}

{silk_blocks}
{bound_block}
{refdes_block}

  (axlMsgPut (strcat "saved: " axlSaveDesign()))
  ;; 一并把 .psm 编译出来：Allegro 的 Create Symbol，psm 名必须与符号的
  ;; PCB Footprint 属性一致，否则 PCB 里放不进去（名字已按 allegro_name 规范化）
  (axlMsgPut (sprintf nil "compiled: %L" (axlCompileSymbol ?symbol "{name}")))
  (axlMsgPut "=== cw_build done")
  t
)

(cw_build)
'''


if __name__ == '__main__':
    print(__doc__)
