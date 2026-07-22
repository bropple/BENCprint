from flask import Flask, request, jsonify
import serial
import threading
import time
import formats_engine
from formatter import format_message

app = Flask(__name__)

# Optional browser UI (server/webui/). Registered defensively: if its assets or
# the soft Excel dependency can't load, the core print API (/print, /health)
# still serves normally - the web UI is purely additive, and the desktop .exe is
# unaffected either way.
try:
    from webui import webui as webui_blueprint
    app.register_blueprint(webui_blueprint)
except Exception as e:  # pragma: no cover - only when webui/ is absent/broken
    app.logger.warning('web UI not loaded: %s', e)

PRINTER_PORT = '/dev/ttyUSB0'
PRINTER_BAUD = 9600

# THE FIX for long jobs losing their tail (Mouser BOM: bottom divider, closing
# line, trailing feed never printed; short R. Triy jobs fine). Root cause: this
# unit's DTR/DSR hardware flow control is NOT effectively pacing the printer, so
# a long job is sent in a burst faster than the slow dot-matrix mechanism can
# print. Its input buffer overflows and the overflow - the tail - is silently
# dropped. Short jobs fit inside the buffer, so they never overflow. (Confirmed
# by elimination: the bytes are complete out of the formatter, and it truncated
# even with the port held open, so it's not a close/DTR-drop or FIFO artifact -
# it's mid-transmission buffer overflow.)
#
# Software pacing makes it independent of whether the flow-control wire works:
# hand the printer small chunks no faster than it can physically print them, so
# the in-flight (sent-but-not-yet-printed) data stays bounded and the buffer
# can't overflow. The TM-U325D prints ~2.5 lines/sec; with the ~4KB default
# input buffer that gives plenty of headroom at the rate below (~160 B/s), while
# still covering any realistically sized receipt. If a receipt STILL truncates,
# lower CHUNK_DELAY's denominator (slow down); if prints feel needlessly slow and
# nothing truncates, raise it. flush() per chunk still lets real hardware flow
# control help when present.
CHUNK_SIZE = 64
CHUNK_DELAY = 64 / 160.0   # seconds per 64-byte chunk -> ~160 bytes/sec

# ONE persistent serial connection, reused across every print job, guarded by a
# lock (Flask's dev server is threaded, so concurrent /print requests must not
# interleave writes to the port). Kept open rather than closed per job so DTR
# stays asserted and the printer is never interrupted mid-buffer.
_serial_lock = threading.Lock()
_serial_conn = None

def _get_serial():
    global _serial_conn
    if _serial_conn is None or not _serial_conn.is_open:
        _serial_conn = serial.Serial(
            port=PRINTER_PORT,
            baudrate=PRINTER_BAUD,
            bytesize=serial.EIGHTBITS,
            parity=serial.PARITY_NONE,
            stopbits=serial.STOPBITS_ONE,
            dsrdtr=True,
            timeout=2
        )
    return _serial_conn

def send_to_printer(data: bytes):
    global _serial_conn
    with _serial_lock:
        try:
            ser = _get_serial()
            # Paced, chunked write - see the note above. Each chunk is flushed
            # (tcdrain) so hardware flow control paces it when it's working, and
            # the fixed delay caps the rate when it isn't. The port is left OPEN
            # afterward so the printer finishes its buffer uninterrupted.
            for start in range(0, len(data), CHUNK_SIZE):
                ser.write(data[start:start + CHUNK_SIZE])
                ser.flush()
                time.sleep(CHUNK_DELAY)
        except Exception:
            # A failed write may have left a half-dead handle (adapter
            # unplugged, etc.) - drop it so the next request re-opens cleanly.
            try:
                if _serial_conn is not None:
                    _serial_conn.close()
            except Exception:
                pass
            _serial_conn = None
            raise

@app.route('/print', methods=['POST'])
def print_endpoint():
    payload = request.get_json(silent=True)
    if not payload:
        return jsonify({'error': 'request body must be valid JSON'}), 400

    try:
        data = format_message(payload)
    except Exception as e:
        return jsonify({'error': 'formatting failed: ' + str(e)}), 400

    try:
        send_to_printer(data)
    except Exception as e:
        return jsonify({'error': 'printer write failed: ' + str(e)}), 500

    return jsonify({'status': 'printed', 'type': payload.get('type', 'plain')}), 200

@app.route('/formats', methods=['GET'])
def formats_endpoint():
    """Every installed format, with the field list a client needs to build a
    panel for it. Re-reads server/formats/ when anything in there has changed,
    so a template dropped in while the service is running shows up on the next
    request - no restart, no deploy.

    `errors` carries any template that failed to load, with the reason, so a
    broken drop-in explains itself instead of just silently not appearing.
    A malformed template never affects the ones that loaded cleanly."""
    return jsonify({
        'formats': formats_engine.manifests(),
        'errors': formats_engine.errors(),
    }), 200

@app.route('/health', methods=['GET'])
def health():
    return jsonify({'status': 'ok'}), 200

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=8420)
