# server/ — Printer Endpoint (Orange Pi)

Flask app + ESC/POS formatter, running as a systemd service on `r-triy`. Receives `POST /print` with JSON, writes formatted bytes to the real serial-connected printer.

## Files

- `server.py` — the Flask app. `POST /print`, `GET /formats`, a health check, and (registered defensively) the `webui/` blueprint. Also owns the one persistent serial connection + lock and the paced chunked write (see "Serial Write" below).
- `formats/` — **every printable format lives here, one file each.** Drop-in, hot-reloaded. See "Drop-in Formats" below and the full authoring reference in `formats/WRITING-TEMPLATES.md`.
- `formatter_api.py` — the primitives (ESC/POS constants, `sanitize`, `wrap_text`, `center_block`, the money helpers, the banners). This is where the hard-won detail lives now, and it's the stable surface a template imports. Treat it as a contract.
- `formats_engine.py` — discovery, manifest validation, the declarative block interpreter, the Python-renderer loader, and the change-detecting reload.
- `formatter.py` — a thin compatibility layer: `format_message`, the `format_<type>` helpers, and re-exports of the primitives, all resolving through the engine. Kept so nothing that already imported from here had to change.
- `webui/` — optional browser UI, a faithful clone of the desktop app (`gui/`). Served by *this* Flask process so there's a single owner of the serial port. See "Web UI" below.
- `bencprint.service` — systemd unit. `User=micro`, paths under `/home/micro/benco-printer` — update both if the actual user/path ever changes.
- `test_paper_status.py` — standalone diagnostic script (not part of the automated suite) that sends raw `DLE EOT n` ESC/POS status queries to check paper-end sensor reporting. Confirmed working on the real hardware despite the printer's own manual claiming those commands are disabled — worth re-running if the printer ever gets swapped for a different unit.

## Hardware Calibration — Derived Empirically, Don't Reset Blindly

```python
LEADING_FEED = 0
TRAILING_FEED = 14
```

These aren't arbitrary. They came from physically printing test receipts and measuring the real margins with calipers:
- `LEADING_FEED = 0` still produces ~29mm of top margin — a **fixed mechanical gap** between the print head and the tear bar that no amount of code can shrink further. Confirmed by testing with genuinely zero leading feed and still seeing that margin.
- `~4.2mm per feed line` was derived by comparing two real prints at different `LEADING_FEED` values (matches the ESC/POS default 1/6" line pitch, which is a nice independent sanity check).
- `TRAILING_FEED = 14` was picked so the *visible* trailing margin (after the ~28mm mechanical gap silently eats most of it) roughly matches the same ~29mm floor the leading side is stuck at, since it can't go lower.

If this ever needs recalibrating (different printer, different paper): print something, measure the actual top and bottom margins with calipers, and use the math in this file's own comments (search `_round_up_to_cent` and the `LEADING_FEED`/`TRAILING_FEED` comment block) as the worked example. Don't just guess at new numbers.

## ESC/POS Bytes in Use

```python
ESC = b'\x1b'
INIT = ESC + b'@'          # reset printer state - sent at the start of every job
BOLD_ON / BOLD_OFF = ESC + b'E\x01' / b'E\x00'
ALIGN_LEFT/CENTER/RIGHT = ESC + b'a\x00'/b'a\x01'/b'a\x02'
feed(n) = ESC + b'd' + bytes([n])   # real-time paper feed, n lines
```

Real-time status query (used in `test_paper_status.py`, confirmed working): `DLE EOT n` = `\x10\x04\x01..4`. Bit 5 of the response byte is the documented paper-end flag per Epson's spec.

## Drop-in Formats (`formats/`)

Formats used to be hardcoded `format_*` functions in `formatter.py`. They're now files in `formats/`, discovered at runtime — adding a format is dropping in a file, removing one is deleting it, and neither needs a restart or a code change. `GET /formats` lists what's installed, with each format's declared fields, which is what lets a client build a panel for a template it's never seen.

**Two kinds, one discovery path.** Every format is a `.toml` manifest owning its identity (`type`, `label`, `order`) and its inputs (`[[fields]]`). What differs is who draws the bytes:

- **Declarative** (`plain`) — the manifest lists `[[blocks]]` (`banner`/`title`/`divider`/`wrapped`/`lines`/`right`/…) and the engine renders them. No code runs.
- **Python renderer** (`receipt`, `todo`, `mouser_bom`, `digikey_bom`) — `renderer = "python:<file>.py"`, and that module's `format(payload)` returns the complete byte stream. These four stayed as code because their output is *computation*, not layout: invoice math, duplicate guards, section-dependent bullet logic. Their bodies moved over verbatim.

**The migration was byte-identical** — every migrated format produced exactly the same bytes as before, verified against a 35-payload corpus covering every type plus 18 error cases. That was the acceptance criterion, and it's what protects the rounding invariants documented below. If you ever restructure this again, do the same thing: dump the corpus first, diff after.

**Things worth knowing before editing a template:**

- **Alignment is not auto-managed.** The printer stays in whatever alignment the previous block left it in; a block changes it only via `align = "left"` or by being inherently centered (`title`, `center_bold`, `center`). This is deliberate — it's what made byte-identical migration possible — and it's why `r_triy_memo.toml`'s `lines` block carries an explicit `align = "left"`.
- **ASCII art must use TOML literal strings (`'''`), never basic (`"""`)** — basic strings eat the backslashes. Trailing spaces in art lines are load-bearing (the block is centered on its widest line).
- **A broken template can't take the server down.** It's skipped, and the reason appears in `GET /formats`'s `errors` array. Duplicate `type`, unknown block/field kind, invalid TOML, a renderer that's missing or raises on import — all reported, never fatal.
- **Templates can share helpers.** `formats/` is on the import path, so `mouser_bom.py` and `digikey_bom.py` both `from _bom_common import format_bom`. Underscore-prefixed `.py` files with no matching `.toml` are inert. The module cache is purged on reload, so editing a helper takes effect without a restart.
- **`sanitize()` and the feed calibration live in `formatter_api.py` now.** New codepoint mappings go there. The near-identical-glyph hazard the root `CLAUDE.md` warns about is real and bit this refactor: a copy/paste silently collapsed U+03A9 and U+2126 into one. Those replacements are now written as explicit `\uXXXX` escapes with the glyph in the comment — keep them that way.

Full authoring reference (every manifest key, block kind, field kind, the Python renderer contract, the `formatter_api` surface, troubleshooting): **`formats/WRITING-TEMPLATES.md`**.

## Message Types (installed in `formats/`; `formatter.FORMATTERS` is a live view)

| type | schema | notes |
|---|---|---|
| `plain` | `{text}` | Wrapped text, nothing else. Also the fallback for an unrecognised type. Declarative (`plain.toml`, no code). |
| `receipt` | `{title?, text?, items: [{name,qty,price}], closing?, tax?}` | General-purpose itemized receipt. With `tax` it prints a `SUBTOTAL`/`TAX`/`TOTAL` breakdown; without it, a single `TOTAL`. Title and closing are both optional — omit them and neither the line nor its divider prints. |
| `todo` | `{items: [str or {text, header?, numbered?, checkbox?, checklist?}], title?, closing?}` | To-do list: a title, bold section headers, hanging-indent tasks. A header carries **two independent switches**: `checkbox:true` gives the *header itself* a `[ ] ` box (and indents its tasks 4 columns under the header text); and a task bullet style for everything beneath it until the next header — `checklist:true` → `[ ] task`, else `numbered:true` → `1.`/`2.`/… (counter resets at each header), else the `- ` dash. `checklist` wins if a payload sets both (they're one setting; both clients keep them mutually exclusive). Tasks before any header keep the dash. Plain-string items are accepted as dashed tasks. **Width cost:** `    [ ] ` leaves 32 of 40 columns before wrapping. |
| `mouser_bom` | `{title?, items: [{mfr_number,description,qty,price,tariff}], shipping?, carrier?, closing?, tax?}` | Distributor BOM, see below. `tax` is a manual dollar amount (like `shipping`) — its own `TAX` line, folded into `ORDER TOTAL`. |
| `digikey_bom` | same as `mouser_bom` | **identical layout/schema** to `mouser_bom` — both are thin wrappers over `_bom_common.format_bom`, differing only in default title (`DIGIKEY ORDER` vs `MOUSER ORDER`) and banner. See below. |

**The BENCO-branded formats are not in this repo.** `r_triy`, `r_triy_memo`, `c_maximus`, `benco_receipt` and `benco_todo` live in the private **BENCprint-BENCO-Templates** repo and install into this same `formats/` directory (where they're gitignored). `benco_receipt`/`benco_todo` share their generic counterpart's schema, so both clients reuse the `receipt`/`todo` panels for them via `PANEL_ALIASES`; the three text ones get auto-generated panels. Nothing here depends on any of them — the suites pass on a clean clone.

All of them run through the shared `sanitize()` (em/en dash, smart quotes, ellipsis → plain ASCII) via `wrap_text()`. Fields that bypass `wrap_text()` (titles, subjects) call `_sanitize()` separately — if adding a new displayed field anywhere, check whether it needs its own explicit `_sanitize()` call.

## Top-of-receipt ASCII banners

`BENCO_BANNER` / `MOUSER_BANNER` / `DIGIKEY_BANNER` are figlet-style ASCII logos (verbatim from the shared `BENCnonsense/*-ASCII.txt` files) printed at the top of certain receipts:
- **`MOUSER_BANNER` / `DIGIKEY_BANNER`** *replace* the default title text on `mouser_bom` / `digikey_bom`. A **custom** title (one the user changed from the default `MOUSER ORDER` / `DIGIKEY ORDER`, e.g. an order number) still prints bold+centered just below the banner, so order numbers aren't lost.
- **`BENCO_BANNER`** is used only by the private BENCO templates (`benco_receipt` above its title, `r_triy_memo` above `M E M O R A N D U M`, `benco_todo` above its title). It stays here in `formatter_api.py` as a shared graphical asset so `art = "BENCO"` resolves without those templates carrying their own copy — deliberately **not** used by any format this repo ships.

**They must be centered as a whole block via `_center_block`, NOT with ESC/POS `ALIGN_CENTER`.** The printer centers on printable content and *drops leading spaces*, which skews art whose top row is indented (all three banners' row 1 has 3 leading spaces that are load-bearing for alignment) — Ben caught exactly this in a test print. `_center_block` computes one left pad from the widest line and prepends it to every line under `ALIGN_LEFT`, preserving each line's internal/leading spacing. Same technique as the C. Maximus asterisk block. Tested in `test_formatter.py` (#87–89): banner presence per template, verbatim block-centering (leading spaces intact), and the replace-default-but-keep-custom title behavior. The banners are hardcoded constants (not read from the network share) so the Pi never depends on that share at print time.

## `mouser_bom` / `digikey_bom` — Real Invoice Math, Not Guessed

**Shared body.** `format_mouser_bom` and `format_digikey_bom` are one-line wrappers over `_format_bom(payload, default_title, kind)` — same schema, same layout, same math; only the default title differs (`MOUSER ORDER` / `DIGIKEY ORDER`). A test asserts they produce byte-identical output for the same payload. If a third distributor shows up, add another wrapper, don't copy the body. (DigiKey's real export predates tariffs, so its items come in with `tariff=0`; the format already renders a 0-tariff line plainly.) Everything below about invoice-matching math applies to both.

This format exists specifically to match a real distributor order invoice number-for-number, not just to look plausible. Two rounding lessons, both learned the hard way against a real invoice screenshot:

1. **Merchandise rounds to the nearest cent; the tariff total is kept to 3 decimals; then they're summed with shipping and the grand total is rounded (up) once.** Two forces here, and the balance shifted once:
   - Originally *both* merch and tariff were rounded to the nearest cent *before* summing, because a real invoice's totals are built from its own already-rounded subtotals (summing the exact unrounded values first was a penny off from the real invoice in testing).
   - Then Ben's rule: **"keep 3 decimal places until the grand total, because tariffs often have fractions of a cent."** So tariff is now rounded to *3* decimals (not 2) before summing — its tenth-of-a-cent precision is carried all the way to the grand total instead of being dropped per-subtotal. Merchandise still rounds to 2 (retail prices are clean). The `TARIFF:` summary line and each tariff-inclusive *line total* now print at up to 3 decimals (trailing zeros trimmed, so a clean value still reads as plain cents). See `_fmt_precise(v, places=3)`.
   - Net effect on invoice-matching: for the real fixture (`mouser_real.xls`) the tariffs happen to sum to an exact cent (`$11.74`), so `test_formatter.py`'s real-invoice test (#60) still matches to the penny. For synthetic sub-cent tariffs the grand total can now be a cent higher than the old 2-decimal-tariff computation (e.g. tests #48, #55) — that's the intended trade for sub-cent accuracy, not a regression.

2. **Per-line tariff display: "don't round until the end."** Originally the per-item line showed only `qty x price` with tariff silently folded into the total — a real user complaint ("4 x $2.15 is not $11.87, where's the tariff?"). An early fix (round tariff-per-unit to 2 decimals, recompute the line total from that) *looked* right but created a new, subtler bug: a single-item receipt's line total could then disagree by a cent with that same receipt's own summary Order Total, since rounding tariff before multiplying diverges from the exact math the summary uses. The fix: show tariff-per-unit at its **real natural precision** (`_fmt_precise()`, e.g. `$0.817` not `$0.82`), and compute the line total from the true exact `price + tariff`. Following lesson #1's 3-decimal change, the line total itself now also prints at up to 3 decimals (`_fmt_precise(v, 3)`, e.g. `$11.868`), so no tariff precision is lost before the grand total. **The invariant to preserve** (tested directly — `test_formatter.py`, search "REGRESSION GUARD"): the printed `MERCHANDISE + TARIFF` must hand-verify *exactly* against the sum of the line totals, and the `ORDER TOTAL` must equal that sum rounded **up** to a payable cent. So the line total and ORDER TOTAL can now legitimately differ by a fraction of a cent (the final round-up) — every displayed number still reconciles, but don't expect line-total == ORDER-TOTAL for a single-item receipt anymore.

3. **Grand totals always round *up*** (`_round_up_to_cent`), never to nearest — a deliberate house rule, not a Mouser convention. Has a float-noise guard (rounds to 6dp before ceiling) since naive ceiling on a value like `2.0000000000000004` would wrongly bump a clean `$2.00` to `$2.01`.

4. **Real Mouser column names**, confirmed against an actual order export (`Mfr. #:`, `Desc.:`, `Order Qty.`, `Price (USD)`, `Tariff: Price (USD)`) — this is what `gui/excel_import.py`'s Mouser-specific parser looks for. See `gui/CLAUDE.md` for the header-normalization gotcha that bit this once already. **Tariff column has two names:** a finalized order uses `Tariff: Price (USD)`; a not-yet-settled one uses `Estimated Tariff Price (USD)` instead. The parser prefers the finalized one and falls back to the estimate (rather than reading tariff as 0) — confirmed against real exports of both kinds. If Mouser ever adds a third variant, extend `TARIFF_HEADERS` in `import_mouser_bom`.

5. **Per-item line layout: `  QTY: n x (price + tariff)` then the subtotal on its OWN right-aligned line beneath.** The parentheses make the PEMDAS explicit (`qty x` the *sum*), and the breakdown is indented by `DESC_INDENT` to match the description above it, so an item's lines read as one block under its MFR#. The subtotal is deliberately always on its own line (per Ben — "embrace the CVS receipt"): uniform for every item whether or not it has a tariff, and it sidesteps the 40-col width problem entirely since the breakdown never shares a line with the total. The breakdown itself only wraps if it *alone* exceeds 40 cols (a pathological qty/price combo), which drops its indent — acceptable there. So every item is: MFR# line, optional description line, breakdown line(s), subtotal line. Preserve the invariant: tests #76-78 (`test_formatter.py`) assert nothing ever exceeds 40 cols *and* no value is silently cut. If you change the line format, re-check the width math against those.

## Serial Write — Paced, Persistent, Never Closed Per Job

`send_to_printer` is more careful than "open, write, close" for reasons learned the hard way against the real hardware (long receipts kept losing their tail — bottom divider, closing line, trailing feed — while short ones were fine):

- **One persistent `serial.Serial`, reused across jobs, guarded by a `threading.Lock`.** Closing the port per job drops DTR while the slow dot-matrix printer is still working through its buffer; keeping it open avoids that. The lock matters because Flask's dev server is threaded and two jobs must not interleave on the one port.
- **Writes are paced in small chunks** (`CHUNK_SIZE`/`CHUNK_DELAY`, ~160 B/s). The real root cause of the truncation was **buffer overflow**: this unit's DTR/DSR hardware flow control does *not* effectively pace it, so a long job sent in a burst overruns the printer's input buffer and the overflow is dropped. Software pacing bounds the in-flight data regardless of whether the flow-control wire works. If a receipt ever still truncates, lower the `160` (slow down); if prints feel needlessly slow and nothing truncates, raise it. The formatter bytes were verified complete throughout — this is purely a transport problem.
- Because a big BOM now legitimately takes tens of seconds to hand off, the client timeout in `gui/printer_logic.py` was bumped to 300s.

## Web UI (`webui/`)

A browser-based clone of the desktop app, so a phone/tablet/laptop on the LAN can print without installing the `.exe`. It's **additive** — the `.exe` and `gui/` are untouched, and the whole thing is registered defensively in `server.py` (a `try/except` around `app.register_blueprint`) so the core print API still serves even if the UI can't load.

- **Same process, same port (8420).** Deliberately *not* a second service: only one process may own `/dev/ttyUSB0`, and same-origin means no CORS/proxy. Browse to `http://r-triy:8420/`.
- **The format picker is rendered server-side** from `formats_engine.manifests()` — `index.html` loops over them, so a dropped-in template reaches the page with no JS involved and no empty-picker flash. Option **values are message types**, not display labels (they used to be labels, mapped through a `TYPE_MAP` constant that no longer exists). `app.js` then fetches `GET /formats` for each format's *field list*, which is what it builds panels from, and a **refresh** button re-reads it without a page reload.
- **Formats without a hand-built panel get a generated one.** `NATIVE_PANELS` in `app.js` lists the eight that have bespoke markup; anything else is built at runtime from its declared fields into `#dynamic-panel` (`buildDynamicPanel`), and sent via `buildDynamicPayload` — a hand-mirrored copy of `printer_logic.build_dynamic_payload`. **`webui/test_app_js.js` runs both against the same fixtures** (in a `vm` context with a small DOM stub) precisely so the two can't drift apart; it needs `node`, and it's the only optional suite here.
- **Remembered field defaults ("taglines")** are mirrored here too — `app.js`'s `rememberDefault`/`rememberedDefault`/`fieldDefaultValue` back the ★ buttons beside each closing line, persisting to `localStorage` (`bencprint:prefs`) in the **same nested JSON shape** the desktop writes to its prefs file (`{"field_defaults": {"<scope>": {"<name>": "<value>"}}}`). Keyed by `(scope, name)` so the receipt/BOM tagline (`SCOPE_RECEIPT`) and the to-do tagline (`SCOPE_TODO`) are remembered *separately*; generated formats scope by their own type. Purely client-side — the server never sees it. `test_app_js.js` asserts the persisted JSON matches what `printer_logic` produces. See `gui/CLAUDE.md`'s "Remembered Field Defaults" for the full picture.
- **Printing reuses `POST /print`.** The frontend (`static/app.js`) builds the exact JSON shape `gui/printer_logic.py`'s `build_payload` produces; `formatter.py` validates it. The live-total math (3-decimal tariff, round-up order total) is ported to JS and matches the formatter.
- **Blueprint static path is `/webui-assets`, NOT `/static`** — the Flask app already owns `/static` for its own default folder and would shadow the blueprint's assets (they'd 404). `index.html` references them via `url_for`, so the path tracks automatically.
- **Excel import/export (`/upload`, `/export`) reuses `gui/excel_import.py` verbatim** via a `sys.path` insert to `../../gui` — the same tested parser the desktop uses. It's a **soft dependency**: if `gui/excel_import.py` or `openpyxl`/`xlrd` aren't importable, `EXCEL_AVAILABLE` is False, those endpoints return 501, and the frontend hides the Import/Export buttons. **So to get Excel working on the Pi you must also deploy `gui/excel_import.py` and `pip install openpyxl xlrd`** — the core print path needs neither.

## Duplicate Detection

Both `benco_receipt` and `mouser_bom` reject the whole print job (raise before any output is built) if two items share a name/MFR# — case-insensitive. Keyed on name for one, MFR# for the other, since that's the real unique identifier in each context. Deliberately does *not* trigger on two items that both got skipped for `qty<=0` — check `test_formatter.py` for that specific edge case if modifying the skip/dedup ordering.

## Deploying

**The easy path is the installer** (`install.sh` at the repo root, or the curl one-liner below). It creates the venv, installs deps (adding the `tomli` backport automatically on Python < 3.11), copies the server + generic formats + web UI + Excel parser, optionally installs the systemd unit (`--service`), and verifies the engine loads every format. It works locally, or against the Pi over ssh (`--host micro@r-triy`).

```bash
# On the Pi, base server in one line (public repo, no auth needed):
curl -fsSL https://raw.githubusercontent.com/bropple/BENCprint/main/pi-setup.sh | bash -s -- --service
# The private BENCO templates are a second step - see that repo's install-templates.sh.
```

The manual steps below are the same thing by hand, for when you're changing just a file or two.

**Nothing ever needs deleting on the Pi** — the formats refactor only added files (`formatter_api.py`, `formats_engine.py`, `formats/`); it removed none.

**Check the Pi's Python first.** Reading `formats/*.toml` needs `tomllib`, which is stdlib only from **3.11**. On an older Armbian python3, install the backport — `formats_engine` falls back to it automatically and its import error tells you so:

```bash
ssh micro@r-triy '~/benco-printer/bin/python3 -c "import tomllib" || ~/benco-printer/bin/pip install tomli'
```

```bash
cd server
# Make the target dirs first - scp -r into an EXISTING dir nests it
# (~/benco-printer/formats/formats), which is the classic way to break this.
ssh micro@r-triy 'mkdir -p ~/benco-printer/formats ~/benco-printer/webui/static ~/benco-printer/webui/templates ~/benco-printer/gui'

# Core print server (engine + endpoint):
scp formatter.py formatter_api.py formats_engine.py server.py micro@r-triy:~/benco-printer/
# The formats themselves — contents, not the folder:
scp formats/*.toml formats/*.py micro@r-triy:~/benco-printer/formats/
# Web UI (blueprint + template + assets):
scp webui/__init__.py micro@r-triy:~/benco-printer/webui/
scp webui/templates/index.html micro@r-triy:~/benco-printer/webui/templates/
scp webui/static/* micro@r-triy:~/benco-printer/webui/static/
# Excel import/export in the web UI also needs the desktop parser + libs on the Pi:
scp ../gui/excel_import.py micro@r-triy:~/benco-printer/gui/
ssh micro@r-triy '~/benco-printer/bin/pip install openpyxl xlrd'
ssh micro@r-triy 'sudo systemctl restart bencprint'

# Verify: the engine loaded every template and reported no broken ones.
curl -s http://r-triy:8420/formats | python3 -m json.tool | head -20
```

**Adding or changing ONE template later is just the file — no restart:**

```bash
scp formats/shop_note.toml micro@r-triy:~/benco-printer/formats/
```

`webui/`'s soft import finds `excel_import.py` by searching a few candidate locations (`../gui`, `../../gui`, `..`) and using whichever actually contains it — so it works in **both** the repo (`server/webui/` → `../../gui`) and the flattened Pi deployment (`~/benco-printer/webui/` → `../gui`, since `server.py` lives at the app root there, not under a `server/` subdir). Hard-coding a single depth previously broke Excel silently on the Pi (`../../gui` resolved to `~/gui`), just hiding the Import/Export buttons — if they're ever missing again, check the journal for `[webui] Excel import/export disabled: …`, which prints the exact reason (`EXCEL_IMPORT_ERROR`). Without the parser (or `openpyxl`/`xlrd`), the print server and manual-entry web UI still work; only Excel import/export is disabled.

Test suite: `python3 test_formatter.py && python3 test_formats_engine.py && python3 test_server.py && python3 webui/test_webui.py` (all mock `serial.Serial` only — everything else, including Flask's real request handling and real Excel I/O against the genuine fixture, runs for real). Several tests reach into `../gui` (Mouser parser / Excel) and `../test-data` (the real fixture file) via relative paths — run them from inside `server/`, not the repo root. `test_formats_engine.py` mocks nothing at all: it loads the eight real templates, then builds genuine template files in a temp directory and points the engine at it, because "drop a file in and it appears" is only provable against a real filesystem — including the live add/edit/delete cases and every malformed-template failure mode.
