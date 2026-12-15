"""立创器件 -> Cadence 的中间表示（IR）。

约定：
  * 所有长度一律 float **毫米**，角度为度。不要在 IR 里混 mil / inch。
  * 结构只描述"器件是什么"，不描述"写到哪个文件"；writer 各自负责换算。
  * 纯标准库，无第三方依赖。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import List, Optional

MIL = 0.0254          # 1 mil = 0.0254 mm
XML_UNIT = 0.254      # Capture Library XML 的 1 单位 = 0.01 inch = 0.254 mm


# --------------------------------------------------------------------------- 基础枚举

class PinType(int, Enum):
    """Capture XML 的 SymbolPinScalar@type 取值。"""
    INPUT = 1
    OUTPUT = 2
    BIDIR = 3
    PASSIVE = 4          # 立创数据几乎全是这个
    POWER = 5
    OPEN_COLLECTOR = 6
    OPEN_EMITTER = 7
    TRISTATE = 8
    UNSPECIFIED = 9


class Orientation(str, Enum):
    LEFT = 'L'           # 引脚从器件左侧伸出，pin 名字在体内
    RIGHT = 'R'
    UP = 'U'
    DOWN = 'D'


class PadShape(str, Enum):
    RECT = 'rect'
    ELLIPSE = 'ellipse'
    OBLONG = 'oblong'    # 长圆（跑道形）
    ROUND = 'round'
    POLYGON = 'polygon'


# --------------------------------------------------------------------------- 图形

@dataclass
class Point:
    x: float
    y: float


@dataclass
class BodyRect:
    x1: float
    y1: float
    x2: float
    y2: float
    fill: int = 1        # XML fillStyle
    line_width: int = 0

    def to_xml_units(self) -> 'BodyRect':
        return BodyRect(*(round(v / XML_UNIT) for v in (self.x1, self.y1, self.x2, self.y2)),
                        fill=self.fill, line_width=self.line_width)


@dataclass
class BodyEllipse:
    x1: float
    y1: float
    x2: float
    y2: float
    fill: int = 0
    line_width: int = 0


@dataclass
class BodyPolyline:
    points: List[Point]
    line_width: float = 0.15


@dataclass
class BodyPolygon:
    """闭合填充多边形（Capture XML 的 Polygon）。"""
    points: List[Point]
    fill: int = 0
    line_width: int = 0


@dataclass
class Text:
    text: str
    x: float
    y: float
    rotation: float = 0.0
    justify: int = 0
    font_index: int = 0
    visible: bool = True


# --------------------------------------------------------------------------- 符号

@dataclass
class Pin:
    number: str
    name: str
    x: float             # 引脚靠器件体的一端（对应 XML 的 startX/startY），mm
    y: float
    length: float = 2.54
    orientation: Orientation = Orientation.LEFT
    electrical_type: PinType = PinType.PASSIVE
    visible: bool = True
    clock: bool = False
    dot: bool = False
    net_style: bool = False
    no_connect: bool = False
    global_: bool = False
    name_inside: bool = True     # 对应 IsLong 的语义待确认，先留着

    @property
    def hot_point(self) -> Point:
        """引脚的电气连接点：外端点再向外一个 pin 长度。"""
        dx = {'L': -self.length, 'R': self.length, 'U': 0, 'D': 0}[self.orientation.value]
        dy = {'L': 0, 'R': 0, 'U': self.length, 'D': -self.length}[self.orientation.value]
        return Point(self.x + dx, self.y + dy)


@dataclass
class SymbolUnit:
    """单部件符号只有一个 unit；多部件时一个 unit 一份图形。"""
    body: List[object] = field(default_factory=list)
    pins: List[Pin] = field(default_factory=list)


@dataclass
class Symbol:
    units: List[SymbolUnit]
    ref_prefix: str = 'U'
    pin_numbers_visible: bool = True
    pin_names_visible: bool = True
    props: dict = field(default_factory=dict)   # Value / MPN / LCSC / Datasheet ...


# --------------------------------------------------------------------------- 封装

@dataclass
class Pad:
    number: str
    shape: PadShape
    w: float
    h: float
    x: float
    y: float
    rotation: float = 0.0
    layer: str = 'Top'
    drill: float = 0.0
    points: Optional[List[Point]] = None        # polygon 专用

    def padstack_name(self) -> str:
        """自研命名：smd_r158x25（0.01 mm 为单位，去小数点）。见规格书 §6.3。"""
        code = {'rect': 'r', 'ellipse': 'e', 'oblong': 'o', 'round': 'c', 'polygon': 'p'}[self.shape.value]
        prefix = 'thr' if self.drill > 0 else 'smd'
        return f'{prefix}_{code}{round(self.w * 100)}x{round(self.h * 100)}'


@dataclass
class Footprint:
    name: str
    pads: List[Pad] = field(default_factory=list)
    silkscreen: List[object] = field(default_factory=list)
    assembly: List[object] = field(default_factory=list)
    place_bound: Optional[BodyRect] = None
    height: float = 0.0
    texts: List[Text] = field(default_factory=list)


# --------------------------------------------------------------------------- 器件

@dataclass
class Component:
    mpn: str
    lcsc: str
    symbol: Symbol
    footprint: Optional[Footprint] = None
    manufacturer: str = ''
    value: str = ''
    datasheet: str = ''
    description: str = ''
    package_name: str = ''

    def xml_package_name(self) -> str:
        """Capture 里 Package 的 name，实测用「型号_C编号」。"""
        return f'{self.mpn}_{self.lcsc}' if self.lcsc else self.mpn


# --------------------------------------------------------------------------- IPC-7352 命名（见规格书 §7）

FAMILY_CODE = {
    'LQFP': 'qfp', 'TQFP': 'qfp', 'QFP': 'qfp',
    'QFN': 'qfn', 'LQFN': 'qfn', 'DFN': 'qfn',
    'SOIC': 'soic', 'SOP': 'sop', 'TSSOP': 'sop', 'SSOP': 'sop',
    'SOT': 'sot', 'DIP': 'dip', 'BGA': 'bga',
}


def ipc_footprint_name(family: str, pitch_mm: float,
                       span_x_mm: float, span_y_mm: float,
                       height_mm: float, pin_count: int, variant: str = 'n') -> str:
    """生成 qfp50p900x900x160-48n 这种名字。

    span 是引脚外缘到外缘的跨距，不是本体尺寸。变体字母语义未确认，默认 n。
    """
    fam = FAMILY_CODE.get(family.upper(), family.lower())
    return (f'{fam}{round(pitch_mm * 100)}p'
            f'{round(span_x_mm * 100)}x{round(span_y_mm * 100)}x'
            f'{round(height_mm * 100)}-{pin_count}{variant}')


if __name__ == '__main__':
    # 冒烟测试：用 STM32F103C8T6 的真实尺寸跑一遍
    print(ipc_footprint_name('LQFP', 0.5, 9.0, 9.0, 1.6, 48))          # qfp50p900x900x160-48n
    p = Pin(number='1', name='VBAT', x=0.0, y=0.0)
    print('pin hot point:', p.hot_point, 'xml x:', round(p.x / XML_UNIT))
    pad = Pad(number='1', shape=PadShape.RECT, w=1.58, h=0.25, x=0, y=0)
    print('padstack:', pad.padstack_name())
