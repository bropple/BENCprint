import openpyxl
import os
import csv as _csv
from excel_import import import_items_from_xlsx, _find_column, _to_float, looks_like_mouser_export, import_mouser_bom, read_meta_sheet, export_benco_receipt, export_mouser_bom
from excel_import import import_digikey_bom, looks_like_digikey_export, export_digikey_bom
from excel_import import import_benco_todo, export_benco_todo
import os as _os_path
REAL_MOUSER_FILE = _os_path.path.join(_os_path.path.dirname(__file__), '..', 'test-data', 'mouser_sample.xlsx')
REAL_DIGIKEY_FILE = _os_path.path.join(_os_path.path.dirname(__file__), '..', 'test-data', 'digikey_sample.csv')

failures = 0
def assert_(cond, msg):
    global failures
    if not cond:
        print('FAIL:', msg)
        failures += 1
    else:
        print('ok:', msg)

def make_xlsx(path, headers, data_rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(headers)
    for row in data_rows:
        ws.append(row)
    wb.save(path)

# 1. Clean, exact-match headers
make_xlsx('test1.xlsx', ['name', 'qty', 'price'], [
    ['Resistor 10k', 100, 0.02],
    ['Capacitor 1uF', 50, 0.08],
])
items, warnings = import_items_from_xlsx('test1.xlsx')
assert_(len(items) == 2, 'clean exact-header file imports both rows')
assert_(items[0] == {'name': 'Resistor 10k', 'qty': 100.0, 'price': 0.02}, 'first row imports with correct types and values')

# 2. Realistic Mouser-style headers (different naming, extra unrelated columns)
make_xlsx('test2.xlsx',
    ['Mouser #', 'Description', 'Order Qty.', 'Unit Price', 'Ext. Price'],
    [
        ['71-CRCW060310K0FKEA', '10K Ohm Resistor 1% 0603', 500, 0.015, 7.50],
        ['80-C0603C104K5R', '0.1uF Ceramic Capacitor 0603', 200, 0.032, 6.40],
    ]
)
items2, warnings2 = import_items_from_xlsx('test2.xlsx')
assert_(len(items2) == 2, 'realistic Mouser-style headers (Description/Order Qty./Unit Price) still import correctly')
assert_(items2[0]['name'] == '10K Ohm Resistor 1% 0603', 'fuzzy matching finds "Description" as the name column, not the part number column')
assert_(items2[0]['qty'] == 500.0, 'fuzzy matching finds "Order Qty." as the quantity column')
assert_(items2[0]['price'] == 0.015, 'fuzzy matching finds "Unit Price" specifically, not "Ext. Price"')

# 3. Price with a dollar sign and comma formatting (common in real exports)
make_xlsx('test3.xlsx', ['Item', 'Quantity', 'Cost'], [
    ['Widget', 10, '$1,234.56'],
])
items3, warnings3 = import_items_from_xlsx('test3.xlsx')
assert_(items3[0]['price'] == 1234.56, 'a price formatted as "$1,234.56" parses correctly to a real float')

# 4. Missing qty/price columns entirely - should default sensibly, not crash
make_xlsx('test4.xlsx', ['Part Name'], [['Just A Name'], ['Another Name']])
items4, warnings4 = import_items_from_xlsx('test4.xlsx')
assert_(len(items4) == 2, 'a spreadsheet with only a name column still imports, defaulting qty/price')
assert_(items4[0]['qty'] == 1.0 and items4[0]['price'] == 0.0, 'missing qty/price columns default to qty=1, price=0 rather than crashing')

# 5. Blank rows and rows missing a name are skipped with a warning, not silently corrupting the list
make_xlsx('test5.xlsx', ['name', 'qty', 'price'], [
    ['Real Item', 5, 1.0],
    [None, None, None],
    ['', 3, 2.0],
    ['Another Real Item', 2, 3.0],
])
items5, warnings5 = import_items_from_xlsx('test5.xlsx')
assert_(len(items5) == 2, 'blank rows and rows with no name are correctly skipped, keeping only the 2 real items')
assert_(len(warnings5) >= 1, 'skipped rows produce a warning the caller can show, rather than disappearing silently')

# 6. Completely unrecognizable headers raise a clear, actionable error
make_xlsx('test6.xlsx', ['Column A', 'Column B', 'Column C'], [['x', 'y', 'z']])
try:
    import_items_from_xlsx('test6.xlsx')
    assert_(False, 'unrecognizable headers should raise, not silently return garbage')
except ValueError as e:
    assert_('Column A' in str(e), 'the error message actually shows the headers it saw, so the user can fix their file')

# 7. Empty spreadsheet (headers only, no data) is handled gracefully
make_xlsx('test7.xlsx', ['name', 'qty', 'price'], [])
items7, warnings7 = import_items_from_xlsx('test7.xlsx')
assert_(len(items7) == 0 and len(warnings7) >= 1, 'a header-only spreadsheet returns zero items with an explanatory warning, not a crash')

# 8. Realistic JLC-style BOM headers
make_xlsx('test8.xlsx', ['Comment', 'Designator', 'Footprint', 'Qty', 'Price'], [
    ['10uF', 'C1,C2,C3', '0603', 3, 0.05],
])
items8, warnings8 = import_items_from_xlsx('test8.xlsx')
assert_(len(items8) == 1, 'JLC-style BOM headers (Comment/Designator/Footprint/Qty) still find a usable name+qty+price')
assert_(items8[0]['name'] == '10uF', 'JLC-style "Comment" column correctly matched as the item name')

for f in ['test1.xlsx','test2.xlsx','test3.xlsx','test4.xlsx','test5.xlsx','test6.xlsx','test7.xlsx','test8.xlsx']:
    os.remove(f)

# 9. REGRESSION: "Order Qty." with trailing punctuation matches correctly (the actual bug just found)
make_xlsx('test9.xlsx', ['Description', 'Order Qty.', 'Unit Price'], [['Thing', 25, 1.50]])
items9, _ = import_items_from_xlsx('test9.xlsx')
assert_(items9[0]['qty'] == 25.0, 'REGRESSION: "Order Qty." with trailing period now matches correctly')
os.remove('test9.xlsx')

# 10. qty=0 rows are skipped on import with a warning, not silently included
make_xlsx('test10.xlsx', ['name', 'qty', 'price'], [
    ['Good Item', 5, 1.0],
    ['Zero Item', 0, 2.0],
])
items10, warnings10 = import_items_from_xlsx('test10.xlsx')
assert_(len(items10) == 1, 'a qty=0 row is skipped on import, only the good row survives')
assert_(any('Zero Item' in w for w in warnings10), 'the skip is reported in the warnings, not silent')
os.remove('test10.xlsx')

# 11. Duplicate names within an imported file produce a warning, but items still import
make_xlsx('test11.xlsx', ['name', 'qty', 'price'], [
    ['Duplicated Part', 5, 1.0],
    ['Duplicated Part', 3, 1.0],
    ['Unique Part', 2, 2.0],
])
items11, warnings11 = import_items_from_xlsx('test11.xlsx')
assert_(len(items11) == 3, 'duplicate rows still both import (warning, not a hard block, at import time)')
assert_(any('Duplicated Part' in w for w in warnings11), 'a warning correctly flags the duplicate found in the imported file')
os.remove('test11.xlsx')

# 12. REAL FILE: the actual uploaded Mouser .xls is correctly detected as a Mouser export
assert_(looks_like_mouser_export(REAL_MOUSER_FILE) == True, 'the real uploaded Mouser .xls file is correctly auto-detected via its header fingerprint')

# 13. REAL FILE: a plain generic file is NOT falsely detected as a Mouser export
make_xlsx('generic.xlsx', ['name', 'qty', 'price'], [['Widget', 1, 5.0]])
assert_(looks_like_mouser_export('generic.xlsx') == False, 'a generic non-Mouser file is correctly NOT detected as a Mouser export')
os.remove('generic.xlsx')

# 14. REAL FILE: import_mouser_bom parses the actual uploaded file completely
items14, warnings14 = import_mouser_bom(REAL_MOUSER_FILE)
assert_(len(items14) > 0, 'the sample Mouser export produces imported items')
first = items14[0]
assert_(first['mfr_number'] == 'ADS1115IDGSR', 'first row MFR# parses correctly (ADS1115IDGSR)')
assert_(first['qty'] == 4.0, 'first real row quantity parses correctly')
assert_(abs(first['price'] - 2.28) < 0.001, 'first real row price parses correctly ($2.28)')
assert_(first['tariff'] == 0.0, 'first real row has no tariff, correctly defaults to 0.0 (blank cell in the real file)')

# 15. REAL FILE: a row WITH a real tariff value parses that tariff correctly
row2_item = [i for i in items14 if i['mfr_number'] == '43860-0001'][0]
assert_(abs(row2_item['tariff'] - 0.817) < 0.001, 'a real row with an actual tariff value parses it correctly ($0.817)')
assert_(row2_item['qty'] == 4.0, 'that same real row\'s quantity parses correctly')

# 16. The generic .xlsx importer ALSO works on a real .xls file now (format-agnostic path)
make_xlsx('legacy_test.xlsx', ['name', 'qty', 'price'], [['Test Item', 2, 3.5]])
items16, _ = import_items_from_xlsx('legacy_test.xlsx')
assert_(len(items16) == 1 and items16[0]['name'] == 'Test Item', 'generic importer still works correctly on .xlsx after the multi-format refactor')
os.remove('legacy_test.xlsx')

# 17. import_mouser_bom rejects a file that genuinely isn't a Mouser export, with a clear message
make_xlsx('not_mouser.xlsx', ['Column A', 'Column B'], [['x', 'y']])
try:
    import_mouser_bom('not_mouser.xlsx')
    assert_(False, 'a non-Mouser file should raise a clear error from import_mouser_bom')
except ValueError as e:
    assert_('Mouser' in str(e), 'the error clearly explains this does not look like a Mouser export')
os.remove('not_mouser.xlsx')

# 18. export_benco_receipt + reimport reproduces the exact same items
export_items = [{'name': 'Widget', 'qty': 3, 'price': 5.5}, {'name': 'Gadget', 'qty': 1, 'price': 12.0}]
export_benco_receipt('roundtrip_receipt.xlsx', export_items, title='TEST RECEIPT', note='A test note.')
reimported, warnings18 = import_items_from_xlsx('roundtrip_receipt.xlsx')
assert_(len(reimported) == 2, 'exported BENCO Receipt items reimport to the same count')
assert_(reimported[0] == {'name': 'Widget', 'qty': 3.0, 'price': 5.5}, 'first exported item round-trips exactly')
assert_(reimported[1] == {'name': 'Gadget', 'qty': 1.0, 'price': 12.0}, 'second exported item round-trips exactly')

# 19. Meta sheet (title/note) round-trips correctly for BENCO Receipt exports
meta19 = read_meta_sheet('roundtrip_receipt.xlsx')
assert_(meta19.get('title') == 'TEST RECEIPT', 'exported title round-trips correctly via the Meta sheet')
assert_(meta19.get('note') == 'A test note.', 'exported note round-trips correctly via the Meta sheet')
os.remove('roundtrip_receipt.xlsx')

# 20. A file with no Meta sheet (never exported by this tool) returns {} gracefully, not an error
make_xlsx('no_meta.xlsx', ['name', 'qty', 'price'], [['X', 1, 1.0]])
assert_(read_meta_sheet('no_meta.xlsx') == {}, 'a plain file with no Meta sheet returns an empty dict, not an error')
os.remove('no_meta.xlsx')

# 21. export_mouser_bom produces a file that is ALSO correctly auto-detected as a real Mouser export
export_mouser_items = [
    {'mfr_number': '5000', 'description': 'TEST POINT RED', 'qty': 3, 'price': 0.32, 'tariff': 0.048},
    {'mfr_number': '5001', 'description': 'TEST POINT BLACK', 'qty': 4, 'price': 0.26, 'tariff': 0.0},
]
export_mouser_bom('roundtrip_mouser.xlsx', export_mouser_items, title='TEST MOUSER ORDER', shipping=9.39)
assert_(looks_like_mouser_export('roundtrip_mouser.xlsx') == True, 'exported Mouser BOM file is correctly auto-detected as a real Mouser export on reimport')

# 22. export_mouser_bom + reimport reproduces the exact same items, including tariff
reimported_mouser, warnings22 = import_mouser_bom('roundtrip_mouser.xlsx')
assert_(len(reimported_mouser) == 2, 'exported Mouser BOM items reimport to the same count')
assert_(reimported_mouser[0]['mfr_number'] == '5000' and reimported_mouser[0]['description'] == 'TEST POINT RED', 'first exported Mouser item round-trips exactly (mfr + description)')
assert_(abs(reimported_mouser[0]['tariff'] - 0.048) < 0.0001, 'tariff value round-trips exactly, not lost or zeroed')
assert_(reimported_mouser[1]['tariff'] == 0.0, 'a zero-tariff item round-trips correctly as exactly 0, not corrupted')

# 23. Title and shipping round-trip correctly for Mouser BOM exports
meta23 = read_meta_sheet('roundtrip_mouser.xlsx')
assert_(meta23.get('title') == 'TEST MOUSER ORDER', 'exported Mouser title round-trips correctly')
assert_(abs(meta23.get('shipping', 0) - 9.39) < 0.001, 'exported shipping value round-trips correctly')
os.remove('roundtrip_mouser.xlsx')

# 24. FULL REAL-DATA ROUND TRIP: export the actual 44-item real order, reimport, confirm EXACT match
real_items_24, _ = import_mouser_bom(REAL_MOUSER_FILE)
real_shipping_24 = 180.76 - 159.63 - 11.74
export_mouser_bom('roundtrip_real.xlsx', real_items_24, title='MOUSER ORDER #280776629', shipping=real_shipping_24)
reimported_real, warnings24 = import_mouser_bom('roundtrip_real.xlsx')
assert_(len(reimported_real) == len(real_items_24) == 4, 'every item survives a full export+reimport round trip')
# Confirm every single item matches exactly, not just the count
all_match = all(
    a['mfr_number'] == b['mfr_number'] and a['description'] == b['description']
    and abs(a['qty'] - b['qty']) < 0.0001 and abs(a['price'] - b['price']) < 0.0001
    and abs(a['tariff'] - b['tariff']) < 0.0001
    for a, b in zip(real_items_24, reimported_real)
)
assert_(all_match, 'EVERY item matches exactly after a full export+reimport round trip - true lossless fidelity')
real_meta_24 = read_meta_sheet('roundtrip_real.xlsx')
assert_(abs(real_meta_24.get('shipping', 0) - real_shipping_24) < 0.001, 'real shipping value survives the full real-data round trip exactly')
os.remove('roundtrip_real.xlsx')

# 25. Carrier round-trips correctly through export + reimport
export_mouser_bom('roundtrip_carrier.xlsx', [{'mfr_number': '5000', 'description': 'x', 'qty': 1, 'price': 1.0, 'tariff': 0}],
                   title='TEST', shipping=9.39, carrier='FedEx')
meta25 = read_meta_sheet('roundtrip_carrier.xlsx')
assert_(meta25.get('carrier') == 'FedEx', 'carrier round-trips correctly via the Meta sheet')
assert_(abs(meta25.get('shipping', 0) - 9.39) < 0.001, 'shipping still round-trips correctly alongside carrier')
os.remove('roundtrip_carrier.xlsx')

# 26. A file with no carrier given doesn't create a bogus empty carrier entry
export_mouser_bom('roundtrip_no_carrier.xlsx', [{'mfr_number': '5000', 'qty': 1, 'price': 1.0}], title='TEST')
meta26 = read_meta_sheet('roundtrip_no_carrier.xlsx')
assert_('carrier' not in meta26, 'no carrier key exists in the Meta sheet when none was provided')
os.remove('roundtrip_no_carrier.xlsx')

# 27. Closing round-trips correctly through export + reimport, both formats
export_benco_receipt('roundtrip_closing.xlsx', [{'name': 'X', 'qty': 1, 'price': 1.0}], closing='have a nice day.')
meta27 = read_meta_sheet('roundtrip_closing.xlsx')
assert_(meta27.get('closing') == 'have a nice day.', 'closing round-trips correctly for BENCO Receipt export')
os.remove('roundtrip_closing.xlsx')

export_mouser_bom('roundtrip_closing_m.xlsx', [{'mfr_number': 'X', 'qty': 1, 'price': 1.0}], closing='shipped and done.')
meta27b = read_meta_sheet('roundtrip_closing_m.xlsx')
assert_(meta27b.get('closing') == 'shipped and done.', 'closing round-trips correctly for Mouser BOM export')
os.remove('roundtrip_closing_m.xlsx')

# 28. Manual sales tax round-trips through export + reimport, both formats
export_benco_receipt('roundtrip_tax.xlsx', [{'name': 'X', 'qty': 1, 'price': 1.0}], tax=0.83)
meta28 = read_meta_sheet('roundtrip_tax.xlsx')
assert_(abs(float(meta28.get('tax', 0)) - 0.83) < 0.001, 'sales tax round-trips correctly for BENCO Receipt export')
os.remove('roundtrip_tax.xlsx')

export_mouser_bom('roundtrip_tax_m.xlsx', [{'mfr_number': 'X', 'qty': 1, 'price': 1.0}], shipping=9.39, tax=2.15)
meta28b = read_meta_sheet('roundtrip_tax_m.xlsx')
assert_(abs(float(meta28b.get('tax', 0)) - 2.15) < 0.001, 'sales tax round-trips correctly for Mouser BOM export')
assert_(abs(float(meta28b.get('shipping', 0)) - 9.39) < 0.001, 'shipping still round-trips alongside the new tax field')
os.remove('roundtrip_tax_m.xlsx')

# 29. Mouser import falls back to "Estimated Tariff Price (USD)" when the
# finalized "Tariff: Price (USD)" column isn't present (a not-yet-settled order),
# instead of silently reading the tariff as 0. Confirmed against a real such
# export (order #281011273).
import openpyxl as _opx
_wb = _opx.Workbook(); _ws = _wb.active
_ws.append(['Mouser #:', 'Mfr. #:', 'Desc.:', 'Order Qty.', 'Price (USD)', 'Estimated Tariff Price (USD)'])
_ws.append(['', 'PART-1', 'A widget', 4, 11.00, 0.88])
_wb.save('roundtrip_est_tariff.xlsx')
est_items, _ = import_mouser_bom('roundtrip_est_tariff.xlsx')
assert_(len(est_items) == 1 and abs(est_items[0]['tariff'] - 0.88) < 1e-6,
        'import falls back to the Estimated Tariff column when the actual Tariff column is absent (0.88, not 0)')
os.remove('roundtrip_est_tariff.xlsx')

# 30. When BOTH tariff columns are present, the finalized "Tariff: Price (USD)"
# wins over the estimate (by header preference, regardless of column order).
_wb2 = _opx.Workbook(); _ws2 = _wb2.active
_ws2.append(['Mouser #:', 'Mfr. #:', 'Desc.:', 'Order Qty.', 'Price (USD)', 'Estimated Tariff Price (USD)', 'Tariff: Price (USD)'])
_ws2.append(['', 'PART-2', 'B widget', 1, 5.00, 0.99, 0.50])
_wb2.save('roundtrip_both_tariff.xlsx')
both_items, _ = import_mouser_bom('roundtrip_both_tariff.xlsx')
assert_(abs(both_items[0]['tariff'] - 0.50) < 1e-6, 'the finalized Tariff column takes precedence over the Estimated one when both are present')
os.remove('roundtrip_both_tariff.xlsx')

# 31. REAL DIGIKEY DATA: the actual DigiKey .csv export imports correctly - a
# CSV (not xls/xlsx), DigiKey column names, tariff 0 (pre-tariff), and the
# trailing "Subtotal" footer row skipped quietly (no spurious warning).
assert_(looks_like_digikey_export(REAL_DIGIKEY_FILE), 'the real DigiKey .csv is auto-detected as a DigiKey export')
assert_(not looks_like_mouser_export(REAL_DIGIKEY_FILE), 'the DigiKey file is NOT mistaken for a Mouser export')
dk_items, dk_warnings = import_digikey_bom(REAL_DIGIKEY_FILE)
assert_(len(dk_items) == 3, 'all 3 real DigiKey line items parse (the Subtotal footer row is skipped)')
assert_(dk_warnings == [], 'no spurious warning for the Subtotal footer row (warn_no_mfr=False)')
assert_(dk_items[0]['mfr_number'] == 'CL10B104KB8NNNC' and dk_items[0]['qty'] == 10 and abs(dk_items[0]['price'] - 0.10) < 1e-6,
        'first DigiKey row parses mfr/qty/unit-price correctly')
assert_(all(i['tariff'] == 0 for i in dk_items), 'DigiKey (pre-tariff export) imports tariff as 0')

# 32. DigiKey export round trip: re-fingerprints as DigiKey and restores Meta,
# and a manually-entered tariff survives (our export writes a tariff column).
export_digikey_bom('roundtrip_digikey.xlsx',
                   [{'mfr_number': 'PART-9', 'description': 'a part', 'qty': 3, 'price': 1.25, 'tariff': 0.07}],
                   title='DK TEST', shipping=4.99, carrier='UPS', tax=0.55)
assert_(looks_like_digikey_export('roundtrip_digikey.xlsx'), 'an exported DigiKey file still fingerprints as a DigiKey export on reimport')
dk_round, _ = import_digikey_bom('roundtrip_digikey.xlsx')
assert_(len(dk_round) == 1 and abs(dk_round[0]['tariff'] - 0.07) < 1e-6, 'a manually-entered DigiKey tariff survives the export/reimport round trip')
dk_meta = read_meta_sheet('roundtrip_digikey.xlsx')
assert_(dk_meta.get('title') == 'DK TEST' and abs(float(dk_meta.get('tax')) - 0.55) < 1e-6 and dk_meta.get('carrier') == 'UPS',
        'DigiKey Meta (title/tax/carrier) round-trips through export + reimport')
os.remove('roundtrip_digikey.xlsx')

# 33. BENCO To-Do: simple one-column round trip (export -> reimport), and a CSV
# with a task-ish header imports; a headerless CSV falls back to the first column.
export_benco_todo('roundtrip_todo.xlsx', ['Clear the floor', 'Feed the BENCbuddy', 'File everything'], title='CHORES')
todo_items, todo_warn = import_benco_todo('roundtrip_todo.xlsx')
assert_(todo_items == ['Clear the floor', 'Feed the BENCbuddy', 'File everything'], 'to-do tasks round-trip exactly through export + reimport')
assert_(todo_warn == [], 'a clean to-do round trip produces no warnings')
assert_(read_meta_sheet('roundtrip_todo.xlsx').get('title') == 'CHORES', 'to-do title round-trips via the Meta sheet')
os.remove('roundtrip_todo.xlsx')

# 33b. To-do with SECTION HEADERS round-trips (Task/Header/Numbered/Box/Checklist).
def _hdr(text, **flags):
    entry = {'text': text, 'header': True, 'numbered': False, 'checkbox': False, 'checklist': False}
    entry.update(flags)
    return entry

todo_mixed = ['Sweep', _hdr('BENCH', numbered=True), 'Reflow U3', _hdr('SHOP'), 'Coffee']
export_benco_todo('roundtrip_todo_hdr.xlsx', todo_mixed)
back_mixed, _ = import_benco_todo('roundtrip_todo_hdr.xlsx')
assert_(back_mixed == todo_mixed, 'to-do section headers + per-section numbering survive export + reimport exactly')
os.remove('roundtrip_todo_hdr.xlsx')

# 33b-ii. The checklist switches round-trip too: a boxed header, a checklist
# section, and a boxed+numbered one.
todo_checks = [
    _hdr('SHOP FLOOR', checkbox=True, checklist=True), 'sweep the bay',
    _hdr('PAPERWORK', checkbox=True, numbered=True), 'file the memo',
    _hdr('PLAIN'), 'no flags',
]
export_benco_todo('roundtrip_todo_chk.xlsx', todo_checks)
back_checks, _ = import_benco_todo('roundtrip_todo_chk.xlsx')
assert_(back_checks == todo_checks,
        'boxed headers and checklist sections survive export + reimport exactly')
os.remove('roundtrip_todo_chk.xlsx')

# 33b-iii. A file written BEFORE the Box/Checklist columns existed still reads
# correctly - the new flags simply come back False, not missing or truthy.
with open('todo_legacy.csv', 'w', newline='') as _f:
    _w = _csv.writer(_f)
    _w.writerow(['Task', 'Header', 'Numbered'])
    _w.writerow(['BENCH', 'yes', 'yes'])
    _w.writerow(['Reflow U3', '', ''])
legacy_back, _ = import_benco_todo('todo_legacy.csv')
assert_(legacy_back == [_hdr('BENCH', numbered=True), 'Reflow U3'],
        'a to-do file predating the Box/Checklist columns imports unchanged, new flags false')
os.remove('todo_legacy.csv')

# 33c. A plain headerless task CSV still imports as plain task strings (no dicts).
with open('todo_plain.csv', 'w', newline='') as _f:
    _w = _csv.writer(_f); _w.writerow(['Task']); _w.writerow(['Alpha']); _w.writerow(['Beta'])
plain_back, _ = import_benco_todo('todo_plain.csv')
assert_(plain_back == ['Alpha', 'Beta'], 'a task-only file (no Header column) imports as plain strings, unchanged')
os.remove('todo_plain.csv')

with open('todo_headered.csv', 'w', newline='') as _f:
    _w = _csv.writer(_f); _w.writerow(['To-Do']); _w.writerow(['Buy resistors']); _w.writerow(['Solder the board'])
assert_(import_benco_todo('todo_headered.csv')[0] == ['Buy resistors', 'Solder the board'], 'a CSV with a "To-Do" header imports via TODO_HEADERS')
os.remove('todo_headered.csv')

print('\n' + ('ALL EXCEL IMPORT TESTS PASSED (v15 - to-do checklists)' if failures == 0 else str(failures) + ' TEST(S) FAILED'))
exit(0 if failures == 0 else 1)
