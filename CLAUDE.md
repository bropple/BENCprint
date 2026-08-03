# BENCO Receipt Printer Pipeline

A real, physical dot-matrix receipt printer (Epson TM-U325D, ESC/POS, no autocutter) wired to an Orange Pi Zero 3, driven by a Flask endpoint, fed by a Tkinter desktop app. Started as a joke about a fictional company's receipt-only AI assistant; became a genuinely working, well-tested piece of hardware/software.

## Repo Layout

```
server/     Runs on the Orange Pi. Flask + format engine + systemd service. Also hosts an optional browser UI (server/webui/). See server/CLAUDE.md.
  formats/  Every printable format, one file each. Drop-in and hot-reloaded — see server/formats/WRITING-TEMPLATES.md.
            Public formats only: plain, receipt, todo, mouser_bom, digikey_bom.
gui/        Desktop client (Windows/.exe or Linux). Tkinter app + Excel import/export. See gui/CLAUDE.md.
tools/      Standalone HTTP clients (import nothing from server/ or gui/). text2checklist.py: plain text or freeform prose (via a local Ollama model) -> a printed `todo` list. See tools/README.md.
test-data/  Synthetic distributor fixtures (real column names, invented parts) shared by both sides' test suites.
backup/     Local snapshots taken before large refactors. Gitignored, never deployed.
```

**[`API.md`](API.md)** (repo root) documents the HTTP `POST /print` API for *external* callers — scripts, an "R. Triy" LLM agent, anything that wants to drive the printer directly rather than through the desktop/web clients. Keep it in sync when message types or payload schemas change.

The **desktop** client and server are fully independent code-wise — `gui/printer_gui.py`/`printer_logic.py` have zero imports from `server/` and vice versa, communicating only at runtime over plain HTTP: a JSON payload POSTed to `http://<pi-ip>:8420/print`, which the server formats into ESC/POS bytes and writes to the serial port. The `.exe` build path and desktop workflow are entirely self-contained.

**One deliberate exception:** the optional web UI (`server/webui/`) *reuses* `gui/excel_import.py` for its Excel import/export, via a runtime `sys.path` insert (the same cross-folder reach `server/test_formatter.py` already uses for the Mouser parser). It's a **soft** dependency — absent `gui/` or the Excel libs, the web UI still runs, minus those buttons — but it does mean the two folders are no longer *strictly* import-isolated once the web UI is in play. Prefer keeping new shared parsing logic in one place and reusing it, rather than duplicating it across the halves.

## Two Repos: Public Engine, Private Templates

**This repo is the public one and contains no BENCO templates.** It ships the engine, the generic formats (`plain`, `receipt`, `todo`, `mouser_bom`, `digikey_bom`) and both clients. The BENCO-branded templates — `r_triy`, `r_triy_memo`, `c_maximus`, `benco_receipt`, `benco_todo` — live in the private **BENCprint-BENCO-Templates** repo.

- They **install into `server/formats/`**, where this repo's `.gitignore` lists them by name, so they're present and working locally while never being committed here. `BENCprint-BENCO-Templates/install.sh` puts them there (`--dev` for a local checkout, `--host user@host` for the Pi, and it sets up the venv and dependencies too).
- **Nothing here depends on them.** Both halves of the suite pass on a clean clone; the assertions that exercise the branded formats moved to that repo's `test_benco_templates.py`. When touching shared code, check it *both* ways — with the templates installed and without.
- **The GUI keeps its BENCO branding** (window title, header, the R. Triy icon). The split is about *templates*, not the app's identity.
- `benco_receipt` / `benco_todo` share the schema of `receipt` / `todo`, so both clients reuse those hand-built panels for them via `PANEL_ALIASES`. The three text-only branded formats get auto-generated panels from their declared fields, which is exactly what any drop-in template gets.
- **The real distributor order exports** (genuine invoices) also live in the private repo. The public suite runs against synthetic `test-data/*_sample.*` fixtures built with the real column names, so the parsers are still tested against the shapes that matter.

## The Actual Hardware

- **Printer:** Epson TM-U325D. Confirmed: 9600 baud, 8N1, **DTR/DSR hardware flow control** (the setting most likely to be silently wrong if a fresh serial connection doesn't work). No autocutter — manual tear bar only. 40-column print width, ASCII character set only (no Unicode).
- **Host:** Orange Pi Zero 3 (Armbian), hostname `r-triy`, running the Flask server as a systemd service (`bencprint.service`).
- **Serial adapter:** FTDI-chip USB-serial, shows up as `/dev/ttyUSB0` on Linux (a different chip family than CDC-ACM, which would show as `/dev/ttyACM0` — don't assume the device path without checking `dmesg`/`lsusb` first if the adapter ever changes).

## Cross-Cutting Lessons (apply to both halves)

- **The printer can't render em/en dashes, the Unicode minus sign (`−` U+2212, a real negative like `−11.7V`, distinct from a hyphen), smart quotes, ellipsis, arrows (→ ← ↔ ⇒ ⇐), or electronics symbols (Ω/ohm→`Ohm`, ±→`+/-`, μ/µ→`u`)** — all common in AI text and real BOM descriptions. `_sanitize()` in `server/formatter.py` maps them to plain ASCII before printing, rather than letting them fall through to a generic `?`. Add new mappings there. Watch for near-identical glyphs that are actually different codepoints: `−`(U+2212) vs `-`(hyphen) vs en/em dash; Ω is U+03A9 *and* U+2126; μ is U+03BC *and* U+00B5 — handle each.
- **"Don't round until the end."** Repeated theme across this whole build: whenever a computed total is built from several component numbers, round the *components* to display precision if they're independently displayed, but never round an *intermediate* value that still needs to be multiplied or summed further — do that arithmetic on the true exact values and round exactly once, at final display. Getting this backwards produces numbers that don't hand-verify against each other (a line's own displayed math not matching the line's own total; a summary section not matching individual line totals). See `server/CLAUDE.md` for the specific history of getting this wrong, then right.
- **Test against real data, not just synthetic examples.** `test-data/mouser_real.xls` (a genuine Mouser order export) and `test-data/digikey_real.csv` (a genuine DigiKey one) are referenced by tests in *both* `server/` and `gui/` (via relative paths — `gui/` needs them directly, `server/test_formatter.py` reaches into `../gui` to reuse the parser and `../test-data` for the files). Several real bugs were only found by testing against these actual files and an actual printed-receipt photo — synthetic fixtures alone didn't surface them (header-normalization edge cases, a rounding-order mismatch that only shows up with real fractional-cent tariff values, DigiKey's `.csv`-with-a-`Subtotal`-footer shape, etc.). If touching BOM-related code, prefer testing against these real files over hand-written fixtures where possible.
- **Testing philosophy throughout:** mock only the actual hardware/network boundary (`serial.Serial`, `tkinter.filedialog`, `urllib.request.urlopen`) — everything else runs for real, including actually instantiating the Tkinter app under Xvfb for GUI tests rather than only unit-testing pure logic in isolation.

## Where to Look for What

- Want to add a new message type / change what gets printed? → **`server/formats/`** — one file per format, dropped in and picked up live. Read `server/formats/WRITING-TEMPLATES.md` first; it's the complete reference. Simple text formats are declarative TOML with no code; formats whose output is real computation use a `renderer = "python:<file>.py"` escape hatch. (A new distributor BOM like DigiKey is still a thin wrapper over the shared `_bom_common.format_bom` + a parser + a mirrored panel in both clients — see `mouser_bom`/`digikey_bom`.)
- Want to change a printing *primitive* (a new Unicode→ASCII mapping, a money helper, the feed calibration)? → `server/formatter_api.py`. Every format depends on it, so it's a contract.
- Want to change the desktop app / add a GUI field? → `gui/CLAUDE.md`, `gui/printer_gui.py`
- Want to change the **browser** UI? → `server/CLAUDE.md`'s "Web UI" section, `server/webui/`. **A new field on one of the eight built-in formats still needs updating in both clients** (`gui/printer_gui.py` and `server/webui/static/app.js`) plus `build_payload`'s shape — those panels intentionally mirror each other. A field on a *new* format needs neither: both clients build a panel from what `GET /formats` declares.
- **Both clients get their format list from the server** (`GET /formats`), so a template dropped into `server/formats/` appears in the desktop app and the web UI without either being rebuilt. Formats with no hand-built panel get one generated from their declared fields. The desktop app caches the list to disk and falls back to a built-in eight, so it still opens and prints offline. The generated-panel payload builder exists in both languages (`printer_logic.build_dynamic_payload` / `app.js`'s `buildDynamicPayload`) and `server/webui/test_app_js.js` tests them against shared fixtures so they can't diverge.
- Want to change how Excel import/export works? → `gui/CLAUDE.md`, `gui/excel_import.py` (shared: the desktop app *and* the web UI both use it)
- Deploying to the actual Pi? → `server/CLAUDE.md`'s Deploying section (note the extra steps if deploying the web UI + its Excel support)
- Building the Windows `.exe`? → `gui/CLAUDE.md`'s PyInstaller section
