"""Compatibility surface over the drop-in format engine.

The formats themselves no longer live here - every one of them is a file in
`formats/` (see `formats_engine.py` and `formats/WRITING-TEMPLATES.md`), so
templates can be added or removed while the service is running. What stays is
this module's long-standing public API: `format_message(payload)`, the
`format_<type>(payload)` helpers, and the primitives (`wrap_text`, `LINE_WIDTH`,
the banners) that the test suite and older callers import from here.

New code should prefer `formatter_api` for primitives and `formats_engine` for
dispatch; this module exists so nothing that already worked had to change.
"""

import formats_engine
from formats_engine import FormatError  # noqa: F401  (re-exported for callers)
from formatter_api import (  # noqa: F401  (re-exported: long-standing imports)
    ALIGN_CENTER, ALIGN_LEFT, ALIGN_RIGHT, BENCO_BANNER, BOLD_OFF, BOLD_ON,
    DIGIKEY_BANNER, ESC, INIT, LEADING_FEED, LINE_WIDTH, MOUSER_BANNER,
    TRAILING_FEED, center_block, enc, feed, right_pad_line, sanitize, titled,
    wrap_text,
)
from formatter_api import (  # noqa: F401  (underscore aliases, as they were)
    fmt_money as _fmt_money,
    fmt_precise as _fmt_precise,
    round_up_to_cent as _round_up_to_cent,
    right_pad_line as _right_pad_line,
    center_block as _center_block,
    sanitize as _sanitize,
    titled as _titled,
)


def format_message(payload):
    """Render a payload to printer bytes. An unrecognised type falls back to
    `plain`, exactly as it always has."""
    return formats_engine.render(payload)


def _bind(type_name):
    """A `format_<type>(payload)` helper that resolves through the engine, so
    it keeps working when that format is edited or replaced on disk."""
    def _format(payload):
        fmt = formats_engine.get_format(type_name)
        if fmt is None:
            raise FormatError(f'format "{type_name}" is not installed in {formats_engine.FORMATS_DIR}')
        return fmt.render(payload)
    _format.__name__ = 'format_' + type_name
    _format.__qualname__ = _format.__name__
    _format.__doc__ = f'Render a {type_name} payload (see formats/{type_name}.toml).'
    return _format


# Helpers for the formats that ship in this repo. Anything else installed into
# formats/ (a drop-in template, or the private BENCO set) is reached through
# format_message / formats_engine rather than a name bound here - that's the
# point of the engine. `_bind` is public API for exactly that use.
format_plain = _bind('plain')
format_receipt = _bind('receipt')
format_todo = _bind('todo')
format_mouser_bom = _bind('mouser_bom')
format_digikey_bom = _bind('digikey_bom')


def __getattr__(name):
    """`FORMATTERS` used to be a module-level dict of type -> function. It's now
    a live view of whatever is installed in formats/, rebuilt on access so it
    can't go stale after a template is dropped in or removed."""
    if name == 'FORMATTERS':
        return {t: f.render for t, f in formats_engine.get_formats().items()}
    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')
