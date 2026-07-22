"""Discovers, validates and renders the drop-in formats in `formats/`.

Every printable format - including the eight that shipped hardcoded - is a
`.toml` manifest in `formats/`. The manifest owns the format's identity
(`type`, `label`) and its inputs (`[[fields]]`, which is what lets the clients
build a panel for it without knowing anything about it in advance). How the
bytes get drawn is the only thing that varies:

  * no `renderer` key  -> this module walks the manifest's `[[blocks]]` list
    and emits the receipt itself. No code involved; safe to drop in.
  * `renderer = "python:<file>.py"` -> that file, in the same directory, is
    imported and its `format(payload)` returns the complete byte stream. This
    is the escape hatch for formats whose output is real computation (the
    invoice math in the BOMs, the section logic in the to-do list) rather than
    a layout.

Files are re-read whenever the directory changes, so a template can be added
or removed while the service is running. A broken file is skipped and reported
via `errors()` (surfaced on `GET /formats`) rather than taking the server down
with it - one bad template must never cost you the printer.

The full authoring reference is `formats/WRITING-TEMPLATES.md`.
"""

import datetime
import importlib.util
import os
import re
import sys
# tomllib is stdlib from Python 3.11. The Pi's Armbian python3 may be older, and
# a bare `import tomllib` there would take the whole print server down at import
# time - not just the formats. `tomli` is the same library under its pre-stdlib
# name (`pip install tomli`), so fall back to it before giving up, and make the
# failure say exactly what to do about it.
try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - only on Python < 3.11
    try:
        import tomli as tomllib
    except ModuleNotFoundError:
        raise ModuleNotFoundError(
            'reading formats/*.toml needs tomllib (Python 3.11+) or the tomli '
            'backport on older Pythons - run: pip install tomli'
        )

from formatter_api import (
    ALIGN_CENTER, ALIGN_LEFT, ALIGN_RIGHT, BANNERS, BOLD_OFF, BOLD_ON,
    INIT, LEADING_FEED, LINE_WIDTH, TRAILING_FEED,
    center_block, divider, enc, feed, right_pad_line, sanitize, titled,
    wrap_text,
)

FORMATS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'formats')

# A Python-renderer template does `from formatter_api import ...`, so the
# directory holding this module has to be importable no matter what the process
# was launched from.
_HERE = os.path.dirname(os.path.abspath(__file__))
for _path in (_HERE, FORMATS_DIR):
    # FORMATS_DIR too, so templates can import shared helpers sitting beside
    # them (`from _bom_common import format_bom`).
    if _path not in sys.path:
        sys.path.insert(0, _path)

BLOCK_KINDS = {
    'banner', 'art', 'title', 'center_bold', 'center', 'wrapped', 'lines',
    'divider', 'blank', 'right', 'right_align',
}
FIELD_KINDS = {'line', 'multiline', 'money', 'number', 'choice', 'items', 'todo_items'}
TEXT_FIELD_KINDS = {'line', 'multiline', 'choice'}
ALIGNMENTS = {'left': ALIGN_LEFT, 'center': ALIGN_CENTER, 'right': ALIGN_RIGHT}

# `{field}`, or `{today:%Y-%m-%d}` for the one built-in dynamic value.
_PLACEHOLDER = re.compile(r'\{([a-zA-Z_][a-zA-Z0-9_]*)(?::([^{}]*))?\}')
_DEFAULT_DATE_FORMAT = '%B %d, %Y'


class FormatError(ValueError):
    """A template is malformed. Raised at load time (bad manifest) or at render
    time (a required field is missing); the caller turns it into a 400.

    Subclasses ValueError deliberately: the renderers raise plain ValueError for
    bad payloads, and `POST /print` catches one thing for both."""


class Format:
    """One loaded template: its manifest, plus whichever renderer draws it."""

    def __init__(self, type, label, order, fields, blocks, renderer, path,
                 description='', renderer_path=None):
        self.type = type
        self.label = label
        self.order = order
        self.fields = fields
        self.blocks = blocks
        self.renderer = renderer          # callable, or None for declarative
        self.path = path
        self.description = description
        self.renderer_path = renderer_path

    @property
    def is_declarative(self):
        return self.renderer is None

    def render(self, payload):
        if self.renderer is not None:
            return self.renderer(payload)
        return _render_blocks(self, payload)

    def manifest(self):
        """The JSON shape `GET /formats` serves - everything a client needs to
        build a panel for this format, and nothing about how it's rendered."""
        return {
            'type': self.type,
            'label': self.label,
            'order': self.order,
            'description': self.description,
            'fields': self.fields,
            'declarative': self.is_declarative,
        }


# --------------------------------------------------------------------------
# Manifest loading
# --------------------------------------------------------------------------

def _require(cond, msg):
    if not cond:
        raise FormatError(msg)


def _normalize_field(field, index, type_name):
    _require(isinstance(field, dict), f'{type_name}: [[fields]] entry {index} must be a table')
    name = field.get('name')
    _require(isinstance(name, str) and name.strip(), f'{type_name}: [[fields]] entry {index} needs a name')
    kind = field.get('kind', 'line')
    _require(kind in FIELD_KINDS,
             f'{type_name}: field "{name}" has unknown kind "{kind}" (valid: {", ".join(sorted(FIELD_KINDS))})')
    out = dict(field)
    out['name'] = name
    out['kind'] = kind
    out.setdefault('label', name)
    out.setdefault('required', False)
    return out


def _normalize_block(block, index, type_name):
    _require(isinstance(block, dict), f'{type_name}: [[blocks]] entry {index} must be a table')
    kind = block.get('kind')
    _require(kind in BLOCK_KINDS,
             f'{type_name}: [[blocks]] entry {index} has unknown kind "{kind}" '
             f'(valid: {", ".join(sorted(BLOCK_KINDS))})')
    align = block.get('align')
    _require(align is None or align in ALIGNMENTS,
             f'{type_name}: [[blocks]] entry {index} has unknown align "{align}" (valid: left, center, right)')
    if kind == 'banner':
        art = block.get('art')
        _require(art in BANNERS,
                 f'{type_name}: [[blocks]] entry {index} names unknown banner "{art}" '
                 f'(valid: {", ".join(sorted(BANNERS))}); use kind = "art" for inline art')
    if kind == 'art':
        _require(isinstance(block.get('text'), str) and block['text'].strip(),
                 f'{type_name}: [[blocks]] entry {index} (art) needs a text block')
    return dict(block)


def _load_renderer(spec, type_name, directory, generation):
    """Import `renderer = "python:<file>.py"` from the formats directory.

    Module names carry a generation counter so re-dropping an edited file
    genuinely re-executes it instead of handing back the cached module."""
    _require(isinstance(spec, str) and spec.startswith('python:'),
             f'{type_name}: renderer must look like "python:<file>.py", got {spec!r}')
    filename = spec[len('python:'):].strip()
    _require(filename and '/' not in filename and '\\' not in filename,
             f'{type_name}: renderer "{filename}" must be a bare filename in the formats directory')
    path = os.path.join(directory, filename)
    _require(os.path.isfile(path), f'{type_name}: renderer file "{filename}" not found in {directory}')

    mod_name = 'bencprint_format_{}_{}'.format(re.sub(r'\W', '_', type_name), generation)
    module_spec = importlib.util.spec_from_file_location(mod_name, path)
    _require(module_spec and module_spec.loader, f'{type_name}: could not load renderer "{filename}"')
    module = importlib.util.module_from_spec(module_spec)
    sys.modules[mod_name] = module
    try:
        module_spec.loader.exec_module(module)
    except Exception as e:
        sys.modules.pop(mod_name, None)
        raise FormatError(f'{type_name}: renderer "{filename}" failed to import: {e}')
    renderer = getattr(module, 'format', None)
    _require(callable(renderer), f'{type_name}: renderer "{filename}" must define format(payload)')
    return renderer, path


def _load_one(toml_path, generation):
    directory = os.path.dirname(toml_path)
    stem = os.path.splitext(os.path.basename(toml_path))[0]
    with open(toml_path, 'rb') as f:
        try:
            manifest = tomllib.load(f)
        except tomllib.TOMLDecodeError as e:
            raise FormatError(f'{stem}: invalid TOML - {e}')

    type_name = manifest.get('type', stem)
    _require(isinstance(type_name, str) and re.fullmatch(r'[a-z][a-z0-9_]*', type_name),
             f'{stem}: type must be lower_snake_case, got {type_name!r}')
    label = manifest.get('label', type_name)
    order = manifest.get('order', 500)
    _require(isinstance(order, int), f'{type_name}: order must be an integer')
    description = manifest.get('description', '')

    fields = [_normalize_field(f, i, type_name) for i, f in enumerate(manifest.get('fields', []))]
    seen = set()
    for f in fields:
        _require(f['name'] not in seen, f'{type_name}: duplicate field name "{f["name"]}"')
        seen.add(f['name'])

    renderer = renderer_path = None
    blocks = []
    if manifest.get('renderer'):
        renderer, renderer_path = _load_renderer(manifest['renderer'], type_name, directory, generation)
    else:
        raw_blocks = manifest.get('blocks', [])
        _require(raw_blocks, f'{type_name}: needs either [[blocks]] or a renderer key')
        blocks = [_normalize_block(b, i, type_name) for i, b in enumerate(raw_blocks)]

    return Format(type=type_name, label=label, order=order, fields=fields, blocks=blocks,
                  renderer=renderer, path=toml_path, description=description,
                  renderer_path=renderer_path)


# --------------------------------------------------------------------------
# Rendering (declarative)
# --------------------------------------------------------------------------

def field_values(fmt, payload):
    """Resolve every declared field against the payload, applying defaults and
    enforcing `required`. Text fields are stripped, matching what the original
    hardcoded formatters did before validating them."""
    values = {}
    for field in fmt.fields:
        name, kind = field['name'], field['kind']
        raw = payload.get(name, field.get('default', '' if kind in TEXT_FIELD_KINDS else None))
        if kind in TEXT_FIELD_KINDS:
            value = str(raw).strip() if raw is not None else ''
            if not value and field.get('default'):
                value = str(field['default']).strip()
            if field.get('required') and not value:
                raise FormatError(field.get(
                    'required_message',
                    f'{fmt.type} messages require a non-empty {name} field'))
        else:
            value = raw
            if field.get('required') and not value:
                raise FormatError(field.get(
                    'required_message',
                    f'{fmt.type} messages require a non-empty {name} field'))
        values[name] = value
    return values


def _substitute(template, values):
    def repl(match):
        name, spec = match.group(1), match.group(2)
        if name == 'today' and 'today' not in values:
            return datetime.date.today().strftime(spec or _DEFAULT_DATE_FORMAT)
        value = values.get(name)
        return '' if value is None else str(value)
    return _PLACEHOLDER.sub(repl, template)


def _block_text(block, values):
    return _substitute(block.get('text', ''), values)


def _render_blocks(fmt, payload):
    """Walk a declarative template's blocks.

    Alignment is deliberately NOT auto-managed: the printer keeps whatever
    alignment the previous block left it in, and a block changes it only when
    it says so (`align = "left"`) or when its kind inherently centers. That
    keeps the emitted byte stream exactly what the template describes."""
    values = field_values(fmt, payload)
    out = INIT + feed(LEADING_FEED) + ALIGN_LEFT

    for block in fmt.blocks:
        condition = block.get('if')
        if condition and not values.get(condition):
            continue

        kind = block['kind']
        align = block.get('align')
        if align:
            out += ALIGNMENTS[align]

        if kind == 'banner':
            out += center_block(BANNERS[block['art']])
        elif kind == 'art':
            out += center_block(block['text'].rstrip('\n').split('\n'))
        elif kind == 'title':
            out += titled(_block_text(block, values))
        elif kind == 'center_bold':
            out += ALIGN_CENTER + BOLD_ON + enc(sanitize(_block_text(block, values))) + b'\n' + BOLD_OFF
        elif kind == 'center':
            out += ALIGN_CENTER + enc(sanitize(_block_text(block, values))) + b'\n'
        elif kind == 'wrapped':
            width = block.get('width', LINE_WIDTH)
            for line in wrap_text(_block_text(block, values), width=width):
                out += enc(line) + b'\n'
        elif kind == 'lines':
            for line in sanitize(_block_text(block, values)).split('\n'):
                out += enc(line) + b'\n'
        elif kind == 'divider':
            out += divider(block.get('width', LINE_WIDTH))
        elif kind == 'blank':
            out += b'\n' * int(block.get('count', 1))
        elif kind == 'right':
            out += enc(right_pad_line('', sanitize(_block_text(block, values)))) + b'\n'
        elif kind == 'right_align':
            out += ALIGN_RIGHT + enc(sanitize(_block_text(block, values))) + b'\n' + ALIGN_LEFT

    return out + feed(TRAILING_FEED)


# --------------------------------------------------------------------------
# Discovery + live reload
# --------------------------------------------------------------------------

_cache = {'signature': None, 'formats': {}, 'errors': [], 'generation': 0}


def _signature(directory):
    """Cheap fingerprint of the directory - name/mtime/size of every template
    file. Changes when a file is added, removed, or edited, which is exactly
    when a reload is needed."""
    try:
        entries = []
        with os.scandir(directory) as it:
            for entry in it:
                if entry.is_file() and entry.name.endswith(('.toml', '.py')):
                    stat = entry.stat()
                    entries.append((entry.name, stat.st_mtime_ns, stat.st_size))
        return tuple(sorted(entries))
    except FileNotFoundError:
        return None


def _load_all(directory, generation):
    formats, errors = {}, []
    if not os.path.isdir(directory):
        return formats, [{'file': directory, 'error': 'formats directory not found'}]

    for name in sorted(os.listdir(directory)):
        if not name.endswith('.toml'):
            continue
        path = os.path.join(directory, name)
        try:
            fmt = _load_one(path, generation)
        except FormatError as e:
            errors.append({'file': name, 'error': str(e)})
            continue
        except Exception as e:   # a template must never take the server down
            errors.append({'file': name, 'error': f'{type(e).__name__}: {e}'})
            continue
        if fmt.type in formats:
            errors.append({'file': name, 'error': f'duplicate type "{fmt.type}" (already defined by '
                                                  f'{os.path.basename(formats[fmt.type].path)})'})
            continue
        formats[fmt.type] = fmt
    return formats, errors


def _purge_module_cache(directory):
    """Drop every already-imported module that lives in the formats directory.

    Renderers may import shared helpers from beside them (`_bom_common`), and a
    plain import would be served from sys.modules forever - editing the helper
    would silently do nothing until a restart. Generation-suffixed renderer
    modules are dropped by name for the same reason."""
    directory = os.path.abspath(directory)
    for name, module in list(sys.modules.items()):
        path = getattr(module, '__file__', None)
        if path and os.path.dirname(os.path.abspath(path)) == directory:
            del sys.modules[name]


def reload(directory=None):
    """Force a re-read, ignoring the cache."""
    directory = directory or FORMATS_DIR
    _purge_module_cache(directory)
    _cache['generation'] += 1
    formats, errors = _load_all(directory, _cache['generation'])
    _cache['signature'] = _signature(directory)
    _cache['formats'] = formats
    _cache['errors'] = errors
    return formats, errors


def _ensure_current(directory=None):
    directory = directory or FORMATS_DIR
    signature = _signature(directory)
    if signature != _cache['signature'] or not _cache['formats']:
        reload(directory)
    return _cache


def get_formats():
    """type -> Format, reloading first if anything in formats/ changed."""
    return _ensure_current()['formats']


def errors():
    """Templates that failed to load, as [{file, error}] - served on
    GET /formats so a broken drop-in explains itself instead of just
    silently not appearing."""
    _ensure_current()
    return list(_cache['errors'])


def manifests():
    """Every loaded format's client-facing manifest, in display order."""
    formats = get_formats()
    return [f.manifest() for f in sorted(formats.values(), key=lambda f: (f.order, f.label.lower()))]


def get_format(type_name):
    return get_formats().get(type_name)


def render(payload):
    """Dispatch a payload to its format. An unrecognised type falls back to
    `plain`, exactly as the hardcoded FORMATTERS dict did."""
    formats = get_formats()
    fmt = formats.get(payload.get('type', 'plain')) or formats.get('plain')
    if fmt is None:
        raise FormatError('no printable formats are loaded (is server/formats/ present?)')
    return fmt.render(payload)
