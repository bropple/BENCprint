# BENCO Print Endpoint — GUI Client

A desktop app for sending messages to the R. Triy receipt printer endpoint, without fighting curl/PowerShell quoting. Talks to the server package (see the other zip) over your local network.

## Files

- **printer_gui.py** — the app itself (Tkinter). Run this.
- **printer_logic.py** — pure request-building/network logic, deliberately free of any GUI import so it's independently testable.
- **excel_import.py** — reads item lists out of `.xlsx` files, fuzzy-matching real-world Mouser/JLC/DigiKey-style column headers rather than requiring an exact template.
- **triy_icon.ico** / **triy_icon_256.png** — app icon, rendered directly from the real triangle+visor drawing code in `benco-match-filed.html` (via node-canvas), not a recreation from memory.
- **test_*.py** — the actual test suite this was built against. Re-run these anytime you modify the code, especially `printer_logic.py` or `excel_import.py`.

## Format Types

- **R. Triy** — casual voice, wrapped body text, ends with "filed."
- **R. Triy Memo** — formal memorandum header (name, title, real current date, optional subject line), still ends with "filed."
- **C. Maximus** — real ASCII asterisk art, centered as one block, then the text, no signoff. Minimal, deliberately.
- **BENCO Receipt** — itemized: name/qty/price columns, live subtotals, auto-computed grand total (always rounds UP to the next penny), duplicate-name detection blocks the send with a clear error, Excel import button for bulk item lists (.xlsx and .xls).
- **Mouser BOM** — Mouser-order-specific: MFR#, a truncated single-line description printed beneath it, qty x unit price, and a total that includes tariff. Has its own "Import Mouser Order..." button that reads a real Mouser order export directly (auto-detects the file via its actual header columns) — supports both .xlsx and legacy .xls, since Mouser's own export is .xls.
- **Plain** — just wrapped text, nothing else.

All text-bearing types run through a sanitization filter first: em dashes, en dashes, smart quotes, and the ellipsis character (all extremely common in AI-generated text) get converted to plain ASCII equivalents rather than printing as "?" — the printer's character set can't render them natively.

## Running It

**Requires:** Python 3.9+, with Tkinter (usually bundled; `sudo apt install python3-tk` on Debian/Ubuntu if it's missing), `openpyxl`, and `xlrd` (for legacy .xls support, needed specifically for real Mouser order exports).

```bash
pip install openpyxl xlrd
python3 printer_gui.py
```

The endpoint URL field defaults to `http://10.0.0.223:8420/print` — change it in the app if your printer box's IP is different, or edit `DEFAULT_URL` in `printer_logic.py`.

## Building a Windows .exe

```powershell
pip install pyinstaller openpyxl xlrd
pyinstaller --onefile --windowed --icon=triy_icon.ico --add-data "triy_icon_256.png;." --name "R-Triy-Printer" printer_gui.py
```

The `.exe` lands in `dist\`. `--windowed` suppresses the console window; the icon is already bundled at multiple resolutions so Windows picks the right one automatically for taskbar/desktop/Alt-Tab.

## Linux Desktop Icon

Icons don't embed into the executable on Linux the way they do on Windows — they're associated via a `.desktop` launcher file instead:

```bash
mkdir -p ~/.local/share/icons
cp triy_icon_256.png ~/.local/share/icons/triy-printer.png

cat > ~/.local/share/applications/triy-printer.desktop << 'EOF'
[Desktop Entry]
Name=R. Triy Printer
Exec=python3 /path/to/printer_gui.py
Icon=/home/YOUR_USERNAME/.local/share/icons/triy-printer.png
Type=Application
Categories=Utility;
EOF
```

## Running the Test Suite

```bash
pip install openpyxl
python3 test_gui_logic.py
python3 test_excel_import.py

# The two below need a display - use xvfb-run on a headless machine
python3 test_gui_smoke.py
python3 test_gui_excel_integration.py
```
