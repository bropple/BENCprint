# BENCO Receipt Printer — HTTP API

How to make any program print to the physical receipt printer by POSTing JSON to
the Flask server. This is the same endpoint the desktop `.exe` and the web UI
use; there is nothing special about them. Written so an LLM (e.g. an "R. Triy"
agent) or a script can drive the printer directly. See the bottom section for
LLM-specific guidance.

- **Base URL:** `http://r-triy:8420` (hostname on the LAN) — or by IP, e.g.
  `http://10.0.0.223:8420`. Port **8420**.
- **Scope:** LAN only. **No authentication** — anyone who can reach the host can
  print. Don't expose it to the internet.
- **The printer is a real, slow dot-matrix unit**: 40 columns wide, ASCII only.
  Keep jobs to a sensible length; a long one physically takes tens of seconds to
  print (the server paces the bytes so nothing is dropped).

---

## Endpoints

### `POST /print`
Formats the JSON payload into ESC/POS bytes and prints it.

- **Request:** header `Content-Type: application/json` is **required** (the
  server rejects anything else as invalid JSON), body is a JSON object with a
  `type` field plus that type's fields (see below).
- **Responses:**
  | Status | Body | Meaning |
  |---|---|---|
  | `200` | `{"status": "printed", "type": "<type>"}` | Printed. |
  | `400` | `{"error": "request body must be valid JSON"}` | Missing/invalid JSON or wrong Content-Type. |
  | `400` | `{"error": "formatting failed: <reason>"}` | Payload was valid JSON but failed validation (empty text, duplicate item, non-numeric price, etc). The `<reason>` is human-readable — surface it. |
  | `500` | `{"error": "printer write failed: <reason>"}` | Reached the printer but the serial write failed (unplugged, powered off, out of paper handling). |

  A `200` means the bytes were handed to the printer successfully. It does not
  independently confirm ink hit paper, but in practice it's reliable.

- An **unknown `type`** silently falls back to `plain` (so it will error unless a
  `text` field is present). Always send a known `type`.

### `GET /formats`
Lists every format currently installed on the server, with the fields each one
takes. Returns `200`:

```json
{
  "formats": [
    {
      "type": "plain",
      "label": "Plain",
      "order": 10,
      "description": "Wrapped text and nothing else. Also the fallback for an unrecognised type.",
      "declarative": true,
      "fields": [
        {"name": "text", "label": "message", "kind": "multiline", "required": true}
      ]
    }
  ],
  "errors": []
}
```

**Prefer this over hardcoding the table below.** Formats are drop-in files on the
server (`server/formats/`), added and removed without a restart, so the
authoritative list is whatever this endpoint says right now — the table below
documents the eight that ship, not the limit of what a given server has.

Each field carries a `kind` that says how to collect it: `line`, `multiline`,
`money`, `number`, `choice`, `items` (a list of objects; the field also declares
its `columns`), or `todo_items`. `required` fields are rejected when empty.

`errors` lists any template on the server that failed to load, as
`{"file": "...", "error": "..."}`. A broken template never affects the ones that
loaded cleanly — it just won't appear in `formats`.

### `GET /health`
Liveness check. Returns `200` `{"status": "ok"}`. Use it to confirm the server is
up before sending a job.

---

## Message types

Every job is `{"type": "<one of below>", ...}`. Fields marked `?` are optional.

These ship with the server. An unrecognised `type` falls back to `plain` rather
than erroring.

| `type` | fields | what prints |
|---|---|---|
| `plain` | `text` | Plain wrapped text, no branding or signoff. |
| `receipt` | `title?`, `text?`, `items[]`, `closing?`, `tax?` | Optional title, optional message, itemized list, `SUBTOTAL`/`TAX`/`TOTAL`. Needs `text` **or** `items`. |
| `todo` | `items[]`, `title?`, `closing?` | Title, bulleted tasks (`- ` hanging indent), optional bold **section headers** — each able to carry its own `[ ]` box and to set its section's bullet style (`- `, `1.`/`2.`, or `[ ]` checkboxes). |
| `mouser_bom` | `title?`, `items[]`, `shipping?`, `carrier?`, `closing?`, `tax?` | MOUSER banner, per-item `QTY: n x (price + tariff)` with subtotal, summary (`MERCHANDISE`/`TARIFF`/`SHIPPING`/`TAX`/`CARRIER`/`ORDER TOTAL`). Needs ≥1 item. |
| `digikey_bom` | same as `mouser_bom` | Identical to `mouser_bom` but with the DIGIKEY banner. |

A given server may offer more than these — templates are drop-in files, so
`GET /formats` is the authoritative list. In particular a BENCO install adds
`r_triy`, `r_triy_memo`, `c_maximus`, `benco_receipt` and `benco_todo`; the last
two take exactly the same fields as `receipt` and `todo`.

### Item shapes
- `receipt` item: `{"name": str, "qty": number, "price": number}`
- `mouser_bom` / `digikey_bom` item: `{"mfr_number": str, "description": str, "qty": number, "price": number, "tariff": number}` (`tariff` may be `0`)
- `todo` item: a plain string `"task text"` (or `{"text": "task text"}`).
  A **section header** is `{"text": "SECTION LABEL", "header": true}` — it prints
  bold and flush-left, separates sections, and resets the task counter.

  A header carries two **independent** switches:

  | key | effect |
  |---|---|
  | `"checkbox": true` | The *header itself* prints with a box: `[ ] SHOP FLOOR`. Its tasks then indent 4 columns to sit under the header text. |
  | `"checklist": true` | The tasks beneath it print as `[ ] task` instead of `- task`. |
  | `"numbered": true` | The tasks beneath it print `1.`, `2.`, … instead. Counter resets at each header. |

  `checklist` and `numbered` are the same setting (the section's task bullet)
  spelled two ways — set both and `checklist` wins. `checkbox` is independent of
  both. Tasks before any header use the `- ` dash by default — **unless** the
  payload sets a top-level `"checklist": true` or `"numbered": true`, which
  styles that leading (header-less) section. That's how a flat checklist with no
  sections prints as boxes: `{"type": "todo", "checklist": true, "items": ["milk", "eggs"]}`.
  A later header still takes over from that header on. Omitting all of these is
  identical to setting them false, so payloads written before they existed print
  exactly as they always did.

  ```json
  {"type": "todo", "items": [
    {"text": "SHOP FLOOR", "header": true, "checkbox": true, "checklist": true},
    "sweep the bay",
    {"text": "PAPERWORK", "header": true, "checkbox": true, "numbered": true},
    "file the memo"
  ]}
  ```

  ```
  [ ] SHOP FLOOR
      [ ] sweep the bay

  [ ] PAPERWORK
      1. file the memo
  ```

  **Mind the width:** `    [ ] ` leaves 32 of the 40 columns for the task text
  before it wraps (continuation lines hang under the text).

### Field defaults & notes
- `title` — `mouser_bom`/`digikey_bom` default
  to `MOUSER ORDER`/`DIGIKEY ORDER` (the banner **replaces** a default title; a
  *custom* title still prints below the banner); `todo` to `To-Do List`;
  `receipt` has none, and prints no title line unless you give one.
- `closing` — an optional centered tagline. The formats in this repo print no
  closing line (and no divider above it) unless you supply one.
- `shipping`, `tax` — manual dollar amounts (numbers or numeric strings). Folded
  into the total; each prints its own line only when non-zero.
- **You pass raw prices/quantities; the server does all the money math** (line
  totals, tax, rounding). Don't pre-compute totals.

---

## Validation rules (causes of a `400`)

- `plain`: `text` must be non-empty. (Any text-only template is the same.)
- `receipt`: needs at least one of `text` or `items`.
- `mouser_bom` / `digikey_bom` / `todo`: need at least one item.
- **Duplicate names/MFR#s** (case-insensitive) in a `receipt` or a BOM are
  rejected — combine quantities or rename first.
- Items with `qty <= 0` are silently skipped (not an error).
- Non-numeric `qty`/`price`/`tariff`/`shipping`/`tax` → error naming the field.

---

## Formatting the printer imposes (important for generated content)

- **40 columns, ASCII only.** Text is word-wrapped to 40 cols; your explicit
  newlines (`\n`) are preserved (each paragraph wraps independently).
- **Automatic character cleanup** (`_sanitize`): em/en dashes and the Unicode
  minus `−` → `-`, smart quotes → `'`/`"`, `…` → `...`, arrows `→ ← ↔ ⇒ ⇐` →
  `-> <- <-> => <=`, `Ω`→`Ohm`, `±`→`+/-`, `μ`/`µ`→`u`. **Any other non-ASCII
  character prints as `?`** — so avoid emoji, accented letters, box-drawing, etc.
- **No markdown/HTML** — it prints literally (`**bold**` prints the asterisks).
- Bold/centering is applied by the templates themselves; you just send text.

---

## Examples

**curl — a casual R. Triy note:**
```bash
curl -X POST http://r-triy:8420/print \
  -H 'Content-Type: application/json' \
  -d '{"type": "plain", "text": "Coffee machine descaled."}'
```

**curl — a to-do list (with a numbered section under a header):**
```bash
curl -X POST http://r-triy:8420/print \
  -H 'Content-Type: application/json' \
  -d '{"type": "todo", "title": "SHOP TASKS",
       "items": ["Label the FTDI cable",
                 {"text": "BENCH", "header": true, "numbered": true},
                 "Reflow U3", "Order 10k 0603 resistors"]}'
```

**curl — a memo with a subject:**
```bash
curl -X POST http://r-triy:8420/print \
  -H 'Content-Type: application/json' \
  -d '{"type": "receipt", "title": "Q3 FLOOR STATUS",
       "text": "The floor is, against all odds, clear. This will not last."}'
```

**Python:**
```python
import requests

def print_job(payload, host="http://r-triy:8420"):
    r = requests.post(f"{host}/print", json=payload, timeout=300)
    r.raise_for_status()          # raises on 4xx/5xx
    return r.json()               # {"status": "printed", "type": ...}

print_job({"type": "plain", "text": "Done."})
```

**JavaScript (fetch):**
```js
async function printJob(payload, host = "http://r-triy:8420") {
  const r = await fetch(`${host}/print`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!r.ok) throw new Error((await r.json()).error);
  return r.json();
}
```

---

## Driving this from an LLM (or any content generator)

Point the LLM at `POST /print` and give it **one tool/function** — deciding the
`type` and writing the `text`/`items` is the whole job. A workable function
schema to hand the model:

```json
{
  "name": "print_receipt",
  "description": "Print a physical receipt on the BENCO dot-matrix printer.",
  "parameters": {
    "type": "object",
    "properties": {
      "type": {"type": "string", "enum": ["plain", "receipt", "todo"]},
      "text": {"type": "string", "description": "Body text. Required for plain; optional message for receipt."},
      "title": {"type": "string", "description": "receipt / todo header."},
      "items": {"type": "array", "items": {"oneOf": [{"type": "string"}, {"type": "object", "properties": {"text": {"type": "string"}, "header": {"type": "boolean"}, "numbered": {"type": "boolean"}, "checkbox": {"type": "boolean"}, "checklist": {"type": "boolean"}}, "required": ["text"]}]}, "description": "todo entries: a task string, or a section header {text, header:true, ...} that groups the tasks after it and sets their bullet style."},
      "closing": {"type": "string", "description": "Override the centered tagline."}
    },
    "required": ["type"]
  }
}
```
(For BOM printing add the `mouser_bom`/`digikey_bom` item objects; those are
usually driven by a real order export rather than an LLM, so they're omitted
above for simplicity.)

**Guidance to put in the LLM's system prompt:**

- **Ask the server what it can print** (`GET /formats`) rather than assuming this
  list. Templates are drop-in files, so a given printer may offer formats this
  document has never heard of — each one arrives with a `description` saying when
  to use it and a `fields` list saying what it takes.
- **Pick the template:** `plain` for a one-liner or short note; `todo` for a
  checklist (set `checklist: true` on a section header to get tickable boxes);
  `receipt` for anything itemized with prices.
- **Don't add a signoff** unless the format asks for one — several templates
  append their own closing line, and a doubled sign-off reads badly.
- **Stay printable:** ASCII only (the sanitizer covers common dashes/arrows/`Ω`/
  `±`/`μ` — everything else becomes `?`). No markdown, no emoji, no tables. Lines
  wrap at 40 characters, so favor short sentences.
- **Keep it short.** It's a receipt on a slow impact printer, not a page.
- **On errors:** a `400` returns a plain-English `error` string — read it and fix
  the payload (e.g. add missing `text`, dedupe items) rather than retrying blindly.

**Example — the model decides to print a note:**
```json
{"type": "plain", "text": "Reviewed the incident. Root cause: someone microwaved fish. No exposure."}
```

---

## Reference

- Full formatting internals & history: `server/CLAUDE.md`.
- **Adding your own format** (a new `type` this API will then accept):
  `server/formats/WRITING-TEMPLATES.md`. Simple layouts are a declarative TOML
  file with no code; anything computational gets a Python renderer. Drop the
  file in `server/formats/` and it's live on the next request.
- The exact payload the GUI builds (a reference implementation of these schemas):
  `gui/printer_logic.py` → `build_payload()`.
- **Making checklists from plain text (or freeform prose):** `tools/text2checklist.py`
  turns a markdown-ish checklist — or, with `--llm`, a brain-dump run through a
  local Ollama model — into a `todo` payload and prints it. See `tools/README.md`.
- Deploy / restart the server: `server/CLAUDE.md`'s Deploying section.
