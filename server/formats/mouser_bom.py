"""Renderer for mouser_bom (see mouser_bom.toml).

Mouser order receipt - the whole body lives in _bom_common.format_bom, which
DigiKey shares. Headed by the MOUSER banner, which replaces the default
'MOUSER ORDER' title text.
"""

from formatter_api import MOUSER_BANNER
from _bom_common import format_bom


def format(payload):
    return format_bom(payload, default_title='MOUSER ORDER', kind='mouser_bom', banner=MOUSER_BANNER)
