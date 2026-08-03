#!/usr/bin/env python3
"""text2checklist - turn a plain-text checklist into a BENCO /print payload.

Two front-ends onto one tiny grammar:

  * parse_checklist(text) -> payload dict      (deterministic, no dependencies)
        A markdown-ish checklist becomes a `{"type": "todo", ...}` payload ready
        to POST to the printer. This is the fast, wasteful-to-use-an-LLM path:
        if you can type a few lines of `- task`, you never needed a model.

  * --llm turns FREEFORM prose into that markdown first, via a local Ollama
        model, then parses it. The model only ever emits the same text you'd
        write by hand - so its output is readable, editable, and goes through
        the exact same deterministic parser. No opaque JSON from the model.

THE GRAMMAR (one line each; blank lines are ignored):

    # Title                document title            (else "To-Do List")
    ## Section             bold section header
    ## [ ] Section         header with its own tick box
    - task     * task      a dash task
    1. task    2) task     a numbered task  (its section becomes numbered)
    [ ] task   [x] task    a tick task      (its section becomes a checklist)
    > closing line         a centered closing tagline

A section's bullet style is decided by its FIRST task (dash / numbered / tick);
mixing styles inside one section warns and the first wins, because the printer
renders one style per section. Tasks before any `##` header are the "leading"
section - a flat checklist (`[ ] milk`, `[ ] eggs`) with no headers at all still
prints as boxes, via the payload's top-level `checklist`/`numbered` flag.

USAGE

    text2checklist [INPUT] [options]

    INPUT              a text file, or - / omitted to read stdin.

    --title TEXT       set or override the list title.
    --llm              run the input through Ollama to structure it first.
    --model NAME       Ollama model      (env OLLAMA_MODEL, default qwen2.5:3b).
    --ollama-host URL  Ollama base URL    (env OLLAMA_HOST, default
                       http://localhost:11434).
    --show-markdown    with --llm, also echo the model's markdown to stderr.
    --print            POST the payload to the printer instead of printing JSON.
    --host URL         printer base URL   (env BENCO_HOST, default
                       http://r-triy:8420).

By default the tool writes the JSON payload to stdout, so you can inspect it or
pipe it (`... | curl -H 'Content-Type: application/json' -d @- .../print`).
--print sends it for you.

EXAMPLES

    # a flat tick-list, typed by hand, straight to the printer
    printf '# Groceries\\n[ ] milk\\n[ ] eggs\\n' | text2checklist --print

    # sections, from a file, just show the payload
    text2checklist chores.txt

    # freeform brain-dump, structured by a local model, to the printer
    echo "remind me to sweep the bay, reflow U3, and order more 0603 resistors" \\
        | text2checklist --llm --print
"""

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request

DEFAULT_OLLAMA_HOST = os.environ.get('OLLAMA_HOST', 'http://localhost:11434')
DEFAULT_MODEL = os.environ.get('OLLAMA_MODEL', 'qwen2.5:3b')
DEFAULT_PRINTER = os.environ.get('BENCO_HOST', 'http://r-triy:8420')

# --- grammar ---------------------------------------------------------------
_H1 = re.compile(r'^#(?!#)\s+(.*\S)\s*$')          # "# Title"  (single hash)
_H2 = re.compile(r'^##\s+(.*\S)\s*$')              # "## Section"
_NUM = re.compile(r'^(\d+)[.)]\s+(.*\S)\s*$')      # "1. task" / "2) task"
_DASH = re.compile(r'^[-*]\s+(.*\S)\s*$')          # "- task" / "* task"
_BOX = re.compile(r'^\[\s*[xX]?\s*\]\s*(.*\S)\s*$')  # "[ ] task" / "[x]task"
_CLOSE = re.compile(r'^>\s*(.*\S)\s*$')            # "> closing line"
_LEAD_BOX = re.compile(r'^\[\s*[xX]?\s*\]\s*(.*)$')  # a box token leading a header


class ChecklistError(ValueError):
    """The input could not be parsed into a checklist."""


def parse_checklist(text, default_title=None, warn=None):
    """Parse markdown-ish `text` into a `{"type": "todo", ...}` payload.

    `default_title` seeds the title when the text has no `# ` line. `warn` is an
    optional callable(str) for non-fatal notes (style mixing); defaults to
    writing to stderr. Raises ChecklistError if no tasks are found.
    """
    if warn is None:
        def warn(msg):
            print('text2checklist: ' + msg, file=sys.stderr)

    title = default_title
    closing = None
    items = []                 # header dicts and plain task strings, in order
    lead_style = 'dash'        # style for tasks before the first header
    cur_header = None          # the header dict currently open, or None
    section_style = None       # first task's style in the current section

    def apply_style(style):
        """Lock the current section's bullet style to the first task's style."""
        nonlocal section_style
        if section_style is None:
            section_style = style
            if style == 'dash':
                return
            if cur_header is None:
                nonlocal_set_lead(style)
            elif style == 'checklist':
                cur_header['checklist'] = True
            elif style == 'numbered':
                cur_header['numbered'] = True
        elif style != section_style:
            where = repr(cur_header['text']) if cur_header else 'the leading section'
            warn('mixed bullet styles under {} - using {} for the whole section'
                 .format(where, section_style))

    def nonlocal_set_lead(style):
        nonlocal lead_style
        lead_style = style

    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue

        m = _H1.match(line)
        if m:
            title = m.group(1)
            continue

        m = _H2.match(line)
        if m:
            htext = m.group(1)
            boxed = _LEAD_BOX.match(htext)
            header = {'text': boxed.group(1).strip() if boxed else htext,
                      'header': True}
            if boxed:
                header['checkbox'] = True
            if not header['text']:
                warn('skipping a header with no text')
                continue
            items.append(header)
            cur_header = header
            section_style = None
            continue

        m = _CLOSE.match(line)
        if m:
            closing = m.group(1)
            continue

        m = _BOX.match(line)
        if m:
            apply_style('checklist')
            items.append(m.group(1))
            continue

        m = _NUM.match(line)
        if m:
            apply_style('numbered')
            items.append(m.group(2))
            continue

        m = _DASH.match(line)
        if m:
            apply_style('dash')
            items.append(m.group(1))
            continue

        # A bare, unmarked line is taken as a plain task - keeps loose input
        # (and stray LLM lines) usable rather than dropping them.
        apply_style('dash')
        items.append(line)

    if not any(not isinstance(it, dict) for it in items):
        raise ChecklistError('no tasks found - a checklist needs at least one '
                             'task line (e.g. "- sweep the bay" or "[ ] sweep")')

    payload = {'type': 'todo'}
    if title:
        payload['title'] = title
    payload['items'] = items
    if lead_style == 'checklist':
        payload['checklist'] = True
    elif lead_style == 'numbered':
        payload['numbered'] = True
    if closing:
        payload['closing'] = closing
    return payload


# --- the LLM front-end -----------------------------------------------------
_LLM_SYSTEM = """You convert a person's freeform notes into a checklist written \
in a strict, tiny markdown grammar. Output ONLY the checklist - no preamble, no \
explanation, no code fences.

Grammar (one item per line):
  # Title            -> the list's title (include one only if the notes imply a topic)
  ## Section         -> a bold section header, to group related tasks
  ## [ ] Section     -> a section header that itself has a tick box
  - task             -> a plain task
  1. task            -> a numbered task (use for ordered steps)
  [ ] task           -> a tick-box task (use for a checklist to tick off)

Rules:
- Keep every task short and imperative; split compound sentences into separate tasks.
- ASCII only. No emoji, no markdown bold/italics, no tables, no links.
- Prefer [ ] tick tasks for a checklist unless the notes clearly describe ordered steps.
- Only add ## sections if the notes clearly cover distinct groups; otherwise a flat list.
- Do not invent tasks that are not in the notes."""


def prose_to_markdown(prose, model=DEFAULT_MODEL, ollama_host=DEFAULT_OLLAMA_HOST):
    """Ask a local Ollama model to rewrite freeform `prose` as checklist markdown."""
    body = json.dumps({
        'model': model,
        'stream': False,
        'messages': [
            {'role': 'system', 'content': _LLM_SYSTEM},
            {'role': 'user', 'content': prose},
        ],
        'options': {'temperature': 0.2},
    }).encode('utf-8')
    req = urllib.request.Request(
        ollama_host.rstrip('/') + '/api/chat', data=body,
        headers={'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            data = json.loads(resp.read().decode('utf-8'))
    except urllib.error.URLError as e:
        reason = getattr(e, 'reason', e)
        raise ChecklistError(
            'could not reach Ollama at {} ({}). Is it running? Try `ollama serve` '
            'and `ollama pull {}`.'.format(ollama_host, reason, model))
    content = (data.get('message') or {}).get('content', '')
    return _strip_fences(content)


def _strip_fences(text):
    """Drop a wrapping ``` code fence if the model added one anyway."""
    lines = text.strip().splitlines()
    if lines and lines[0].startswith('```'):
        lines = lines[1:]
        if lines and lines[-1].startswith('```'):
            lines = lines[:-1]
    return '\n'.join(lines)


# --- the printer front-end -------------------------------------------------
def post_payload(payload, host=DEFAULT_PRINTER, timeout=300):
    """POST `payload` to `<host>/print`. Returns the server's JSON response."""
    body = json.dumps(payload).encode('utf-8')
    req = urllib.request.Request(
        host.rstrip('/') + '/print', data=body,
        headers={'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode('utf-8'))
    except urllib.error.HTTPError as e:
        detail = e.read().decode('utf-8', 'replace')
        try:
            detail = json.loads(detail).get('error', detail)
        except ValueError:
            pass
        raise ChecklistError('printer returned {}: {}'.format(e.code, detail))
    except urllib.error.URLError as e:
        raise ChecklistError('could not reach the printer at {} ({}).'
                             .format(host, getattr(e, 'reason', e)))


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog='text2checklist',
        description='Turn plain text (or freeform prose, with --llm) into a '
                    'checklist and print it on the BENCO receipt printer.')
    ap.add_argument('input', nargs='?', default='-',
                    help='text file, or - / omitted for stdin')
    ap.add_argument('--title', help='set or override the list title')
    ap.add_argument('--llm', action='store_true',
                    help='structure freeform prose with a local Ollama model first')
    ap.add_argument('--model', default=DEFAULT_MODEL,
                    help='Ollama model (default %(default)s)')
    ap.add_argument('--ollama-host', default=DEFAULT_OLLAMA_HOST,
                    help='Ollama base URL (default %(default)s)')
    ap.add_argument('--show-markdown', action='store_true',
                    help='with --llm, echo the model output to stderr')
    ap.add_argument('--print', dest='do_print', action='store_true',
                    help='POST to the printer instead of printing the JSON payload')
    ap.add_argument('--host', default=DEFAULT_PRINTER,
                    help='printer base URL (default %(default)s)')
    args = ap.parse_args(argv)

    if args.input == '-':
        source = sys.stdin.read()
    else:
        try:
            with open(args.input, encoding='utf-8') as fh:
                source = fh.read()
        except OSError as e:
            print('text2checklist: cannot read {}: {}'.format(args.input, e),
                  file=sys.stderr)
            return 2

    try:
        if args.llm:
            markdown = prose_to_markdown(source, args.model, args.ollama_host)
            if args.show_markdown:
                print('--- model markdown ---\n' + markdown + '\n----------------------',
                      file=sys.stderr)
            source = markdown
        payload = parse_checklist(source, default_title=args.title)
        if args.title:                      # --title always wins over an inline "# "
            payload['title'] = args.title
    except ChecklistError as e:
        print('text2checklist: ' + str(e), file=sys.stderr)
        return 1

    if args.do_print:
        try:
            result = post_payload(payload, args.host)
        except ChecklistError as e:
            print('text2checklist: ' + str(e), file=sys.stderr)
            return 1
        print(json.dumps(result))
    else:
        print(json.dumps(payload, indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())
