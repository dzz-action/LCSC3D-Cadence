# -*- coding: utf-8 -*-
"""Cadence 目标：OrCAD Capture 符号库（.olb）+ Allegro 封装脚本（.il）。

数据流与 AD / KiCad 一致：官方 JSON → eda_ir → 能力检查 → 本模块生成文件。
符号走 Capture 自己的 XMATIC 原语编译（XML → .olb），封装走 Allegro 的
SKILL 脚本（.il，需在 Allegro 里 load 一次生成 .dra/.psm）。
"""
from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

from lcsc3d.core.errors import DownloadError
from lcsc3d.eda.eda_ir import Graphic, Pad, Via
from lcsc3d.eda.eda_targets import TargetCapabilities

from lcsc3d.eda.cadence import mapping
from lcsc3d.eda.cadence.olb_import import xml_to_olb
from lcsc3d.eda.cadence.writer_olb import write_olb_xml
from lcsc3d.eda.cadence.writer_skill import generate_il
from lcsc3d.eda.cadence.naming import allegro_name

FORMATS = ('CADENCE_SYMBOL', 'CADENCE_FOOTPRINT')
FORMAT_LABELS = {
    'CADENCE_SYMBOL': 'Cadence 符号库 (.olb)',
    'CADENCE_FOOTPRINT': 'Allegro 封装脚本 (.il)',
}

CAPABILITIES = TargetCapabilities(
    'Cadence OrCAD 17.4',
    ('Capture Library XML 17.4', 'Allegro SKILL .il'),
    frozenset({'local-mm-y-up', 'pad-copper-drill'}),
    frozenset({'rect', 'ellipse', 'text'}),
    frozenset({'rect', 'ellipse', 'polyline', 'polygon', 'path', 'text', 'region'}),
    frozenset({'rect', 'ellipse', 'oval', 'octagon', 'polygon'}),
    append_existing=False, model_placement=False, mechanical_footprints=False,
)


@dataclass(frozen=True)
class Artifact:
    path: str
    payload: bytes
    format: str
    parts: tuple[str, ...]


def library_name(name):
    cleaned = ''.join(c for c in (name or '') if c.isalnum() or c in '_-').strip('_-')
    if not cleaned:
        raise DownloadError('Cadence 库名无效')
    return cleaned


def _symbol_payload(components, lib, check):
    with tempfile.TemporaryDirectory(prefix='cadence-symbol-') as work:
        xml_path = Path(work) / (lib + '.xml')
        olb_path = Path(work) / (lib + '.olb')
        write_olb_xml([mapping.symbol(c, []) for c in components], xml_path, lib_name=lib)
        check()
        xml_to_olb(xml_path, olb_path)
        check()
        return olb_path.read_bytes()


def conversion_warnings(component, formats):
    """把会被丢掉的源图元说清楚，别让用户以为导全了。

    符号的折线/多边形/曲线、丝印的圆弧与贝塞尔已能在两侧表达（曲线按
    0.00127 mm 容差打散成折线），因此不再对这两类报警。
    """
    warnings = []
    if 'CADENCE_FOOTPRINT' in formats and component.footprint and any(
            isinstance(i, Via) for i in component.footprint.items):
        warnings.append('封装过孔未导出')
    if 'CADENCE_FOOTPRINT' in formats and component.footprint and any(
            isinstance(i, Pad) and i.shape == 'octagon' for i in component.footprint.items):
        warnings.append('八角焊盘按矩形导出')
    return tuple(warnings)


def build_library(components, requested, name, check=lambda: None, **kwargs):
    """返回 Artifact 列表；符号失败整库失败，封装失败只影响该器件。"""
    lib = library_name(name)
    artifacts, errors = [], {}
    members = [c for c in components if 'CADENCE_SYMBOL' in requested.get(c.part, ())]
    if members:
        try:
            check()
            payload = _symbol_payload(members, lib, check)
            artifacts.append(Artifact(lib + '.olb', payload, 'CADENCE_SYMBOL',
                                      tuple(c.part for c in members)))
        except Exception as exc:  # 符号是整库一个文件，失败即整批失败
            for component in members:
                errors[(component.part, 'CADENCE_SYMBOL')] = str(exc)
    for component in components:
        if 'CADENCE_FOOTPRINT' not in requested.get(component.part, ()):
            continue
        try:
            check()
            warnings = []
            value = mapping.footprint(component, warnings)
            target = allegro_name(
                component.footprint_name or component.part or 'PART')
            script = generate_il(_il_component(component, value))
            artifacts.append(Artifact(f'{lib}/{target}.il', script.encode('utf-8'),
                                      'CADENCE_FOOTPRINT', (component.part,)))
        except Exception as exc:
            errors[(component.part, 'CADENCE_FOOTPRINT')] = str(exc)
    return artifacts, errors


def _il_component(component, cadence_footprint):
    from lcsc3d.eda.cadence.ir import Component as CadenceComponent, Symbol, SymbolUnit
    return CadenceComponent(
        mpn=component.title or component.part,
        lcsc=component.part,
        symbol=Symbol(units=[SymbolUnit()]),
        footprint=cadence_footprint,
        description=component.description,
        package_name=cadence_footprint.name,
    )
