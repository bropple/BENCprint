"""Renderer for todo (see todo.toml).

A general-purpose to-do list: a title, bold section headers, and hanging-indent
tasks that can be dashed, numbered, or printed as [ ] checkboxes.

A Python renderer because the entry list is structural, not textual: section
headers change the bullet style of everything beneath them, numbering resets
per section, and each task is a hanging indent whose continuation lines have to
line up under the first line's text.
"""

from formatter_api import (
    ALIGN_CENTER, ALIGN_LEFT, BOLD_OFF, BOLD_ON, INIT, LEADING_FEED, LINE_WIDTH,
    TRAILING_FEED, divider, enc, feed, sanitize, titled, wrap_text,
)

TODO_BULLET = '- '
CHECKBOX = '[ ] '
# Tasks under a BOXED header indent to sit under the header's text rather than
# its box, so the boxes read as a hierarchy instead of one flat column. It costs
# width: '    [ ] ' leaves 32 of 40 columns for the task before it wraps.
BOXED_TASK_INDENT = '    '


def format(payload):
    """A to-do list: a wrapped title (default 'To-Do List'), a divider, then the
    entries.

    Entries are strings (tasks) or dicts. A dict with `header: true` is a SECTION
    HEADER: printed bold at column 0 with NO bullet/indent (a blank line above it
    separates sections). A task is a HANGING-INDENT bullet - `- ` on the FIRST
    line only, continuation lines indented under the text.

    A header carries two INDEPENDENT switches:
      - `checkbox: true` gives the HEADER ITSELF a box - `[ ] SHOP FLOOR` - for
        ticking off a whole section. Its tasks then indent under the header text.
      - the section's bullet style for the tasks beneath it, until the next
        header: `checklist: true` -> `[ ] task`, else `numbered: true` -> `1. `,
        `2. ` ..., else the plain `- ` dash. (`checklist` wins if both are set;
        both clients make the two mutually exclusive.)

    Numbering resets at each header; tasks before any header get plain dashes,
    UNLESS the payload sets a top-level `checklist: true` or `numbered: true` -
    that styles the leading (header-less) section, so a flat checklist with no
    sections (`[ ] milk`, `[ ] eggs`) prints as boxes. Omitting both keeps the
    old behavior (dashes), so payloads written before this print byte-identically.
    A section header still overrides the leading style from that header on."""
    raw_items = payload.get('items', [])
    title = str(payload.get('title', 'To-Do List')).strip() or 'To-Do List'

    entries = []
    for it in raw_items:
        if isinstance(it, dict):
            text = str(it.get('text', '')).strip()
            entry = {'text': text, 'header': bool(it.get('header')),
                     'numbered': bool(it.get('numbered')),
                     'checkbox': bool(it.get('checkbox')),
                     'checklist': bool(it.get('checklist'))}
        else:
            text = str(it).strip()
            entry = {'text': text, 'header': False, 'numbered': False,
                     'checkbox': False, 'checklist': False}
        if text:
            entries.append(entry)
    if not entries:
        raise ValueError('todo needs at least one item')

    out = INIT + feed(LEADING_FEED) + ALIGN_LEFT
    out += titled(title)
    out += ALIGN_LEFT
    out += divider()

    # The leading (header-less) section is dashes by default, but a top-level
    # flag lets a section-less checklist print as boxes/numbers. checklist wins
    # over numbered, exactly as it does on a header (they're one setting).
    checklist_section = bool(payload.get('checklist'))
    numbered_section = bool(payload.get('numbered')) and not checklist_section
    task_indent = ''           # set when a header carries its own checkbox
    counter = 0
    for i, e in enumerate(entries):
        if e['header']:
            if i != 0:
                out += b'\n'   # blank line separates one section from the previous
            # A boxed header hangs its wrapped lines under the text, past the box.
            box = CHECKBOX if e['checkbox'] else ''
            box_indent = ' ' * len(box)
            for idx, line in enumerate(wrap_text(e['text'], width=LINE_WIDTH - len(box))):
                out += BOLD_ON + enc((box if idx == 0 else box_indent) + line) + b'\n' + BOLD_OFF
            numbered_section = e['numbered']
            checklist_section = e['checklist']
            task_indent = BOXED_TASK_INDENT if e['checkbox'] else ''
            counter = 0
        else:
            if checklist_section:
                bullet = CHECKBOX
            elif numbered_section:
                counter += 1
                bullet = '{}. '.format(counter)
            else:
                bullet = TODO_BULLET
            prefix = task_indent + bullet
            indent = ' ' * len(prefix)
            for idx, line in enumerate(wrap_text(e['text'], width=LINE_WIDTH - len(prefix))):
                out += enc((prefix if idx == 0 else indent) + line) + b'\n'

    # A closing line is optional here (unlike the branded templates, which always
    # have one), so an unbranded list ends at the last task unless asked otherwise.
    closing = str(payload.get('closing', '')).strip()
    if closing:
        out += divider()
        out += ALIGN_CENTER + enc(sanitize(closing)) + b'\n' + ALIGN_LEFT
    out += feed(TRAILING_FEED)
    return out
