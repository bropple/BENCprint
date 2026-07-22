"""Stable primitives shared by the format engine and every template.

This is the API surface a Python-renderer template imports (see
`formats/WRITING-TEMPLATES.md`). Everything here was factored out of the
original monolithic `formatter.py` unchanged - the hardware calibration,
the sanitizer's codepoint mappings and the money helpers' rounding rules are
all hard-won against the real printer and a real invoice, so treat this module
as a contract: add to it freely, but don't quietly change what's here.
"""

import textwrap
import re
import math

LINE_WIDTH = 40

ESC = b'\x1b'
INIT = ESC + b'@'
BOLD_ON = ESC + b'E\x01'
BOLD_OFF = ESC + b'E\x00'
ALIGN_LEFT = ESC + b'a\x00'
ALIGN_CENTER = ESC + b'a\x01'
ALIGN_RIGHT = ESC + b'a\x02'

def feed(n=4):
    return ESC + b'd' + bytes([n])

# Real hardware calibration, derived from two measured print tests:
# ~4.2mm per feed line (matches ESC/POS default 1/6-inch line pitch).
# LEADING_FEED=0 still produces ~29mm of top margin - a fixed mechanical
# gap between the print head and tear bar that code can't shrink below.
# TRAILING_FEED loses roughly that same ~28mm before anything becomes
# visible/tearable, so it's set higher to net out to a comparable margin
# rather than trying to shrink an un-shrinkable top margin.
LEADING_FEED = 0
TRAILING_FEED = 14

def enc(text):
    """The one place text becomes printer bytes. ASCII-only hardware, so
    anything `sanitize` didn't map falls through to '?' rather than raising."""
    return text.encode('ascii', errors='replace')

def sanitize(text):
    """The printer's character set can't render em/en dashes, smart quotes,
    or the ellipsis character - all extremely common in AI-generated text
    specifically. Without this, they'd fall through to a generic '?' via
    ascii-replace, which reads badly. Em dash becomes a spaced hyphen
    (avoids "word-word" reading like a compound word); any pre-existing
    whitespace around it is consumed first so the result never double-spaces.

    Written with explicit codepoint escapes rather than literal glyphs wherever two
    codepoints look identical in an editor but are genuinely different (U+2212
    vs a hyphen vs the two dashes; omega is U+03A9 *and* U+2126; micro is
    U+03BC *and* U+00B5). Copying this file collapsed the omega pair once
    already - the glyph belongs in the comment, the escape in the code."""
    text = re.sub(r'\s*\u2014\s*', ' - ', text)   # em dash —
    text = re.sub(r'\s*\u2013\s*', '-', text)     # en dash – (e.g. "3-5", no spaces wanted)
    text = text.replace('\u2212', '-')            # minus sign (a negative like -11.7V; plain hyphen, keep spacing)
    text = text.replace('\u2018', "'").replace('\u2019', "'")   # smart single quotes
    text = text.replace('\u201c', '"').replace('\u201d', '"')   # smart double quotes
    text = text.replace('\u2026', '...')          # ellipsis …
    # Arrows -> ASCII (others still fall through to '?'; add as needed).
    text = text.replace('\u2192', '->').replace('\u2190', '<-').replace('\u2194', '<->')
    text = text.replace('\u21d2', '=>').replace('\u21d0', '<=')
    # Electronics symbols that show up constantly in real BOM descriptions:
    text = text.replace('\u03a9', 'Ohm').replace('\u2126', 'Ohm')  # omega / ohm sign
    text = text.replace('\u00b1', '+/-')                            # plus-minus
    text = text.replace('\u03bc', 'u').replace('\u00b5', 'u')       # mu / micro sign
    return text

def wrap_text(text, width=LINE_WIDTH):
    """Word-wrap to the printer's real column width, respecting word
    boundaries. Wraps each newline-separated paragraph independently so
    intentional line breaks in the source text survive, rather than
    collapsing everything into one wrapped blob."""
    text = sanitize(text)
    paragraphs = text.split('\n')
    out_lines = []
    for para in paragraphs:
        if para.strip() == '':
            out_lines.append('')
        else:
            wrapped = textwrap.wrap(para, width=width) or ['']
            out_lines.extend(wrapped)
    return out_lines

def divider(width=LINE_WIDTH):
    return b'-' * width + b'\n'

def fmt_money(v):
    return '${:.2f}'.format(v)

def fmt_precise(v, places=4):
    """Shows a dollar amount with just enough decimal precision to
    represent it exactly (up to `places` places, minimum 2), rather than
    force-rounding to 2 like fmt_money does. Trailing zeros are trimmed,
    so a clean value still reads as plain cents ($9.12, not $9.120).

    Used wherever a value carries genuine sub-cent precision that rounding
    to a cent would silently drop:
      - `places=4` (default): tariff-per-unit, often a derived value like
        $0.817.
      - `places=3`: the tariff-inclusive line totals and the TARIFF
        summary line - tariffs frequently land on fractions of a cent, and
        per Ben's spec that precision is carried all the way through to the
        grand total rather than rounded to cents at each line.

    Don't round until the end: keeping these values at their real precision
    means every number on a line stays exact and hand-verifiable, with a
    round-to-cent happening only once, at the final ORDER TOTAL."""
    s = ('{:.' + str(places) + 'f}').format(v).rstrip('0').rstrip('.')
    if '.' not in s:
        s += '.00'
    elif len(s.split('.')[1]) < 2:
        s += '0' * (2 - len(s.split('.')[1]))
    return '$' + s

def round_up_to_cent(value):
    """Always rounds UP to the next penny, never nearest. Rounds to 6
    decimal places first to strip floating-point representation noise
    (e.g. a true 2.00 sometimes stored as 2.0000000000000004) - without
    that guard, ceiling would incorrectly bump exact totals up by a cent."""
    cents = round(value * 100, 6)
    return math.ceil(cents) / 100

def right_pad_line(left, right, width=LINE_WIDTH):
    """Left text and right text on one line, right-justified within width.
    Truncates left text if there's genuinely no room, rather than overflowing."""
    space = width - len(left) - len(right)
    if space < 1:
        left = left[:max(0, width - len(right) - 1)]
        space = width - len(left) - len(right)
    return left + (' ' * max(1, space)) + right

# ASCII banners printed at the top of certain receipts, transcribed verbatim
# from the shared BENCnonsense/*-ASCII.txt files. The leading spaces on the top
# row are load-bearing (they align the art) - preserve them. Centered as a WHOLE
# block via center_block, NEVER with ESC/POS ALIGN_CENTER: the printer centers
# on printable content and drops leading spaces, which skews indented art. Same
# reason the C. Maximus asterisk block is hand-centered.
BENCO_BANNER = [
    '   ___  _____  ___________',
    '  / _ )/ __/ |/ / ___/ __ \\',
    ' / _  / _//    / /__/ /_/ /',
    '/____/___/_/|_/\\___/\\____/',
]
MOUSER_BANNER = [
    '   __  _______  __  _____________',
    '  /  |/  / __ \\/ / / / __/ __/ _ \\',
    ' / /|_/ / /_/ / /_/ /\\ \\/ _// , _/',
    '/_/  /_/\\____/\\____/___/___/_/|_|',
]
DIGIKEY_BANNER = [
    '   ___  _____________    __ ________  __',
    '  / _ \\/  _/ ___/  _/___/ //_/ __/\\ \\/ /',
    ' / // // // (_ // //___/ ,< / _/   \\  /',
    '/____/___/\\___/___/   /_/|_/___/   /_/',
]

# Named art a template can reference by name (`kind = "banner", art = "BENCO"`)
# instead of pasting the block into its own file. Add new shared art here; art
# used by exactly one template belongs inline in that template instead.
BANNERS = {
    'BENCO': BENCO_BANNER,
    'MOUSER': MOUSER_BANNER,
    'DIGIKEY': DIGIKEY_BANNER,
}

def center_block(lines):
    """Center a block of pre-formatted ASCII lines as one unit under ALIGN_LEFT,
    preserving each line's internal/leading spacing (unlike ESC/POS ALIGN_CENTER,
    which would center each line on its own printable width and lose the leading
    spaces). Computes a single left pad from the widest line and prepends it to
    every line. Returns encoded bytes, one newline-terminated line each."""
    block_width = max((len(l) for l in lines), default=0)
    left_pad = ' ' * max(0, (LINE_WIDTH - block_width) // 2)
    return b''.join(enc(left_pad + l) + b'\n' for l in lines)

def titled(text):
    """A bold, centered title line - WRAPPED to the 40-col width (each wrapped
    line centered) so a long title/subheading doesn't run off the edge. wrap_text
    also sanitizes. Used for the title/subheading printed under the banner on
    benco_receipt, the BOMs, and benco_todo."""
    out = b''
    for line in wrap_text(text):
        out += ALIGN_CENTER + BOLD_ON + enc(line) + b'\n' + BOLD_OFF
    return out
