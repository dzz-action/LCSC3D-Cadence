"""Allegro 侧的名字规则。

立创的封装名把参数写到小数点里（TSSOP-38_L9.7-W4.4-P0.50-LS6.4-BL），
但 Allegro 把文件名里最后一个点之后的内容当扩展名，名字带多个点会被拒绝：
    Illegal file extension in 'TSSOP-38_L9.7-W4.4-P0.50-LS6'
所以生成 .psm/.dra/.il 时统一把点换成 P（L9.7 -> L9P7），其余非法字符换成 _。
"""
from __future__ import annotations

import re

_ILLEGAL = re.compile(r'[^A-Za-z0-9_\-]')


def allegro_name(name: str) -> str:
    s = (name or '').strip()
    if not s:
        return s
    s = s.replace('.', 'P')
    s = _ILLEGAL.sub('_', s)
    return s.strip('_')
