#!/usr/bin/env python3
"""Tests for text2checklist.

The parser is pure and tested directly. Following this repo's philosophy, the
only things mocked are the actual network boundaries: urllib.request.urlopen for
the Ollama (--llm) call and the printer POST. Everything else runs for real.
"""

import io
import json
import os
import sys
import urllib.error

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import text2checklist as t2c

failures = 0


def assert_(cond, msg):
    global failures
    if cond:
        print('ok: ' + msg)
    else:
        failures += 1
        print('FAIL: ' + msg)


def parse(text, **kw):
    # Silence non-fatal warnings unless a test asks to capture them.
    kw.setdefault('warn', lambda m: None)
    return t2c.parse_checklist(text, **kw)


# --- flat lists ------------------------------------------------------------
p = parse('- sweep the bay\n- reflow U3')
assert_(p['type'] == 'todo', 'payload type is todo')
assert_(p['items'] == ['sweep the bay', 'reflow U3'], 'dash tasks become plain strings')
assert_('checklist' not in p and 'numbered' not in p, 'a plain dash list carries no top-level style flag')

p = parse('[ ] milk\n[x] eggs\n[]bread')
assert_(p['items'] == ['milk', 'eggs', 'bread'], 'tick tasks parse regardless of [ ]/[x]/[] spelling')
assert_(p.get('checklist') is True, 'a header-less tick list sets top-level checklist:true')

p = parse('1. first\n2) second')
assert_(p['items'] == ['first', 'second'], 'numbered tasks (dot or paren) become plain strings')
assert_(p.get('numbered') is True, 'a header-less numbered list sets top-level numbered:true')


# --- title -----------------------------------------------------------------
p = parse('# Groceries\n[ ] milk')
assert_(p['title'] == 'Groceries', 'a single # line sets the title')
assert_(p['items'] == ['milk'], 'the # title line is not itself a task')

p = parse('[ ] milk')
assert_('title' not in p, 'no # line leaves the title to the server default')

p = parse('[ ] milk', default_title='Fallback')
assert_(p['title'] == 'Fallback', 'default_title seeds the title when there is no # line')


# --- sections --------------------------------------------------------------
p = parse('## SHOP FLOOR\n[ ] sweep\n[ ] mop\n## BENCH\n1. reflow U3\n2. test')
items = p['items']
assert_(items[0] == {'text': 'SHOP FLOOR', 'header': True, 'checklist': True},
        'a ## header with tick tasks becomes a checklist section header')
assert_(items[1:3] == ['sweep', 'mop'], 'the checklist section tasks follow as plain strings')
assert_(items[3] == {'text': 'BENCH', 'header': True, 'numbered': True},
        'a following ## header with 1. tasks becomes a numbered section')
assert_(items[4:] == ['reflow U3', 'test'], 'numbered section tasks follow as plain strings')
assert_('checklist' not in p and 'numbered' not in p,
        'section styles do not leak to the top-level leading-section flags')

p = parse('## [ ] SHOP FLOOR\n[ ] sweep')
assert_(p['items'][0] == {'text': 'SHOP FLOOR', 'header': True, 'checkbox': True, 'checklist': True},
        'a "## [ ] Section" gives the header its own box AND a tick section')

p = parse('## PLAIN\n- a\n- b')
assert_(p['items'][0] == {'text': 'PLAIN', 'header': True},
        'a dash-only section header carries no style keys (defaults to dashes)')


# --- leading section then a header -----------------------------------------
p = parse('[ ] lead task\n## SECTION\n- dashed')
assert_(p.get('checklist') is True, 'leading tick tasks still set the top-level flag')
assert_(p['items'] == ['lead task', {'text': 'SECTION', 'header': True}, 'dashed'],
        'a header after leading tasks opens a fresh (dash) section')


# --- closing ---------------------------------------------------------------
p = parse('- x\n> the floor will be clear.')
assert_(p['items'] == ['x'], 'a > line is not a task')
assert_(p.get('closing') == 'the floor will be clear.', 'a > line sets the closing tagline')


# --- lenient bare lines ----------------------------------------------------
p = parse('sweep the bay\nreflow U3')
assert_(p['items'] == ['sweep the bay', 'reflow U3'],
        'bare unmarked lines are taken as plain tasks')


# --- blank lines & mixed style warning -------------------------------------
p = parse('- a\n\n\n- b')
assert_(p['items'] == ['a', 'b'], 'blank lines are ignored')

warned = []
parse('## S\n[ ] a\n- b', warn=lambda m: warned.append(m))
assert_(any('mixed bullet styles' in m for m in warned),
        'mixing styles in one section warns (first wins)')


# --- errors ----------------------------------------------------------------
try:
    parse('# Just a title\n\n')
    assert_(False, 'a title with no tasks should raise')
except t2c.ChecklistError:
    assert_(True, 'a checklist with no task lines raises ChecklistError')

try:
    parse('## header only')
    assert_(False, 'headers without tasks should raise')
except t2c.ChecklistError:
    assert_(True, 'headers with zero tasks raise ChecklistError')


# --- fence stripping -------------------------------------------------------
assert_(t2c._strip_fences('```\n- a\n```') == '- a', '_strip_fences drops a bare ``` fence')
assert_(t2c._strip_fences('```markdown\n- a\n- b\n```') == '- a\n- b',
        '_strip_fences drops a language-tagged fence')
assert_(t2c._strip_fences('- a\n- b') == '- a\n- b', '_strip_fences leaves unfenced text alone')


# --- LLM path (mock the urlopen boundary only) -----------------------------
class FakeResp:
    def __init__(self, payload):
        self._b = json.dumps(payload).encode('utf-8')

    def read(self):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


captured_req = {}


def fake_urlopen_llm(req, timeout=None):
    captured_req['url'] = req.full_url
    captured_req['body'] = json.loads(req.data.decode('utf-8'))
    return FakeResp({'message': {'content': '```\n# Bay\n[ ] sweep\n[ ] mop\n```'}})


_real_urlopen = t2c.urllib.request.urlopen
t2c.urllib.request.urlopen = fake_urlopen_llm
try:
    md = t2c.prose_to_markdown('sweep and mop the bay', model='qwen2.5:3b',
                               ollama_host='http://localhost:11434')
    assert_(md == '# Bay\n[ ] sweep\n[ ] mop', 'prose_to_markdown returns fence-stripped model text')
    assert_(captured_req['url'] == 'http://localhost:11434/api/chat',
            'the Ollama request hits /api/chat on the given host')
    assert_(captured_req['body']['model'] == 'qwen2.5:3b' and captured_req['body']['stream'] is False,
            'the request carries the model and stream:false')
    # And it parses into a real payload end-to-end.
    p = parse(md)
    assert_(p == {'type': 'todo', 'title': 'Bay', 'items': ['sweep', 'mop'], 'checklist': True},
            'the model markdown parses into a checklist payload')
finally:
    t2c.urllib.request.urlopen = _real_urlopen


def fake_urlopen_refused(req, timeout=None):
    raise urllib.error.URLError('Connection refused')


t2c.urllib.request.urlopen = fake_urlopen_refused
try:
    try:
        t2c.prose_to_markdown('x', model='m', ollama_host='http://localhost:11434')
        assert_(False, 'a refused Ollama connection should raise')
    except t2c.ChecklistError as e:
        assert_('ollama' in str(e).lower() and 'ollama pull m' in str(e).lower(),
                'a down Ollama gives an actionable error naming the model')
finally:
    t2c.urllib.request.urlopen = _real_urlopen


# --- printer POST path (mock the urlopen boundary only) --------------------
posted = {}


def fake_urlopen_print(req, timeout=None):
    posted['url'] = req.full_url
    posted['body'] = json.loads(req.data.decode('utf-8'))
    posted['ctype'] = req.headers.get('Content-type')
    return FakeResp({'status': 'printed', 'type': 'todo'})


t2c.urllib.request.urlopen = fake_urlopen_print
try:
    res = t2c.post_payload({'type': 'todo', 'items': ['x']}, host='http://r-triy:8420')
    assert_(res == {'status': 'printed', 'type': 'todo'}, 'post_payload returns the server JSON')
    assert_(posted['url'] == 'http://r-triy:8420/print', 'post_payload targets /print')
    assert_(posted['ctype'] == 'application/json', 'post_payload sends application/json')
finally:
    t2c.urllib.request.urlopen = _real_urlopen


def fake_urlopen_400(req, timeout=None):
    raise urllib.error.HTTPError(
        req.full_url, 400, 'Bad Request', {},
        io.BytesIO(json.dumps({'error': 'formatting failed: todo needs at least one item'}).encode()))


t2c.urllib.request.urlopen = fake_urlopen_400
try:
    try:
        t2c.post_payload({'type': 'todo', 'items': []})
        assert_(False, 'a 400 should raise')
    except t2c.ChecklistError as e:
        assert_('todo needs at least one item' in str(e),
                'a printer 400 surfaces the server error string')
finally:
    t2c.urllib.request.urlopen = _real_urlopen


# --- main() smoke: stdin -> JSON on stdout ---------------------------------
_real_stdin, _real_stdout = sys.stdin, sys.stdout
sys.stdin = io.StringIO('# Chores\n[ ] dishes\n')
sys.stdout = io.StringIO()
try:
    rc = t2c.main([])
    out = sys.stdout.getvalue()
finally:
    sys.stdin, sys.stdout = _real_stdin, _real_stdout
assert_(rc == 0, 'main() with stdin returns 0')
assert_(json.loads(out) == {'type': 'todo', 'title': 'Chores', 'items': ['dishes'], 'checklist': True},
        'main() prints the JSON payload to stdout by default')

# --title overrides an inline # title.
sys.stdin = io.StringIO('# Inline\n- x\n')
sys.stdout = io.StringIO()
try:
    t2c.main(['--title', 'Override'])
    out = sys.stdout.getvalue()
finally:
    sys.stdin, sys.stdout = _real_stdin, _real_stdout
assert_(json.loads(out)['title'] == 'Override', '--title wins over an inline # title')


print('\n' + ('ALL text2checklist TESTS PASSED' if failures == 0 else str(failures) + ' TEST(S) FAILED'))
sys.exit(1 if failures else 0)
