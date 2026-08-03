# tools/ — helpers that drive the printer over HTTP

Standalone utilities that talk to the Flask server the same way the desktop and
web clients do (a JSON `POST /print`). They import nothing from `server/` or
`gui/` — they're just clients, safe to copy anywhere that can reach the printer.

## `text2checklist.py` — plain text (or prose) → a printed checklist

Making a checklist through the GUI is nice, but typing a few lines is faster —
and a local LLM can turn a brain-dump into those lines when you can't be
bothered. This does both, onto **one** deterministic parser, so the LLM never
emits anything but the same text you'd type by hand.

No dependencies — standard-library `urllib` only.

### The grammar

One item per line; blank lines are ignored:

| you write | you get |
|---|---|
| `# Title` | the list's title (else the server's default, `To-Do List`) |
| `## Section` | a bold section header |
| `## [ ] Section` | a header with its **own** tick box, for ticking off a whole section |
| `- task` / `* task` | a dash task |
| `1. task` / `2) task` | a numbered task — its section counts `1.`, `2.`, … |
| `[ ] task` / `[x] task` | a tick task — its section prints `[ ]` boxes |
| `> closing line` | a centered closing tagline |

A section's bullet style is set by its **first** task. Mixing styles in one
section warns and the first wins (the printer renders one style per section).
Tasks before any `## ` header are the *leading* section — so a flat checklist
with no headers at all still prints as boxes:

```
# Groceries
[ ] milk
[ ] eggs
```
```
              Groceries
----------------------------------------
[ ] milk
[ ] eggs
```

A bare line with no marker is taken as a plain task, so loose input still works.

### Usage

```
text2checklist [INPUT] [options]

  INPUT              a text file, or - / omitted to read stdin

  --title TEXT       set or override the list title
  --llm              structure freeform prose with a local Ollama model first
  --model NAME       Ollama model      (env OLLAMA_MODEL, default qwen2.5:3b)
  --ollama-host URL  Ollama base URL   (env OLLAMA_HOST, default http://localhost:11434)
  --show-markdown    with --llm, echo the model's markdown to stderr
  --print            POST to the printer instead of printing the JSON payload
  --host URL         printer base URL  (env BENCO_HOST, default http://r-triy:8420)
```

By default it writes the JSON payload to stdout — inspect it, or pipe it. Add
`--print` to send it to the printer.

```bash
# type a tick-list by hand, straight to the printer
printf '# Groceries\n[ ] milk\n[ ] eggs\n' | text2checklist --print

# from a file, just show the payload it would send
text2checklist chores.txt

# see the payload, then hand-pipe it with curl
text2checklist chores.txt | curl -H 'Content-Type: application/json' \
  -d @- http://r-triy:8420/print
```

### The `--llm` path (optional, local, free)

For a genuinely freeform brain-dump, `--llm` runs the input through a **local**
[Ollama](https://ollama.com) model, which rewrites it into the grammar above —
then the same parser takes over. The model's job is tiny, so a small 3B model is
plenty and runs on a normal laptop in a second or two.

```bash
# one-time setup
ollama pull qwen2.5:3b        # or llama3.2:3b, phi3.5, etc.

echo "remind me to sweep the bay, reflow U3, and order more 0603 resistors" \
  | text2checklist --llm --show-markdown --print
```

Run Ollama on your **desktop**, not the Orange Pi (it's too small) — the Pi just
prints. `--show-markdown` echoes what the model produced so you can see (and, if
you save it, edit) the checklist before it prints. If Ollama isn't running the
tool says so and names the model to `ollama pull`.

Because the model only ever emits the plain grammar, its output is auditable and
never an opaque blob — and the deterministic parser, not the model, has the final
say on the payload.

### Tests

```bash
python test_text2checklist.py
```

Pure-parser assertions plus the two network paths (Ollama call, printer POST)
with `urllib.request.urlopen` mocked — the only boundary this repo ever mocks.
