"""Web UI for the receipt printer - a browser-based counterpart to the Tkinter
desktop app (gui/), served by the SAME Flask process that owns the serial port
so there is exactly one owner of /dev/ttyUSB0 (no second process fighting over
it, no CORS, no proxy hop). The desktop .exe still works unchanged; this is
purely additive.

This blueprint serves the page and two Excel helper endpoints. Printing itself
reuses the existing POST /print route in server.py - the frontend posts the same
JSON payload the desktop app builds, and formatter.py validates it either way.

Excel import/export reuses gui/excel_import.py verbatim (the same tested parser
the desktop uses, with all its real-world header/rounding gotchas), imported via
a path insert - the same cross-folder reach test_formatter.py already does. It's
a SOFT dependency: if gui/excel_import.py (or openpyxl/xlrd) isn't present next
to the deployed server, EXCEL_AVAILABLE stays False, the import/export endpoints
return 501, and the frontend hides those buttons. The core print path never
depends on it.
"""
import io
import os
import sys
import tempfile

from flask import Blueprint, jsonify, render_template, request, send_file

webui = Blueprint(
    'webui',
    __name__,
    template_folder='templates',
    static_folder='static',
    # NOT '/static': the Flask app already owns that path for its own default
    # static folder, which would shadow the blueprint's and 404 our assets. A
    # distinct path avoids the collision; index.html references it via url_for,
    # so the generated URLs track this automatically.
    static_url_path='/webui-assets',
)

# Soft-import the desktop's Excel parser/exporter (gui/excel_import.py). The
# gui/ folder sits at a DIFFERENT depth depending on layout, so search the
# plausible spots and pick whichever actually contains excel_import.py rather
# than hard-coding one depth:
#   - repo checkout:   server/webui/       -> ../../gui
#   - Pi deployment:   benco-printer/webui/ -> ../gui   (server.py is flattened
#                      to the app root, so gui/ is only one level up, NOT two)
#   - fallback:        excel_import.py sitting directly beside server.py -> ..
# Hard-coding ../../gui silently broke Excel on the Pi (it resolved to ~/gui),
# which just hid the Import/Export buttons with no error. EXCEL_IMPORT_ERROR
# records the reason when it can't load, and it's logged to stderr (the journal).
EXCEL_AVAILABLE = False
EXCEL_IMPORT_ERROR = None
try:
    _here = os.path.dirname(os.path.abspath(__file__))
    _candidates = [
        os.path.abspath(os.path.join(_here, '..', 'gui')),        # flattened deploy
        os.path.abspath(os.path.join(_here, '..', '..', 'gui')),  # repo layout
        os.path.abspath(os.path.join(_here, '..')),               # beside server.py
    ]
    _gui_dir = next((c for c in _candidates
                     if os.path.exists(os.path.join(c, 'excel_import.py'))), None)
    if _gui_dir is None:
        raise ImportError('excel_import.py not found in any of: ' + ', '.join(_candidates))
    if _gui_dir not in sys.path:
        sys.path.insert(0, _gui_dir)
    from excel_import import (  # noqa: E402
        import_items_from_xlsx,
        import_mouser_bom,
        looks_like_mouser_export,
        import_digikey_bom,
        looks_like_digikey_export,
        import_benco_todo,
        read_meta_sheet,
        export_benco_receipt,
        export_mouser_bom,
        export_digikey_bom,
        export_benco_todo,
    )
    EXCEL_AVAILABLE = True
except Exception as _e:  # gui/ absent, wrong layout, or openpyxl/xlrd missing
    EXCEL_IMPORT_ERROR = repr(_e)
    print('[webui] Excel import/export disabled:', EXCEL_IMPORT_ERROR, file=sys.stderr)


@webui.route('/')
def index():
    """The format dropdown is rendered SERVER-SIDE from the installed formats,
    not hardcoded in the template and not filled in by JavaScript afterwards:
    the list is already known at render time, so the page arrives complete
    rather than briefly showing an empty picker. app.js then fetches
    /formats for each format's field list, which is what it builds panels from."""
    try:
        import formats_engine
        formats = formats_engine.manifests()
    except Exception:  # pragma: no cover - engine import is the server's own
        formats = []
    return render_template('index.html', excel_available=EXCEL_AVAILABLE, formats=formats)


def _jsonable_meta(meta):
    """read_meta_sheet returns whatever the cells held (str/int/float from
    openpyxl or xlrd). Those are already JSON-safe, but coerce defensively so a
    stray type can't 500 the whole import."""
    out = {}
    for key, value in (meta or {}).items():
        if value is None:
            continue
        if isinstance(value, (str, int, float, bool)):
            out[str(key)] = value
        else:
            out[str(key)] = str(value)
    return out


@webui.route('/upload', methods=['POST'])
def upload():
    """Parse an uploaded spreadsheet into item + meta JSON. `mode` selects the
    parser: 'mouser' uses the exact-column Mouser parser (and, unless
    force=true, first fingerprint-checks the file exactly like the desktop's
    'doesn't look like a Mouser export' confirm dialog); anything else uses the
    fuzzy receipt importer."""
    if not EXCEL_AVAILABLE:
        return jsonify({'error': 'Excel support is not installed on this server'}), 501

    f = request.files.get('file')
    if f is None or not f.filename:
        return jsonify({'error': 'no file uploaded'}), 400

    # 'benco' is the legacy name for the 'receipt' mode; still accepted so an
    # older template (or client) declaring it keeps working.
    mode = request.form.get('mode', 'receipt')
    if mode == 'benco':
        mode = 'receipt'
    force = request.form.get('force') == 'true'

    # Preserve the real extension so excel_import dispatches to xlrd (.xls) vs
    # openpyxl (.xlsx) correctly - Mouser's own export is legacy .xls.
    suffix = os.path.splitext(f.filename)[1] or '.xlsx'
    fd, tmp_path = tempfile.mkstemp(suffix=suffix)
    os.close(fd)
    try:
        f.save(tmp_path)
        meta = read_meta_sheet(tmp_path)
        if mode == 'mouser':
            if not force and not looks_like_mouser_export(tmp_path):
                # Mirror the desktop's askyesno: let the browser confirm, then
                # re-post with force=true.
                return jsonify({'needs_confirm': True}), 409
            items, warnings = import_mouser_bom(tmp_path)
        elif mode == 'digikey':
            if not force and not looks_like_digikey_export(tmp_path):
                return jsonify({'needs_confirm': True}), 409
            items, warnings = import_digikey_bom(tmp_path)
        elif mode == 'todo':
            items, warnings = import_benco_todo(tmp_path)
        else:
            items, warnings = import_items_from_xlsx(tmp_path)
    except Exception as e:
        return jsonify({'error': str(e)}), 400
    finally:
        try:
            os.remove(tmp_path)
        except OSError:
            pass

    return jsonify({'items': items, 'meta': _jsonable_meta(meta), 'warnings': warnings})


def _clean_number(value, default=0.0):
    try:
        return float(value) if value not in (None, '') else default
    except (TypeError, ValueError):
        return default


@webui.route('/export', methods=['POST'])
def export():
    """Write the current items + meta to a real .xlsx and stream it back as a
    download, reusing the same export functions the desktop app uses (so a
    web-exported file re-imports identically, here or in the .exe)."""
    if not EXCEL_AVAILABLE:
        return jsonify({'error': 'Excel support is not installed on this server'}), 501

    body = request.get_json(silent=True) or {}
    mode = body.get('mode', 'receipt')
    if mode == 'benco':
        mode = 'receipt'   # legacy alias, see /upload
    raw_items = body.get('items', [])

    fd, tmp_path = tempfile.mkstemp(suffix='.xlsx')
    os.close(fd)
    try:
        if mode in ('mouser', 'digikey'):
            # Mouser and DigiKey BOMs export identically (same item schema);
            # only the writer (and thus the column headers / download name) differ.
            items = [{
                'mfr_number': str(it.get('mfr_number', '')),
                'description': str(it.get('description', '')),
                'qty': _clean_number(it.get('qty'), 0),
                'price': _clean_number(it.get('price'), 0),
                'tariff': _clean_number(it.get('tariff'), 0),
            } for it in raw_items]
            shipping_raw = body.get('shipping')
            tax_raw = body.get('tax')
            export_fn = export_digikey_bom if mode == 'digikey' else export_mouser_bom
            export_fn(
                tmp_path, items,
                title=body.get('title'),
                shipping=_clean_number(shipping_raw, None) if shipping_raw not in (None, '') else None,
                carrier=body.get('carrier'),
                closing=body.get('closing'),
                tax=_clean_number(tax_raw, None) if tax_raw not in (None, '') else None,
            )
            download_name = mode + '_bom.xlsx'
        elif mode == 'todo':
            # items are task strings and/or header dicts ({text, header, numbered})
            export_benco_todo(tmp_path, raw_items,
                              title=body.get('title'), closing=body.get('closing'))
            download_name = 'todo.xlsx'
        else:
            items = [{
                'name': str(it.get('name', '')),
                'qty': _clean_number(it.get('qty'), 0),
                'price': _clean_number(it.get('price'), 0),
            } for it in raw_items]
            tax_raw = body.get('tax')
            export_benco_receipt(
                tmp_path, items,
                title=body.get('title'),
                note=body.get('note'),
                closing=body.get('closing'),
                tax=_clean_number(tax_raw, None) if tax_raw not in (None, '') else None,
            )
            download_name = 'receipt.xlsx'

        with open(tmp_path, 'rb') as fh:
            content = fh.read()
    except Exception as e:
        return jsonify({'error': str(e)}), 400
    finally:
        try:
            os.remove(tmp_path)
        except OSError:
            pass

    return send_file(
        io.BytesIO(content),
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        as_attachment=True,
        download_name=download_name,
    )
