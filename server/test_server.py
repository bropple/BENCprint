import unittest.mock as mock
import sys

# Mock pyserial's Serial class before importing the server, so tests never
# try to actually open a real device - this is the same "test against the
# real code, fake the hardware boundary" approach used throughout the session.
mock_serial = mock.MagicMock()
mock_serial_instance = mock.MagicMock()
mock_serial.Serial.return_value = mock_serial_instance
sys.modules['serial'] = mock_serial

import server

# The server paces its serial writes with a per-chunk sleep. That's essential on
# real hardware but pointless in tests and would add real seconds - no-op it.
server.time.sleep = lambda *a, **k: None

failures = 0
def assert_(cond, msg):
    global failures
    if not cond:
        print('FAIL:', msg)
        failures += 1
    else:
        print('ok:', msg)

client = server.app.test_client()

# 1. Health check works
resp = client.get('/health')
assert_(resp.status_code == 200, 'health endpoint returns 200')

# 2. A valid plain print request succeeds and actually calls the printer
mock_serial_instance.reset_mock()
resp = client.post('/print', json={'type': 'plain', 'text': 'test message'})
assert_(resp.status_code == 200, 'valid plain print request returns 200 (got ' + str(resp.status_code) + ')')
assert_(mock_serial_instance.write.called, 'a valid request genuinely reaches the serial write call, not just returns success without doing anything')

# 3. plain type with missing text is rejected with 400 (formatter-level validation), never reaches the printer
mock_serial_instance.reset_mock()
resp = client.post('/print', json={'type': 'plain'})
assert_(resp.status_code == 400, 'a plain request missing text is rejected with 400')
assert_(not mock_serial_instance.write.called, 'a rejected request never reaches the printer write call')

# 3b. THE ACTUAL REPORTED BUG: a receipt with items but no text field must now succeed
mock_serial_instance.reset_mock()
resp = client.post('/print', json={
    'type': 'receipt',
    'title': 'HARDWARE',
    'items': [{'name': 'Widget', 'qty': 1, 'price': 0.0}]
})
assert_(resp.status_code == 200, 'REGRESSION CHECK: a receipt with items but no text field now succeeds (was the reported bug)')
assert_(mock_serial_instance.write.called, 'the fixed items-only receipt actually reaches the printer')

# 3c. THE SERIAL-TRUNCATION BUG: a long job (Mouser BOM) lost its tail - bottom
# divider, closing line, trailing feed - because the port was closed while the
# slow printer was still working through its buffer, yanking DTR/the FTDI FIFO
# out mid-print. The fix keeps ONE persistent connection open: on a successful
# print we write + flush but must NOT close the port, so the printer finishes
# uninterrupted.
mock_serial_instance.reset_mock()
resp = client.post('/print', json={'type': 'plain', 'text': 'test message'})
assert_(mock_serial_instance.write.called, 'a successful print writes to the serial port')
assert_(mock_serial_instance.flush.called, 'a successful print flushes the kernel buffer so the bytes start moving')
assert_(not mock_serial_instance.close.called, 'the port is NOT closed after a successful print - it stays open so the printer can finish its buffer without DTR being dropped (this is what truncated long jobs)')

# 3d. The persistent connection is reused, not reopened, across jobs - a second
# print does not construct a new Serial() (which would drop DTR between jobs).
mock_serial.Serial.reset_mock()
mock_serial_instance.reset_mock()
resp = client.post('/print', json={'type': 'plain', 'text': 'second job'})
assert_(mock_serial_instance.write.called, 'the second print still reaches the serial write')
assert_(not mock_serial.Serial.called, 'the already-open connection is reused, not reconstructed, for a follow-up job')

# 3e. THE OVERFLOW FIX: a long job is written in SMALL PACED CHUNKS, not one
# burst - that's what stops the slow printer's input buffer from overflowing and
# dropping the tail. A job longer than CHUNK_SIZE must produce multiple writes,
# each no bigger than CHUNK_SIZE, and together they must reconstruct the exact
# full formatted payload (nothing dropped, nothing duplicated).
mock_serial_instance.reset_mock()
long_text = 'A reasonably wordy line item description. ' * 12  # comfortably over one chunk
resp = client.post('/print', json={'type': 'receipt', 'text': long_text})
chunks = [c[0][0] for c in mock_serial_instance.write.call_args_list]
assert_(len(chunks) > 1, 'a long job is split into multiple paced writes, not sent as a single buffer-overflowing burst (got ' + str(len(chunks)) + ' write(s))')
assert_(all(len(c) <= server.CHUNK_SIZE for c in chunks), 'no single write exceeds CHUNK_SIZE, so the in-flight data stays bounded')
assert_(b''.join(chunks) == server.format_message({'type': 'receipt', 'text': long_text}), 'the paced chunks reassemble into the exact complete payload - the whole point is that the tail is no longer dropped')

# 4. No JSON body at all is rejected gracefully, not a 500 crash
resp = client.post('/print', data='not json', content_type='text/plain')
assert_(resp.status_code == 400, 'a non-JSON body is rejected with 400, not a server crash')

# 5. A second type routes through correctly and produces distinct output from plain.
# Writes are chunked now, so reassemble the full payload from all chunk writes.
mock_serial_instance.reset_mock()
# A receipt with only body text prints exactly like plain (by design), so give
# it a title - that's what makes the two formats visibly different.
resp1 = client.post('/print', json={'type': 'receipt', 'title': 'HARDWARE', 'text': 'noted.'})
call1 = b''.join(c[0][0] for c in mock_serial_instance.write.call_args_list)
mock_serial_instance.reset_mock()
resp2 = client.post('/print', json={'type': 'plain', 'text': 'noted.'})
call2 = b''.join(c[0][0] for c in mock_serial_instance.write.call_args_list)
assert_(call1 != call2, 'two different types produce genuinely different formatted output for the same text')

# 6. If the printer write itself throws (device unplugged, etc), the server returns 500 rather than crashing
mock_serial_instance.write.side_effect = Exception("device not found")
resp = client.post('/print', json={'type': 'plain', 'text': 'test'})
assert_(resp.status_code == 500, 'a printer hardware failure returns a clean 500 rather than an unhandled crash')
mock_serial_instance.write.side_effect = None

# 7. receipt type with real item data works end to end through the actual HTTP layer
mock_serial_instance.reset_mock()
resp = client.post('/print', json={
    'type': 'receipt',
    'title': 'HARDWARE',
    'text': 'Thank you for your patronage.',
    'items': [{'name': 'Bench Supply (30V, 5A)', 'qty': 1, 'price': 0.0}]
})
assert_(resp.status_code == 200, 'a full receipt request with items/total succeeds through the real HTTP layer')

# 8. GET /formats serves the installed formats and their field lists - this is
# what lets a client build a panel for a template it has never seen before.
resp = client.get('/formats')
assert_(resp.status_code == 200, 'GET /formats returns 200')
body = resp.get_json()
types = [f['type'] for f in body['formats']]
assert_(set(types) >= {'plain', 'receipt', 'todo', 'mouser_bom', 'digikey_bom'},
        'GET /formats lists every format this repo ships')
assert_(body['errors'] == [], 'GET /formats reports no load errors for the shipped templates')
todo = [f for f in body['formats'] if f['type'] == 'todo'][0]
assert_(todo['label'] and any(fl['name'] == 'items' and fl['kind'] == 'todo_items' for fl in todo['fields']),
        'a format manifest carries the label and typed fields a client needs to render it')

# 9. A format that fails validation still returns 400 through the real HTTP
# layer now that the error comes from the engine rather than a hardcoded fn.
resp = client.post('/print', json={'type': 'plain'})
assert_(resp.status_code == 400 and 'non-empty text' in resp.get_json()['error'],
        'an engine-raised validation error still surfaces as a 400 with its message')

print('\n' + ('ALL SERVER TESTS PASSED' if failures == 0 else str(failures) + ' TEST(S) FAILED'))
exit(0 if failures == 0 else 1)
