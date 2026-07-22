# BENCO Print Endpoint — Server (Orange Pi / Linux)

Runs on the box physically wired to the Epson TM-U325D over USB-serial. Receives print requests over HTTP, formats them correctly for the real hardware, sends them out the serial port.

## Files

- **server.py** — the Flask app. `POST /print` with JSON, `GET /health` for a quick liveness check. Run this (or install it as the systemd service below).
- **formatter.py** — all the actual formatting logic: word-wrap (fixed to the real 40-column hardware limit), ESC/POS byte generation, the five message-type templates, line-item receipt math.
- **bencprint.service** — systemd unit file so this survives reboots and auto-restarts on crash.
- **test_paper_status.py** — diagnostic script that sends real ESC/POS status queries (`DLE EOT n`) directly to the printer to check paper-end sensor reporting. Confirmed working on this exact printer despite the manual claiming it's disabled — worth re-running if the printer ever gets swapped.
- **test_formatter.py** / **test_server.py** — the actual test suite this was built and verified against.

## Confirmed Hardware Settings (Epson TM-U325D)

9600 baud, 8 data bits, no parity, 1 stop bit, **DTR/DSR hardware handshaking** — this last one is the setting most likely to be silently wrong and cause "nothing happens" symptoms. No autocutter on this model (manual tear bar only).

## Format Types

- **plain** — wrapped text, nothing else. Also the fallback for an unknown type.
- **receipt** — `items: [{name, qty, price}]`. Auto-computed subtotals and grand total (rounds UP to next penny). qty=1 items skip the redundant "1 x $price" line. qty<=0 items are silently skipped, not errors. Duplicate item names (case-insensitive) block the entire job with a clear error before anything prints.
- **todo** — section headers (each able to carry its own `[ ]` box), per-section bullet style (dashes, `1.`/`2.` numbering, or `[ ]` checkboxes), hanging-indent tasks.
- **mouser_bom** — Mouser-order-specific: `items: [{mfr_number, description, qty, price, tariff}]`. MFR# as the line header, a single truncated (not wrapped) description line beneath it, unit price shown separately from a tariff-inclusive line total. Same duplicate/qty<=0 handling, keyed on MFR# instead of name.
- **plain** — just wrapped text.

All text-bearing fields (body text, titles, subjects, item names, descriptions) pass through a sanitization filter: em dashes, en dashes, smart quotes, and the ellipsis character get converted to plain ASCII rather than printing as "?" - the printer's character set can't render them natively, and they're extremely common in AI-generated text specifically.

## Running It Manually

```bash
python3 -m venv ~/benco-printer
source ~/benco-printer/bin/activate
pip install flask pyserial
python3 server.py
```

Defaults to `/dev/ttyUSB0` at 9600 baud — check `dmesg | tail` after plugging in the serial adapter to confirm the actual device path if it's different (FTDI-chip adapters show up as `ttyUSB*`; CDC-ACM chips like the AT91 show up as `ttyACM*`).

## Installing as a systemd Service

Edit `bencprint.service` first — it currently assumes `User=micro` and paths under `/home/micro/benco-printer`. Update both to match your actual setup.

```bash
sudo mv bencprint.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable bencprint
sudo systemctl start bencprint
sudo systemctl status bencprint    # should show "active (running)"
journalctl -u bencprint -f         # live log tail
```

`Restart=on-failure` means a crash gets auto-recovered rather than leaving the endpoint dead. `After=network-online.target` means it waits for real connectivity before starting.

## Testing From Another Machine

```bash
curl -X POST http://<pi-ip>:8420/print \
  -H "Content-Type: application/json" \
  -d '{"type":"plain","text":"noted."}'
```

## Running the Test Suite

```bash
source ~/benco-printer/bin/activate
pip install flask pyserial
python3 test_formatter.py
python3 test_server.py    # mocks the serial hardware boundary, tests everything else for real
```
