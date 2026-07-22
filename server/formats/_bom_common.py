"""Shared distributor-BOM body for mouser_bom.py and digikey_bom.py.

Not a template itself - the engine only ever scans `.toml` manifests, so a
leading-underscore helper module like this one is inert until a renderer
imports it. Templates in this directory may import each other freely; the
directory is on `sys.path` and is purged from the module cache on reload, so
editing this file takes effect without a restart.

If a third distributor shows up, add another thin wrapper - don't copy this
body.
"""

from formatter_api import (
    ALIGN_CENTER, ALIGN_LEFT, INIT, LEADING_FEED, LINE_WIDTH, TRAILING_FEED,
    center_block, divider, enc, feed, fmt_money, fmt_precise, right_pad_line,
    round_up_to_cent, sanitize, titled, wrap_text,
)


def format_bom(payload, default_title, kind, banner):
    """Distributor-order receipt layout shared by mouser_bom and digikey_bom:
    MFR# as the line header, a single indented+truncated description line beneath
    it (not word-wrapped - real distributor descriptions run 60+ chars and
    wrapping every one would make a large BOM unreadably long), then
    "QTY: n x (price + tariff)" with the subtotal on its own line, and a summary
    block (merchandise / tariff / shipping / tax / carrier / order total).

    Mouser and DigiKey use the SAME schema and layout - the only per-distributor
    difference is the default title - so this is one function with thin wrappers
    (mouser_bom.py / digikey_bom.py), not two near-identical copies.
    `default_title` is the title when the payload omits one; `kind` names the
    format in the "needs at least one item" error."""
    title = payload.get('title', default_title)
    raw_items = payload.get('items', [])
    shipping_raw = payload.get('shipping', 0)
    try:
        shipping = float(shipping_raw) if shipping_raw not in (None, '') else 0.0
    except (TypeError, ValueError):
        raise ValueError('shipping must be a number')
    carrier = str(payload.get('carrier', '')).strip()
    tax_raw = payload.get('tax', 0)
    try:
        tax = float(tax_raw) if tax_raw not in (None, '') else 0.0
    except (TypeError, ValueError):
        raise ValueError('tax must be a number')

    if not raw_items:
        raise ValueError(f'{kind} needs at least one item')

    DESC_INDENT = '  '
    DESC_WIDTH = LINE_WIDTH - len(DESC_INDENT)

    valid_items = []
    for item in raw_items:
        mfr = str(item.get('mfr_number', '')).strip()
        desc = str(item.get('description', '')).strip()
        qty = item.get('qty', 1)
        price = item.get('price', 0)
        tariff = item.get('tariff', 0)
        try:
            qty = float(qty)
            price = float(price)
            tariff = float(tariff) if tariff not in (None, '') else 0.0
        except (TypeError, ValueError):
            raise ValueError(f'item "{mfr}" has a non-numeric qty, price, or tariff')
        if qty <= 0:
            continue
        valid_items.append({'mfr': mfr, 'desc': desc, 'qty': qty, 'price': price, 'tariff': tariff})

    seen = set()
    duplicates = []
    for it in valid_items:
        key = it['mfr'].lower()
        if key in seen and it['mfr'] not in duplicates:
            duplicates.append(it['mfr'])
        seen.add(key)
    if duplicates:
        dup_list = ', '.join(f'"{d}"' for d in duplicates)
        raise ValueError(f'duplicate MFR#(s): {dup_list} - combine quantities before printing')

    out = INIT + feed(LEADING_FEED)
    # The distributor banner REPLACES the default title text. A CUSTOM title (one
    # the user changed from the default, e.g. an order number) still prints,
    # bold+centered, just beneath the banner - so order numbers aren't lost.
    out += ALIGN_LEFT + center_block(banner)
    if title.strip() and title.strip() != default_title:
        out += titled(title) + ALIGN_LEFT
    out += divider()
    out += ALIGN_LEFT

    merch_total = 0.0
    tariff_total = 0.0
    for item in valid_items:
        mfr = item['mfr']
        desc = sanitize(item['desc'])
        qty = item['qty']
        price = item['price']
        tariff = item['tariff']

        # Accumulators use the exact unrounded values - unaffected by the
        # display choices below, and still what the summary block's
        # (correct, real-invoice-matching) totals are built from.
        merch_total += qty * price
        tariff_total += qty * tariff

        for line in wrap_text(mfr):
            out += enc(line) + b'\n'

        if desc:
            truncated = desc if len(desc) <= DESC_WIDTH else desc[:DESC_WIDTH - 3] + '...'
            out += enc(DESC_INDENT + truncated) + b'\n'

        # Don't round until the end: tariff is shown at its own natural
        # precision (not force-rounded to 2 decimals), and the line total
        # is carried at 3 decimals so a fraction-of-a-cent tariff isn't
        # silently dropped before the grand total. Both stay computed from
        # the exact price+tariff, so the line remains hand-verifiable and
        # its own math agrees with the 3-decimal TARIFF summary below.
        #
        # Format: "  QTY: n x (price + tariff)". The parentheses make the PEMDAS
        # explicit - the total is qty times the SUM, not qty*price plus a flat
        # tariff - and the QTY: label names the multiplier. It's indented by
        # DESC_INDENT to match the description line above it, so an item's
        # detail lines read as one visually-grouped block under its MFR#.
        qty_display = str(int(qty)) if qty == int(qty) else '{:g}'.format(qty)
        if tariff:
            breakdown = DESC_INDENT + 'QTY: {} x ({} + {} tariff)'.format(qty_display, fmt_money(price), fmt_precise(tariff))
        else:
            breakdown = DESC_INDENT + 'QTY: {} x {}'.format(qty_display, fmt_money(price))
        line_total = fmt_precise(qty * (price + tariff), 3)

        # The subtotal ALWAYS gets its own right-aligned line beneath the
        # breakdown - a uniform receipt layout for every item, tariff or not.
        # This also sidesteps the 40-col width juggling entirely: the breakdown
        # never has to share the line with the total, so nothing gets truncated
        # to make room. The breakdown itself still wraps only if it alone exceeds
        # 40 cols (a pathological qty/price combo), which drops its indent -
        # acceptable for that rare case.
        if len(breakdown) <= LINE_WIDTH:
            out += enc(breakdown) + b'\n'
        else:
            for line in wrap_text(breakdown):
                out += enc(line) + b'\n'
        out += enc(right_pad_line('', line_total)) + b'\n'

    # Merchandise rounds to the nearest cent (retail prices are clean), but
    # the tariff total is kept to 3 decimals - tariffs routinely land on
    # fractions of a cent, and per Ben's spec that precision is carried all
    # the way to the grand total rather than being rounded away here. The
    # subtotals are still summed and only THEN rounded (up) to a payable
    # 2-decimal ORDER TOTAL, so MERCHANDISE + TARIFF still hand-verifies
    # against the sum of the line totals above.
    merch_rounded = round(merch_total, 2)
    tariff_rounded = round(tariff_total, 3)
    order_total = round_up_to_cent(merch_rounded + tariff_rounded + shipping + tax)

    out += divider()
    out += enc(right_pad_line('', 'MERCHANDISE TOTAL: ' + fmt_money(merch_rounded))) + b'\n'
    out += enc(right_pad_line('', 'TARIFF: ' + fmt_precise(tariff_rounded, 3))) + b'\n'
    if shipping:
        out += enc(right_pad_line('', 'SHIPPING: ' + fmt_money(shipping))) + b'\n'
    if tax:
        out += enc(right_pad_line('', 'TAX: ' + fmt_money(tax))) + b'\n'
    if carrier:
        out += enc(right_pad_line('', 'CARRIER: ' + sanitize(carrier))) + b'\n'
    out += enc(right_pad_line('', 'ORDER TOTAL: ' + fmt_money(order_total))) + b'\n'

    # Optional, with no built-in default: the clients send whatever sign-off is
    # wanted (theirs is pre-filled in the UI), so an unbranded BOM ends at the
    # order total rather than carrying someone else's tagline.
    closing = str(payload.get('closing', '')).strip()
    if closing:
        out += divider()
        out += ALIGN_CENTER + enc(sanitize(closing)) + b'\n' + ALIGN_LEFT
    out += feed(TRAILING_FEED)
    return out
