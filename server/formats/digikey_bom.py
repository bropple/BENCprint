"""Renderer for digikey_bom (see digikey_bom.toml).

Identical layout/schema to the Mouser BOM (per Ben's spec), headed by the
DIGIKEY banner (replacing the default 'DIGIKEY ORDER' title text). DigiKey's
own export predates the tariff column, so tariff simply comes through as 0
until a tariff-bearing export shows up; the shared body already handles a 0
tariff (plain 'QTY: n x price' line).
"""

from formatter_api import DIGIKEY_BANNER
from _bom_common import format_bom


def format(payload):
    return format_bom(payload, default_title='DIGIKEY ORDER', kind='digikey_bom', banner=DIGIKEY_BANNER)
