# gui/ — Desktop Client

Tkinter app for sending print jobs without fighting `curl`/PowerShell quoting. Talks to `server/` over plain HTTP.

## Files

- `printer_gui.py` — the app. `ItemRow` / `MouserItemRow` / `TodoItemRow` for the hand-built tables, `DynamicItemRow` / `DynamicPanel` for generated ones, `PrinterApp` for everything else.
- `printer_logic.py` — pure request-building/network logic, **deliberately has zero Tkinter import** so it's testable without a display. `build_payload()` is the single source of truth for turning raw GUI state into a valid server payload; if adding a new field anywhere, it goes through here, not scattered into GUI event handlers. Also owns format discovery (`resolve_formats`) and `build_dynamic_payload()`, the same-source-of-truth rule applied to server-defined formats.
- `excel_import.py` — reads/writes `.xlsx`/`.xls` for both formats. See below, this file has real accumulated gotchas.
- `triy_icon.ico` / `triy_icon_256.png` — rendered directly from the *actual* game sprite code (`benco-match-filed.html`'s `drawPieceVector`/`drawVisor`) via a real headless `node-canvas` render, not redrawn from memory. If the game's colors/shape ever change, regenerate from the real source rather than hand-editing the PNG.

## Where the Format List Comes From

**Not from this folder.** Formats are drop-in files on the server (`server/formats/`), so the app asks it — `GET /formats`, derived automatically from the configured `/print` endpoint by `formats_url()`. The dropdown shows whatever the server currently has, and there's a **refresh** button beside it for picking up a template dropped in since launch.

The startup sequence is deliberately ordered so the window *always* opens instantly and *always* works:

1. Build the dropdown from the **on-disk cache** (`~/.cache/bencprint/formats.json`, `%APPDATA%\BENCprint\formats.json` on Windows), or the **built-in eight** (`BUILTIN_FORMATS`) if there's no cache yet.
2. *Then* ask the server on a **daemon thread**, applying the result via `root.after` — Tk isn't thread-safe, so nothing touches a widget off the main thread. A dead server costs a status line, not a frozen window.

`resolve_formats()` returns `(formats, errors, source)` where source is `server`/`cache`/`builtin`; `errors` is the server's own list of templates that failed to load, surfaced in the status line so "my new template isn't in the list" says why.

**`PrinterApp(root, discover=False)`** skips step 2 — only tests pass it, so the suite never touches the network.

## Two Kinds of Panel

- **Hand-built** (`NATIVE_PANEL_TYPES` — the eight that ship): the frames described below. They stay hand-built because their behavior isn't inferable from a field list — live totals matched to the formatter's rounding, Excel import/export with real parsers, layouts tuned against actual printed output.
- **Generated** (`DynamicPanel`): everything else. The manifest's `[[fields]]` say what the format takes, and each `kind` maps to a widget — `line`/`money`/`number` → Entry, `multiline` → Text, `choice` → Combobox, `items` → a column table built from the declared `columns` (with live totals when the field declares `totals`), `todo_items` → the task/header row editor. A wide text column (width ≥ 24, i.e. a description) drops to its own line under the row, the same shape `MouserItemRow` uses.

Sending a generated panel goes through `build_dynamic_payload()` in `printer_logic.py`, **not** `build_payload()`. `server/webui/static/app.js` has a hand-mirrored copy of that function; `server/webui/test_app_js.js` runs both against the same fixtures so they can't silently diverge.

## Panel Architecture

Mutually-exclusive panels (`text_frame`, `receipt_frame`, `mouser_frame`, `digikey_frame`, `todo_frame`, plus `dynamic_frame` for generated ones) toggled by `_on_type_change()`, all children of `root` directly (not nested under a container frame). **Known Tkinter gotcha already fixed once:** `pack_forget()` + `pack()` on a widget re-adds it at the *end* of the current packing order, not back to its original slot. This silently reordered the send button below whichever panel was last toggled. Fixed by packing the send button (and the format dropdown above it) **once, early, before any of the panels are ever packed** — so it's structurally immune to the dynamic show/hide cycling below it. If adding a new always-visible control, pack it in that same early block, not inside one of the toggled panels.

**Row reordering** relies on that same pack ordering quirk, deliberately: every editable row class (`ItemRow`/`MouserItemRow`/`TodoItemRow`) has ▲/▼ buttons (`_pack_move_buttons`) that call `PrinterApp._move_row(row, delta, items)`, which swaps the entry in its backing list and then `pack_forget()`s + re-`pack()`s **every** row in the new list order. So the on-screen order always follows the list. The web UI mirrors this with `mkMove()` re-`append`ing DOM rows. This is how you reorder an entry without retyping it.

## Building the Windows `.exe`

```powershell
pip install pyinstaller openpyxl xlrd
pyinstaller --onefile --windowed --icon=triy_icon.ico --add-data "triy_icon_256.png;." --name "R-Triy-Printer" printer_gui.py
```

**The `--add-data` flag is not optional.** `--icon` only sets the compiled `.exe`'s own file-level icon (Explorer/taskbar when not running). The *running app's* window icon is set in code via `root.iconphoto()`, which needs the PNG bundled as a data file and located at runtime via `resource_path()` (checks `sys._MEIPASS`, PyInstaller's extraction dir, falling back to the script's own directory when run unpackaged). Omit `--add-data` and the app still runs fine — it just silently falls back to Tkinter's default feather icon, no error.

## Excel Import/Export (`excel_import.py`)

Parsers with genuinely different philosophies, matching the receipt types:

- **`import_items_from_xlsx`** — fuzzy header matching (`NAME_HEADERS`/`QTY_HEADERS`/`PRICE_HEADERS` sets) against whatever a real-world spreadsheet happens to call its columns. For `receipt` (and the private `benco_receipt`, which shares its schema).
- **`import_mouser_bom`** / **`import_digikey_bom`** — exact match against each distributor's real column names, not fuzzy. For `mouser_bom` / `digikey_bom`. Auto-detected via `looks_like_mouser_export()` (`Mouser #:` + `Mfr. #:`) / `looks_like_digikey_export()` (`DigiKey Part #` + `Manufacturer Part Number`). Both delegate row→item extraction to the shared `_extract_bom_items()` (same {mfr,desc,qty,price,tariff} shape), differing only in column names and one flag: DigiKey passes `warn_no_mfr=False` so its trailing **`Subtotal` footer row** (no part number) is skipped quietly rather than warning on every import.
- **`import_benco_todo`** — one column of task text (matched via `TODO_HEADERS`, or the first column if no recognizable header), plus optional `Header` / `Numbered` / `Box` / `Checklist` flag columns that turn a row into a section header and set its style. Returns task strings and `{text, header, numbered, checkbox, checklist}` dicts. For `todo` (and the private `benco_todo`, which shares its schema). `export_benco_todo` writes exactly those columns back. **Every flag column is optional on import** — a file predating any of them (or a bare one-column task list) reads exactly as it always did, with the missing flags coming back `False`, which `test_excel_import.py` pins down explicitly.

**A real bug worth knowing about if touching header matching:** `_normalize()` strips *all* trailing `.`/`:` characters via `rstrip()`, not just one. `"Desc.:"` normalizes all the way down to `"desc"`, not `"desc."` — cost a debugging pass the first time, since the fingerprint set and the column-lookup code both initially assumed one trailing char would survive. If adding new exact-match column names, verify what they actually normalize to (`python3 -c "from excel_import import _normalize; print(_normalize('Your Header:'))"`) rather than assuming.

**`.xlsx` (openpyxl), legacy `.xls` (xlrd), and `.csv` (stdlib `csv`) are all supported**, dispatched by file extension in `_read_rows()`. This matters because the distributors' own exports differ: **Mouser's is `.xls`**, **DigiKey's is `.csv`** — both confirmed against real downloaded order files. `xlrd` returns blank cells as `''`, `openpyxl` returns `None`, `csv` returns `''` — code that checks for blank rows/cells needs to handle both (`if all(c in (None, '') for c in row)`, not just `c is None`). A `.csv` has no sheets, so `read_meta_sheet()` short-circuits to `{}` for it (round-trip *exports* are always `.xlsx`, which do carry a `Meta` sheet).

## Remembered Field Defaults ("taglines")

A user can set a **default they want remembered** for a field — chiefly the **closing line** (their house tagline) — so it pre-fills on every launch instead of starting blank. Lives in `printer_logic.py` (so it's testable with no Tkinter): `load_prefs`/`save_prefs`, `remembered_default(scope, name)`, `remember_default(scope, name, value)` (empty value clears it), and `field_default(scope, field)` — which returns the remembered value if set, else the template's declared `default`.

- **Keyed by `(scope, field name)`, so taglines are remembered per group** — you can have a *different* one for receipts vs to-dos. The scopes: `SCOPE_RECEIPT` (`"receipt"`) covers the receipt + both BOM panels, which share one `closing_var` in the desktop app so they share one tagline; `SCOPE_TODO` (`"todo"`) is the to-do list's own (future-tense) tagline; a **generated format uses its own message type as the scope**, so each custom format remembers its fields independently. The two scope constants are exported from `printer_logic` so the app and tests agree on them.
- **Storage:** a JSON prefs file under the config dir (`~/.config/bencprint/prefs.json`, `%APPDATA%\BENCprint\prefs.json`), shape `{"field_defaults": {"<scope>": {"<name>": "<value>"}}}`. Deliberately the config dir, *not* the cache dir where the format list lives — one is a preference, the other is disposable. A scope emptied of all fields is dropped, so cleared entries don't linger.
- **UI:** a small **★** button beside each closing line (and beside every `line` field in a generated panel). It remembers that field's current value as the default *for its scope*; an empty value clears it. `_add_default_star(parent, var, scope, name, on_saved)` in `printer_gui.py` builds it.
- **The web UI mirrors this exactly** in `localStorage` (`server/webui/static/app.js`: `rememberDefault`/`rememberedDefault`/`fieldDefaultValue` all take a scope, key `bencprint:prefs`, same `SCOPE_RECEIPT`/`SCOPE_TODO` constants) — the *same nested JSON shape* as the desktop prefs file. `test_app_js.js` asserts the persisted JSON matches what `printer_logic` writes, so they can't drift.
- The desktop **to-do panel gained a closing-line field** as part of this (it had none before), so its remembered tagline applies to to-do lists too. It round-trips through the `Meta` sheet on Excel export/import like the other closing lines.
- The remembered value only **pre-fills the input** — it's not sent to the server or baked into any template. Leaving a field blank still lets the template apply its own default at print time, exactly as before.

## Round-Trip Export (Meta Sheet Pattern)

`export_benco_receipt()` / `export_mouser_bom()` write items using the *exact same headers* their corresponding import function already reads — the Mouser export deliberately includes an empty `Mouser #:` placeholder column purely so `looks_like_mouser_export()` still fingerprint-matches the file on reimport. Fields that don't fit the item-list shape (title, shipping, carrier, closing, note, tax) go on a separate `Meta` sheet as key-value rows, read back via `read_meta_sheet()`. A file with no `Meta` sheet (i.e. anything not exported by this tool) still imports exactly as it always did — this is additive, not a format change.

If adding a new exportable field: add it to the relevant `export_*` function's `Meta` sheet block, add the restore logic to the matching `import_*_excel()` GUI handler (search for `meta.get(...)` calls), and add it to `build_payload()` in `printer_logic.py`. All three need updating together or the round trip silently drops the new field. The manual **sales tax** field (added to both templates) is the worked example: it touches `export_*` (Meta), the `import_*` GUI restore, `build_payload`, the live-total recalc in *both* clients (`printer_gui.py` + `server/webui/static/app.js`), and the formatter — a new money field really does span every layer.

## Testing

```bash
pip install openpyxl xlrd
python3 test_gui_logic.py        # pure logic, no display needed
python3 test_excel_import.py     # real file I/O, no display needed
xvfb-run -a python3 test_gui_smoke.py               # needs a display (or Xvfb)
xvfb-run -a python3 test_gui_excel_integration.py    # needs a display (or Xvfb)
```

Run these from inside `gui/` — `test_excel_import.py` and `test_gui_smoke.py` both reference the real fixture file at `../test-data/mouser_real.xls` via a relative path.

Every `PrinterApp` in the smoke tests is constructed with `discover=False`, so the suite never calls out to a server. Format discovery itself is covered in `test_gui_logic.py` with a mocked `urlopen` (server / cache / built-in fallbacks), and the generated panels are driven for real in `test_gui_smoke.py` — built from a manifest, rows added and reordered, live totals checked against the formatter's rounding, then actually sent.

The smoke tests actually instantiate `PrinterApp` under a real (headless) Tk root and drive real widgets — not just unit-testing the logic layer in isolation. This caught real bugs (a price-precision-loss bug on Excel import, the send-button reordering) that pure logic tests wouldn't have.
