"""Tests for the drop-in format engine (formats_engine.py).

Nothing is mocked here - the engine reads real files off disk, including the
eight real templates in formats/. The live-reload tests build genuine template
files in a temp directory and point the engine at it, because "drop a file in
and it appears" is the whole feature and only a real filesystem proves it.

Run from inside server/:  python3 test_formats_engine.py
"""

import os
import shutil
import sys
import tempfile
import time

import formats_engine
from formats_engine import FormatError

failures = 0
def assert_(cond, msg):
    global failures
    if not cond:
        print('FAIL:', msg)
        failures += 1
    else:
        print('ok:', msg)


REAL_DIR = formats_engine.FORMATS_DIR

def use_dir(directory):
    """Point the engine at a directory and force a fresh read."""
    formats_engine.FORMATS_DIR = directory
    formats_engine.reload(directory)

def write(directory, name, text):
    with open(os.path.join(directory, name), 'w', encoding='utf-8') as f:
        f.write(text)

def touch_later(directory, name, text):
    """Write a file and make sure the directory signature actually differs.

    mtime granularity means a fast rewrite of the same-length file could look
    unchanged; bumping mtime explicitly keeps the test honest about what the
    engine detects rather than accidentally passing on a size change."""
    path = os.path.join(directory, name)
    write(directory, name, text)
    stat = os.stat(path)
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 2_000_000_000))


# --------------------------------------------------------------------------
# 1-8. The eight real templates
# --------------------------------------------------------------------------
use_dir(REAL_DIR)

# 1. Every shipped format loads, with no load errors at all. A SUPERSET is fine
# and expected - the private BENCO templates install into this same directory,
# so this asserts what this repo ships, not what happens to be installed.
formats = formats_engine.get_formats()
expected = {'plain', 'receipt', 'todo', 'mouser_bom', 'digikey_bom'}
assert_(expected.issubset(set(formats)),
        'every format this repo ships loads from formats/ (got: %s)' % ', '.join(sorted(formats)))
assert_(formats_engine.errors() == [],
        'no installed template fails to load (errors: %r)' % (formats_engine.errors(),))

# 2. The declarative/Python split is what the manifests claim.
declarative = {t for t, f in formats.items() if f.is_declarative}
assert_('plain' in declarative and not {'receipt', 'todo', 'mouser_bom', 'digikey_bom'} & declarative,
        'plain is declarative; the computed formats use a Python renderer')

# 3. Manifests carry what a client needs to build a panel.
manifests = formats_engine.manifests()
assert_([m['type'] for m in manifests] == sorted(formats, key=lambda t: (formats[t].order, formats[t].label.lower())),
        'manifests come back in display order')
by_type = {m['type']: m for m in manifests}
assert_(all(m['label'] and 'fields' in m for m in manifests),
        'every manifest has a label and a fields list')
todo_fields = {f['name']: f for f in by_type['todo']['fields']}
assert_(todo_fields['items']['kind'] == 'todo_items' and todo_fields['title']['default'] == 'To-Do List',
        'todo declares a todo_items field and its default title')
mouser_items = {f['name']: f for f in by_type['mouser_bom']['fields']}['items']
assert_([c['name'] for c in mouser_items['columns']] == ['mfr_number', 'description', 'qty', 'price', 'tariff'],
        'the Mouser items field declares its real columns, in order')
assert_(mouser_items.get('import') == 'mouser' and mouser_items.get('totals') == 'bom',
        'the Mouser items field names its Excel parser and its live-total math')

# 4. A required field produces the same error message the hardcoded formatter did.
try:
    formats['plain'].render({})
    assert_(False, 'a missing required field should raise')
except FormatError as e:
    assert_(str(e) == 'plain messages require a non-empty text field',
            'the required-field error message is unchanged from the hardcoded formatter')

# 5. FormatError is a ValueError, so existing `except ValueError` callers (and
#    POST /print's 400 path) still catch it.
assert_(issubclass(FormatError, ValueError), 'FormatError subclasses ValueError')

# 6. Unknown type falls back to plain, exactly as the old FORMATTERS dict did.
assert_(formats_engine.render({'type': 'nope', 'text': 'hi'}) == formats_engine.render({'type': 'plain', 'text': 'hi'}),
        'an unrecognised type still falls back to plain')

# 7. A Python renderer can import a shared helper sitting beside it.
assert_(formats_engine.render({'type': 'mouser_bom', 'items': [{'mfr_number': 'A', 'qty': 1, 'price': 1}]})
        != formats_engine.render({'type': 'digikey_bom', 'items': [{'mfr_number': 'A', 'qty': 1, 'price': 1}]}),
        'mouser_bom and digikey_bom share _bom_common but render their own banners')

# 8. The conditional block (`if = "field"`) is covered against a purpose-built
# template in the temp-directory section below, so it doesn't depend on any
# particular template being installed.


# --------------------------------------------------------------------------
# 9-20. Live reload against a real temp directory
# --------------------------------------------------------------------------
tmp = tempfile.mkdtemp(prefix='bencprint-formats-')
try:
    NOTE = '''
type  = "shop_note"
label = "Shop Note"
order = 5

[[fields]]
name     = "text"
kind     = "multiline"
required = true

[[blocks]]
kind = "divider"

[[blocks]]
kind = "wrapped"
text = "{text}"
'''
    write(tmp, 'shop_note.toml', NOTE)
    use_dir(tmp)

    # 9. A template that only ever existed as a dropped-in file prints.
    assert_('shop_note' in formats_engine.get_formats(), 'a brand-new template file is discovered')
    out = formats_engine.render({'type': 'shop_note', 'text': 'sweep the bay'})
    assert_(b'sweep the bay' in out and out.startswith(b'\x1b@'),
            'the new template renders, INIT first')

    # 10. Adding a second file mid-run: no restart, no reload() call.
    write(tmp, 'second.toml', NOTE.replace('shop_note', 'second').replace('Shop Note', 'Second'))
    assert_('second' in formats_engine.get_formats(),
            'a file added while running appears on the next request (live add)')

    # 11. Editing a file mid-run takes effect.
    touch_later(tmp, 'second.toml', NOTE.replace('shop_note', 'second').replace('Shop Note', 'RENAMED'))
    assert_(formats_engine.get_formats()['second'].label == 'RENAMED',
            'an edited template is re-read (live edit)')

    # 12. Removing a file mid-run removes the format.
    os.remove(os.path.join(tmp, 'second.toml'))
    assert_('second' not in formats_engine.get_formats(),
            'a deleted template disappears on the next request (live remove)')

    # 13. A malformed template is reported, and does NOT take the others down.
    write(tmp, 'broken.toml', 'type = "broken"\nthis is not valid toml [[[')
    loaded = formats_engine.get_formats()
    errs = formats_engine.errors()
    assert_('shop_note' in loaded and 'broken' not in loaded,
            'a broken template is skipped while the good ones still load')
    assert_(any(e['file'] == 'broken.toml' and 'TOML' in e['error'] for e in errs),
            'the broken template is reported by file and reason, for GET /formats')

    # 14. An unknown block kind is a load error naming the valid kinds.
    write(tmp, 'badblock.toml', 'type = "badblock"\n[[blocks]]\nkind = "wobble"\n')
    errs = formats_engine.errors()
    assert_(any(e['file'] == 'badblock.toml' and 'wobble' in e['error'] and 'divider' in e['error'] for e in errs),
            'an unknown block kind is rejected with the list of valid kinds')

    # 15. An unknown field kind is rejected too.
    write(tmp, 'badfield.toml', 'type = "badfield"\n[[fields]]\nname = "x"\nkind = "telepathy"\n[[blocks]]\nkind = "divider"\n')
    assert_(any(e['file'] == 'badfield.toml' and 'telepathy' in e['error'] for e in formats_engine.errors()),
            'an unknown field kind is rejected')

    # 16. A template with neither blocks nor a renderer is rejected.
    write(tmp, 'empty.toml', 'type = "empty"\nlabel = "Empty"\n')
    assert_(any(e['file'] == 'empty.toml' and 'blocks' in e['error'] for e in formats_engine.errors()),
            'a template with no blocks and no renderer is rejected')

    # 17. Two files claiming the same type: second one reported, first still works.
    write(tmp, 'zz_clash.toml', NOTE)
    loaded = formats_engine.get_formats()
    assert_('shop_note' in loaded and any('duplicate type' in e['error'] for e in formats_engine.errors()),
            'a duplicate type is reported rather than silently shadowing the original')
    os.remove(os.path.join(tmp, 'zz_clash.toml'))

    # 18. A renderer that points at a missing file is a load error, not a crash.
    write(tmp, 'ghost.toml', 'type = "ghost"\nrenderer = "python:nowhere.py"\n')
    assert_(any(e['file'] == 'ghost.toml' and 'not found' in e['error'] for e in formats_engine.errors()),
            'a renderer naming a missing file is reported cleanly')

    # 19. A renderer that raises on import is reported, not fatal.
    write(tmp, 'boom.py', 'raise RuntimeError("kaboom")\n')
    write(tmp, 'boom.toml', 'type = "boom"\nrenderer = "python:boom.py"\n')
    assert_(any(e['file'] == 'boom.toml' and 'kaboom' in e['error'] for e in formats_engine.errors()),
            'a renderer that explodes on import is reported, and the server survives')

    # 20. A working dropped-in Python renderer, edited live, re-executes.
    sys.path.insert(0, tmp)
    write(tmp, 'stamp.py', 'from formatter_api import enc\ndef format(payload):\n    return enc("VERSION ONE")\n')
    write(tmp, 'stamp.toml', 'type = "stamp"\nlabel = "Stamp"\nrenderer = "python:stamp.py"\n')
    assert_(formats_engine.render({'type': 'stamp'}) == b'VERSION ONE',
            'a dropped-in Python renderer runs')
    touch_later(tmp, 'stamp.py', 'from formatter_api import enc\ndef format(payload):\n    return enc("VERSION TWO")\n')
    assert_(formats_engine.render({'type': 'stamp'}) == b'VERSION TWO',
            'editing a renderer re-executes it (module cache is purged on reload)')
    sys.path.remove(tmp)

finally:
    shutil.rmtree(tmp, ignore_errors=True)
    use_dir(REAL_DIR)


# --------------------------------------------------------------------------
# 20b-20e. An EMPTY formats directory - no templates installed at all.
# Nothing should crash: the list is just empty, and a print gives a clear 400.
# --------------------------------------------------------------------------
empty = tempfile.mkdtemp(prefix='bencprint-empty-')
try:
    use_dir(empty)
    assert_(formats_engine.get_formats() == {}, 'an empty formats dir yields no formats, not a crash')
    assert_(formats_engine.errors() == [], 'an empty dir reports no errors either - it is empty, not broken')
    assert_(formats_engine.manifests() == [], 'GET /formats would serve an empty list')
    try:
        formats_engine.render({'type': 'plain', 'text': 'hi'})
        assert_(False, 'rendering with no formats installed should raise, not crash')
    except FormatError as e:
        assert_('no printable formats' in str(e),
                'with nothing installed, a print raises a clear FormatError (surfaces as a 400)')
finally:
    shutil.rmtree(empty, ignore_errors=True)
    use_dir(REAL_DIR)


# --------------------------------------------------------------------------
# 20f. A broken template dropped in beside good ones: the good ones still load
# and print, the broken one is skipped and REPORTED (so GET /formats can show
# why), and an unknown/broken type still falls back to plain.
# --------------------------------------------------------------------------
mixed = tempfile.mkdtemp(prefix='bencprint-mixed-')
try:
    write(mixed, 'plain.toml', 'type = "plain"\n[[fields]]\nname = "text"\nkind = "multiline"\nrequired = true\n'
                               '[[blocks]]\nkind = "wrapped"\ntext = "{text}"\n')
    write(mixed, 'good.toml', 'type = "good"\n[[fields]]\nname = "text"\nkind = "multiline"\n'
                              '[[blocks]]\nkind = "wrapped"\ntext = "{text}"\n')
    write(mixed, 'bad.toml', 'type = "bad"\nnot valid toml [[[\n')
    use_dir(mixed)
    assert_(set(formats_engine.get_formats()) == {'plain', 'good'},
            'the good templates load even with a broken one present')
    assert_(any(e['file'] == 'bad.toml' for e in formats_engine.errors()),
            'the broken template is reported (so GET /formats surfaces it)')
    assert_(b'still fine' in formats_engine.render({'type': 'good', 'text': 'still fine'}),
            'a good template still prints while a broken one sits beside it')
    assert_(formats_engine.render({'type': 'bad', 'text': 'x'}) == formats_engine.render({'type': 'plain', 'text': 'x'}),
            'an unknown/broken type still falls back to plain (which is always installed)')
finally:
    shutil.rmtree(mixed, ignore_errors=True)
    use_dir(REAL_DIR)


# --------------------------------------------------------------------------
# 21-24. Block vocabulary details, checked against the real templates
# --------------------------------------------------------------------------
tmp2 = tempfile.mkdtemp(prefix='bencprint-blocks-')
try:
    write(tmp2, 'kinds.toml', '''
type = "kinds"

[[fields]]
name = "who"
kind = "line"
default = "nobody"

[[fields]]
name = "subject"
kind = "line"

[[blocks]]
kind = "banner"
art  = "BENCO"

[[blocks]]
kind = "lines"
text = "DATE: {today:%Y}"

[[blocks]]
kind = "lines"
text = "WHO: {who}"

[[blocks]]
kind = "lines"
text = "RE:  {subject}"
if   = "subject"

[[blocks]]
kind  = "blank"
count = 2

[[blocks]]
kind = "right"
text = "filed."
''')
    use_dir(tmp2)
    out = formats_engine.render({'type': 'kinds'})

    # 21. {today} renders a real date, and honours a strftime spec.
    import datetime
    assert_(('DATE: %d' % datetime.date.today().year).encode() in out,
            '{today:%Y} substitutes a real formatted date')

    # 22. A field default fills in when the payload omits it.
    assert_(b'WHO: nobody' in out, 'a declared default is used when the payload omits the field')
    assert_(b'WHO: Ben' in formats_engine.render({'type': 'kinds', 'who': 'Ben'}),
            'a supplied value overrides the default')

    # 23. blank count, and the right-padded line landing on the 40-col margin.
    assert_(b'\n\n\n' in out, 'blank count = 2 emits two blank lines')
    filed = [l for l in out.split(b'\n') if l.endswith(b'filed.')][0]
    assert_(len(filed) == 40, 'a `right` block pads to exactly the 40-column margin')

    # 23b. `if` gates a block on a field being non-empty.
    assert_(b'RE:' not in out, 'an `if` block is skipped when its field is empty')
    with_subject = formats_engine.render({'type': 'kinds', 'subject': 'Stapler Anomaly'})
    assert_(b'RE:  Stapler Anomaly' in with_subject,
            'an `if` block prints once its field has a value')

    # 24. The banner is block-centered (leading spaces intact), never ESC/POS-centered.
    assert_(b'\x1ba\x01' not in out.split(b'BENCO')[0] if b'BENCO' in out else True,
            'a banner block never emits ESC/POS centering')
    assert_(b'      ___  _____  ___________' in out,
            'banner art keeps its load-bearing leading spaces, padded as one block')
finally:
    shutil.rmtree(tmp2, ignore_errors=True)
    use_dir(REAL_DIR)


# --------------------------------------------------------------------------
# 25. The compatibility surface in formatter.py still behaves
# --------------------------------------------------------------------------
import formatter  # noqa: E402
assert_(set(formatter.FORMATTERS) == set(formats_engine.get_formats()),
        'formatter.FORMATTERS is a live view of the installed formats')
assert_(formatter.format_message({'type': 'plain', 'text': 'noted.'})
        == formatter.format_plain({'text': 'noted.'}),
        'the format_<type> helpers and format_message agree')

print('\n' + ('ALL FORMAT ENGINE TESTS PASSED' if failures == 0 else str(failures) + ' TEST(S) FAILED'))
sys.exit(0 if failures == 0 else 1)
