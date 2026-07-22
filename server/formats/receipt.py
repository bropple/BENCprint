"""Renderer for receipt (see receipt.toml).

A general-purpose itemized receipt: a title, an optional message, priced line
items, and a SUBTOTAL/TAX/TOTAL breakdown.

A Python renderer rather than a declarative template because the output is
computation, not layout: per-item subtotals, a duplicate-name guard that has to
reject the whole job before any bytes are built, and totals that must
hand-verify against the lines above them.
"""

from formatter_api import (
    ALIGN_CENTER, ALIGN_LEFT, INIT, LEADING_FEED, TRAILING_FEED,
    divider, enc, feed, fmt_money, right_pad_line, round_up_to_cent,
    sanitize, titled, wrap_text,
)


def format(payload):
    title = payload.get('title', '')
    text = payload.get('text', '').strip()
    raw_items = payload.get('items', [])
    tax_raw = payload.get('tax', 0)
    try:
        tax = float(tax_raw) if tax_raw not in (None, '') else 0.0
    except (TypeError, ValueError):
        raise ValueError('tax must be a number')

    if not text and not raw_items:
        raise ValueError('receipt needs at least one of: text, items')

    # First pass: validate every item and collect only the ones that will
    # actually be printed (qty<=0 items are skipped here, before the
    # duplicate check, so two skipped items sharing a name never falsely
    # trigger it - they were never going to print anyway).
    valid_items = []
    for item in raw_items:
        name = str(item.get('name', '')).strip()
        qty = item.get('qty', 1)
        price = item.get('price', 0)
        try:
            qty = float(qty)
            price = float(price)
        except (TypeError, ValueError):
            raise ValueError(f'item "{name}" has a non-numeric qty or price')
        if qty <= 0:
            continue
        valid_items.append({'name': name, 'qty': qty, 'price': price})

    # Duplicate name check - case-insensitive, since "Widget" and "widget"
    # are almost certainly meant to be the same real item. Blocks the
    # whole job cleanly, before any print output is built.
    seen = set()
    duplicates = []
    for it in valid_items:
        key = it['name'].lower()
        if key in seen and it['name'] not in duplicates:
            duplicates.append(it['name'])
        seen.add(key)
    if duplicates:
        dup_list = ', '.join(f'"{d}"' for d in duplicates)
        raise ValueError(f'duplicate item name(s): {dup_list} - combine quantities or rename before printing')

    # Second pass: actually build the receipt now that everything's valid.
    out = INIT + feed(LEADING_FEED) + ALIGN_LEFT
    if title.strip():
        out += titled(title)
        out += ALIGN_LEFT
        out += divider()

    if text:
        out += enc('\n'.join(wrap_text(text))) + b'\n'
        if valid_items:
            out += divider()

    grand_total = 0.0
    for item in valid_items:
        name, qty, price = item['name'], item['qty'], item['price']
        subtotal = qty * price
        grand_total += subtotal

        for line in wrap_text(name):
            out += enc(line) + b'\n'

        if qty == 1:
            # a single unit's "subtotal" is just its price - showing
            # "1 x $5.00  $5.00" is redundant, so just print the price once
            out += enc(right_pad_line('', fmt_money(price))) + b'\n'
        else:
            qty_display = str(int(qty)) if qty == int(qty) else '{:g}'.format(qty)
            detail_left = '  {} x {}'.format(qty_display, fmt_money(price))
            out += enc(right_pad_line(detail_left, fmt_money(subtotal))) + b'\n'

    if valid_items:
        out += divider()
        # With a manual tax amount, break the total out into SUBTOTAL / TAX /
        # TOTAL so the receipt hand-verifies (the subtotal is rounded to a cent
        # first, so subtotal + tax reconciles exactly with the printed TOTAL).
        # Without tax, a single TOTAL line.
        if tax:
            subtotal = round(grand_total, 2)
            out += enc(right_pad_line('', 'SUBTOTAL: ' + fmt_money(subtotal))) + b'\n'
            out += enc(right_pad_line('', 'TAX: ' + fmt_money(tax))) + b'\n'
            total_value = round_up_to_cent(subtotal + tax)
        else:
            total_value = round_up_to_cent(grand_total)
        out += enc(right_pad_line('', 'TOTAL: ' + fmt_money(total_value))) + b'\n'

    # Optional here (unlike the branded templates, which always sign off), so an
    # unbranded receipt ends at the total unless a closing line is asked for.
    closing = str(payload.get('closing', '')).strip()
    if closing:
        out += divider()
        out += ALIGN_CENTER + enc(sanitize(closing)) + b'\n' + ALIGN_LEFT
    out += feed(TRAILING_FEED)
    return out
