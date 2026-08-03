"""Formatter + public template tests.

Covers the primitives (wrap/sanitize/feed/money) and every format that ships in
this repo: plain, receipt, todo, mouser_bom, digikey_bom.

The BENCO templates live in a separate private repo (BENCprint-BENCO-Templates)
and are tested by its own test_benco_templates.py - nothing here depends on
them, so a clean clone passes. Run from inside server/:
    python3 test_formatter.py
"""
import re
import re as _re
from formatter import (
    MOUSER_BANNER, wrap_text, format_plain, format_receipt, format_todo, format_mouser_bom,
    format_digikey_bom, format_message, LINE_WIDTH,
)

failures = 0
def assert_(cond, msg):
    global failures
    if not cond:
        print('FAIL:', msg)
        failures += 1
    else:
        print('ok:', msg)

def _clean(out):
    """Strip ESC sequences precisely: INIT (ESC @, no arg) and ESC E/a/d + one
    argument byte. A looser regex mis-eats the ESC after INIT and leaves a stray
    'd', which is fine mid-receipt but wrong on the top row."""
    return _re.sub(rb'\x1b@|\x1b[Ead].', b'', out)

# 1. THE original bug: "BENCO Holdings" must never split mid-word
lines = wrap_text("I am the Chief Actuarial Officer at BENCO Holdings.")
joined = ' '.join(lines)
assert_('BENC ' not in ' '.join(lines) and 'BENC\n' not in '\n'.join(lines), 'BENCO never splits mid-word (the exact bug from the first real print)')
assert_(all('BENCO' in line or 'BENCO' not in joined for line in lines) or 'BENCO' in [l for l in lines if 'BENCO' in l][0], 'BENCO stays intact as one whole word on one line')

# 2. No line ever exceeds the real 40-column printer width
long_text = "This is a genuinely long sentence that will definitely need to wrap across several lines to test the column width boundary properly and thoroughly."
lines = wrap_text(long_text)
assert_(all(len(l) <= LINE_WIDTH for l in lines), 'no wrapped line ever exceeds 40 characters (max found: ' + str(max(len(l) for l in lines)) + ')')

# 3. Intentional newlines in source text are preserved as separate paragraphs, not collapsed
lines = wrap_text("First line.\nSecond line.")
assert_(len(lines) == 2 and lines[0] == 'First line.' and lines[1] == 'Second line.', 'explicit newlines in source text are preserved as real paragraph breaks')

# 4b. receipt with NO text but WITH items should succeed (the real bug this fixes)
try:
    result = format_receipt({'items': [{'name':'BENCbuddy','qty':1,'price':0.0}]})
    assert_(isinstance(result, bytes) and len(result) > 0, 'receipt with items but no text field succeeds (the actual reported bug)')
except Exception as e:
    assert_(False, 'receipt with items but no text incorrectly failed: ' + str(e))

# 4c. receipt with truly nothing at all correctly raises
try:
    format_receipt({})
    assert_(False, 'receipt with absolutely nothing should raise, not silently succeed')
except ValueError:
    assert_(True, 'receipt with zero content correctly raises ValueError')

# 5. Unknown type falls back to plain formatter safely
result = format_message({'type': 'totally_made_up_type', 'text': 'hello'})
plain_result = format_message({'type': 'plain', 'text': 'hello'})
assert_(result == plain_result, 'an unrecognized type falls back to plain formatting rather than crashing')

# 6. Missing type field defaults to plain
result_no_type = format_message({'text': 'hello'})
assert_(result_no_type == plain_result, 'omitting the type field entirely defaults correctly to plain')

# 10. Real-world test: the exact sentence that broke on the actual hardware
real_test = "Hello.\nThis is the receipt endpoint.\nI am the Chief Actuarial Officer at BENCO Holdings."
lines = wrap_text(real_test)
has_broken_benco = any(line.strip() == 'BENC' for line in lines)
assert_(not has_broken_benco, 'the EXACT real sentence from the first hardware print no longer breaks BENCO mid-word')
print('\nWrapped output:')
for l in lines:
    print(' ', repr(l))

# 12. Subtotal math is actually correct: qty * price, not just displayed numbers
receipt = format_receipt({'items': [{'name': 'Resistor 10k', 'qty': 100, 'price': 0.02}]})
assert_(b'$2.00' in receipt, 'a single item subtotal (100 x $0.02) computes correctly to $2.00')

# 13. Grand total is the genuine sum of all item subtotals, not a coincidence
receipt = format_receipt({'items': [
    {'name': 'Resistor 10k', 'qty': 100, 'price': 0.02},   # subtotal 2.00
    {'name': 'Capacitor 1uF', 'qty': 50, 'price': 0.08},   # subtotal 4.00
    {'name': 'MCU', 'qty': 3, 'price': 4.50},              # subtotal 13.50
]})
assert_(b'TOTAL: $19.50' in receipt, 'grand total correctly sums all item subtotals (2.00 + 4.00 + 13.50 = 19.50)')

# 14. A single-item receipt still shows a total line
receipt = format_receipt({'items': [{'name': 'BENCbuddy', 'qty': 1, 'price': 0}]})
assert_(b'TOTAL:' in receipt, 'even a single free item still prints a total line')

# 15. Non-numeric qty/price raises a clear error instead of crashing obscurely or silently miscalculating
try:
    format_receipt({'items': [{'name': 'Bad Item', 'qty': 'a lot', 'price': 5}]})
    assert_(False, 'a non-numeric qty should raise, not silently succeed with wrong math')
except ValueError as e:
    assert_('Bad Item' in str(e), 'the error message identifies which item had the bad data')

# 16. Whole-number quantities print without a decimal point, fractional ones keep it
receipt_whole = format_receipt({'items': [{'name': 'Widget', 'qty': 5, 'price': 1.0}]})
assert_(b'5 x $1.00' in receipt_whole, 'a whole-number quantity prints as "5", not "5.0"')
receipt_frac = format_receipt({'items': [{'name': 'Wire (meters)', 'qty': 2.5, 'price': 1.0}]})
assert_(b'2.5 x $1.00' in receipt_frac, 'a fractional quantity keeps its decimal (e.g. 2.5 meters of wire)')

# 17. Real stress test: a long parts list (Mouser/JLC-style BOM) still produces valid, width-safe output
import random
big_items = [{'name': f'Part Number {i:04d} Widget Assembly', 'qty': random.randint(1,500), 'price': round(random.uniform(0.01, 99.99), 2)} for i in range(40)]
big_receipt = format_receipt({'title': 'MOUSER ORDER', 'items': big_items})
stripped_big = re.sub(rb'\x1b[Ea@d][\x00-\xff]?', b'', big_receipt)
overflow = [line for line in stripped_big.split(b'\n') if len(line) > LINE_WIDTH]
assert_(len(overflow) == 0, 'a 40-item randomized parts list never overflows the 40-column width (found ' + str(len(overflow)) + ' bad lines)')

# 18. qty=0 is now silently SKIPPED (not printed, not an error)
receipt18 = format_receipt({'items': [
    {'name': 'Zero Item', 'qty': 0, 'price': 5.00},
    {'name': 'Real Item', 'qty': 1, 'price': 3.00},
]})
assert_(b'Zero Item' not in receipt18, 'a qty=0 item is silently excluded from the printed receipt entirely')
assert_(b'Real Item' in receipt18, 'the valid item alongside it still prints normally')

# 19. negative qty is also silently skipped, same as zero
receipt19 = format_receipt({'items': [
    {'name': 'Negative Item', 'qty': -3, 'price': 5.00},
    {'name': 'Real Item', 'qty': 1, 'price': 3.00},
]})
assert_(b'Negative Item' not in receipt19, 'a negative-qty item is also silently excluded, not an error')

# 20. a valid qty (e.g. 1) still works fine after adding the qty<=0 check
receipt = format_receipt({'items': [{'name': 'Fine Item', 'qty': 1, 'price': 5.00}]})
assert_(b'Fine Item' in receipt, 'a legitimate qty=1 item still prints correctly, the fix did not break the normal case')

# 21. qty=1 skips the "x price" detail line entirely, just shows the price once
receipt21 = format_receipt({'items': [{'name': 'Single Widget', 'qty': 1, 'price': 5.00}]})
text21 = strip_esc_local = __import__('re').sub(rb'\x1b[Ea@d][\x00-\xff]?', b'', receipt21)
assert_(b'1 x' not in text21, 'qty=1 item does not print the redundant "1 x $price" prefix')
assert_(b'$5.00' in text21, 'qty=1 item still shows its price')

# 22. qty>1 STILL shows the full "qty x price" detail line (regression - didn't break the normal case)
receipt22 = format_receipt({'items': [{'name': 'Multi Widget', 'qty': 3, 'price': 5.00}]})
assert_(b'3 x $5.00' in receipt22, 'qty>1 items still show the full detail line as before')

# 23. Grand total rounds UP (ceiling), not to nearest - a genuine fractional-cent case
receipt23 = format_receipt({'items': [{'name': 'Odd Price', 'qty': 1, 'price': 1.001}]})
assert_(b'TOTAL: $1.01' in receipt23, 'a total of $1.001 rounds UP to $1.01 (ceiling), not down to $1.00 (nearest would round down)')

# 24. An exact, already-clean total is NOT incorrectly bumped up by floating-point noise
receipt24 = format_receipt({'items': [{'name': 'Clean Total', 'qty': 100, 'price': 0.02}]})
assert_(b'TOTAL: $2.00' in receipt24, 'an exact $2.00 total stays $2.00, not incorrectly bumped to $2.01 by float noise in the ceiling function')

# 25. Prices entered as plain 2-decimal values still print correctly as 2 decimals
receipt25 = format_receipt({'items': [{'name': 'Normal Item', 'qty': 2, 'price': 4.50}]})
assert_(b'x $4.50' in receipt25, 'a plain 2-decimal price (4.50) prints correctly as $4.50, not mangled')
assert_(b'TOTAL: $9.00' in receipt25, 'the resulting total from clean 2-decimal inputs is also clean (2 x 4.50 = 9.00)')

# 26. A genuine duplicate name blocks the whole receipt, before any output builds
try:
    format_receipt({'items': [
        {'name': 'Resistor 10k', 'qty': 100, 'price': 0.02},
        {'name': 'Resistor 10k', 'qty': 50, 'price': 0.02},
    ]})
    assert_(False, 'a genuine duplicate item name should raise, not print two separate lines for the same thing')
except ValueError as e:
    assert_('Resistor 10k' in str(e), 'the duplicate error identifies the actual duplicated name')

# 27. Case-insensitive matching catches "Widget" vs "widget" as the same duplicate
try:
    format_receipt({'items': [
        {'name': 'Widget', 'qty': 1, 'price': 5},
        {'name': 'widget', 'qty': 2, 'price': 5},
    ]})
    assert_(False, 'case-insensitive duplicate ("Widget" vs "widget") should still be caught')
except ValueError:
    assert_(True, 'case-insensitive duplicate detection works correctly')

# 28. Genuinely different item names never false-positive as duplicates
receipt28 = format_receipt({'items': [
    {'name': 'Resistor 10k', 'qty': 1, 'price': 5},
    {'name': 'Resistor 20k', 'qty': 1, 'price': 5},
]})
assert_(b'Resistor 10k' in receipt28 and b'Resistor 20k' in receipt28, 'genuinely different names print fine, no false-positive duplicate error')

# 29. CRITICAL: duplicates that only occur among SKIPPED (qty<=0) items do NOT falsely trigger
receipt29 = format_receipt({'items': [
    {'name': 'Ghost Item', 'qty': 0, 'price': 5},
    {'name': 'Ghost Item', 'qty': -1, 'price': 5},
    {'name': 'Real Item', 'qty': 1, 'price': 3},
]})
assert_(b'Real Item' in receipt29, 'two skipped items sharing a name do not falsely block a receipt that only actually prints one real item')

# 30. Multiple DIFFERENT duplicate groups are all reported, not just the first one found
try:
    format_receipt({'items': [
        {'name': 'Item A', 'qty': 1, 'price': 1},
        {'name': 'Item A', 'qty': 1, 'price': 1},
        {'name': 'Item B', 'qty': 1, 'price': 1},
        {'name': 'Item B', 'qty': 1, 'price': 1},
    ]})
    assert_(False, 'multiple distinct duplicate groups should raise')
except ValueError as e:
    assert_('Item A' in str(e) and 'Item B' in str(e), 'BOTH duplicate groups are named in the error, not just the first found')

# 41. Em-dash in a receipt TITLE is also caught (title bypasses wrap_text, needed its own fix)
receipt41 = format_receipt({'title': 'BENCO \u2014 HOLDINGS', 'items': [{'name': 'x', 'qty': 1, 'price': 1}]})
assert_(b'\xe2\x80\x94' not in receipt41, 'em-dash in the receipt title is also correctly sanitized')
assert_(b'BENCO - HOLDINGS' in receipt41, 'title em-dash becomes a plain hyphen')

# 43. Em dash becomes a spaced hyphen, not a compound-word-looking hyphen
receipt38 = format_plain({'text': 'This is a test\u2014it should work.'})
text38 = __import__('re').sub(rb'\x1b[Ea@d][\x00-\xff]?', b'', receipt38)
assert_(b' - ' in text38, 'em dash becomes a properly spaced hyphen')
assert_(b'\xe2' not in receipt38, 'no raw UTF-8 em-dash bytes leak through to the printer')

# 44. Em dash with existing surrounding spaces does not produce a double space
receipt39 = format_plain({'text': 'word \u2014 word'})
text39 = __import__('re').sub(rb'\x1b[Ea@d][\x00-\xff]?', b'', receipt39)
assert_(b'  ' not in text39, 'pre-existing spaces around an em dash do not create a double space after replacement')

# 45. En dash becomes a plain hyphen with no added spaces (e.g. "3-5")
receipt40 = format_plain({'text': 'pages 3\u20135'})
text40 = __import__('re').sub(rb'\x1b[Ea@d][\x00-\xff]?', b'', receipt40)
assert_(b'3-5' in text40, 'en dash in a range like "3-5" converts cleanly with no added spaces')

# 46. Smart quotes and ellipsis also convert correctly (same root problem as em dash)
receipt41 = format_plain({'text': '\u201cHello,\u201d she said\u2026 it\u2019s fine.'})
text41 = __import__('re').sub(rb'\x1b[Ea@d][\x00-\xff]?', b'', receipt41)
assert_(b'"Hello,"' in text41, 'smart double quotes convert to straight quotes')
assert_(b"it's fine" in text41, 'smart apostrophe converts to a straight apostrophe')
assert_(b'...' in text41, 'ellipsis character converts to three periods')

# 47. Sanitization applies to item names too (receipt), not just plain text types
receipt42 = format_receipt({'items': [{'name': 'Resistor \u2014 10k', 'qty': 1, 'price': 1.0}]})
text42 = __import__('re').sub(rb'\x1b[Ea@d][\x00-\xff]?', b'', receipt42)
assert_(b' - ' in text42, 'em dash sanitization applies to item names too, via the shared wrap_text entry point')

# 48. Basic mouser_bom output structure: MFR#, indented description, qty x price, tariff-inclusive total
receipt48 = format_mouser_bom({'items': [
    {'mfr_number': '5000', 'description': 'TEST POINT RED', 'qty': 3, 'price': 0.32, 'tariff': 0.048}
]})
text48 = __import__('re').sub(rb'\x1b[Ea@d][\x00-\xff]?', b'', receipt48)
assert_(b'5000' in text48, 'MFR# appears as the line header')
assert_(b'  TEST POINT RED' in text48, 'description appears on its own indented line beneath the MFR#')
assert_(b'  QTY: 3 x ($0.32 + $0.048 tariff)' in text48, 'qty line shows the indented parenthesized "  QTY: n x (price + tariff)" breakdown with unit price, not tariff-inclusive')
# Tariff is now carried at 3 decimals all the way to the grand total:
# line total 3 x (0.32 + 0.048) = 1.104 shown at full precision; TARIFF summary
# round(0.144, 3) = 0.144; order = round-up(round(0.96,2) + 0.144) = round-up(1.104) = 1.11.
assert_(b'$1.104' in text48, 'line total keeps its fraction-of-a-cent tariff (3 x (0.32+0.048) = 1.104)')
assert_(b'TARIFF: $0.144' in text48, 'tariff total keeps 3 decimals (3 x $0.048 = $0.144), not rounded to $0.14')
assert_(b'ORDER TOTAL: $1.11' in text48, 'order total carries the 3-decimal tariff through, then rounds up once (0.96+0.144=1.104 -> $1.11)')

# 49. Long descriptions are TRUNCATED to one line (with "..."), never word-wrapped across multiple lines
long_desc = 'Modular Connectors / Ethernet Connectors Modular Connectors / Ethernet Connectors RA 8/8 INVERTED RJ45 low profile'
receipt49 = format_mouser_bom({'items': [
    {'mfr_number': '43860-0001', 'description': long_desc, 'qty': 4, 'price': 2.15, 'tariff': 0.817}
]})
stripped49 = __import__('re').sub(rb'\x1b[Ea@d][\x00-\xff]?', b'', receipt49)
lines49 = stripped49.split(b'\n')
desc_lines = [l for l in lines49 if l.startswith(b'  ') and b'Modular' in l]
assert_(len(desc_lines) == 1, 'a 114-character real description produces exactly ONE printed line, not wrapped across several')
assert_(len(desc_lines[0]) <= 40, 'the single truncated description line never exceeds the 40-column width')
assert_(desc_lines[0].endswith(b'...'), 'a truncated description ends with "..." to signal content was cut')

# 50. REAL DATA VALIDATION: exact row from the actual uploaded Mouser file
receipt50 = format_mouser_bom({'items': [
    {'mfr_number': '43860-0001', 'description': long_desc, 'qty': 4, 'price': 2.15, 'tariff': 0.817}
]})
text50 = __import__('re').sub(rb'\x1b[Ea@d][\x00-\xff]?', b'', receipt50)
# 4 x (2.15 + 0.817) = 4 x 2.967 = 11.868, now shown at full 3-decimal precision on the line
assert_(b'$11.868' in text50, 'real uploaded-file row (43860-0001) line total keeps its tenth-of-a-cent: $11.868')

# 51. A short description (under the width limit) prints in full, no truncation applied unnecessarily
receipt51 = format_mouser_bom({'items': [{'mfr_number': 'X1', 'description': 'Short desc', 'qty': 1, 'price': 1.0, 'tariff': 0}]})
text51 = __import__('re').sub(rb'\x1b[Ea@d][\x00-\xff]?', b'', receipt51)
assert_(b'Short desc' in text51 and b'...' not in text51.split(b'Short desc')[0][-3:], 'a short description prints in full without unnecessary truncation')

# 52. Missing/blank tariff defaults cleanly to 0 (many real rows have no tariff at all)
receipt52 = format_mouser_bom({'items': [{'mfr_number': 'Y1', 'description': 'No tariff item', 'qty': 4, 'price': 2.28, 'tariff': ''}]})
text52 = __import__('re').sub(rb'\x1b[Ea@d][\x00-\xff]?', b'', receipt52)
assert_(b'$9.12' in text52, 'blank tariff defaults to 0, giving a plain qty x price total (4 x 2.28 = 9.12)')

# 53. Duplicate MFR# is rejected, same philosophy as receipt
try:
    format_mouser_bom({'items': [
        {'mfr_number': '5000', 'description': 'A', 'qty': 1, 'price': 1, 'tariff': 0},
        {'mfr_number': '5000', 'description': 'B', 'qty': 2, 'price': 1, 'tariff': 0},
    ]})
    assert_(False, 'duplicate MFR# should raise, same as duplicate item names in receipt')
except ValueError as e:
    assert_('5000' in str(e), 'duplicate MFR# error identifies the actual duplicated part number')

# 54. qty<=0 items are silently skipped, matching receipt's established behavior
receipt54 = format_mouser_bom({'items': [
    {'mfr_number': 'Ghost', 'description': 'x', 'qty': 0, 'price': 5, 'tariff': 0},
    {'mfr_number': 'Real', 'description': 'x', 'qty': 1, 'price': 3, 'tariff': 0},
]})
text54 = __import__('re').sub(rb'\x1b[Ea@d][\x00-\xff]?', b'', receipt54)
assert_(b'Ghost' not in text54 and b'Real' in text54, 'qty=0 item silently skipped, valid item alongside it still prints')

# 55. Multi-item grand total sums correctly across all line totals
receipt55 = format_mouser_bom({'items': [
    {'mfr_number': 'A', 'description': '', 'qty': 4, 'price': 2.15, 'tariff': 0.817},
    {'mfr_number': 'B', 'description': '', 'qty': 3, 'price': 0.32, 'tariff': 0.048},
]})
text55 = __import__('re').sub(rb'\x1b[Ea@d][\x00-\xff]?', b'', receipt55)
# merch_rounded=9.56, tariff kept to 3 decimals=3.412, order = round-up(9.56+3.412) = round-up(12.972) = 12.98
assert_(b'TARIFF: $3.412' in text55, 'tariff total keeps 3 decimals across multiple items (4x0.817 + 3x0.048 = 3.412), not rounded to $3.41')
assert_(b'ORDER TOTAL: $12.98' in text55, 'order total sums merch (9.56) + 3-decimal tariff (3.412), then rounds up once (12.972 -> 12.98)')

# 56. Registered correctly in FORMATTERS and reachable via format_message
assert_(format_message({'type': 'mouser_bom', 'items': [{'mfr_number': 'Z', 'qty': 1, 'price': 1}]}) == format_mouser_bom({'items': [{'mfr_number': 'Z', 'qty': 1, 'price': 1}]}), 'mouser_bom correctly registered in FORMATTERS')

# 57. The summary now shows the real invoice's own breakdown structure
receipt57 = format_mouser_bom({'items': [{'mfr_number': 'X', 'qty': 1, 'price': 10.0, 'tariff': 1.0}]})
text57 = __import__('re').sub(rb'\x1b[Ea@d][\x00-\xff]?', b'', receipt57)
assert_(b'MERCHANDISE TOTAL: $10.00' in text57, 'merchandise total shown separately, matching real invoice terminology')
assert_(b'TARIFF: $1.00' in text57, 'tariff total shown separately, matching real invoice terminology')
assert_(b'ORDER TOTAL: $11.00' in text57, 'final line uses "ORDER TOTAL" label, matching the real invoice')

# 58. Shipping is included in the order total when provided
receipt58 = format_mouser_bom({'items': [{'mfr_number': 'X', 'qty': 1, 'price': 10.0, 'tariff': 1.0}], 'shipping': 5.00})
text58 = __import__('re').sub(rb'\x1b[Ea@d][\x00-\xff]?', b'', receipt58)
assert_(b'SHIPPING: $5.00' in text58, 'shipping line appears when a nonzero shipping value is given')
assert_(b'ORDER TOTAL: $16.00' in text58, 'order total correctly includes shipping (10+1+5=16.00)')

# 59. Shipping line is omitted entirely when zero or not provided (no clutter for the common case)
receipt59 = format_mouser_bom({'items': [{'mfr_number': 'X', 'qty': 1, 'price': 10.0, 'tariff': 1.0}]})
text59 = __import__('re').sub(rb'\x1b[Ea@d][\x00-\xff]?', b'', receipt59)
assert_(b'SHIPPING' not in text59, 'shipping line is correctly omitted when not provided')

receipt59b = format_mouser_bom({'items': [{'mfr_number': 'X', 'qty': 1, 'price': 10.0, 'tariff': 1.0}], 'shipping': 0})
text59b = __import__('re').sub(rb'\x1b[Ea@d][\x00-\xff]?', b'', receipt59b)
assert_(b'SHIPPING' not in text59b, 'shipping line is also omitted when explicitly set to 0')

# 60. END-TO-END against a real distributor export: the parser feeds the
# formatter, and every printed number must reconcile with every other one.
# Values are COMPUTED from the parsed file rather than hardcoded, so this
# checks the two halves agree rather than checking a memorised total.
# (The real-invoice fixture lives in the private template repo; this runs
# against test-data/mouser_sample.xlsx, which uses the real column names.)
import sys as _sys2, os as _os_path2, math as _math2
_sys2.path.insert(0, _os_path2.path.join(_os_path2.path.dirname(__file__), '..', 'gui'))
from excel_import import import_mouser_bom
_sample = _os_path2.path.join(_os_path2.path.dirname(__file__), '..', 'test-data', 'mouser_sample.xlsx')
sample_items, _ = import_mouser_bom(_sample)
assert_(len(sample_items) == 4, 'the sample Mouser export parses to 4 line items')

exp_merch = round(sum(i['qty'] * i['price'] for i in sample_items), 2)
exp_tariff = round(sum(i['qty'] * i['tariff'] for i in sample_items), 3)
exp_ship = 7.99
exp_total = _math2.ceil(round((exp_merch + exp_tariff + exp_ship) * 100, 6)) / 100

receipt60 = format_mouser_bom({'title': 'MOUSER ORDER #12345', 'items': sample_items, 'shipping': exp_ship})
text60 = __import__('re').sub(rb'\x1b[Ea@d][\x00-\xff]?', b'', receipt60)
assert_(('MERCHANDISE TOTAL: $%.2f' % exp_merch).encode() in text60,
        'merchandise total matches the sum of the parsed line items ($%.2f)' % exp_merch)
assert_(b'TARIFF: $4.968' in text60,
        'the tariff total keeps its sub-cent precision through to the summary ($4.968)')
assert_(('ORDER TOTAL: $%.2f' % exp_total).encode() in text60,
        'order total = merchandise + tariff + shipping, rounded UP once ($%.2f)' % exp_total)
assert_(all(len(l) <= LINE_WIDTH for l in text60.split(b'\n')),
        'a real parsed export still prints inside 40 columns')

# 61. Non-numeric shipping raises a clear error rather than crashing obscurely
try:
    format_mouser_bom({'items': [{'mfr_number': 'X', 'qty': 1, 'price': 1}], 'shipping': 'a lot'})
    assert_(False, 'non-numeric shipping should raise')
except ValueError as e:
    assert_('shipping' in str(e).lower(), 'the error clearly identifies shipping as the problem field')

# 62. Carrier prints as its own line, independent of shipping
receipt62 = format_mouser_bom({'items': [{'mfr_number': 'X', 'qty': 1, 'price': 10.0}], 'carrier': 'FedEx'})
text62 = __import__('re').sub(rb'\x1b[Ea@d][\x00-\xff]?', b'', receipt62)
assert_(b'CARRIER: FedEx' in text62, 'carrier prints correctly even with no shipping value given')

# 63. Carrier and shipping both print together, correctly, when both are given
receipt63 = format_mouser_bom({'items': [{'mfr_number': 'X', 'qty': 1, 'price': 10.0}], 'shipping': 9.39, 'carrier': 'USPS'})
text63 = __import__('re').sub(rb'\x1b[Ea@d][\x00-\xff]?', b'', receipt63)
assert_(b'SHIPPING: $9.39' in text63 and b'CARRIER: USPS' in text63, 'both shipping and carrier print correctly together')

# 64. Carrier is correctly omitted when blank
receipt64 = format_mouser_bom({'items': [{'mfr_number': 'X', 'qty': 1, 'price': 10.0}]})
text64 = __import__('re').sub(rb'\x1b[Ea@d][\x00-\xff]?', b'', receipt64)
assert_(b'CARRIER' not in text64, 'carrier line is omitted entirely when not provided')

# 65. Carrier text is sanitized like everything else (em dash safety)
receipt65 = format_mouser_bom({'items': [{'mfr_number': 'X', 'qty': 1, 'price': 10.0}], 'carrier': 'Fed\u2014Ex Ground'})
text65 = __import__('re').sub(rb'\x1b[Ea@d][\x00-\xff]?', b'', receipt65)
assert_(b'Fed - Ex' in text65, 'carrier text runs through the same sanitization filter as everything else')

# 66. receipt: a dashed divider separates the totals from a closing line, and
# the closing is centred. With no closing given, neither is printed.
receipt66 = format_receipt({'items': [{'name': 'X', 'qty': 1, 'price': 1.0}], 'closing': 'thanks!'})
stripped66 = __import__('re').sub(rb'\x1b[Ea@d][\x00-\xff]?', b'', receipt66)
lines66 = [l for l in stripped66.split(b'\n') if l]
assert_(lines66[-2] == b'-'*40, 'receipt has a dashed divider immediately before the closing line')
assert_(lines66[-1] == b'thanks!', 'the closing line prints exactly as given')

# 67. mouser_bom: divider now appears before the closing line
receipt67 = format_mouser_bom({'items': [{'mfr_number': 'X', 'qty': 1, 'price': 1.0}]})
stripped67 = __import__('re').sub(rb'\x1b[Ea@d][\x00-\xff]?', b'', receipt67)
lines67 = [l for l in stripped67.split(b'\n') if l]
assert_(lines67[-1].strip().startswith(b'ORDER TOTAL:'), 'with no closing line, a BOM ends at the order total - no empty tagline block')
receipt67b = format_mouser_bom({'items': [{'mfr_number': 'X', 'qty': 1, 'price': 1.0}], 'closing': 'shipped.'})
lines67b = [l for l in __import__('re').sub(rb'\x1b[Ea@d][\x00-\xff]?', b'', receipt67b).split(b'\n') if l]
assert_(lines67b[-2] == b'-'*40, 'when a closing line IS given, a dashed divider precedes it')

# 68. Custom closing text overrides the default, in both formats
receipt68a = format_receipt({'items': [{'name': 'X', 'qty': 1, 'price': 1.0}], 'closing': 'have a nice day.'})
assert_(b'have a nice day.' in receipt68a, 'a closing line prints when given, on receipt')
receipt68b = format_mouser_bom({'items': [{'mfr_number': 'X', 'qty': 1, 'price': 1.0}], 'closing': 'shipped and done.'})
assert_(b'shipped and done.' in receipt68b, 'a closing line prints when given, on mouser_bom')

# 69. Blank/whitespace-only closing prints nothing at all - no empty tagline,
# no orphan divider. (The branded templates default it instead; see the private
# repo's suite.)
receipt69 = format_receipt({'items': [{'name': 'X', 'qty': 1, 'price': 1.0}], 'closing': '   '})
lines69 = [l for l in __import__('re').sub(rb'\x1b[Ea@d][\x00-\xff]?', b'', receipt69).split(b'\n') if l]
assert_(lines69[-1].strip().startswith(b'TOTAL:'), 'a whitespace-only closing prints nothing, leaving no empty tagline block')

# 70. Custom closing text is sanitized like everything else
receipt70 = format_mouser_bom({'items': [{'mfr_number': 'X', 'qty': 1, 'price': 1.0}], 'closing': 'all set \u2014 thanks!'})
assert_(b'all set - thanks!' in receipt70, 'custom closing text runs through the same sanitization filter')

# 71. No redundant double-dividers in a text-only receipt (no items)
receipt71 = format_receipt({'text': 'Just a message, no items.'})
stripped71 = __import__('re').sub(rb'\x1b[Ea@d][\x00-\xff]?', b'', receipt71)
lines71 = [l for l in stripped71.split(b'\n') if l]
dash_count = sum(1 for l in lines71 if l == b'-'*40)
assert_(dash_count == 0, 'a text-only receipt with no title and no closing has no dividers at all - nothing to separate')

# 72. Tariff shown explicitly, at natural precision, when nonzero
receipt72 = format_mouser_bom({'items': [{'mfr_number': '43860-0001', 'qty': 4, 'price': 2.15, 'tariff': 0.817}]})
text72 = __import__('re').sub(rb'\x1b[Ea@d][\x00-\xff]?', b'', receipt72)
assert_(b'  QTY: 4 x ($2.15 + $0.817 tariff)' in text72, 'tariff shown explicitly at its real precision inside the indented parenthesized (price + tariff) breakdown, not rounded to 2 decimals')
assert_(b'$11.868' in text72, 'line total computed from exact values keeps its real precision (4 x (2.15+0.817) = 11.868)')

# 73. Zero tariff: line stays simple, no "+tariff" clutter (checking only the item's own line, since the summary always shows a TARIFF: line regardless)
receipt73 = format_mouser_bom({'items': [{'mfr_number': 'X', 'qty': 4, 'price': 2.28, 'tariff': 0}]})
text73 = __import__('re').sub(rb'\x1b[Ea@d][\x00-\xff]?', b'', receipt73)
item_line_73 = [l for l in text73.split(b'\n') if b'x $2.28' in l][0]
assert_(b'tariff' not in item_line_73.lower(), 'zero-tariff items keep the simple "qty x price" line, no annotation clutter')
assert_(item_line_73 == b'  QTY: 4 x $2.28', 'zero-tariff breakdown is the indented "  QTY: n x price" line, with NO inline total')
assert_(any(l.strip() == b'$9.12' for l in text73.split(b'\n')), 'the subtotal ALWAYS gets its own right-aligned line, even for a zero-tariff item (uniform layout)')

# 74. REGRESSION GUARD: for a single-item receipt, the line total is carried at
# full 3-decimal precision, and the summary MERCHANDISE + TARIFF hand-verifies
# against it EXACTLY. ORDER TOTAL is that sum rounded UP to a payable cent - so
# it may legitimately sit a fraction of a cent above the line total, but every
# displayed number still reconciles: 8.60 (merch) + 3.268 (tariff) = 11.868
# (line), which rounds up to 11.87 (order total).
receipt74 = format_mouser_bom({'items': [{'mfr_number': 'X', 'qty': 4, 'price': 2.15, 'tariff': 0.817}]})
text74 = __import__('re').sub(rb'\x1b[Ea@d][\x00-\xff]?', b'', receipt74)
breakdown74 = [l for l in text74.split(b'\n') if b'x ($2.15' in l]
assert_(len(breakdown74) == 1 and breakdown74[0] == b'  QTY: 4 x ($2.15 + $0.817 tariff)', 'the breakdown line is indented and intact (its total sits on the next line since both cannot share 40 cols)')
assert_(any(l.strip() == b'$11.868' for l in text74.split(b'\n')), 'single item line total keeps its tenth-of-a-cent ($11.868) on its own line, not pre-rounded to $11.87')
assert_(b'MERCHANDISE TOTAL: $8.60' in text74 and b'TARIFF: $3.268' in text74, 'summary subtotals (8.60 + 3.268 = 11.868) hand-verify against the line total exactly')
assert_(b'ORDER TOTAL: $11.87' in text74, 'ORDER TOTAL is the merch+tariff sum rounded UP to a payable cent (11.868 -> 11.87)')

# 75. A tariff value that's already a clean 2-decimal number displays cleanly (no false extra precision)
receipt75 = format_mouser_bom({'items': [{'mfr_number': 'X', 'qty': 1, 'price': 1.0, 'tariff': 0.10}]})
text75 = __import__('re').sub(rb'\x1b[Ea@d][\x00-\xff]?', b'', receipt75)
assert_(b'+ $0.10 tariff' in text75, 'a clean 2-decimal tariff value displays as $0.10, not $0.1 or $0.1000')

# 76. Width safety: a large realistic order still never overflows 40 columns with the new tariff annotation
receipt76 = format_mouser_bom({'items': [{'mfr_number': 'ABC-123456789', 'qty': 500, 'price': 99.99, 'tariff': 12.3456}]})
stripped76 = __import__('re').sub(rb'\x1b[Ea@d][\x00-\xff]?', b'', receipt76)
overflow76 = [l for l in stripped76.split(b'\n') if len(l) > 40]
assert_(len(overflow76) == 0, 'even an extreme realistic case (500 units, $99.99 price, precise tariff) never overflows 40 columns')

# 77. Overflow degradation: when a big qty x price + tariff can't share a 40-col
# line with its total, the total drops to its own right-aligned line rather than
# _right_pad_line truncating a value mid-number. The indented breakdown stays intact.
receipt77 = format_mouser_bom({'items': [{'mfr_number': 'BIG', 'qty': 200, 'price': 250.00, 'tariff': 5.00}]})
text77 = __import__('re').sub(rb'\x1b[Ea@d][\x00-\xff]?', b'', receipt77)
lines77 = text77.split(b'\n')
assert_(all(len(l) <= 40 for l in lines77), 'no line exceeds 40 columns even with a 3-digit qty AND a 3-digit unit price')
assert_(b'  QTY: 200 x ($250.00 + $5.00 tariff)' in text77, 'the full INDENTED breakdown is preserved intact - NOT truncated mid-value the way a single padded line would')
# 200 x (250.00 + 5.00) = 51000.00, which cannot share the breakdown line
assert_(any(l.strip() == b'$51000.00' for l in lines77), 'the line total drops to its own right-aligned line, in full, when it cannot fit beside the breakdown')

# 78. Even a pathological breakdown (4-digit qty, 5-digit price, 4-dp tariff)
# that alone exceeds 40 cols wraps instead of overflowing, and keeps its closing
# "tariff)" - no value is ever silently cut.
receipt78 = format_mouser_bom({'items': [{'mfr_number': 'HUGE', 'qty': 9999, 'price': 99999.99, 'tariff': 9999.9999}]})
text78 = __import__('re').sub(rb'\x1b[Ea@d][\x00-\xff]?', b'', receipt78)
assert_(all(len(l) <= 40 for l in text78.split(b'\n')), 'an extreme breakdown wraps within 40 cols, never producing an over-width line')
assert_(b'tariff)' in text78, 'the breakdown keeps its closing "tariff)" even when wrapped across lines - nothing is cut')

# 79. Manual sales tax: breaks the total into SUBTOTAL / TAX / TOTAL and
# hand-verifies (10.00 + 0.83 = 10.83).
receipt79 = format_receipt({'items': [{'name': 'Widget', 'qty': 2, 'price': 5.00}], 'tax': 0.83})
text79 = __import__('re').sub(rb'\x1b[Ea@d][\x00-\xff]?', b'', receipt79)
assert_(b'SUBTOTAL: $10.00' in text79, 'benco with tax shows a SUBTOTAL line')
assert_(b'TAX: $0.83' in text79, 'benco with tax shows the manual TAX line')
assert_(b'TOTAL: $10.83' in text79, 'benco TOTAL includes tax and hand-verifies (10.00 + 0.83 = 10.83)')

# 80. Receipt without tax is unchanged - single TOTAL line, no SUBTOTAL/TAX clutter.
receipt80 = format_receipt({'items': [{'name': 'Widget', 'qty': 2, 'price': 5.00}]})
text80 = __import__('re').sub(rb'\x1b[Ea@d][\x00-\xff]?', b'', receipt80)
assert_(b'SUBTOTAL' not in text80 and b'TAX' not in text80, 'benco without tax shows neither a SUBTOTAL nor a TAX line')
assert_(b'TOTAL: $10.00' in text80, 'benco without tax still shows the plain TOTAL')

# 81. Receipt non-numeric tax is rejected with a clear error.
try:
    format_receipt({'items': [{'name': 'X', 'qty': 1, 'price': 1}], 'tax': 'lots'})
    assert_(False, 'non-numeric benco tax should raise')
except ValueError as e:
    assert_('tax' in str(e).lower(), 'benco non-numeric tax error identifies tax as the problem field')

# 82. Mouser manual sales tax: a TAX line (after SHIPPING) that is included in
# ORDER TOTAL. 10 + 1 + 5 + 1.50 = 17.50.
receipt82 = format_mouser_bom({'items': [{'mfr_number': 'X', 'qty': 1, 'price': 10.0, 'tariff': 1.0}], 'shipping': 5.00, 'tax': 1.50})
text82 = __import__('re').sub(rb'\x1b[Ea@d][\x00-\xff]?', b'', receipt82)
assert_(b'TAX: $1.50' in text82, 'mouser shows the manual TAX line')
assert_(b'ORDER TOTAL: $17.50' in text82, 'mouser ORDER TOTAL includes tax (10 + 1 + 5 + 1.50 = 17.50)')

# 83. Mouser without tax is unchanged (no TAX line).
receipt83 = format_mouser_bom({'items': [{'mfr_number': 'X', 'qty': 1, 'price': 10.0, 'tariff': 1.0}]})
assert_(b'TAX' not in __import__('re').sub(rb'\x1b[Ea@d][\x00-\xff]?', b'', receipt83), 'mouser without tax shows no TAX line')

# 84. Mouser non-numeric tax is rejected with a clear error.
try:
    format_mouser_bom({'items': [{'mfr_number': 'X', 'qty': 1, 'price': 1}], 'tax': 'nope'})
    assert_(False, 'non-numeric mouser tax should raise')
except ValueError as e:
    assert_('tax' in str(e).lower(), 'mouser non-numeric tax error identifies tax as the problem field')

# 85. DigiKey BOM: registered in FORMATTERS, headed by the DIGIKEY banner (which
# replaces the default title text), and shares the BOM layout/math with Mouser.
from formatter import DIGIKEY_BANNER  # noqa: E402
receipt85 = format_message({'type': 'digikey_bom', 'items': [{'mfr_number': 'KGM15BR71H104JT', 'description': 'CAP CER 0.1UF', 'qty': 10, 'price': 0.061, 'tariff': 0}], 'shipping': 5.00})
text85 = __import__('re').sub(rb'\x1b[Ea@d][\x00-\xff]?', b'', receipt85)
assert_(DIGIKEY_BANNER[3].encode() in text85, 'digikey_bom prints the DIGIKEY ASCII banner at the top')
assert_(b'DIGIKEY ORDER' not in text85, 'the default DIGIKEY ORDER title TEXT is replaced by the banner (banner only when title is default)')
assert_(b'QTY: 10 x $0.06' in text85 and b'ORDER TOTAL: $5.61' in text85, 'digikey_bom uses the shared BOM layout/math (0.61 merch + 5.00 shipping = 5.61)')
# Same custom-title payload => the two differ ONLY by their banner; everything
# from the first divider down is byte-identical (proves the shared _format_bom body).
same_items = {'items': [{'mfr_number': 'X', 'qty': 2, 'price': 1.5, 'tariff': 0.1}], 'title': 'SAME', 'shipping': 3}
dk85, mo85 = format_digikey_bom(same_items), format_mouser_bom(same_items)
assert_(dk85 != mo85, 'digikey and mouser receipts differ (different banners)')
assert_(dk85[dk85.index(b'-'*40):] == mo85[mo85.index(b'-'*40):], 'below the banner, digikey and mouser output is byte-identical (single shared _format_bom body)')

# 88. Banner is centered as a WHOLE BLOCK with leading spaces preserved: every
# banner line prints verbatim behind the SAME left pad (so the row-1 leading
# spaces survive and lines are not re-centered individually). Nothing over 40.
mo88 = _clean(format_mouser_bom({'items': [{'mfr_number': 'X', 'qty': 1, 'price': 1, 'tariff': 0}]}))
pad88 = b' ' * ((LINE_WIDTH - max(len(l) for l in MOUSER_BANNER)) // 2)
for i, bl in enumerate(MOUSER_BANNER):
    assert_((pad88 + bl.encode() + b'\n') in mo88, f'mouser banner line {i} prints verbatim at the block left-pad (leading spaces intact, block-centered)')
assert_(all(len(l) <= LINE_WIDTH for l in mo88.split(b'\n')), 'no banner line exceeds 40 columns')

# 89. Mouser/DigiKey banner REPLACES the default title text, but a CUSTOM title
# (e.g. an order number) still prints below the banner.
assert_(b'MOUSER ORDER' not in _clean(format_mouser_bom({'title': 'MOUSER ORDER', 'items': [{'mfr_number': 'X', 'qty': 1, 'price': 1, 'tariff': 0}]})),
        'a default MOUSER ORDER title is fully replaced by the banner (no title text printed)')
assert_(b'ORDER #12345' in _clean(format_mouser_bom({'title': 'ORDER #12345', 'items': [{'mfr_number': 'X', 'qty': 1, 'price': 1, 'tariff': 0}]})),
        'a custom title still prints (below the banner) so order numbers are not lost')

# ---- To-Do ----

# 91. Accepts {text} dicts too, drops blanks, and requires at least one item.
assert_(b'- Do it' in _clean(format_todo({'items': [{'text': 'Do it'}, {'text': '  '}, '']})), 'to-do accepts {text} dicts and drops blank items')
try:
    format_todo({'items': ['', '   ']})
    assert_(False, 'an all-blank to-do should raise')
except ValueError as e:
    assert_('item' in str(e).lower(), 'an empty to-do list raises a clear error')

# 92. Registered in FORMATTERS / reachable via format_message.
assert_(format_message({'type': 'todo', 'items': ['x']}) == format_todo({'items': ['x']}), 'todo is registered in FORMATTERS')

# 93. New _sanitize replacements (arrows, ohm, plus-minus, micro) - both Unicode
# codepoints for omega and micro map to the same ASCII. Built via chr() so this
# test file stays plain ASCII.
from formatter import _sanitize as _san  # noqa: E402
assert_(_san('IN ' + chr(0x2192) + ' OUT') == 'IN -> OUT', 'right arrow -> "->"')
assert_(_san(chr(0x2190)) == '<-' and _san(chr(0x2194)) == '<->', 'left/both arrows simplified')
# U+2212 MINUS SIGN (a real negative, distinct from hyphen/en-dash/em-dash) -> '-'
assert_(_san('Vgs = ' + chr(0x2212) + '11.7V') == 'Vgs = -11.7V', 'the Unicode minus sign becomes a plain hyphen, keeping spacing (negative like -11.7V)')
assert_(_san('10k' + chr(0x03A9)) == '10kOhm' and _san('10k' + chr(0x2126)) == '10kOhm', 'both omega codepoints -> Ohm')
assert_(_san(chr(0x00B1) + '5%') == '+/-5%', 'plus-minus -> +/-')
assert_(_san('4.7' + chr(0x03BC) + 'F') == '4.7uF' and _san('4.7' + chr(0x00B5) + 'F') == '4.7uF', 'both micro codepoints -> u')
# and it flows through a real receipt (mouser desc uses _sanitize via wrap_text)
receipt93 = format_mouser_bom({'items': [{'mfr_number': 'R1', 'description': 'RES 10k' + chr(0x03A9) + ' ' + chr(0x00B1) + '1%', 'qty': 1, 'price': 1, 'tariff': 0}]})
assert_(b'RES 10kOhm +/-1%' in _clean(receipt93), 'sanitized symbols reach the printed BOM description')

# 94. To-Do title: default 'To-Do List' below the banner, overridable.
assert_(b'To-Do List' in _clean(format_todo({'items': ['x']})), 'to-do prints the default "To-Do List" title below the banner')
t94 = _clean(format_todo({'title': 'GROCERIES', 'items': ['Milk']}))
assert_(b'GROCERIES' in t94 and b'To-Do List' not in t94, 'a custom to-do title replaces the default')
# title sits between the banner and the first divider
lines94 = [l for l in t94.split(b'\n') if l]
assert_(lines94[lines94.index(b'-' * 40) - 1] == b'GROCERIES', 'the title is the line immediately before the first divider')

# 95. To-do SECTION HEADERS + per-section numbering.
receipt95 = format_todo({'title': 'Chores', 'items': [
    'Sweep',                                            # task before any header -> dash
    {'text': 'BENCH', 'header': True, 'numbered': True},   # numbered section
    'Reflow U3', 'Label cable',
    {'text': 'SHOP', 'header': True, 'numbered': False},   # dashed section
    'Coffee',
]})
text95 = _clean(receipt95)
lines95 = text95.split(b'\n')
assert_(b'BENCH' in lines95 and b'SHOP' in lines95, 'section headers print as their bare label (no bullet/indent)')
assert_(b'- Sweep' in text95, 'a task before the first header uses a dash bullet')
assert_(b'1. Reflow U3' in text95 and b'2. Label cable' in text95, 'a numbered section numbers its tasks 1., 2., ...')
assert_(b'- Coffee' in text95, 'a non-numbered section reverts to dash bullets')
assert_(b'1. Coffee' not in text95, 'numbering RESETS at each header (Coffee is not "2." carried over)')
# a blank line separates a section header from what precedes it
bench_idx = lines95.index(b'BENCH')
assert_(lines95[bench_idx - 1] == b'', 'a blank line separates a section header from the entries above it')

# 96. Numbered-section wrapping: continuation lines indent under the number.
receipt96 = format_todo({'items': [
    {'text': 'S', 'header': True, 'numbered': True},
    'A task long enough to wrap onto a second printed line for sure yes',
]})
lines96 = [l for l in _clean(receipt96).split(b'\n') if l]
firstwrap = [i for i, l in enumerate(lines96) if l.startswith(b'1. ')][0]
assert_(lines96[firstwrap + 1].startswith(b'   ') and not lines96[firstwrap + 1].lstrip().startswith(b'1'),
        'a wrapped numbered task indents its continuation under the text, no repeated number')

# 97. Long title/subheading now WRAPS (was overflowing) - and stays <= 40 cols,
# both for todo and receipt (shared _titled helper).
longtitle = 'Weekend Workshop Tasks And Assorted Errands To Complete'
for out in (format_todo({'title': longtitle, 'items': ['x']}),
            format_receipt({'title': longtitle, 'items': [{'name': 'X', 'qty': 1, 'price': 1}]})):
    tl = _clean(out)
    assert_(all(len(l) <= 40 for l in tl.split(b'\n')), 'a long title wraps to <= 40 cols, no overflow')
    assert_(b'Weekend Workshop Tasks And Assorted' in tl and b'Errands To Complete' in tl, 'the wrapped title keeps all its words across lines')

# 98. To-do CHECKLIST support: a header can carry its own '[ ] ' box, and it
# independently sets whether its tasks print as '[ ] ' checkboxes.
checklist_out = format_todo({'items': [
    {'text': 'SHOP FLOOR', 'header': True, 'checkbox': True, 'checklist': True},
    'sweep the bay',
    {'text': 'PAPERWORK', 'header': True, 'checkbox': True, 'numbered': True},
    'file the memo',
    'reconcile tariffs',
    {'text': 'PLAIN', 'header': True},
    'no box, no numbers',
]})
ct = _clean(checklist_out)
assert_(b'[ ] SHOP FLOOR' in ct, 'a header with checkbox:true prints its own [ ] box')
assert_(b'\n    [ ] sweep the bay' in ct,
        "a checklist section's tasks print as [ ] boxes, indented under the boxed header's text")
assert_(b'\n    1. file the memo' in ct and b'\n    2. reconcile tariffs' in ct,
        'a boxed+numbered section still numbers its tasks, indented under the header text')
assert_(b'\nPLAIN' in ct and b'\n- no box, no numbers' in ct,
        'a header without checkbox/checklist is unchanged: no box, no indent, dash bullets')

# 99. checklist wins over numbered when a payload sets both (they're the same
# setting - the section's task bullet - and the clients keep them exclusive).
both = _clean(format_todo({'items': [
    {'text': 'S', 'header': True, 'numbered': True, 'checklist': True}, 'a task',
]}))
assert_(b'[ ] a task' in both and b'1. a task' not in both,
        'checklist takes precedence over numbered when a payload sets both')

# 100. The width cost is real: '    [ ] ' leaves 32 columns, and a long task
# still wraps inside 40 with its continuation hanging under the text.
wrapped_box = _clean(format_todo({'items': [
    {'text': 'BENCH', 'header': True, 'checkbox': True, 'checklist': True},
    'check the DTR line on the serial adapter before assuming anything else',
]}))
assert_(all(len(l) <= 40 for l in wrapped_box.split(b'\n')),
        'a boxed checklist task still never exceeds the 40-column printer width')
assert_(b'    [ ] check the DTR line on the serial' in wrapped_box and b'\n        adapter' in wrapped_box,
        "a wrapped checklist task hangs its continuation under the text, past the box")

# 101. A boxed header that wraps hangs under its own text too, not under the box.
long_box = _clean(format_todo({'items': [
    {'text': 'A SECTION HEADER LONG ENOUGH TO WRAP PAST FORTY COLUMNS', 'header': True, 'checkbox': True},
    'x',
]}))
assert_(all(len(l) <= 40 for l in long_box.split(b'\n')), 'a wrapped boxed header stays inside 40 columns')
assert_(b'[ ] A SECTION HEADER LONG ENOUGH TO WRAP' in long_box and b'\n    PAST FORTY COLUMNS' in long_box,
        'a wrapped boxed header indents its continuation under the text, no repeated box')

# 102. Backward compatibility: a payload with none of the new flags prints
# exactly what it did before they existed.
assert_(format_todo({'items': [{'text': 'BENCH', 'header': True, 'numbered': True}, 'Reflow U3']})
        == format_todo({'items': [
            {'text': 'BENCH', 'header': True, 'numbered': True, 'checkbox': False, 'checklist': False},
            'Reflow U3']}),
        'omitting the new flags is identical to setting them false (old payloads unaffected)')

# 103. Top-level checklist/numbered flag styles the LEADING (header-less)
# section, so a flat checklist with no sections prints as boxes/numbers.
flat_boxes = _clean(format_todo({'checklist': True, 'items': ['Milk', 'Eggs']}))
assert_(b'[ ] Milk' in flat_boxes and b'[ ] Eggs' in flat_boxes,
        'a top-level checklist:true styles header-less tasks as [ ] boxes')
flat_num = _clean(format_todo({'numbered': True, 'items': ['First', 'Second']}))
assert_(b'1. First' in flat_num and b'2. Second' in flat_num,
        'a top-level numbered:true numbers header-less tasks, counting from 1')
# checklist wins over numbered at the top level too (same as on a header).
flat_both = _clean(format_todo({'checklist': True, 'numbered': True, 'items': ['X']}))
assert_(b'[ ] X' in flat_both and b'1. X' not in flat_both,
        'top-level checklist wins over numbered when both are set')
# The leading flag only styles the leading section; a later header still takes over.
lead_then_header = _clean(format_todo({'checklist': True, 'items': [
    'boxed lead task',
    {'text': 'PLAIN SECTION', 'header': True}, 'dashed task']}))
assert_(b'[ ] boxed lead task' in lead_then_header and b'- dashed task' in lead_then_header,
        'a header after leading-checklist tasks resets to its own (dash) style')
# 104. Backward compatibility: no top-level flag == the old dash behavior.
assert_(format_todo({'items': ['a', 'b']}) == format_todo({'checklist': False, 'numbered': False, 'items': ['a', 'b']}),
        'omitting the top-level flags is identical to setting them false')

print('\n' + ('ALL FORMATTER TESTS PASSED (v25 - public templates)' if failures == 0 else str(failures) + ' TEST(S) FAILED'))
exit(0 if failures == 0 else 1)
