"""Web UI route tests. Mocks the serial hardware boundary (same approach as
test_server.py), then drives the real Flask app + blueprint through its test
client - including a real Excel import/export round trip against the genuine
Mouser fixture, exactly like the rest of the suite prefers real data over
synthetic. Run from inside server/:  python3 webui/test_webui.py
"""
import os
import sys
import unittest.mock as mock

# server.py imports `serial`; fake it so no real device is opened.
_fake = mock.MagicMock()
_fake.Serial.return_value = mock.MagicMock(is_open=True)
sys.modules['serial'] = _fake

# Run as if from server/ (server.py does `from formatter import ...` /
# `from webui import ...`, and the blueprint reaches ../../gui for excel_import).
_SERVER_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _SERVER_DIR)
os.chdir(_SERVER_DIR)

import server
import webui as webui_mod
from webui import EXCEL_AVAILABLE

# Synthetic fixture with the REAL Mouser column names; the genuine order
# export lives in the private template repo.
REAL_MOUSER = os.path.join(_SERVER_DIR, '..', 'test-data', 'mouser_sample.xlsx')

failures = 0
def assert_(cond, msg):
    global failures
    if not cond:
        print('FAIL:', msg)
        failures += 1
    else:
        print('ok:', msg)

client = server.app.test_client()

# 1. The page renders and carries the same identity as the desktop app.
resp = client.get('/')
body = resp.get_data(as_text=True)
assert_(resp.status_code == 200, 'GET / serves the web UI page')
assert_('BENCO RECEIPT PRINTER ENDPOINT' in body, 'page shows the same header as the desktop app')
assert_('unauthorized, functional, filed regardless' in body, 'page shows the same subtitle as the desktop app')
for label in ['Plain', 'Receipt', 'To-Do List', 'Mouser BOM', 'DigiKey BOM']:
    assert_(label in body, f'format option "{label}" is offered, matching the desktop dropdown')

# 1b. The remembered-default ("tagline") controls are on the page: a ★ button
# beside each closing line, and app.js carries the prefs logic that backs them.
for star_id in ('benco-closing-star', 'mouser-closing-star', 'digikey-closing-star', 'todo-closing-star'):
    assert_(f'id="{star_id}"' in body, f'the {star_id} "remember default" button is on the page')
assert_('id="todo-closing"' in body, 'the to-do panel now has its own closing-line field')

# 2. Static assets are served (under the blueprint's own path, not the app's /static).
css = client.get('/webui-assets/style.css')
js = client.get('/webui-assets/app.js')
assert_('rememberDefault' in js.get_data(as_text=True) and 'localStorage' in js.get_data(as_text=True),
        'app.js carries the remembered-default logic (localStorage-backed)')
assert_(css.status_code == 200 and '#78b946' in css.get_data(as_text=True), 'style.css is served from the blueprint asset path (with the desktop accent color)')
assert_(js.status_code == 200 and 'buildPayload' in js.get_data(as_text=True), 'app.js is served from the blueprint asset path')

# The R. Triy favicon (copied from gui/) is linked and actually served.
assert_('rel="icon"' in body, 'the page links a favicon')
fav = client.get('/webui-assets/favicon.ico')
assert_(fav.status_code == 200, 'the R. Triy favicon.ico is served (copied from gui/ into webui assets)')

# 3. Printing still flows through the existing /print route from the browser payload.
mock_ser = _fake.Serial.return_value
mock_ser.reset_mock()
resp = client.post('/print', json={'type': 'plain', 'text': 'from the web ui'})
assert_(resp.status_code == 200, 'a print posted the way the web UI posts it succeeds')
assert_(mock_ser.write.called, 'the web-originated print actually reaches the serial write')

# The Excel soft-import must resolve gui/excel_import.py regardless of layout
# (repo vs the flattened Pi deployment). A path regression would hide the
# Import/Export buttons with no error, so assert it loaded here rather than
# letting the Excel tests silently skip.
assert_(EXCEL_AVAILABLE, 'Excel support resolves (gui/excel_import.py found + openpyxl/xlrd present) - reason if not: ' + str(webui_mod.EXCEL_IMPORT_ERROR))

if not EXCEL_AVAILABLE:
    print('\n(SKIPPED Excel tests - openpyxl/xlrd or gui/excel_import.py not importable here)')
else:
    # 4. Import the genuine Mouser .xls through the real /upload endpoint.
    with open(REAL_MOUSER, 'rb') as f:
        resp = client.post('/upload', data={'mode': 'mouser', 'file': (f, 'mouser_sample.xlsx')},
                           content_type='multipart/form-data')
    data = resp.get_json()
    assert_(resp.status_code == 200, 'uploading a Mouser-shaped export returns 200')
    assert_(len(data['items']) == 4, 'every row of the sample export parses through the web upload (got ' + str(len(data.get('items', []))) + ')')
    assert_(set(data['items'][0]) == {'mfr_number', 'description', 'qty', 'price', 'tariff'},
            'each imported item has the exact mouser_bom item shape')

    # 5. A non-Mouser file in mouser mode triggers the confirm handshake (409),
    #    then imports when forced - mirroring the desktop's askyesno dialog.
    import tempfile
    from webui import export_benco_receipt
    fd, plain_xlsx = tempfile.mkstemp(suffix='.xlsx'); os.close(fd)
    export_benco_receipt(plain_xlsx, [{'name': 'Widget', 'qty': 2, 'price': 3.0}], title='NOT MOUSER')
    try:
        with open(plain_xlsx, 'rb') as f:
            resp = client.post('/upload', data={'mode': 'mouser', 'file': (f, 'plain.xlsx')},
                               content_type='multipart/form-data')
        assert_(resp.status_code == 409 and resp.get_json().get('needs_confirm'),
                'a non-Mouser file in mouser mode asks for confirmation (409), not a silent bad import')
    finally:
        os.remove(plain_xlsx)

    # 6. Export -> re-import round trip: an exported Mouser file is still detected
    #    as a Mouser export and restores its Meta (title/shipping/carrier).
    resp = client.post('/export', json={
        'mode': 'mouser', 'title': 'ROUND TRIP', 'shipping': 9.39, 'carrier': 'UPS', 'tax': 2.15,
        'items': [{'mfr_number': '43860-0001', 'description': 'RJ45', 'qty': 4, 'price': 2.15, 'tariff': 0.817}],
    })
    assert_(resp.status_code == 200, 'export returns a file')
    assert_(resp.headers.get('Content-Disposition', '').find('mouser_bom.xlsx') != -1, 'export is offered as a download named mouser_bom.xlsx')

    fd, exported = tempfile.mkstemp(suffix='.xlsx'); os.close(fd)
    with open(exported, 'wb') as fh:
        fh.write(resp.get_data())
    try:
        with open(exported, 'rb') as f:
            resp = client.post('/upload', data={'mode': 'mouser', 'file': (f, 'mouser_bom.xlsx')},
                               content_type='multipart/form-data')
        data = resp.get_json()
        assert_(resp.status_code == 200 and len(data['items']) == 1, 'the exported file re-imports without a confirm prompt (still fingerprinted as Mouser)')
        assert_(data['meta'].get('title') == 'ROUND TRIP' and float(data['meta'].get('shipping')) == 9.39 and data['meta'].get('carrier') == 'UPS',
                'exported Meta (title/shipping/carrier) round-trips back through import')
        assert_(float(data['meta'].get('tax')) == 2.15, 'exported sales tax round-trips back through the web import too')
    finally:
        os.remove(exported)

    # 7. DigiKey: the real .csv uploads through /upload (mode=digikey) - a CSV,
    #    parsed via import_digikey_bom, Subtotal footer skipped.
    REAL_DIGIKEY = os.path.join(_SERVER_DIR, '..', 'test-data', 'digikey_sample.csv')
    with open(REAL_DIGIKEY, 'rb') as f:
        resp = client.post('/upload', data={'mode': 'digikey', 'file': (f, 'digikey_sample.csv')},
                           content_type='multipart/form-data')
    data = resp.get_json()
    assert_(resp.status_code == 200 and len(data['items']) == 3, 'the DigiKey .csv uploads and parses to 3 items through the web endpoint')
    assert_(data['items'][0]['mfr_number'] == 'CL10B104KB8NNNC' and data['items'][0]['tariff'] == 0,
            'DigiKey web import has the right MFR# and a 0 tariff (pre-tariff export)')

    # 8. DigiKey export round trip through the web endpoints.
    resp = client.post('/export', json={
        'mode': 'digikey', 'title': 'DK ROUND TRIP', 'shipping': 4.99, 'tax': 0.55,
        'items': [{'mfr_number': 'PART-9', 'description': 'x', 'qty': 3, 'price': 1.25, 'tariff': 0.07}],
    })
    assert_(resp.status_code == 200 and 'digikey_bom.xlsx' in resp.headers.get('Content-Disposition', ''),
            'DigiKey export returns a digikey_bom.xlsx download')
    fd, dk_exported = tempfile.mkstemp(suffix='.xlsx'); os.close(fd)
    with open(dk_exported, 'wb') as fh:
        fh.write(resp.get_data())
    try:
        with open(dk_exported, 'rb') as f:
            resp = client.post('/upload', data={'mode': 'digikey', 'file': (f, 'digikey_bom.xlsx')},
                               content_type='multipart/form-data')
        data = resp.get_json()
        assert_(resp.status_code == 200 and len(data['items']) == 1 and abs(data['items'][0]['tariff'] - 0.07) < 1e-6,
                'the exported DigiKey file re-imports (fingerprinted as DigiKey) with its tariff preserved')
        assert_(data['meta'].get('title') == 'DK ROUND TRIP' and float(data['meta'].get('tax')) == 0.55,
                'DigiKey Meta round-trips through the web export/import')
    finally:
        os.remove(dk_exported)

    # 9. BENCO To-Do: upload a task CSV, and export/reimport round trip.
    fd, todo_csv = tempfile.mkstemp(suffix='.csv'); os.close(fd)
    with open(todo_csv, 'w', newline='') as fh:
        fh.write('Task\nClear the floor\nFeed the BENCbuddy\n')
    try:
        with open(todo_csv, 'rb') as f:
            resp = client.post('/upload', data={'mode': 'todo', 'file': (f, 'todo.csv')},
                               content_type='multipart/form-data')
        data = resp.get_json()
        assert_(resp.status_code == 200 and data['items'] == ['Clear the floor', 'Feed the BENCbuddy'],
                'a to-do CSV uploads to a list of task strings through /upload')
    finally:
        os.remove(todo_csv)

    todo_export_items = ['Clear the floor', {'text': 'BENCH', 'header': True, 'numbered': True, 'checkbox': False, 'checklist': False}, 'File everything']
    resp = client.post('/export', json={'mode': 'todo', 'title': 'MY LIST', 'items': todo_export_items})
    assert_(resp.status_code == 200 and 'todo.xlsx' in resp.headers.get('Content-Disposition', ''),
            'to-do export returns a todo.xlsx download')
    fd, todo_x = tempfile.mkstemp(suffix='.xlsx'); os.close(fd)
    with open(todo_x, 'wb') as fh:
        fh.write(resp.get_data())
    try:
        with open(todo_x, 'rb') as f:
            resp = client.post('/upload', data={'mode': 'todo', 'file': (f, 'benco_todo.xlsx')},
                               content_type='multipart/form-data')
        data = resp.get_json()
        assert_(data['items'] == todo_export_items, 'the exported to-do file re-imports its tasks AND section header (with numbering) exactly')
        assert_(data['meta'].get('title') == 'MY LIST', 'the to-do title round-trips through the web export/import')
    finally:
        os.remove(todo_x)

# --------------------------------------------------------------------------
# Server-driven format list
#
# The picker is rendered from the installed formats, so a template dropped into
# server/formats/ has to reach the page without anyone editing index.html.
# --------------------------------------------------------------------------
import shutil  # noqa: E402
import formats_engine  # noqa: E402

body = client.get('/').get_data(as_text=True)
for type_name in ['plain', 'receipt', 'todo', 'mouser_bom', 'digikey_bom']:
    assert_(f'value="{type_name}"' in body,
            f'the format picker carries the real message type as the option value ({type_name})')

# A genuinely new template file, dropped in while the server is running.
NEW_TEMPLATE = os.path.join(formats_engine.FORMATS_DIR, 'zz_webui_probe.toml')
with open(NEW_TEMPLATE, 'w', encoding='utf-8') as f:
    f.write('type = "zz_webui_probe"\nlabel = "Webui Probe"\norder = 900\n'
            '[[fields]]\nname = "text"\nkind = "multiline"\nrequired = true\n'
            '[[blocks]]\nkind = "wrapped"\ntext = "{text}"\n')
try:
    body = client.get('/').get_data(as_text=True)
    assert_('value="zz_webui_probe"' in body and 'Webui Probe' in body,
            'a template dropped in while running appears in the page\'s format picker, no restart')

    data = client.get('/formats').get_json()
    probe = [f for f in data['formats'] if f['type'] == 'zz_webui_probe']
    assert_(probe and probe[0]['fields'][0]['kind'] == 'multiline',
            'GET /formats gives the frontend the field list it builds the panel from')

    mock_ser.reset_mock()
    resp = client.post('/print', json={'type': 'zz_webui_probe', 'text': 'dropped in and printed'})
    assert_(resp.status_code == 200, 'the dropped-in template prints through the same POST /print the UI uses')
    written = b''.join(c[0][0] for c in mock_ser.write.call_args_list)
    assert_(b'dropped in and printed' in written, 'its text actually reaches the serial write')
finally:
    os.remove(NEW_TEMPLATE)

body = client.get('/').get_data(as_text=True)
assert_('zz_webui_probe' not in body, 'removing the template file removes it from the picker again')

# A BROKEN template dropped in is skipped and reported via GET /formats' errors
# array (which the frontend shows in the status line), while the good formats
# still load and still print. It must NOT take the page or the print API down.
BROKEN = os.path.join(formats_engine.FORMATS_DIR, 'zz_broken_probe.toml')
with open(BROKEN, 'w', encoding='utf-8') as f:
    f.write('type = "zz_broken_probe"\nthis is not valid toml [[[\n')
try:
    data = client.get('/formats').get_json()
    types = [f['type'] for f in data['formats']]
    assert_('plain' in types and 'receipt' in types,
            'the good formats still load with a broken template present')
    assert_('zz_broken_probe' not in types,
            'the broken template does NOT appear as a usable format')
    assert_(any(e['file'] == 'zz_broken_probe.toml' for e in data['errors']),
            "GET /formats reports the broken template under 'errors', so the UI can say why")
    assert_(client.get('/').status_code == 200,
            'the page still renders with a broken template present')
    mock_ser.reset_mock()
    resp = client.post('/print', json={'type': 'plain', 'text': 'unaffected'})
    assert_(resp.status_code == 200, 'a good print still works while a broken template sits in the dir')
finally:
    os.remove(BROKEN)

print('\n' + ('ALL WEB UI TESTS PASSED' if failures == 0 else str(failures) + ' TEST(S) FAILED'))
sys.exit(0 if failures == 0 else 1)
