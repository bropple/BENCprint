# Writing a Print Template

Every format this printer can produce is a file in this directory. Drop one in
and it's available on the next request — no restart, no code change, no deploy
step beyond copying the file. Delete it and it's gone. This document is the
complete reference for writing one.

**Contents:** [Quick start](#quick-start) · [How a template is found](#how-a-template-is-found)
· [Manifest keys](#manifest-keys) · [Fields](#fields) · [Blocks](#blocks)
· [Placeholders](#placeholders) · [Alignment](#alignment)
· [Printer constraints](#printer-constraints-read-this-one)
· [Python renderers](#python-renderers) · [When it doesn't work](#when-it-doesnt-work)
· [Deploying](#deploying)

---

## Quick start

Save this as `shop_note.toml` in this directory:

```toml
type  = "shop_note"
label = "Shop Note"

[[fields]]
name     = "text"
kind     = "multiline"
required = true

[[blocks]]
kind = "banner"
art  = "BENCO"

[[blocks]]
kind = "divider"

[[blocks]]
kind = "wrapped"
text = "{text}"

[[blocks]]
kind = "right"
text = "filed."
```

That's a complete, working format. It shows up in `GET /formats`, both clients
grow a panel for it with one message box, and it prints:

```
         ___  _____  ___________
        / _ )/ __/ |/ / ___/ __ \
       / _  / _//    / /__/ /_/ /
      /____/___/_/|_/\___/\____/
----------------------------------------
sweep the bay, check the DTR line on the
serial adapter
                                  filed.
```

Print it directly with:

```bash
curl -X POST http://r-triy:8420/print -H 'Content-Type: application/json' \
     -d '{"type":"shop_note","text":"sweep the bay"}'
```

---

## How a template is found

A template is **one `.toml` file** in this directory. The file declares what the
format is called, what inputs it takes, and how it's drawn.

There are two ways to draw it:

- **Declarative** — the manifest lists `[[blocks]]` and the engine renders them.
  No code runs. This is the right choice for anything that's fundamentally a
  layout: a header, some text, a rule, a signoff.
- **A Python renderer** — the manifest says `renderer = "python:<file>.py"` and
  that file's `format(payload)` returns the bytes. Reach for this only when the
  output is genuine computation (per-item arithmetic, cross-validation,
  structure that changes shape based on the data). See
  [Python renderers](#python-renderers).

The directory is re-read whenever any file in it changes — added, edited, or
removed — so you can iterate against the live server. A file that fails to load
is skipped and reported (see [When it doesn't work](#when-it-doesnt-work)); it
never affects the templates that loaded cleanly, and it can never take the print
server down.

`.py` files with no matching `.toml` are inert — that's how shared helper
modules like `_bom_common.py` live here without becoming formats.

---

## Manifest keys

Top-level keys in the `.toml` file:

| key | required | default | meaning |
|---|---|---|---|
| `type` | no | the filename | The `"type"` value in a `POST /print` payload. Must be `lower_snake_case`. Two templates claiming the same type is an error (the second one loses). |
| `label` | no | `type` | Human name shown in the format picker in both clients. |
| `order` | no | `500` | Sort position in the picker. Lower sorts first; ties break alphabetically by label. |
| `description` | no | `""` | One or two sentences, shown as help text. Worth writing — it's what tells someone else when to reach for this format. |
| `renderer` | no | — | `"python:<file>.py"`. Its presence is what makes a template a Python renderer; omit it and the engine uses `[[blocks]]`. |

---

## Fields

`[[fields]]` declares the template's inputs. It does two jobs: the server
validates against it, and **the clients build their UI from it** — a format the
desktop app and web UI have never seen still gets a working panel, because the
field list says what to draw.

```toml
[[fields]]
name     = "subject"
label    = "subject (RE:)"
kind     = "line"
required = false
default  = ""
```

| key | meaning |
|---|---|
| `name` | The payload key. Also what `{name}` refers to in a block. |
| `label` | What the clients put next to the input. Defaults to `name`. |
| `kind` | See the table below. Defaults to `line`. |
| `required` | Reject the job if it's empty. Default `false`. |
| `default` | Used when the payload omits the field (or sends it empty). |
| `required_message` | Override the rejection message. The default reads `<type> messages require a non-empty <name> field`. |

### Field kinds

| kind | payload type | client widget |
|---|---|---|
| `line` | string | single-line text box |
| `multiline` | string | multi-line text area |
| `money` | number | numeric box, money-formatted |
| `number` | number | numeric box |
| `choice` | string | dropdown (list them in `options`) |
| `items` | list of objects | column table — declare the columns (below) |
| `todo_items` | list of strings/objects | the section/task row editor |

For `items`, each column is its own sub-table:

```toml
[[fields]]
name   = "items"
kind   = "items"
totals = "bom"        # optional: which live-total math the clients run
import = "mouser"     # optional: which Excel parser the Import button uses

  [[fields.columns]]
  name  = "mfr_number"
  label = "MFR #"
  kind  = "text"      # text | number | money
  width = 16          # column width hint for the clients
```

`totals` and `import` are the two hooks a generated panel can't infer. Leave
them out and the table is a plain editable grid with no running total and no
import button.

> On a **Python renderer**, `required` is advisory — the clients use it, but the
> renderer does its own validation and raises its own errors (it may need rules
> a flag can't express, like receipt's "text *or* items").

---

## Blocks

`[[blocks]]` is the layout, rendered top to bottom. Every block takes two
optional keys:

- `if = "fieldname"` — render this block only when that field is non-empty.
- `align = "left" | "center" | "right"` — see [Alignment](#alignment).

| kind | keys | what it emits |
|---|---|---|
| `banner` | `art` | Named ASCII art, centered as one block. Valid names: `BENCO`, `MOUSER`, `DIGIKEY`. |
| `art` | `text` | Your own ASCII art, centered as one block. **Use a TOML literal string (`'''`), not a basic one (`"""`)** — art is full of backslashes a basic string would eat as escapes. |
| `title` | `text` | Bold, centered, wrapped to 40 columns — each wrapped line centered. |
| `center_bold` | `text` | One bold centered line. Not wrapped. |
| `center` | `text` | One centered line. Not wrapped. |
| `wrapped` | `text`, `width` | Word-wrapped body text. Blank lines in the source survive as blank lines. This is the workhorse. |
| `lines` | `text` | Literal lines, **not** wrapped — each newline in the value is a line break. For aligned headers where wrapping would ruin the layout. |
| `divider` | `width` | A full-width rule: `----------------------------------------`. |
| `blank` | `count` | `count` blank lines (default 1). |
| `right` | `text` | One line, space-padded to the right margin. |
| `right_align` | `text` | One line via ESC/POS right alignment, then back to left. |

`right` vs `right_align` both put text at the right edge; `right` pads with
spaces (so it's exactly 40 columns of content) while `right_align` asks the
printer to do it. Both are in use in the shipped templates — either is fine.

Every declarative template automatically gets `ESC @` (printer reset), the
leading feed, and the trailing paper feed. Don't add those yourself.

---

## Placeholders

Any block's `text` can interpolate a field with `{fieldname}`:

```toml
[[blocks]]
kind = "wrapped"
text = "RE:   {subject}"
if   = "subject"
```

A field that's missing or empty renders as an empty string — pair it with `if`
when a blank line would look wrong.

`{today}` is built in, and takes an optional
[strftime](https://docs.python.org/3/library/datetime.html#strftime-and-strptime-format-codes)
spec:

| written | prints |
|---|---|
| `{today}` | `July 22, 2026` |
| `{today:%Y-%m-%d}` | `2026-07-22` |
| `{today:%b %d}` | `Jul 22` |

---

## Alignment

**Alignment is not managed for you.** The printer stays in whatever alignment
the previous block left it in. A block changes alignment only when its kind
inherently centers (`title`, `center_bold`, `center`) or when you say so with
`align`.

That means: after a centered block, the next block that should be left-aligned
must say so.

```toml
[[blocks]]
kind = "center_bold"
text = "M E M O R A N D U M"

[[blocks]]
kind = "divider"          # 40 cols wide, so centering it makes no difference

[[blocks]]
kind  = "lines"           # <- this one would still be centered without align
align = "left"
text  = "FROM: R. Triy"
```

It's explicit rather than automatic so the bytes a template emits are exactly
what it describes — which is how the eight shipped formats were migrated into
this system byte-for-byte identically.

---

## Printer constraints (read this one)

This is a real 1990s dot-matrix receipt printer, not a PDF.

- **40 columns.** Hard limit. `wrapped` and `title` handle it for you; `lines`,
  `center` and `center_bold` do not — anything longer than 40 characters in
  those will overflow and look broken.
- **ASCII only.** No Unicode. Every template's text runs through the sanitizer
  first, which maps the characters that actually show up in practice — em/en
  dashes, the real minus sign (`−`, not a hyphen), smart quotes, ellipsis,
  arrows, `Ω`→`Ohm`, `±`→`+/-`, `µ`→`u`. Anything unmapped prints as `?`. If you
  need a new mapping, add it to `sanitize()` in `../formatter_api.py` rather
  than working around it in a template.
- **Art is centered as a whole block**, never with ESC/POS centering — the
  printer centers on printable content and drops leading spaces, which skews
  any art whose top row is indented. `banner` and `art` already do the right
  thing. Trailing spaces in art lines are significant for the same reason.
- **No autocutter.** The trailing feed exists so there's something to tear.

---

## Python renderers

When the output is computation rather than layout, write a module beside the
manifest:

```toml
type     = "widget_count"
label    = "Widget Count"
renderer = "python:widget_count.py"

[[fields]]
name = "items"
kind = "items"
```

```python
# widget_count.py
from formatter_api import (
    INIT, LEADING_FEED, TRAILING_FEED, ALIGN_LEFT,
    feed, enc, divider, wrap_text, fmt_money, right_pad_line,
)

def format(payload):
    """Return the COMPLETE byte stream, including INIT and both feeds."""
    items = payload.get('items', [])
    if not items:
        raise ValueError('widget_count needs at least one item')   # -> HTTP 400

    out = INIT + feed(LEADING_FEED) + ALIGN_LEFT
    total = 0.0
    for item in items:
        total += float(item['qty']) * float(item['price'])
        out += enc(str(item['name'])) + b'\n'
    out += divider()
    out += enc(right_pad_line('', 'TOTAL: ' + fmt_money(total))) + b'\n'
    return out + feed(TRAILING_FEED)
```

**The contract:**

1. The module defines `format(payload)` taking the raw JSON payload dict.
2. It returns `bytes` — the complete stream, including `INIT`, the leading feed
   and the trailing feed. (Unlike declarative templates, nothing is added for
   you.)
3. Raise `ValueError` with a human-readable message for a bad payload. It
   becomes the `error` in a `400` response, so write it for whoever sent it.
4. Validate everything *before* emitting bytes, so a rejected job never
   half-prints.

### `formatter_api` — the full surface

| name | what it does |
|---|---|
| `LINE_WIDTH` | `40`. Use it rather than the literal. |
| `INIT` | Printer reset. First bytes of every job. |
| `feed(n)` | Feed `n` lines. |
| `LEADING_FEED` / `TRAILING_FEED` | Calibrated margins — **don't change these**, they were measured against the real hardware with calipers. |
| `ALIGN_LEFT` / `ALIGN_CENTER` / `ALIGN_RIGHT` | ESC/POS alignment. |
| `BOLD_ON` / `BOLD_OFF` | Bold on/off. |
| `enc(str)` | The one place text becomes bytes (ASCII, unmapped → `?`). |
| `sanitize(str)` | Unicode → printable ASCII. |
| `wrap_text(str, width=40)` | Sanitize + word-wrap → list of lines. |
| `divider(width=40)` | A full-width rule, newline included. |
| `center_block(lines)` | Center a block of art as one unit, spacing preserved. |
| `titled(str)` | Bold centered wrapped title. |
| `right_pad_line(left, right, width=40)` | Two strings on one line, right-justified. |
| `fmt_money(v)` | `$1.23`. |
| `fmt_precise(v, places=4)` | `$0.817` — keeps real sub-cent precision, trims trailing zeros. |
| `round_up_to_cent(v)` | Rounds **up** to the next penny (house rule), with a float-noise guard. |
| `BENCO_BANNER` / `MOUSER_BANNER` / `DIGIKEY_BANNER` / `BANNERS` | The shared art. |

**On money:** don't round until the end. Round components only where they're
independently displayed; do the arithmetic on exact values and round once, at
the final total. Getting this backwards produces receipts whose own printed
numbers don't add up — it has happened here twice.

### Sharing code between templates

This directory is on the import path, so templates can import helpers from
beside them:

```python
from _bom_common import format_bom
```

Prefix shared helpers with `_` to signal they aren't templates themselves. The
module cache is purged on every reload, so editing a helper takes effect
immediately — same as editing a renderer.

---

## When it doesn't work

**The template doesn't appear.** Ask the server why:

```bash
curl -s http://r-triy:8420/formats | python3 -m json.tool
```

Anything that failed to load is in `errors`, with the filename and the reason.
A template is only skipped for a real problem — invalid TOML, an unknown block
or field kind, no `[[blocks]]` and no `renderer`, a duplicate `type`, a renderer
file that's missing or raises on import.

**Check it before deploying** — the engine can be exercised without a printer:

```bash
cd server
python3 -c "import formats_engine as e; print(e.errors()); print([f['type'] for f in e.manifests()])"
python3 -c "import formats_engine as e; print(e.render({'type':'shop_note','text':'hello'}).decode('ascii','replace'))"
```

The second command prints the receipt as text — the fastest way to check
layout, wrapping and the 40-column limit without burning paper.

**Common causes of ugly output:**

| symptom | cause |
|---|---|
| Text runs off the right edge | `lines`/`center`/`center_bold` don't wrap. Use `wrapped`. |
| ASCII art is skewed | Basic string (`"""`) ate the backslashes, or trailing spaces were stripped. Use `'''`. |
| Everything after a title is centered | Alignment isn't automatic — add `align = "left"`. |
| Stray `?` characters | A codepoint the sanitizer doesn't map. Add it to `sanitize()`. |
| A number is a penny off | Something rounded mid-calculation. Round once, at the end. |

---

## Deploying

Templates are files, so deploying one is a copy:

```bash
scp server/formats/shop_note.toml micro@r-triy:~/benco-printer/formats/
```

No restart. The next request picks it up.

If you also changed the engine or the API surface, that's a normal deploy:

```bash
scp server/formatter.py server/formatter_api.py server/formats_engine.py server/server.py \
    micro@r-triy:~/benco-printer/
ssh micro@r-triy 'sudo systemctl restart bencprint'
```
