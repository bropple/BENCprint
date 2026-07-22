"""Reads an item list out of a spreadsheet file (.xlsx, legacy .xls, or .csv)
for the benco_receipt format. Deliberately tolerant of real-world header naming
(Mouser/JLC/DigiKey-style exports don't use "name"/"qty"/"price" verbatim)
via fuzzy header matching, rather than requiring an exact, pre-formatted
template. Also includes distributor-order-specific parsers (import_mouser_bom /
import_digikey_bom) for when the file is recognizably a real order export."""
import csv
import openpyxl
import xlrd

NAME_HEADERS = {'name', 'item', 'item name', 'description', 'desc', 'part', 'part number', 'part name', 'mfr part #', 'comment'}
QTY_HEADERS = {'qty', 'quantity', 'order qty', 'order quantity', 'count'}
PRICE_HEADERS = {'price', 'unit price', 'price per unit', 'price/unit', 'unit cost', 'cost'}
TODO_HEADERS = {'task', 'tasks', 'todo', 'to-do', 'to do', 'to-do item', 'to do item', 'item', 'items', 'description', 'desc'}

# Real, exact header names confirmed from actual distributor "Order Details"
# exports - used to auto-detect these specific file types rather than guess.
MOUSER_FINGERPRINT_HEADERS = {'mouser #', 'mfr. #'}
DIGIKEY_FINGERPRINT_HEADERS = {'digikey part #', 'manufacturer part number'}


def _read_rows(path, sheet_name=None):
    """Returns a list of rows (each a tuple of cell values) from an .xlsx, a
    legacy binary .xls, or a .csv file, dispatching on the file extension.
    DigiKey's order export is .csv (Mouser's is .xls) - hence CSV support."""
    lower = str(path).lower()
    if lower.endswith('.csv'):
        # utf-8-sig transparently strips a leading BOM if the export has one.
        with open(path, newline='', encoding='utf-8-sig') as f:
            return [tuple(row) for row in csv.reader(f)]
    if lower.endswith('.xls') and not lower.endswith('.xlsx'):
        wb = xlrd.open_workbook(path)
        ws = wb.sheet_by_name(sheet_name) if sheet_name else wb.sheet_by_index(0)
        return [tuple(ws.row_values(r)) for r in range(ws.nrows)]
    else:
        wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
        ws = wb[sheet_name] if sheet_name else wb.active
        rows = list(ws.iter_rows(values_only=True))
        wb.close()
        return rows


def _normalize(header):
    if header is None:
        return ''
    s = str(header).strip().lower()
    return s.rstrip('.:')


def _find_column(headers, candidates):
    """Returns the column index of the first header matching any candidate
    name, or None if nothing matches."""
    for idx, h in enumerate(headers):
        if _normalize(h) in candidates:
            return idx
    return None


def _to_float(value, default=None):
    if value is None or value == '':
        return default
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip().replace('$', '').replace(',', '')
    if s == '':
        return default
    try:
        return float(s)
    except ValueError:
        return default


def looks_like_mouser_export(path, sheet_name=None):
    """Checks for the real Mouser order-export header fingerprint, so the
    GUI (or a caller) can auto-suggest the Mouser-specific import path
    rather than the generic one."""
    try:
        rows = _read_rows(path, sheet_name)
    except Exception:
        return False
    if not rows:
        return False
    headers = {_normalize(h) for h in rows[0]}
    return MOUSER_FINGERPRINT_HEADERS.issubset(headers)


def import_mouser_bom(path, sheet_name=None):
    """Parses a real Mouser order-export file using its exact known column
    names (not fuzzy matching, since this is a specific, recognized format):
    Mfr. #: / Desc.: / Order Qty. / Price (USD) / Tariff: Price (USD).
    Returns (items, warnings) where items are {mfr_number, description,
    qty, price, tariff} dicts, ready for format_mouser_bom."""
    rows = _read_rows(path, sheet_name)
    if not rows:
        raise ValueError('the spreadsheet appears to be empty')

    headers = [_normalize(h) for h in rows[0]]
    try:
        mfr_col = headers.index('mfr. #')
        desc_col = headers.index('desc')
        qty_col = headers.index('order qty')
        price_col = headers.index('price (usd)')
    except ValueError:
        raise ValueError(
            'this does not look like a Mouser order export - expected columns '
            'like "Mfr. #:", "Desc.:", "Order Qty.", "Price (USD)". Saw: '
            + ', '.join(str(h) for h in rows[0] if h)
        )
    # Mouser exports carry the tariff under one of two column names depending on
    # order status: the finalized "Tariff: Price (USD)" or, before it's settled,
    # "Estimated Tariff Price (USD)". Prefer the actual one; fall back to the
    # estimate so a not-yet-finalized order still imports its per-unit tariff
    # instead of silently coming through as 0.
    TARIFF_HEADERS = ('tariff: price (usd)', 'estimated tariff price (usd)')
    tariff_col = next((headers.index(h) for h in TARIFF_HEADERS if h in headers), None)

    return _extract_bom_items(rows, mfr_col, desc_col, qty_col, price_col, tariff_col, warn_no_mfr=True)


def _extract_bom_items(rows, mfr_col, desc_col, qty_col, price_col, tariff_col, warn_no_mfr):
    """Shared data-row -> item extraction for the distributor BOM parsers
    (Mouser / DigiKey), given the already-resolved column indices. Builds
    {mfr_number, description, qty, price, tariff} dicts, skips blank rows and
    rows with no MFR#, drops qty<=0 rows, and collects human-readable warnings
    for skipped/duplicate rows. `warn_no_mfr` controls whether a no-MFR# row
    warns (Mouser) or is skipped silently (DigiKey - its export ends with a
    'Subtotal' footer row that legitimately has no part number)."""
    items = []
    warnings = []
    for row_num, row in enumerate(rows[1:], start=2):
        if all(c in (None, '') for c in row):
            continue

        mfr = row[mfr_col] if mfr_col < len(row) else None
        if not mfr or not str(mfr).strip():
            if warn_no_mfr:
                warnings.append(f'row {row_num}: skipped, no MFR#')
            continue

        qty = _to_float(row[qty_col], default=1.0) if qty_col < len(row) else 1.0
        price = _to_float(row[price_col], default=0.0) if price_col < len(row) else 0.0
        tariff = _to_float(row[tariff_col], default=0.0) if tariff_col is not None and tariff_col < len(row) else 0.0
        desc = str(row[desc_col]).strip() if desc_col < len(row) and row[desc_col] else ''

        if qty <= 0:
            warnings.append(f'row {row_num}: skipped "{mfr}" - invalid quantity ({qty})')
            continue

        items.append({'mfr_number': str(mfr).strip(), 'description': desc, 'qty': qty, 'price': price, 'tariff': tariff})

    if not items:
        warnings.append('no usable rows found - check that MFR#/quantity/price columns have values')

    seen = set()
    dup_mfrs = []
    for it in items:
        key = it['mfr_number'].lower()
        if key in seen and it['mfr_number'] not in dup_mfrs:
            dup_mfrs.append(it['mfr_number'])
        seen.add(key)
    if dup_mfrs:
        warnings.append(
            'duplicate MFR#(s) found in the file: ' + ', '.join(f'"{d}"' for d in dup_mfrs)
            + ' - the receipt will refuse to print until these are combined'
        )

    return items, warnings


def looks_like_digikey_export(path, sheet_name=None):
    """Checks for the real DigiKey order-export header fingerprint (`DigiKey
    Part #` + `Manufacturer Part Number`), so the GUI can auto-suggest the
    DigiKey-specific import path rather than the generic one."""
    try:
        rows = _read_rows(path, sheet_name)
    except Exception:
        return False
    if not rows:
        return False
    headers = {_normalize(h) for h in rows[0]}
    return DIGIKEY_FINGERPRINT_HEADERS.issubset(headers)


def import_digikey_bom(path, sheet_name=None):
    """Parses a real DigiKey order-export (a .csv) using its exact known column
    names: Manufacturer Part Number / Description / Quantity / Unit Price.
    Returns (items, warnings) with the SAME {mfr_number, description, qty, price,
    tariff} shape as import_mouser_bom, ready for format_digikey_bom. DigiKey's
    export predates tariffs, so there's no tariff column yet - tariff comes
    through as 0. If DigiKey later adds a tariff column, add its normalized
    header name to TARIFF_HEADERS below."""
    rows = _read_rows(path, sheet_name)
    if not rows:
        raise ValueError('the file appears to be empty')

    headers = [_normalize(h) for h in rows[0]]
    try:
        mfr_col = headers.index('manufacturer part number')
        desc_col = headers.index('description')
        qty_col = headers.index('quantity')
        price_col = headers.index('unit price')
    except ValueError:
        raise ValueError(
            'this does not look like a DigiKey order export - expected columns '
            'like "Manufacturer Part Number", "Description", "Quantity", "Unit Price". Saw: '
            + ', '.join(str(h) for h in rows[0] if h)
        )
    # A real DigiKey CSV has no tariff column (pre-tariff) -> tariff comes
    # through as 0. Our OWN round-trip export (export_digikey_bom) does write a
    # "Tariff: Price (USD)" column, though, so a manually-entered tariff survives
    # export+reimport. Recognize that header (and Mouser's estimated variant, in
    # case DigiKey copies the naming) so both cases work.
    TARIFF_HEADERS = ('tariff: price (usd)', 'estimated tariff price (usd)')
    tariff_col = next((headers.index(h) for h in TARIFF_HEADERS if h in headers), None)

    # warn_no_mfr=False: DigiKey's export ends with a "Subtotal" footer row that
    # has no part number - skip it quietly rather than warning on every import.
    return _extract_bom_items(rows, mfr_col, desc_col, qty_col, price_col, tariff_col, warn_no_mfr=False)


def _truthy_cell(value):
    return str(value).strip().lower() in ('yes', 'y', 'true', '1', 'x')


def import_benco_todo(path, sheet_name=None):
    """Reads a to-do list: a task-text column (matched via TODO_HEADERS, else the
    first column), plus optional 'Header', 'Numbered', 'Box' and 'Checklist'
    columns that mark section headers and their style. The header row is
    skipped. Returns (items, warnings) where items is a list of task strings and
    header dicts ({text, header, numbered, checkbox, checklist}), ready for the
    benco_todo format. Blank cells skipped. A file predating the Box/Checklist
    columns still reads exactly as it always did - they simply come back False."""
    rows = _read_rows(path, sheet_name)
    if not rows:
        raise ValueError('the file appears to be empty')

    headers = rows[0]
    col = _find_column(headers, TODO_HEADERS)
    if col is None:
        col = 0  # no recognizable header - assume the first column is the task list
    header_col = _find_column(headers, {'header', 'section', 'section header'})
    numbered_col = _find_column(headers, {'numbered', 'number', 'numbers', 'numbered section'})
    checkbox_col = _find_column(headers, {'box', 'checkbox', 'check box', 'header box'})
    checklist_col = _find_column(headers, {'checklist', 'check list', 'checkboxes', 'boxes'})

    def _cell(row, c):
        return row[c] if (c is not None and c < len(row)) else None

    items = []
    for row in rows[1:]:
        if col >= len(row):
            continue
        val = row[col]
        if val is None or str(val).strip() == '':
            continue
        text = str(val).strip()
        if _truthy_cell(_cell(row, header_col)):
            checklist = _truthy_cell(_cell(row, checklist_col))
            items.append({
                'text': text, 'header': True,
                # numbered and checklist are one setting spelled two ways (the
                # section's task bullet), so a file with both only keeps one.
                'numbered': _truthy_cell(_cell(row, numbered_col)) and not checklist,
                'checkbox': _truthy_cell(_cell(row, checkbox_col)),
                'checklist': checklist,
            })
        else:
            items.append(text)

    warnings = []
    if not items:
        warnings.append('no tasks found - the file needs a column of to-do text')
    return items, warnings


def import_items_from_xlsx(path, sheet_name=None):
    """Returns (items, warnings). items is a list of {name, qty, price} dicts,
    ready to hand straight to the benco_receipt formatter. warnings is a list
    of human-readable strings about any rows that got skipped, so the caller
    can show the user what didn't import rather than silently dropping data.
    Works with both .xlsx and legacy .xls files."""
    rows = _read_rows(path, sheet_name)

    if not rows:
        raise ValueError('the spreadsheet appears to be empty')

    headers = rows[0]
    name_col = _find_column(headers, NAME_HEADERS)
    qty_col = _find_column(headers, QTY_HEADERS)
    price_col = _find_column(headers, PRICE_HEADERS)

    if name_col is None:
        raise ValueError(
            'could not find a name/description column - saw headers: '
            + ', '.join(str(h) for h in headers if h)
        )

    items = []
    warnings = []
    for row_num, row in enumerate(rows[1:], start=2):
        if all(c in (None, '') for c in row):
            continue

        name = row[name_col] if name_col < len(row) else None
        if not name or not str(name).strip():
            warnings.append(f'row {row_num}: skipped, no item name')
            continue

        qty = _to_float(row[qty_col], default=1.0) if qty_col is not None and qty_col < len(row) else 1.0
        price = _to_float(row[price_col], default=0.0) if price_col is not None and price_col < len(row) else 0.0

        if qty <= 0:
            warnings.append(f'row {row_num}: skipped "{name}" - invalid quantity ({qty})')
            continue

        items.append({'name': str(name).strip(), 'qty': qty, 'price': price})

    if not items:
        warnings.append('no usable rows found - check that quantity/price columns have numeric values')

    seen = set()
    dup_names = []
    for it in items:
        key = it['name'].lower()
        if key in seen and it['name'] not in dup_names:
            dup_names.append(it['name'])
        seen.add(key)
    if dup_names:
        warnings.append(
            'duplicate item name(s) found in the file: ' + ', '.join(f'"{d}"' for d in dup_names)
            + ' - the receipt will refuse to print until these are combined or renamed'
        )

    return items, warnings


def read_meta_sheet(path, sheet_name='Meta'):
    """Reads an optional key-value metadata sheet (title, shipping, note,
    etc.) from a previously round-trip-exported file. Returns {} if no
    such sheet exists - so a file that was never exported by this tool
    still imports exactly as before, with nothing extra to populate."""
    try:
        lower = str(path).lower()
        if lower.endswith('.csv'):
            return {}  # a flat CSV has no sheets, let alone a Meta one
        if lower.endswith('.xls') and not lower.endswith('.xlsx'):
            wb = xlrd.open_workbook(path)
            if sheet_name not in wb.sheet_names():
                return {}
            ws = wb.sheet_by_name(sheet_name)
            rows = [tuple(ws.row_values(r)) for r in range(ws.nrows)]
        else:
            # try/finally so the read_only workbook's file handle is ALWAYS
            # released - the early "no Meta sheet" return used to leak it, which
            # on Windows left the file locked and broke a later os.remove.
            wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
            try:
                if sheet_name not in wb.sheetnames:
                    return {}
                ws = wb[sheet_name]
                rows = list(ws.iter_rows(values_only=True))
            finally:
                wb.close()
    except Exception:
        return {}

    meta = {}
    for row in rows:
        if len(row) >= 2 and row[0] not in (None, ''):
            meta[str(row[0]).strip().lower()] = row[1]
    return meta


def export_benco_receipt(path, items, title=None, note=None, closing=None, tax=None):
    """Writes items (+ optional title/note/closing/tax) to a real .xlsx file,
    using the plain 'name'/'qty'/'price' headers the fuzzy importer
    already matches directly - so re-importing this exact file
    reproduces the original state exactly, no special-casing needed on
    the import side."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'Items'
    ws.append(['name', 'qty', 'price'])
    for item in items:
        ws.append([item.get('name', ''), item.get('qty', 1), item.get('price', 0)])

    if title or note or closing or tax:
        meta_ws = wb.create_sheet('Meta')
        if title:
            meta_ws.append(['title', title])
        if note:
            meta_ws.append(['note', note])
        if closing:
            meta_ws.append(['closing', closing])
        if tax:
            meta_ws.append(['tax', tax])

    wb.save(path)


def export_mouser_bom(path, items, title=None, shipping=None, carrier=None, closing=None, tax=None):
    """Writes items (+ optional title/shipping/carrier/closing) to a real
    .xlsx file, using the EXACT real Mouser column headers - so the
    exported file is ALSO correctly auto-detected as a genuine Mouser
    export on re-import, reusing import_mouser_bom's existing logic
    unchanged. 'Mouser #:' is included as an empty placeholder column
    purely so the fingerprint check (which requires it alongside
    'Mfr. #:') still passes cleanly on our own round-trip file."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'Items'
    ws.append(['Mouser #:', 'Mfr. #:', 'Desc.:', 'Order Qty.', 'Price (USD)', 'Tariff: Price (USD)'])
    for item in items:
        ws.append([
            '',
            item.get('mfr_number', ''),
            item.get('description', ''),
            item.get('qty', 1),
            item.get('price', 0),
            item.get('tariff', 0),
        ])

    if title or shipping or carrier or closing or tax:
        meta_ws = wb.create_sheet('Meta')
        if title:
            meta_ws.append(['title', title])
        if shipping:
            meta_ws.append(['shipping', shipping])
        if carrier:
            meta_ws.append(['carrier', carrier])
        if closing:
            meta_ws.append(['closing', closing])
        if tax:
            meta_ws.append(['tax', tax])

    wb.save(path)


def export_digikey_bom(path, items, title=None, shipping=None, carrier=None, closing=None, tax=None):
    """Writes items (+ optional meta) to a real .xlsx using the real DigiKey
    column headers, so the exported file re-fingerprints as a DigiKey export and
    reimports via import_digikey_bom. 'DigiKey Part #' is an empty placeholder
    column purely so the fingerprint check (which requires it alongside
    'Manufacturer Part Number') passes on our own round-trip file. Unlike a real
    DigiKey CSV, this also writes a 'Tariff: Price (USD)' column so a manually
    entered tariff survives the round trip (import_digikey_bom reads it)."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'Items'
    ws.append(['DigiKey Part #', 'Manufacturer Part Number', 'Description', 'Quantity', 'Unit Price', 'Tariff: Price (USD)'])
    for item in items:
        ws.append([
            '',
            item.get('mfr_number', ''),
            item.get('description', ''),
            item.get('qty', 1),
            item.get('price', 0),
            item.get('tariff', 0),
        ])

    if title or shipping or carrier or closing or tax:
        meta_ws = wb.create_sheet('Meta')
        if title:
            meta_ws.append(['title', title])
        if shipping:
            meta_ws.append(['shipping', shipping])
        if carrier:
            meta_ws.append(['carrier', carrier])
        if closing:
            meta_ws.append(['closing', closing])
        if tax:
            meta_ws.append(['tax', tax])

    wb.save(path)


def export_benco_todo(path, items, title=None, closing=None):
    """Writes a to-do list with Task / Header / Numbered / Box / Checklist
    columns (re-read by import_benco_todo), plus optional title/closing on a
    Meta sheet. `items` is a list of task strings and/or header dicts
    ({text, header, numbered, checkbox, checklist}). Every flag column is blank
    for plain tasks, so a file with only tasks reads back identically whether or
    not those columns are present."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'To-Do'
    ws.append(['Task', 'Header', 'Numbered', 'Box', 'Checklist'])
    yes = lambda flag: 'yes' if flag else ''
    for item in items:
        if isinstance(item, dict):
            text = str(item.get('text', ''))
            if item.get('header'):
                ws.append([text, 'yes', yes(item.get('numbered')),
                           yes(item.get('checkbox')), yes(item.get('checklist'))])
            else:
                ws.append([text, '', '', '', ''])
        else:
            ws.append([str(item), '', '', '', ''])

    if title or closing:
        meta_ws = wb.create_sheet('Meta')
        if title:
            meta_ws.append(['title', title])
        if closing:
            meta_ws.append(['closing', closing])

    wb.save(path)
