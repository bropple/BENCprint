"""Pure request-building/network logic, deliberately free of any GUI
framework import so it can be tested (and reused) independently of Tkinter."""
import json
import re
import os
import sys
import urllib.parse
import urllib.request
import urllib.error

# Legacy display-label -> type map. The dropdown is server-driven now (labels
# come from each format's manifest), so this only serves callers that still pass
# a label. It carries the private BENCO labels too, so an install of
# BENCprint-BENCO-Templates keeps working through the same path.
TYPE_MAP = {
    "Receipt": "receipt",
    "To-Do List": "todo",
    "Mouser BOM": "mouser_bom",
    "DigiKey BOM": "digikey_bom",
    "Plain": "plain",
    # Present only when the private template repo is installed:
    "R. Triy": "r_triy",
    "R. Triy Memo": "r_triy_memo",
    "C. Maximus": "c_maximus",
    "BENCO Receipt": "benco_receipt",
    "BENCO To-Do": "benco_todo",
}

DEFAULT_URL = "http://10.0.0.223:8420/print"

# --------------------------------------------------------------------------
# Format discovery
#
# Formats live on the server as drop-in files (server/formats/), so the real
# list is whatever `GET /formats` says right now - not a constant in this file.
# The app asks the server at startup, caches the answer to disk, and falls back
# to the cache and then to this built-in list, so it still opens (and can still
# print the eight that have always existed) with no server reachable.
# --------------------------------------------------------------------------

# The formats that ship with the server, used only as the last-resort offline
# fallback. Only identity is needed: these all have hand-built panels, so their
# field lists aren't consulted. Anything else the server offers (including the
# private BENCO templates) arrives via GET /formats.
BUILTIN_FORMATS = [
    {"type": "plain", "label": "Plain", "order": 10, "fields": []},
    {"type": "receipt", "label": "Receipt", "order": 20, "fields": []},
    {"type": "todo", "label": "To-Do List", "order": 30, "fields": []},
    {"type": "mouser_bom", "label": "Mouser BOM", "order": 50, "fields": []},
    {"type": "digikey_bom", "label": "DigiKey BOM", "order": 55, "fields": []},
]

# Formats the GUI draws with its own purpose-built panel; anything else gets a
# panel generated from its declared fields. The BENCO types are listed because
# they share a schema with the generic ones and reuse the same panels when the
# private template repo is installed - they're simply never offered when it
# isn't, since the dropdown only shows what the server actually has.
NATIVE_PANEL_TYPES = {
    "plain", "receipt", "todo", "mouser_bom", "digikey_bom",
    "r_triy", "r_triy_memo", "c_maximus", "benco_receipt", "benco_todo",
}

# Types that share a hand-built panel: BENCO variant -> the panel's own type.
PANEL_ALIASES = {"benco_receipt": "receipt", "benco_todo": "todo"}


def formats_url(print_url: str) -> str:
    """Derive the /formats URL from the configured /print endpoint, so there's
    only ever one address to type into the app."""
    parts = urllib.parse.urlsplit(print_url.strip())
    path = parts.path or ""
    if path.endswith("/print"):
        path = path[: -len("/print")] + "/formats"
    else:
        path = path.rstrip("/") + "/formats"
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, path, "", ""))


def fetch_formats(print_url: str, timeout: float = 5.0):
    """Ask the server what it can print. Returns (formats, errors).

    `errors` is the server's own list of templates that failed to load - worth
    surfacing, since "my new template isn't in the list" is otherwise silent."""
    url = formats_url(print_url)
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Server rejected the format request: HTTP {e.code}") from e
    except Exception as e:
        raise RuntimeError(f"Could not reach {url}: {e}") from e

    formats = [f for f in (data.get("formats") or []) if isinstance(f, dict) and f.get("type")]
    if not formats:
        raise RuntimeError(f"{url} returned no formats")
    for f in formats:
        f.setdefault("label", f["type"])
        f.setdefault("order", 500)
        f.setdefault("fields", [])
    return formats, (data.get("errors") or [])


def formats_cache_path() -> str:
    """Where the last-seen format list is remembered between runs.

    Deliberately NOT next to the executable: the .exe often lives somewhere
    unwritable, and PyInstaller's own extraction dir is temporary."""
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
        return os.path.join(base, "BENCprint", "formats.json")
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    return os.path.join(base, "bencprint", "formats.json")


def save_cached_formats(formats, path: str = None) -> None:
    path = path or formats_cache_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"formats": formats}, f)
    except OSError:
        pass   # a cache that can't be written is not worth an error dialog


def load_cached_formats(path: str = None):
    """The last format list this machine saw, or None."""
    path = path or formats_cache_path()
    try:
        with open(path, encoding="utf-8") as f:
            formats = json.load(f).get("formats")
    except (OSError, ValueError):
        return None
    if not isinstance(formats, list) or not formats:
        return None
    return [f for f in formats if isinstance(f, dict) and f.get("type")]


def resolve_formats(print_url: str, timeout: float = 5.0):
    """The startup sequence: ask the server, fall back to the on-disk cache,
    fall back to the built-in eight. Returns (formats, errors, source)."""
    try:
        formats, errors = fetch_formats(print_url, timeout=timeout)
        save_cached_formats(formats)
        return formats, errors, "server"
    except RuntimeError:
        cached = load_cached_formats()
        if cached:
            return cached, [], "cache"
        return list(BUILTIN_FORMATS), [], "builtin"


# --------------------------------------------------------------------------
# User preferences: remembered field defaults
#
# A field's default is normally the template's own (`default =` in the manifest,
# or a hardcoded value on a hand-built panel). A user can override that with
# their OWN remembered default, so e.g. a preferred closing line ("tagline")
# pre-fills on every restart until they change or clear it.
#
# Remembered defaults are keyed by (SCOPE, field name). The scope keeps groups
# of formats independent, so you can remember a DIFFERENT tagline per group:
#   - SCOPE_RECEIPT ("receipt")  - the receipt and both BOM panels, which share
#     one closing field in the desktop app, so they share one tagline.
#   - SCOPE_TODO ("todo")        - the to-do list's own (future-tense) tagline.
#   - a generated format uses its own message type as the scope, so each custom
#     format remembers its fields independently.
#
# This is a client-side preference - the server and its templates are untouched;
# the remembered value just pre-fills the input, and leaving a field empty still
# lets the template apply its own default at print time. The desktop app
# persists these to a config file (shape below); the web UI keeps the IDENTICAL
# shape in localStorage.
# --------------------------------------------------------------------------

# The two built-in closing-line groups. Kept as constants so the app and the
# tests agree on the scope names.
SCOPE_RECEIPT = "receipt"
SCOPE_TODO = "todo"


def prefs_path() -> str:
    """Where remembered preferences live. Config, not cache - so it sits under
    the config dir, separate from the format cache which is disposable."""
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
        return os.path.join(base, "BENCprint", "prefs.json")
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "bencprint", "prefs.json")


def load_prefs(path: str = None) -> dict:
    """The saved preferences, or an empty (but well-shaped) dict. `field_defaults`
    is always a dict of scope -> {field name -> value}; anything malformed on
    disk is dropped rather than trusted."""
    path = path or prefs_path()
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    raw = data.get("field_defaults")
    clean = {}
    if isinstance(raw, dict):
        for scope, fields in raw.items():
            if isinstance(fields, dict):
                clean[scope] = {n: v for n, v in fields.items() if isinstance(v, str) and v != ""}
    data["field_defaults"] = clean
    return data


def save_prefs(prefs: dict, path: str = None) -> None:
    path = path or prefs_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(prefs, f, indent=2)
    except OSError:
        pass   # a preference that can't be written isn't worth an error dialog


def remembered_default(scope: str, name: str, path: str = None):
    """The user's remembered default for `name` within `scope`, or None."""
    value = load_prefs(path)["field_defaults"].get(scope, {}).get(name)
    return value if isinstance(value, str) and value != "" else None


def remember_default(scope: str, name: str, value, path: str = None) -> None:
    """Set (or, with an empty value, clear) the remembered default for a field
    within a scope. A scope left with no fields is dropped, so cleared entries
    don't linger in the file."""
    prefs = load_prefs(path)
    fields = prefs["field_defaults"].setdefault(scope, {})
    value = "" if value is None else str(value).strip()
    if value:
        fields[name] = value
    else:
        fields.pop(name, None)
        if not fields:
            prefs["field_defaults"].pop(scope, None)
    save_prefs(prefs, path)


def field_default(scope: str, field: dict, path: str = None) -> str:
    """The value a client should pre-fill a declared field with: the user's
    remembered default for (scope, name) if they set one, else the template's
    declared default."""
    name = field.get("name", "")
    remembered = remembered_default(scope, name, path)
    if remembered is not None:
        return remembered
    declared = field.get("default")
    return "" if declared is None else str(declared)


# --------------------------------------------------------------------------
# Payload building for formats with no hand-built panel
# --------------------------------------------------------------------------

TEXT_KINDS = {"line", "multiline", "choice"}
NUMBER_KINDS = {"money", "number"}


def _clean_dynamic_items(field, rows):
    """Clean an `items` field's raw rows into payload items.

    Mirrors the rules the hand-built panels already use: the first declared
    column is the identity (a row with a blank one is an unfilled row, not an
    error), numeric columns must parse, a non-positive qty drops the row, and
    duplicate identities are rejected before sending rather than by the
    server."""
    columns = field.get("columns") or []
    if not columns:
        return [r for r in rows if any(str(v).strip() for v in r.values())]
    key_col = columns[0]["name"]
    numeric = {c["name"] for c in columns if c.get("kind") in ("number", "money")}

    clean = []
    for row in rows:
        key = str(row.get(key_col, "")).strip()
        if not key:
            continue
        item = {key_col: key}
        for col in columns[1:]:
            name = col["name"]
            raw = row.get(name, "")
            raw = "" if raw is None else str(raw).strip()
            if name in numeric:
                if raw == "":
                    item[name] = 0.0
                    continue
                try:
                    item[name] = float(raw)
                except ValueError:
                    raise ValueError(f'item "{key}" has a non-numeric {col.get("label", name)}')
            else:
                item[name] = raw
        if "qty" in item and item["qty"] <= 0:
            continue
        clean.append(item)

    seen, duplicates = set(), []
    for item in clean:
        low = item[key_col].lower()
        if low in seen and item[key_col] not in duplicates:
            duplicates.append(item[key_col])
        seen.add(low)
    if duplicates:
        dup_list = ", ".join(f'"{d}"' for d in duplicates)
        raise ValueError(f"duplicate {columns[0].get('label', key_col)}: {dup_list} - combine or rename before sending")
    return clean


def _clean_todo_items(rows):
    """Same shape the BENCO To-Do panel produces: a string per task, a
    {text, header, numbered} dict per section header, blanks dropped."""
    clean = []
    for it in rows:
        if isinstance(it, dict):
            text = str(it.get("text", "")).strip()
            if not text:
                continue
            if it.get("header"):
                checklist = bool(it.get("checklist"))
                clean.append({
                    "text": text, "header": True,
                    "numbered": bool(it.get("numbered")) and not checklist,
                    "checkbox": bool(it.get("checkbox")),
                    "checklist": checklist,
                })
            else:
                clean.append(text)
        else:
            text = str(it).strip()
            if text:
                clean.append(text)
    return clean


def build_dynamic_payload(msg_type: str, fields: list, values: dict) -> dict:
    """Build a payload for a format the client has never seen, from its declared
    fields plus the raw values a generated panel collected.

    Empty optional fields are omitted entirely rather than sent blank, so the
    server's own defaults (a template's `default =`) still apply."""
    payload = {"type": msg_type}
    for field in fields or []:
        name = field.get("name")
        if not name:
            continue
        kind = field.get("kind", "line")
        label = field.get("label", name)
        raw = values.get(name)

        if kind in TEXT_KINDS:
            text = "" if raw is None else str(raw).strip()
            if not text:
                if field.get("required"):
                    raise ValueError(f"{label} cannot be empty")
                continue
            payload[name] = text
        elif kind in NUMBER_KINDS:
            text = "" if raw is None else str(raw).strip()
            if not text:
                if field.get("required"):
                    raise ValueError(f"{label} cannot be empty")
                continue
            try:
                payload[name] = float(text)
            except ValueError:
                raise ValueError(f'{label} "{text}" is not a valid number')
        elif kind == "items":
            items = _clean_dynamic_items(field, raw or [])
            if not items:
                if field.get("required"):
                    raise ValueError(f"add at least one {label.rstrip('s')}")
                continue
            payload[name] = items
        elif kind == "todo_items":
            items = _clean_todo_items(raw or [])
            if not items:
                if field.get("required"):
                    raise ValueError(f"add at least one {label.rstrip('s')}")
                continue
            payload[name] = items

    return payload


def build_payload(display_type: str, text: str = '', items: list = None, title: str = None, subject: str = None, shipping: str = None, carrier: str = None, closing: str = None, tax: str = None) -> dict:
    """For R. Triy / Plain: just wraps the text. For BENCO Receipt:
    validates and cleans a list of {name, qty, price} dicts into numeric
    items, matching what the formatter's line-item math expects."""
    # Accepts either a display label (legacy callers) or a message type
    # directly - a type is lower_snake_case, which is exactly the server's own
    # rule for one. Anything else falls back to plain, as it always has.
    msg_type = TYPE_MAP.get(display_type)
    if msg_type is None:
        msg_type = display_type if re.fullmatch(r'[a-z][a-z0-9_]*', display_type or '') else "plain"
    payload = {"type": msg_type}

    if msg_type in ("receipt", "benco_receipt"):
        clean_items = []
        for item in (items or []):
            name = str(item.get("name", "")).strip()
            if not name:
                continue
            try:
                qty = float(item.get("qty", 1))
                price = float(item.get("price", 0))
            except (TypeError, ValueError):
                raise ValueError(f'item "{name}" has a non-numeric qty or price')
            if qty <= 0:
                continue  # invalid quantity - silently skipped, not an error
            clean_items.append({"name": name, "qty": qty, "price": price})

        seen = set()
        duplicates = []
        for it in clean_items:
            key = it["name"].lower()
            if key in seen and it["name"] not in duplicates:
                duplicates.append(it["name"])
            seen.add(key)
        if duplicates:
            dup_list = ", ".join(f'"{d}"' for d in duplicates)
            raise ValueError(f"duplicate item name(s): {dup_list} - combine quantities or rename before sending")

        text_clean = text.strip()
        if not clean_items and not text_clean:
            raise ValueError("add at least one item, or some message text")
        if title and title.strip():
            payload["title"] = title.strip()
        if text_clean:
            payload["text"] = text_clean
        if clean_items:
            payload["items"] = clean_items
        if closing and closing.strip():
            payload["closing"] = closing.strip()
        if tax and str(tax).strip():
            try:
                payload["tax"] = float(tax)
            except (TypeError, ValueError):
                raise ValueError(f'tax "{tax}" is not a valid number')
        return payload

    if msg_type in ("mouser_bom", "digikey_bom"):
        # Mouser and DigiKey BOMs share the exact same payload shape (items with
        # mfr/desc/qty/price/tariff, plus shipping/carrier/closing/tax) - only
        # the msg_type and the printed title differ - so one branch builds both.
        clean_items = []
        for item in (items or []):
            mfr = str(item.get("mfr_number", "")).strip()
            if not mfr:
                continue
            try:
                qty = float(item.get("qty", 1))
                price = float(item.get("price", 0))
                tariff_raw = item.get("tariff", 0)
                tariff = float(tariff_raw) if tariff_raw not in (None, "") else 0.0
            except (TypeError, ValueError):
                raise ValueError(f'item "{mfr}" has a non-numeric qty, price, or tariff')
            if qty <= 0:
                continue
            desc = str(item.get("description", "")).strip()
            clean_items.append({"mfr_number": mfr, "description": desc, "qty": qty, "price": price, "tariff": tariff})

        seen = set()
        duplicates = []
        for it in clean_items:
            key = it["mfr_number"].lower()
            if key in seen and it["mfr_number"] not in duplicates:
                duplicates.append(it["mfr_number"])
            seen.add(key)
        if duplicates:
            dup_list = ", ".join(f'"{d}"' for d in duplicates)
            raise ValueError(f"duplicate MFR#(s): {dup_list} - combine quantities before sending")

        if not clean_items:
            raise ValueError("add at least one item")
        if title and title.strip():
            payload["title"] = title.strip()
        if shipping and str(shipping).strip():
            try:
                payload["shipping"] = float(shipping)
            except (TypeError, ValueError):
                raise ValueError(f'shipping "{shipping}" is not a valid number')
        if carrier and carrier.strip():
            payload["carrier"] = carrier.strip()
        if closing and closing.strip():
            payload["closing"] = closing.strip()
        if tax and str(tax).strip():
            try:
                payload["tax"] = float(tax)
            except (TypeError, ValueError):
                raise ValueError(f'tax "{tax}" is not a valid number')
        payload["items"] = clean_items
        return payload

    if msg_type in ("todo", "benco_todo"):
        # To-do entries: a plain string is a task; a dict with header=True is a
        # section header ({text, header, numbered}). Drop blank-text entries.
        clean_items = []
        for it in (items or []):
            if isinstance(it, dict):
                text = str(it.get("text", "")).strip()
                if not text:
                    continue
                if it.get("header"):
                    # A header carries its own box plus the bullet style for the
                    # tasks beneath it. numbered/checklist are the same setting
                    # spelled two ways, so they never both survive.
                    checklist = bool(it.get("checklist"))
                    clean_items.append({
                        "text": text, "header": True,
                        "numbered": bool(it.get("numbered")) and not checklist,
                        "checkbox": bool(it.get("checkbox")),
                        "checklist": checklist,
                    })
                else:
                    clean_items.append(text)
            else:
                text = str(it).strip()
                if text:
                    clean_items.append(text)
        if not clean_items:
            raise ValueError("add at least one to-do item")
        payload["items"] = clean_items
        if title and title.strip():
            payload["title"] = title.strip()
        if closing and closing.strip():
            payload["closing"] = closing.strip()
        return payload

    text_clean = text.strip()
    if not text_clean:
        raise ValueError("message text cannot be empty")
    payload["text"] = text_clean
    if subject and subject.strip():
        payload["subject"] = subject.strip()
    return payload


def send_print(base_url: str, payload: dict, timeout: float = 300.0) -> dict:
    # Generous timeout: the server paces bytes to the printer in software (the
    # printer's hardware flow control doesn't reliably keep a long job from
    # overflowing its buffer), so a large Mouser BOM can legitimately take tens
    # of seconds of wall-clock to hand off. Too-short a timeout would report a
    # failure on a print that's actually succeeding.
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        base_url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(body)
            msg = parsed.get("error", body)
        except json.JSONDecodeError:
            msg = body
        raise RuntimeError(f"Server rejected the request: {msg}") from e
    except urllib.error.URLError as e:
        raise RuntimeError(f"Could not reach the printer endpoint: {e.reason}") from e
