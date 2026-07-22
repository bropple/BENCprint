import unittest.mock as mock
import json
from printer_logic import build_payload, send_print, TYPE_MAP

failures = 0
def assert_(cond, msg):
    global failures
    if not cond:
        print('FAIL:', msg)
        failures += 1
    else:
        print('ok:', msg)

# 1. Each dropdown label maps to the correct server-side type
assert_(build_payload("R. Triy", "hi")["type"] == "r_triy", "R. Triy label maps to r_triy type")
assert_(build_payload("Receipt", "hi")["type"] == "receipt", "Receipt label maps to the receipt type")
assert_(build_payload("Plain", "hi")["type"] == "plain", "Plain label maps to plain type")

# 2. Empty/whitespace-only text is rejected client-side, before ever hitting the network
try:
    build_payload("Plain", "   \n  ")
    assert_(False, "empty text should raise, not silently build a payload")
except ValueError:
    assert_(True, "empty/whitespace-only text correctly raises before any network call")

# 3. Text gets stripped of surrounding whitespace but internal structure preserved
payload = build_payload("R. Triy", "  Hello.\n\nSecond paragraph.  ")
assert_(payload["text"] == "Hello.\n\nSecond paragraph.", "surrounding whitespace stripped, internal paragraph break preserved")

# 4. Successful send parses and returns the server's JSON response
mock_response = mock.MagicMock()
mock_response.read.return_value = json.dumps({"status": "printed", "type": "r_triy"}).encode()
mock_response.__enter__ = lambda self: mock_response
mock_response.__exit__ = lambda self, *a: None
with mock.patch('urllib.request.urlopen', return_value=mock_response) as mock_urlopen:
    result = send_print("http://fake:8420/print", {"type": "r_triy", "text": "hi"})
    assert_(result["status"] == "printed", "a successful send correctly parses the server's JSON response")
    call_args = mock_urlopen.call_args[0][0]
    assert_(call_args.full_url == "http://fake:8420/print", "the request actually targets the configured URL")
    sent_body = json.loads(call_args.data.decode())
    assert_(sent_body == {"type": "r_triy", "text": "hi"}, "the exact payload sent matches what was built")

# 5. A server-side rejection (400) surfaces as a clear error, not a crash
import urllib.error
mock_error_body = mock.MagicMock()
mock_error_body.read.return_value = json.dumps({"error": "bad payload"}).encode()
http_err = urllib.error.HTTPError("http://fake:8420/print", 400, "Bad Request", {}, mock_error_body)
with mock.patch('urllib.request.urlopen', side_effect=http_err):
    try:
        send_print("http://fake:8420/print", {"type": "plain", "text": "x"})
        assert_(False, "a 400 response should raise, not silently succeed")
    except RuntimeError as e:
        assert_("bad payload" in str(e), "the server's actual error message surfaces to the caller, not a generic failure")

# 6. Network unreachable (printer box off/unplugged) surfaces as a clear error, not a crash
with mock.patch('urllib.request.urlopen', side_effect=urllib.error.URLError("Connection refused")):
    try:
        send_print("http://fake:8420/print", {"type": "plain", "text": "x"})
        assert_(False, "unreachable endpoint should raise, not silently succeed")
    except RuntimeError as e:
        assert_("Could not reach" in str(e), "network failure produces a clear, specific error message")

# 7. All three dropdown options are actually present
assert_({"Plain", "Receipt", "To-Do List", "Mouser BOM", "DigiKey BOM"} <= set(TYPE_MAP),
        "every format this repo ships has a label mapping")
assert_(all(TYPE_MAP[k].islower() for k in TYPE_MAP), "every label maps to a lower_snake_case message type")

# 8. build_payload with items for BENCO Receipt produces a correctly-shaped payload
payload = build_payload("Receipt", items=[
    {"name": "Resistor 10k", "qty": 100, "price": 0.02},
    {"name": "MCU", "qty": 3, "price": 4.5},
], title="MOUSER ORDER")
assert_(payload["type"] == "receipt", "Receipt items build the correct type")
assert_(len(payload["items"]) == 2, "both items make it into the payload")
assert_(payload["items"][0]["qty"] == 100.0, "quantity comes through as a real number, not a string")
assert_(payload["title"] == "MOUSER ORDER", "custom title is included when provided")

# 9. Rows with a blank name are silently dropped (e.g. an empty row left in the UI table)
payload = build_payload("Receipt", items=[
    {"name": "Real Item", "qty": 1, "price": 1.0},
    {"name": "  ", "qty": 5, "price": 9.99},
    {"name": "", "qty": 5, "price": 9.99},
])
assert_(len(payload["items"]) == 1, "blank-name rows (whitespace or empty) are dropped, not sent as garbage items")

# 10. No items AND no text raises a clear error before ever reaching the network
try:
    build_payload("Receipt", items=[])
    assert_(False, "an empty receipt (no items, no text) should raise")
except ValueError:
    assert_(True, "an empty receipt correctly raises before any network call")

# 11. Non-numeric qty/price in a UI row raises a clear, specific error
try:
    build_payload("Receipt", items=[{"name": "Bad Row", "qty": "oops", "price": 5}])
    assert_(False, "a non-numeric qty from the UI should raise, not silently miscalculate")
except ValueError as e:
    assert_("Bad Row" in str(e), "the error identifies which row had bad data")

# 12. A receipt with ONLY text and no items still works (title/message-only receipt)
payload = build_payload("Receipt", text="Thank you for your business.")
assert_("items" not in payload, "a text-only receipt correctly omits the items key entirely")
assert_(payload["text"] == "Thank you for your business.", "text-only receipt payload carries the message")

# 13. qty=0 is silently skipped at the GUI payload-building layer too
payload13 = build_payload("Receipt", items=[
    {"name": "Zero", "qty": 0, "price": 5},
    {"name": "Good", "qty": 1, "price": 5},
])
names13 = [i["name"] for i in payload13["items"]]
assert_("Zero" not in names13, "GUI-side qty=0 item is silently excluded from the payload")
assert_("Good" in names13, "the valid item alongside it still makes it into the payload")

# 14. Duplicate item name blocks the payload before it's ever built (GUI layer)
try:
    build_payload("Receipt", items=[
        {"name": "MCU", "qty": 1, "price": 5},
        {"name": "MCU", "qty": 2, "price": 5},
    ])
    assert_(False, "GUI-side duplicate name should raise")
except ValueError as e:
    assert_("MCU" in str(e), "GUI-side duplicate error identifies the item")

# 15. Duplicates only among GUI-skipped rows (blank name, qty<=0) don't false-positive
payload15 = build_payload("Receipt", items=[
    {"name": "", "qty": 1, "price": 5},
    {"name": "", "qty": 1, "price": 5},
    {"name": "Real Row", "qty": 1, "price": 5},
])
assert_(len(payload15["items"]) == 1, "two blank-name rows do not falsely trigger a duplicate block on the one real row")

# 16. New types route correctly through the existing generic text path - no special-casing needed
payload_memo = build_payload("R. Triy Memo", "A formal report.")
assert_(payload_memo["type"] == "r_triy_memo", "R. Triy Memo label maps to r_triy_memo type")
payload_cmax = build_payload("C. Maximus", "yes.")
assert_(payload_cmax["type"] == "c_maximus", "C. Maximus label maps to c_maximus type")

# 18. Subject is included when provided and non-empty
payload_with_subj = build_payload("R. Triy Memo", "Body text.", subject="Stapler Anomaly")
assert_(payload_with_subj.get("subject") == "Stapler Anomaly", "subject is included in the payload when provided")

# 19. Subject is correctly OMITTED (not even present as an empty key) when blank or not given
payload_no_subj = build_payload("R. Triy Memo", "Body text.")
assert_("subject" not in payload_no_subj, "subject key is entirely absent when not provided")
payload_blank_subj = build_payload("R. Triy Memo", "Body text.", subject="   ")
assert_("subject" not in payload_blank_subj, "a whitespace-only subject is also correctly omitted, not sent as blank")

# 20. mouser_bom items build correctly with all fields
payload20 = build_payload("Mouser BOM", items=[
    {"mfr_number": "5000", "description": "TEST POINT RED", "qty": 3, "price": 0.32, "tariff": 0.048}
])
assert_(payload20["type"] == "mouser_bom", "Mouser BOM label maps to mouser_bom type")
assert_(payload20["items"][0]["mfr_number"] == "5000", "MFR# comes through correctly")
assert_(payload20["items"][0]["tariff"] == 0.048, "tariff comes through correctly")

# 21. Blank tariff defaults to 0.0 rather than crashing
payload21 = build_payload("Mouser BOM", items=[{"mfr_number": "X1", "qty": 1, "price": 5, "tariff": ""}])
assert_(payload21["items"][0]["tariff"] == 0.0, "blank tariff string defaults cleanly to 0.0")

# 22. qty=0 silently skipped, matching benco_receipt's established behavior
payload22 = build_payload("Mouser BOM", items=[
    {"mfr_number": "Ghost", "qty": 0, "price": 5},
    {"mfr_number": "Real", "qty": 1, "price": 5},
])
mfrs22 = [i["mfr_number"] for i in payload22["items"]]
assert_("Ghost" not in mfrs22 and "Real" in mfrs22, "qty=0 mouser item silently skipped")

# 23. Duplicate MFR# blocks the send
try:
    build_payload("Mouser BOM", items=[
        {"mfr_number": "5000", "qty": 1, "price": 1},
        {"mfr_number": "5000", "qty": 2, "price": 1},
    ])
    assert_(False, "duplicate MFR# should raise")
except ValueError as e:
    assert_("5000" in str(e), "duplicate MFR# error identifies the part number")

# 24. END TO END: a real distributor export parses and builds a valid payload
# (excel_import is already same-directory importable - no sys.path needed)
import os as _os_path
_sample_mouser_path = _os_path.path.join(_os_path.path.dirname(__file__), '..', 'test-data', 'mouser_sample.xlsx')
from excel_import import import_mouser_bom
sample_items, _ = import_mouser_bom(_sample_mouser_path)
real_payload = build_payload("Mouser BOM", items=sample_items, title="MOUSER ORDER #12345")
assert_(len(real_payload["items"]) == len(sample_items) == 4,
        "every item from a parsed Mouser export builds into a valid payload")
assert_(all(isinstance(i["qty"], float) and isinstance(i["price"], float) for i in real_payload["items"]),
        "parsed values arrive as real numbers, not strings, in the payload")

# 25. Shipping is included in the mouser_bom payload when provided
payload25 = build_payload("Mouser BOM", items=[{"mfr_number": "X", "qty": 1, "price": 10}], shipping="9.39")
assert_(payload25.get("shipping") == 9.39, "shipping string from a GUI entry converts correctly to a float in the payload")

# 26. Shipping is omitted when blank
payload26 = build_payload("Mouser BOM", items=[{"mfr_number": "X", "qty": 1, "price": 10}], shipping="")
assert_("shipping" not in payload26, "blank shipping field is correctly omitted, not sent as 0 or empty string")

# 27. Non-numeric shipping raises a clear error
try:
    build_payload("Mouser BOM", items=[{"mfr_number": "X", "qty": 1, "price": 10}], shipping="a lot")
    assert_(False, "non-numeric shipping should raise")
except ValueError as e:
    assert_("shipping" in str(e).lower(), "the error clearly identifies shipping as the problem")

# 28. Carrier is included in the mouser_bom payload when provided
payload28 = build_payload("Mouser BOM", items=[{"mfr_number": "X", "qty": 1, "price": 10}], carrier="FedEx")
assert_(payload28.get("carrier") == "FedEx", "carrier is included in the payload when provided")

# 29. Carrier is omitted when blank
payload29 = build_payload("Mouser BOM", items=[{"mfr_number": "X", "qty": 1, "price": 10}], carrier="")
assert_("carrier" not in payload29, "blank carrier is correctly omitted")

# 30. Closing text is included when provided, for both BENCO Receipt and Mouser BOM
payload30a = build_payload("Receipt", items=[{"name": "X", "qty": 1, "price": 1}], closing="have a nice day.")
assert_(payload30a.get("closing") == "have a nice day.", "custom closing included for BENCO Receipt")
payload30b = build_payload("Mouser BOM", items=[{"mfr_number": "X", "qty": 1, "price": 1}], closing="shipped and done.")
assert_(payload30b.get("closing") == "shipped and done.", "custom closing included for Mouser BOM")

# 31. Closing is omitted when blank (falls back to the formatter's own default)
payload31 = build_payload("Receipt", items=[{"name": "X", "qty": 1, "price": 1}], closing="")
assert_("closing" not in payload31, "blank closing is correctly omitted")

# 32. Manual sales tax flows into the payload for BOTH templates, converted to a float.
payload32a = build_payload("Receipt", items=[{"name": "X", "qty": 1, "price": 1}], tax="0.83")
assert_(payload32a.get("tax") == 0.83, "tax string from a BENCO entry converts to a float in the payload")
payload32b = build_payload("Mouser BOM", items=[{"mfr_number": "X", "qty": 1, "price": 10}], tax="1.24")
assert_(payload32b.get("tax") == 1.24, "tax string from a Mouser entry converts to a float in the payload")

# 33. Blank tax is omitted for both templates
assert_("tax" not in build_payload("Receipt", items=[{"name": "X", "qty": 1, "price": 1}], tax=""),
        "blank BENCO tax is correctly omitted, not sent as 0")
assert_("tax" not in build_payload("Mouser BOM", items=[{"mfr_number": "X", "qty": 1, "price": 1}], tax=""),
        "blank Mouser tax is correctly omitted, not sent as 0")

# 34. Non-numeric tax raises a clear error, for both templates
for label, kwargs in [("Receipt", {"items": [{"name": "X", "qty": 1, "price": 1}]}),
                      ("Mouser BOM", {"items": [{"mfr_number": "X", "qty": 1, "price": 1}]})]:
    try:
        build_payload(label, tax="a lot", **kwargs)
        assert_(False, f"non-numeric tax should raise for {label}")
    except ValueError as e:
        assert_("tax" in str(e).lower(), f"the error clearly identifies tax as the problem for {label}")

# 35. DigiKey BOM builds the same payload shape as Mouser BOM (shared branch),
# just with a different msg_type.
payload35 = build_payload("DigiKey BOM", items=[{"mfr_number": "PART-1", "qty": 4, "price": 0.66, "tariff": 0}],
                          title="DIGIKEY ORDER", shipping="5.00", tax="0.41", carrier="UPS")
assert_(payload35.get("type") == "digikey_bom", "DigiKey BOM maps to the digikey_bom message type")
assert_(len(payload35["items"]) == 1 and payload35["items"][0]["mfr_number"] == "PART-1", "DigiKey items come through with the mfr_number shape")
assert_(payload35.get("shipping") == 5.0 and payload35.get("tax") == 0.41 and payload35.get("carrier") == "UPS",
        "DigiKey shipping/tax/carrier flow through the shared BOM payload branch")

# 36. To-Do builds a payload of task strings, dropping blanks; empty raises.
payload36 = build_payload("To-Do List", items=["Clear the floor", "  ", "", "Feed the BENCbuddy"], title="Chores")
assert_(payload36.get("type") == "todo", "To-Do List maps to the todo message type")
assert_(payload36.get("items") == ["Clear the floor", "Feed the BENCbuddy"], "to-do items are cleaned strings with blanks dropped")
assert_(payload36.get("title") == "Chores", "a custom to-do title flows into the payload")

# 36b. To-do section headers pass through as dicts; tasks stay plain strings.
payload36b = build_payload("To-Do List", items=[
    "Sweep",
    {"text": "BENCH", "header": True, "numbered": True, "checkbox": False, "checklist": False},
    "Reflow U3",
    {"text": "  ", "header": True},   # blank header dropped
])
assert_(payload36b["items"] == ["Sweep", {"text": "BENCH", "header": True, "numbered": True, "checkbox": False, "checklist": False}, "Reflow U3"],
        "to-do headers pass through as {text,header,numbered} dicts, tasks as strings, blanks dropped")
try:
    build_payload("To-Do List", items=["", "   "])
    assert_(False, "an all-blank to-do list should raise")
except ValueError as e:
    assert_("item" in str(e).lower(), "empty to-do list raises a clear error")

# --------------------------------------------------------------------------
# Server-driven format discovery + generated-panel payloads
#
# Formats are drop-in files on the server, so the app asks it what exists
# instead of holding the list. These cover the resolve/cache/fallback chain and
# the payload builder that a generated panel feeds - the client's half of the
# contract that GET /formats declares.
# --------------------------------------------------------------------------
import io
import os
import tempfile
import urllib.error
from printer_logic import (
    formats_url, fetch_formats, resolve_formats, build_dynamic_payload,
    save_cached_formats, load_cached_formats, BUILTIN_FORMATS,
)

# The /formats URL is derived from the one endpoint the user configures.
assert_(formats_url('http://r-triy:8420/print') == 'http://r-triy:8420/formats',
        'the /formats URL is derived from the configured /print endpoint')
assert_(formats_url('http://10.0.0.223:8420/') == 'http://10.0.0.223:8420/formats',
        'a bare host URL still resolves to /formats')

SERVED = {
    'formats': [
        {'type': 'shop_note', 'label': 'Shop Note', 'order': 5,
         'fields': [{'name': 'text', 'kind': 'multiline', 'required': True}]},
        {'type': 'plain', 'label': 'Plain', 'order': 10, 'fields': []},
    ],
    'errors': [{'file': 'broken.toml', 'error': 'invalid TOML'}],
}

def fake_urlopen(payload):
    cm = mock.MagicMock()
    cm.__enter__.return_value = io.BytesIO(json.dumps(payload).encode())
    cm.__exit__.return_value = False
    return cm

with mock.patch('urllib.request.urlopen', return_value=fake_urlopen(SERVED)):
    formats, errors = fetch_formats('http://r-triy:8420/print')
assert_([f['type'] for f in formats] == ['shop_note', 'plain'],
        'fetch_formats returns the served formats, in the served order')
assert_(errors and errors[0]['file'] == 'broken.toml',
        "the server's load errors come back too, so a broken template can be reported")

# The cache: what makes the app usable with no server reachable.
cache_file = os.path.join(tempfile.mkdtemp(prefix='bencprint-cache-'), 'formats.json')
save_cached_formats(formats, cache_file)
assert_([f['type'] for f in load_cached_formats(cache_file)] == ['shop_note', 'plain'],
        'the format list round-trips through the on-disk cache')
assert_(load_cached_formats(os.path.join(os.path.dirname(cache_file), 'nope.json')) is None,
        'a missing cache file reads as None rather than raising')

with mock.patch('urllib.request.urlopen', return_value=fake_urlopen(SERVED)), \
     mock.patch('printer_logic.save_cached_formats'):
    got, _errs, source = resolve_formats('http://r-triy:8420/print')
assert_(source == 'server' and len(got) == 2, 'resolve_formats prefers the live server')

with mock.patch('urllib.request.urlopen', side_effect=urllib.error.URLError('down')), \
     mock.patch('printer_logic.load_cached_formats', return_value=None):
    got, _errs, source = resolve_formats('http://r-triy:8420/print')
assert_(source == 'builtin' and [f['type'] for f in got] == [f['type'] for f in BUILTIN_FORMATS],
        'with no server and no cache, the built-in eight are still offered (the app always opens)')

with mock.patch('urllib.request.urlopen', side_effect=urllib.error.URLError('down')), \
     mock.patch('printer_logic.load_cached_formats', return_value=[{'type': 'shop_note', 'label': 'Shop Note'}]):
    got, _errs, source = resolve_formats('http://r-triy:8420/print')
assert_(source == 'cache' and got[0]['type'] == 'shop_note',
        'with no server but a cache, the last known format list is used')

# --- build_dynamic_payload: what a generated panel produces ---
NOTE_FIELDS = [
    {'name': 'title', 'kind': 'line', 'default': 'NOTE'},
    {'name': 'text', 'kind': 'multiline', 'required': True},
    {'name': 'tax', 'kind': 'money'},
]
payload = build_dynamic_payload('shop_note', NOTE_FIELDS,
                                {'title': '  Shop  ', 'text': ' sweep the bay \n', 'tax': '1.25'})
assert_(payload == {'type': 'shop_note', 'title': 'Shop', 'text': 'sweep the bay', 'tax': 1.25},
        'a generated panel builds a clean payload: stripped text, numeric money')

payload = build_dynamic_payload('shop_note', NOTE_FIELDS, {'text': 'x'})
assert_(payload == {'type': 'shop_note', 'text': 'x'},
        'empty optional fields are omitted entirely, so the template\'s own defaults still apply')

try:
    build_dynamic_payload('shop_note', NOTE_FIELDS, {'text': '   '})
    assert_(False, 'a blank required field should raise')
except ValueError as e:
    assert_('cannot be empty' in str(e), 'a blank required field raises before anything is sent')

try:
    build_dynamic_payload('shop_note', NOTE_FIELDS, {'text': 'x', 'tax': 'lots'})
    assert_(False, 'a non-numeric money field should raise')
except ValueError as e:
    assert_('not a valid number' in str(e), 'a non-numeric money field raises with the value quoted')

BOM_FIELDS = [{
    'name': 'items', 'label': 'line items', 'kind': 'items', 'required': True,
    'columns': [
        {'name': 'mfr_number', 'label': 'MFR #', 'kind': 'text'},
        {'name': 'description', 'kind': 'text'},
        {'name': 'qty', 'kind': 'number'},
        {'name': 'price', 'kind': 'money'},
    ],
}]
payload = build_dynamic_payload('parts', BOM_FIELDS, {'items': [
    {'mfr_number': ' A1 ', 'description': ' res ', 'qty': '10', 'price': '0.015'},
    {'mfr_number': '', 'description': '', 'qty': '1', 'price': '1'},      # untouched blank row
    {'mfr_number': 'B2', 'description': '', 'qty': '0', 'price': '5'},    # qty 0 -> dropped
]})
assert_(payload['items'] == [{'mfr_number': 'A1', 'description': 'res', 'qty': 10.0, 'price': 0.015}],
        'generated item rows: blanks skipped, qty<=0 dropped, sub-cent price preserved exactly')

try:
    build_dynamic_payload('parts', BOM_FIELDS, {'items': [
        {'mfr_number': 'A1', 'qty': '1', 'price': '1'},
        {'mfr_number': 'a1', 'qty': '1', 'price': '1'},
    ]})
    assert_(False, 'duplicate identities should raise')
except ValueError as e:
    assert_('duplicate' in str(e).lower(), 'duplicate item identities are caught client-side, case-insensitively')

try:
    build_dynamic_payload('parts', BOM_FIELDS, {'items': []})
    assert_(False, 'a required empty item list should raise')
except ValueError as e:
    assert_('at least one' in str(e), 'a required-but-empty item list raises a clear error')

TODO_FIELDS = [{'name': 'items', 'kind': 'todo_items', 'required': True}]
payload = build_dynamic_payload('list', TODO_FIELDS, {'items': [
    'sweep', {'text': 'SHOP', 'header': True, 'numbered': True}, {'text': '  ', 'header': True}, ' mop ',
]})
assert_(payload['items'] == ['sweep', {'text': 'SHOP', 'header': True, 'numbered': True, 'checkbox': False, 'checklist': False}, 'mop'],
        'generated to-do rows keep the task/header shape the server expects, dropping blanks')

# --- To-do checklists: boxed headers + checklist bullet style ---
payload = build_payload("To-Do List", items=[
    {"text": "SHOP FLOOR", "header": True, "checkbox": True, "checklist": True},
    "sweep the bay",
])
assert_(payload["items"][0] == {"text": "SHOP FLOOR", "header": True, "numbered": False,
                                "checkbox": True, "checklist": True},
        "a header carries its own box and its section's checklist style into the payload")

payload = build_payload("To-Do List", items=[
    {"text": "BOTH", "header": True, "numbered": True, "checklist": True}, "x",
])
assert_(payload["items"][0]["checklist"] is True and payload["items"][0]["numbered"] is False,
        "numbered and checklist are the same setting - checklist wins, so only one reaches the server")

payload = build_payload("To-Do List", items=[{"text": "PLAIN", "header": True}, "x"])
assert_(payload["items"][0] == {"text": "PLAIN", "header": True, "numbered": False,
                                "checkbox": False, "checklist": False},
        "a header with no flags set is unchanged - the new switches default off")

# The same rules on the generated-panel path (a server-defined todo_items field).
payload = build_dynamic_payload('list', TODO_FIELDS, {'items': [
    {'text': 'SHOP', 'header': True, 'checkbox': True, 'numbered': True, 'checklist': True}, 'mop',
]})
assert_(payload['items'][0] == {'text': 'SHOP', 'header': True, 'numbered': False,
                                'checkbox': True, 'checklist': True},
        'generated to-do panels apply the same header rules as the hand-built one')

# --------------------------------------------------------------------------
# Remembered field defaults (user-set "taglines"), scoped per format group
#
# A user can set a default that's remembered across restarts. Stored in a JSON
# prefs file, keyed by (scope, field name); a saved value pre-fills over the
# template's own default, an empty value clears it, and different scopes are
# independent (so the receipt tagline and the to-do tagline are separate).
# Everything runs against a temp path, so the real prefs file is never touched.
# --------------------------------------------------------------------------
import tempfile as _tempfile, os as _os
from printer_logic import (
    load_prefs, save_prefs, remember_default, remembered_default, field_default,
    SCOPE_RECEIPT, SCOPE_TODO,
)

_prefs = _os.path.join(_tempfile.mkdtemp(prefix='bencprint-prefs-'), 'prefs.json')
_C = {"name": "closing", "default": "the floor is clear."}

# Nothing set yet: no remembered default, so a field falls back to its own.
assert_(remembered_default(SCOPE_RECEIPT, "closing", _prefs) is None,
        "with nothing saved, there is no remembered default")
assert_(field_default(SCOPE_RECEIPT, _C, _prefs) == "the floor is clear.",
        "a field with no remembered default pre-fills from its template default")

# Set one, and it's remembered and overrides the template default.
remember_default(SCOPE_RECEIPT, "closing", "  Have a nice day!  ", _prefs)
assert_(remembered_default(SCOPE_RECEIPT, "closing", _prefs) == "Have a nice day!",
        "a set default is remembered, stripped of surrounding whitespace")
assert_(field_default(SCOPE_RECEIPT, _C, _prefs) == "Have a nice day!",
        "a remembered default overrides the template's own default")

# It survives a fresh read (i.e. persists across restarts), stored nested by scope.
assert_(load_prefs(_prefs)["field_defaults"][SCOPE_RECEIPT]["closing"] == "Have a nice day!",
        "the prefs file stores it under field_defaults[scope][name]")

# TWO SEPARATE TAGLINES: the to-do scope is independent of the receipt scope.
remember_default(SCOPE_TODO, "closing", "the floor will be clear.", _prefs)
assert_(remembered_default(SCOPE_TODO, "closing", _prefs) == "the floor will be clear.",
        "the to-do tagline is remembered separately from the receipt one")
assert_(remembered_default(SCOPE_RECEIPT, "closing", _prefs) == "Have a nice day!",
        "setting the to-do tagline does NOT disturb the receipt tagline")
assert_(field_default(SCOPE_TODO, _C, _prefs) == "the floor will be clear."
        and field_default(SCOPE_RECEIPT, _C, _prefs) == "Have a nice day!",
        "each scope pre-fills its own remembered tagline")

# Keyed by name too: an unrelated field in the same scope is unaffected.
assert_(field_default(SCOPE_RECEIPT, {"name": "title", "default": "HOLDINGS"}, _prefs) == "HOLDINGS",
        "a remembered default for one field doesn't leak into another")

# Clearing one scope leaves the other intact.
remember_default(SCOPE_RECEIPT, "closing", "   ", _prefs)
assert_(remembered_default(SCOPE_RECEIPT, "closing", _prefs) is None,
        "an empty value clears that scope's remembered default")
assert_(field_default(SCOPE_RECEIPT, _C, _prefs) == "the floor is clear.",
        "after clearing, the receipt field falls back to its template default")
assert_(remembered_default(SCOPE_TODO, "closing", _prefs) == "the floor will be clear.",
        "clearing the receipt tagline leaves the to-do tagline untouched")

# A missing/corrupt prefs file reads as empty rather than raising.
assert_(load_prefs(_os.path.join(_os.path.dirname(_prefs), 'nope.json')) == {"field_defaults": {}},
        "a missing prefs file reads as an empty, well-shaped dict")

print('\n' + ('ALL GUI LOGIC TESTS PASSED (v19 - scoped remembered defaults)' if failures == 0 else str(failures) + ' TEST(S) FAILED'))
exit(0 if failures == 0 else 1)
