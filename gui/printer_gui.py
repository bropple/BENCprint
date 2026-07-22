import tkinter as tk
from tkinter import ttk, messagebox, filedialog
import sys
import os
import math
import threading
from printer_logic import (
    build_payload, build_dynamic_payload, send_print, resolve_formats,
    load_cached_formats, remembered_default, remember_default, field_default,
    SCOPE_RECEIPT, SCOPE_TODO, BUILTIN_FORMATS, NATIVE_PANEL_TYPES,
    PANEL_ALIASES, TYPE_MAP, DEFAULT_URL,
)
from excel_import import (
    import_items_from_xlsx, import_mouser_bom, looks_like_mouser_export,
    import_digikey_bom, looks_like_digikey_export, import_benco_todo,
    read_meta_sheet, export_benco_receipt, export_mouser_bom, export_digikey_bom,
    export_benco_todo,
)

def resource_path(relative_path):
    """Correct path to a bundled resource, whether running as a plain
    script or as a PyInstaller-built .exe (which extracts bundled data
    to a temp dir at runtime, exposed via sys._MEIPASS)."""
    try:
        base_path = sys._MEIPASS
    except AttributeError:
        base_path = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base_path, relative_path)

BG = "#0c1408"
PANEL_BG = "#182010"
FG = "#cdeab0"
ACCENT = "#78b946"
DIM = "#6f8a5c"
FONT = ("Consolas", 10)
FONT_SMALL = ("Consolas", 8)


def _add_default_star(parent, var, scope, field_name, on_saved):
    """Add a compact star button that remembers the field's current value as the
    user's default for (scope, field_name); an empty value clears it. Whatever's
    saved pre-fills that field on the next launch. `on_saved(msg)` reports it.

    The scope keeps groups independent: the receipt and both BOM panels share
    SCOPE_RECEIPT (one tagline), while the to-do list uses SCOPE_TODO (its own),
    so the two can be remembered separately."""
    def _save():
        value = var.get().strip()
        remember_default(scope, field_name, value)
        on_saved('remembered "{}" as the default {}.'.format(value, field_name)
                 if value else 'cleared the default {}.'.format(field_name))

    tk.Button(parent, text="★", command=_save, font=FONT_SMALL,
              bg="#2a3a1e", fg=ACCENT, relief="flat", width=2,
              ).pack(side="left", padx=(4, 0))


def _pack_move_buttons(frame, row):
    """Attach compact up/down reorder buttons to a row's frame (packed side=left,
    so call this just before the remove button). They invoke row.on_move(row, -1)
    / (row, +1), letting the app reorder the entry without retyping it. Shared by
    every editable row class."""
    tk.Button(frame, text="▲", command=lambda: row.on_move(row, -1),
              font=FONT_SMALL, bg="#2a3a1e", fg=FG, relief="flat", width=2).pack(side="left", padx=(2, 0))
    tk.Button(frame, text="▼", command=lambda: row.on_move(row, 1),
              font=FONT_SMALL, bg="#2a3a1e", fg=FG, relief="flat", width=2).pack(side="left", padx=(0, 2))


class ItemRow:
    """One editable line in the item table: name / qty / price, with a
    live-computed subtotal and a remove button. Kept as its own small
    class so the main app doesn't need to track raw widget references."""

    def __init__(self, parent, on_change, on_remove, on_move):
        self.on_change = on_change
        self.on_remove = on_remove
        self.on_move = on_move

        self.frame = tk.Frame(parent, bg=PANEL_BG)
        self.name_var = tk.StringVar()
        self.qty_var = tk.StringVar(value="1")
        self.price_var = tk.StringVar(value="0.00")
        self.subtotal_var = tk.StringVar(value="$0.00")

        name_entry = tk.Entry(self.frame, textvariable=self.name_var, width=22,
                               font=FONT, bg="#1f2a15", fg=FG, insertbackground=FG)
        qty_entry = tk.Entry(self.frame, textvariable=self.qty_var, width=6,
                              font=FONT, bg="#1f2a15", fg=FG, insertbackground=FG)
        price_entry = tk.Entry(self.frame, textvariable=self.price_var, width=8,
                                font=FONT, bg="#1f2a15", fg=FG, insertbackground=FG)
        subtotal_label = tk.Label(self.frame, textvariable=self.subtotal_var, width=9,
                                   font=FONT, bg=PANEL_BG, fg=ACCENT, anchor="e")
        remove_btn = tk.Button(self.frame, text="x", command=self._remove,
                                font=FONT_SMALL, bg="#3a1a1a", fg="#e0a0a0",
                                relief="flat", width=2)

        for w in (name_entry, qty_entry, price_entry):
            w.bind("<KeyRelease>", lambda e: self._changed())

        name_entry.pack(side="left", padx=2)
        qty_entry.pack(side="left", padx=2)
        price_entry.pack(side="left", padx=2)
        subtotal_label.pack(side="left", padx=4)
        _pack_move_buttons(self.frame, self)
        remove_btn.pack(side="left", padx=2)

    def _changed(self):
        self.update_subtotal()
        self.on_change()

    def _remove(self):
        self.on_remove(self)

    def update_subtotal(self):
        try:
            qty = float(self.qty_var.get())
            price = float(self.price_var.get())
            self.subtotal_var.set("${:.2f}".format(qty * price))
        except ValueError:
            self.subtotal_var.set("--")

    def set_data(self, name, qty, price):
        self.name_var.set(name)
        self.qty_var.set(str(qty))
        # Don't force 2-decimal rounding here - real component pricing
        # (resistors, capacitors bought in bulk) routinely has sub-cent
        # unit prices like $0.015, and rounding on import silently
        # corrupts that data. Keep enough precision to represent it
        # exactly, trimming only genuinely unnecessary trailing zeros.
        price_str = "{:.4f}".format(price).rstrip("0").rstrip(".")
        self.price_var.set(price_str if price_str else "0")
        self.update_subtotal()

    def get_raw(self):
        return {"name": self.name_var.get(), "qty": self.qty_var.get(), "price": self.price_var.get()}

    def destroy(self):
        self.frame.destroy()


class MouserItemRow:
    """One editable line in the Mouser BOM table: MFR#, qty, unit price,
    tariff on one row, with description on its own line beneath (real
    Mouser descriptions run 60-100+ chars, mirroring the actual printed
    layout - MFR# as header, description indented below it)."""

    def __init__(self, parent, on_change, on_remove, on_move):
        self.on_change = on_change
        self.on_remove = on_remove
        self.on_move = on_move

        self.frame = tk.Frame(parent, bg=PANEL_BG)
        self.mfr_var = tk.StringVar()
        self.desc_var = tk.StringVar()
        self.qty_var = tk.StringVar(value="1")
        self.price_var = tk.StringVar(value="0.00")
        self.tariff_var = tk.StringVar(value="0.00")
        self.total_var = tk.StringVar(value="$0.00")

        row1 = tk.Frame(self.frame, bg=PANEL_BG)
        row1.pack(fill="x")
        mfr_entry = tk.Entry(row1, textvariable=self.mfr_var, width=15,
                              font=FONT, bg="#1f2a15", fg=FG, insertbackground=FG)
        qty_entry = tk.Entry(row1, textvariable=self.qty_var, width=5,
                              font=FONT, bg="#1f2a15", fg=FG, insertbackground=FG)
        price_entry = tk.Entry(row1, textvariable=self.price_var, width=7,
                                font=FONT, bg="#1f2a15", fg=FG, insertbackground=FG)
        tariff_entry = tk.Entry(row1, textvariable=self.tariff_var, width=6,
                                 font=FONT, bg="#1f2a15", fg=FG, insertbackground=FG)
        total_label = tk.Label(row1, textvariable=self.total_var, width=8,
                                font=FONT, bg=PANEL_BG, fg=ACCENT, anchor="e")
        remove_btn = tk.Button(row1, text="x", command=self._remove,
                                font=FONT_SMALL, bg="#3a1a1a", fg="#e0a0a0",
                                relief="flat", width=2)

        for w in (mfr_entry, qty_entry, price_entry, tariff_entry):
            w.bind("<KeyRelease>", lambda e: self._changed())

        mfr_entry.pack(side="left", padx=1)
        qty_entry.pack(side="left", padx=1)
        price_entry.pack(side="left", padx=1)
        tariff_entry.pack(side="left", padx=1)
        total_label.pack(side="left", padx=2)
        _pack_move_buttons(row1, self)
        remove_btn.pack(side="left", padx=1)

        row2 = tk.Frame(self.frame, bg=PANEL_BG)
        row2.pack(fill="x")
        desc_entry = tk.Entry(row2, textvariable=self.desc_var, font=FONT_SMALL,
                               bg="#1f2a15", fg=DIM, insertbackground=FG)
        desc_entry.pack(fill="x", padx=(4, 4), pady=(0, 3))
        desc_entry.bind("<KeyRelease>", lambda e: self.on_change())

    def _changed(self):
        self.update_total()
        self.on_change()

    def _remove(self):
        self.on_remove(self)

    def update_total(self):
        try:
            qty = float(self.qty_var.get())
            price = float(self.price_var.get())
            tariff_raw = self.tariff_var.get().strip()
            tariff = float(tariff_raw) if tariff_raw else 0.0
            # Match the printed receipt: the tariff-inclusive line total is
            # carried at up to 3 decimals (trailing zeros trimmed, min 2), so
            # a fraction-of-a-cent tariff shows here exactly as it prints.
            s = "{:.3f}".format(qty * (price + tariff)).rstrip("0").rstrip(".")
            if "." not in s:
                s += ".00"
            elif len(s.split(".")[1]) < 2:
                s += "0"
            self.total_var.set("$" + s)
        except ValueError:
            self.total_var.set("--")

    def set_data(self, mfr, desc, qty, price, tariff):
        self.mfr_var.set(mfr)
        self.desc_var.set(desc)
        self.qty_var.set(str(qty))
        price_str = "{:.4f}".format(price).rstrip("0").rstrip(".")
        self.price_var.set(price_str if price_str else "0")
        tariff_str = "{:.4f}".format(tariff).rstrip("0").rstrip(".")
        self.tariff_var.set(tariff_str if tariff_str else "0")
        self.update_total()

    def get_raw(self):
        return {
            "mfr_number": self.mfr_var.get(),
            "description": self.desc_var.get(),
            "qty": self.qty_var.get(),
            "price": self.price_var.get(),
            "tariff": self.tariff_var.get(),
        }

    def destroy(self):
        self.frame.destroy()


class TodoItemRow:
    """One editable to-do row - either a task or a SECTION HEADER.
    - Task: a leading '-' bullet indicator + text field. Prints as a hanging
      bullet.
    - Header (is_header=True): an 'H' indicator, a bold text field, and three
      checkboxes. Prints bold at column 0, and controls everything beneath it
      until the next header:
        * 'box'       -> the header itself prints as '[ ] SECTION', and its
                         tasks indent under the header text.
        * 'numbered'  -> its tasks print '1. ', '2. ' ... instead of '- '.
        * 'checklist' -> its tasks print '[ ] ' instead.
      numbered and checklist are mutually exclusive (they're both a task bullet
      style); ticking one unticks the other. 'box' is independent of both.
    The wrapping/bulleting/numbering all happens at print time."""

    def __init__(self, parent, on_remove, on_move, is_header=False, numbered=False,
                 checkbox=False, checklist=False):
        self.on_remove = on_remove
        self.on_move = on_move
        self.is_header = is_header
        self.frame = tk.Frame(parent, bg=PANEL_BG)
        self.text_var = tk.StringVar()
        self.numbered_var = tk.BooleanVar(value=numbered)
        self.checkbox_var = tk.BooleanVar(value=checkbox)
        self.checklist_var = tk.BooleanVar(value=checklist)

        if is_header:
            tk.Label(self.frame, text="H", bg=PANEL_BG, fg=ACCENT,
                     font=(FONT[0], FONT[1], "bold")).pack(side="left", padx=(3, 0))
            tk.Entry(self.frame, textvariable=self.text_var, font=(FONT[0], FONT[1], "bold"),
                     bg="#1f2a15", fg=ACCENT, insertbackground=FG).pack(side="left", fill="x", expand=True, padx=3)
            for text, var, command in (
                ("box", self.checkbox_var, None),
                ("numbered", self.numbered_var, self._numbered_picked),
                ("checklist", self.checklist_var, self._checklist_picked),
            ):
                tk.Checkbutton(self.frame, text=text, variable=var, command=command,
                               bg=PANEL_BG, fg=DIM, selectcolor="#1f2a15", activebackground=PANEL_BG,
                               activeforeground=FG, font=FONT_SMALL, bd=0,
                               highlightthickness=0).pack(side="left", padx=(0, 2))
        else:
            tk.Label(self.frame, text="-", bg=PANEL_BG, fg=ACCENT, font=FONT).pack(side="left", padx=(3, 0))
            tk.Entry(self.frame, textvariable=self.text_var, font=FONT,
                     bg="#1f2a15", fg=FG, insertbackground=FG).pack(side="left", fill="x", expand=True, padx=3)

        _pack_move_buttons(self.frame, self)
        tk.Button(self.frame, text="x", command=self._remove, font=FONT_SMALL,
                  bg="#3a1a1a", fg="#e0a0a0", relief="flat", width=2).pack(side="left", padx=2)

    def _numbered_picked(self):
        """numbered and checklist are two spellings of the same thing - the
        section's task bullet - so they can't both be on."""
        if self.numbered_var.get():
            self.checklist_var.set(False)

    def _checklist_picked(self):
        if self.checklist_var.get():
            self.numbered_var.set(False)

    def _remove(self):
        self.on_remove(self)

    def get_text(self):
        return self.text_var.get()

    def set_text(self, text):
        self.text_var.set(text)

    def to_payload_item(self):
        """A task row -> its text string; a header row -> {text, header,
        numbered, checkbox, checklist}."""
        if self.is_header:
            return {
                "text": self.text_var.get(), "header": True,
                "numbered": self.numbered_var.get(),
                "checkbox": self.checkbox_var.get(),
                "checklist": self.checklist_var.get(),
            }
        return self.text_var.get()

    def destroy(self):
        self.frame.destroy()


class DynamicItemRow:
    """One row of a GENERATED item table - an Entry per column the format's
    manifest declared, plus the same reorder/remove controls every other row
    class has. The hand-built ItemRow/MouserItemRow stay as they are; this is
    what a format the app has never seen before gets."""

    def __init__(self, parent, columns, on_change, on_remove, on_move, show_total):
        self.columns = columns
        self.on_change = on_change
        self.on_remove = on_remove
        self.on_move = on_move
        self.vars = {}

        self.frame = tk.Frame(parent, bg=PANEL_BG)
        row1 = tk.Frame(self.frame, bg=PANEL_BG)
        row1.pack(fill="x")

        # A wide text column (a description, typically) goes on its own line
        # beneath, exactly like the Mouser row - a 40-col receipt's descriptions
        # are far too long to share a line with the numbers.
        self.wide_column = None
        inline = []
        for col in columns:
            if col.get("kind", "text") == "text" and col.get("width", 12) >= 24 and self.wide_column is None:
                self.wide_column = col
            else:
                inline.append(col)

        for col in inline:
            var = tk.StringVar()
            self.vars[col["name"]] = var
            entry = tk.Entry(row1, textvariable=var, width=min(col.get("width", 12), 18),
                             font=FONT, bg="#1f2a15", fg=FG, insertbackground=FG)
            entry.pack(side="left", padx=1)
            entry.bind("<KeyRelease>", lambda e: self._changed())

        self.total_var = tk.StringVar(value="")
        if show_total:
            tk.Label(row1, textvariable=self.total_var, width=8, font=FONT,
                     bg=PANEL_BG, fg=ACCENT, anchor="e").pack(side="left", padx=2)

        _pack_move_buttons(row1, self)
        tk.Button(row1, text="x", command=self._remove, font=FONT_SMALL,
                  bg="#3a1a1a", fg="#e0a0a0", relief="flat", width=2).pack(side="left", padx=1)

        if self.wide_column:
            var = tk.StringVar()
            self.vars[self.wide_column["name"]] = var
            row2 = tk.Frame(self.frame, bg=PANEL_BG)
            row2.pack(fill="x")
            desc = tk.Entry(row2, textvariable=var, font=FONT_SMALL,
                            bg="#1f2a15", fg=DIM, insertbackground=FG)
            desc.pack(fill="x", padx=(4, 4), pady=(0, 3))
            desc.bind("<KeyRelease>", lambda e: self.on_change())

    def _changed(self):
        self.on_change()

    def _remove(self):
        self.on_remove(self)

    def get_raw(self):
        return {name: var.get() for name, var in self.vars.items()}

    def destroy(self):
        self.frame.destroy()


class DynamicPanel:
    """A whole panel built at runtime from a format manifest's `fields`.

    This is what makes a template dropped into server/formats/ usable here
    without touching this file: the server says what the format takes, and each
    declared field kind maps to a widget. The eight shipped formats keep their
    hand-built panels (live totals, Excel import, layouts tuned against the real
    printed output); everything else lands here."""

    def __init__(self, parent, app, manifest):
        self.app = app
        self.manifest = manifest
        # A generated format remembers its fields under its OWN type, so each
        # custom format's defaults are independent of the others'.
        self.scope = manifest.get("type", "")
        self.fields = manifest.get("fields") or []
        self.frame = tk.Frame(parent, bg=BG)
        self.text_widgets = {}    # name -> tk.Text
        self.vars = {}            # name -> StringVar
        self.item_rows = {}       # name -> [DynamicItemRow]
        self.item_fields = {}     # name -> field manifest
        self.todo_rows = {}       # name -> [TodoItemRow]
        self.total_vars = {}      # name -> StringVar

        description = manifest.get("description")
        if description:
            tk.Label(self.frame, text=description, bg=BG, fg=DIM, font=FONT_SMALL,
                     wraplength=740, justify="left").pack(anchor="w", pady=(0, 6))

        if not self.fields:
            tk.Label(self.frame, text="This format declares no input fields - it prints as-is.",
                     bg=BG, fg=DIM, font=FONT_SMALL).pack(anchor="w")

        for field in self.fields:
            kind = field.get("kind", "line")
            if kind == "multiline":
                self._build_multiline(field)
            elif kind == "items":
                self._build_items(field)
            elif kind == "todo_items":
                self._build_todo(field)
            elif kind == "choice":
                self._build_choice(field)
            else:
                self._build_line(field, narrow=kind in ("money", "number"))

    # --- field builders -------------------------------------------------
    def _label_text(self, field):
        return field.get("label", field["name"]) + (" *" if field.get("required") else "") + ":"

    def _build_line(self, field, narrow=False):
        row = tk.Frame(self.frame, bg=BG)
        row.pack(fill="x", pady=(4, 0))
        tk.Label(row, text=self._label_text(field), bg=BG, fg=FG, font=FONT).pack(side="left")
        # field_default applies the user's remembered default (in this format's
        # scope) over the template's declared one, so a generated panel honours a
        # saved tagline/title too.
        var = tk.StringVar(value=field_default(self.scope, field))
        self.vars[field["name"]] = var
        # width is passed ONLY for the narrow (money/number) case - Tk rejects
        # width=None outright, it isn't treated as "unset".
        kwargs = {"width": 10} if narrow else {}
        entry = tk.Entry(row, textvariable=var, font=FONT, bg=PANEL_BG, fg=FG,
                         insertbackground=FG, **kwargs)
        if narrow:
            entry.pack(side="left", padx=(6, 0))
            entry.bind("<KeyRelease>", lambda e: self._recalc_all())
        else:
            entry.pack(side="left", fill="x", expand=True, padx=(6, 0))
        # A plain text field can have its current value remembered as the default
        # for next time (the same mechanism as the hand-built closing line).
        if not narrow:
            _add_default_star(row, var, self.scope, field["name"], self.app.status_var.set)

    def _build_choice(self, field):
        row = tk.Frame(self.frame, bg=BG)
        row.pack(fill="x", pady=(4, 0))
        tk.Label(row, text=self._label_text(field), bg=BG, fg=FG, font=FONT).pack(side="left")
        var = tk.StringVar(value=str(field.get("default", "") or ""))
        self.vars[field["name"]] = var
        ttk.Combobox(row, textvariable=var, values=list(field.get("options") or []),
                     state="readonly", font=FONT).pack(side="left", padx=(6, 0))

    def _build_multiline(self, field):
        tk.Label(self.frame, text=self._label_text(field), bg=BG, fg=FG,
                 font=FONT).pack(anchor="w", pady=(6, 2))
        box = tk.Text(self.frame, height=10, font=FONT, wrap="word",
                      bg=PANEL_BG, fg=FG, insertbackground=FG)
        box.pack(fill="both", expand=True)
        default = field.get("default")
        if default:
            box.insert("1.0", str(default))
        self.text_widgets[field["name"]] = box

    def _build_items(self, field):
        name = field["name"]
        columns = field.get("columns") or []
        self.item_fields[name] = field
        self.item_rows[name] = []

        tk.Label(self.frame, text=self._label_text(field), bg=BG, fg=FG,
                 font=FONT).pack(anchor="w", pady=(6, 2))

        header = tk.Frame(self.frame, bg=BG)
        header.pack(fill="x")
        for col in columns:
            if col.get("kind", "text") == "text" and col.get("width", 12) >= 24:
                continue    # wide text column renders on its own line per row
            tk.Label(header, text=col.get("label", col["name"]), bg=BG, fg=DIM,
                     font=FONT_SMALL, width=min(col.get("width", 12), 18), anchor="w").pack(side="left", padx=1)

        canvas = tk.Canvas(self.frame, bg=PANEL_BG, highlightthickness=0, height=220)
        scrollbar = tk.Scrollbar(self.frame, orient="vertical", command=canvas.yview)
        rows_frame = tk.Frame(canvas, bg=PANEL_BG)
        rows_frame.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=rows_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        self.item_fields[name] = dict(field, _rows_frame=rows_frame)

        btn_row = tk.Frame(self.frame, bg=BG)
        btn_row.pack(fill="x", pady=6)
        tk.Button(btn_row, text="+ Add Item", command=lambda: self.add_item_row(name),
                  font=FONT_SMALL, bg="#2a3a1e", fg=FG, relief="flat").pack(side="left")

        if field.get("totals"):
            total_row = tk.Frame(self.frame, bg=BG)
            total_row.pack(fill="x", pady=(4, 0))
            var = tk.StringVar(value="TOTAL: $0.00")
            self.total_vars[name] = var
            tk.Label(total_row, textvariable=var, bg=BG, fg=ACCENT,
                     font=("Consolas", 11, "bold")).pack(side="right")

        self.add_item_row(name)

    def _build_todo(self, field):
        name = field["name"]
        self.todo_rows[name] = []
        tk.Label(self.frame, text=self._label_text(field), bg=BG, fg=FG,
                 font=FONT).pack(anchor="w", pady=(6, 2))

        canvas = tk.Canvas(self.frame, bg=PANEL_BG, highlightthickness=0, height=220)
        scrollbar = tk.Scrollbar(self.frame, orient="vertical", command=canvas.yview)
        rows_frame = tk.Frame(canvas, bg=PANEL_BG)
        rows_frame.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=rows_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        self._todo_frames = getattr(self, "_todo_frames", {})
        self._todo_frames[name] = rows_frame

        btn_row = tk.Frame(self.frame, bg=BG)
        btn_row.pack(fill="x", pady=6)
        tk.Button(btn_row, text="+ Add Item", command=lambda: self.add_todo_row(name),
                  font=FONT_SMALL, bg="#2a3a1e", fg=FG, relief="flat").pack(side="left")
        tk.Button(btn_row, text="+ Add Header", command=lambda: self.add_todo_row(name, is_header=True),
                  font=FONT_SMALL, bg="#2a3a1e", fg=FG, relief="flat").pack(side="left", padx=(6, 0))
        self.add_todo_row(name)

    # --- row management -------------------------------------------------
    def add_item_row(self, field_name):
        field = self.item_fields[field_name]
        row = DynamicItemRow(
            field["_rows_frame"], field.get("columns") or [],
            on_change=self._recalc_all,
            on_remove=lambda r: self.remove_item_row(field_name, r),
            on_move=lambda r, d: self.app._move_row(r, d, self.item_rows[field_name]),
            show_total=bool(field.get("totals")),
        )
        row.frame.pack(fill="x", pady=1)
        self.item_rows[field_name].append(row)
        self._recalc_all()
        return row

    def remove_item_row(self, field_name, row):
        row.destroy()
        self.item_rows[field_name].remove(row)
        self._recalc_all()

    def add_todo_row(self, field_name, text="", is_header=False, numbered=False):
        rows = self.todo_rows[field_name]
        row = TodoItemRow(self._todo_frames[field_name],
                          on_remove=lambda r: self.remove_todo_row(field_name, r),
                          on_move=lambda r, d: self.app._move_row(r, d, rows),
                          is_header=is_header, numbered=numbered)
        if text:
            row.set_text(text)
        row.frame.pack(fill="x", pady=1)
        rows.append(row)
        return row

    def remove_todo_row(self, field_name, row):
        row.destroy()
        self.todo_rows[field_name].remove(row)

    # --- live totals ----------------------------------------------------
    def _number(self, name):
        try:
            raw = self.vars[name].get().strip() if name in self.vars else ""
            return float(raw) if raw else 0.0
        except (ValueError, KeyError):
            return 0.0

    def _recalc_all(self):
        """Mirror the formatter's arithmetic for a generated table, driven by
        the field's declared `totals` mode. Same don't-round-until-the-end rule
        as the hand-built panels: merchandise to cents, tariff to 3 decimals,
        one round-UP at the end."""
        for name, var in self.total_vars.items():
            field = self.item_fields[name]
            mode = field.get("totals")
            merch = tariff = 0.0
            for row in self.item_rows[name]:
                raw = row.get_raw()
                try:
                    qty = float(raw.get("qty", "") or 0)
                    price = float(raw.get("price", "") or 0)
                    line_tariff = float(raw.get("tariff", "") or 0)
                except ValueError:
                    row.total_var.set("--")
                    continue
                merch += qty * price
                tariff += qty * line_tariff
                s = "{:.3f}".format(qty * (price + line_tariff)).rstrip("0").rstrip(".")
                if "." not in s:
                    s += ".00"
                elif len(s.split(".")[1]) < 2:
                    s += "0"
                row.total_var.set("$" + s)

            extras = self._number("shipping") + self._number("tax")
            if mode == "bom":
                raw_total = round(merch, 2) + round(tariff, 3) + extras
                label = "ORDER TOTAL"
            else:
                raw_total = round(merch, 2) + extras
                label = "TOTAL"
            var.set("{}: ${:.2f}".format(label, math.ceil(round(raw_total * 100, 6)) / 100))

    # --- value collection ----------------------------------------------
    def values(self):
        """Raw field values, keyed by field name - handed straight to
        build_dynamic_payload, which does the validating and cleaning."""
        out = {}
        for name, var in self.vars.items():
            out[name] = var.get()
        for name, box in self.text_widgets.items():
            out[name] = box.get("1.0", "end")
        for name, rows in self.item_rows.items():
            out[name] = [r.get_raw() for r in rows]
        for name, rows in self.todo_rows.items():
            out[name] = [r.to_payload_item() for r in rows]
        return out

    def destroy(self):
        self.frame.destroy()


class PrinterApp:
    def __init__(self, root, discover=True):
        """`discover=False` skips the startup call to the server's /formats.
        Only tests pass it - the real app always wants to know what the server
        can currently print."""
        self.root = root
        self._discover = discover
        root.title("R. TRIY — Receipt Endpoint")
        # Wide enough that the BOM item rows show their full right-hand controls
        # (total + reorder up/down + remove) without clipping - the reorder
        # buttons pushed the row past the old 680px default, especially under
        # Windows display scaling. minsize keeps them from being shrunk off again.
        root.geometry("800x700")
        root.minsize(740, 480)
        root.configure(bg=BG)

        # Window/taskbar icon - overrides Tkinter's default feather icon.
        # Two mechanisms since platform support differs: iconbitmap is the
        # reliable one on Windows (titlebar + taskbar both), iconphoto is
        # the portable Tk-native one that also works on Linux. Neither
        # should crash the app if the icon files aren't found.
        try:
            root.iconbitmap(resource_path("triy_icon.ico"))
        except Exception:
            pass
        try:
            self._icon_img = tk.PhotoImage(file=resource_path("triy_icon_256.png"))
            root.iconphoto(True, self._icon_img)
        except Exception:
            pass

        self.item_rows = []

        tk.Label(root, text="BENCO RECEIPT PRINTER ENDPOINT", bg=BG, fg=ACCENT,
                 font=("Consolas", 14, "bold")).pack(pady=(12, 2))
        tk.Label(root, text="unauthorized, functional, filed regardless", bg=BG,
                 fg=DIM, font=FONT_SMALL).pack(pady=(0, 10))

        url_frame = tk.Frame(root, bg=BG)
        url_frame.pack(fill="x", padx=16, pady=(0, 8))
        tk.Label(url_frame, text="endpoint:", bg=BG, fg=FG, font=FONT).pack(side="left")
        self.url_var = tk.StringVar(value=DEFAULT_URL)
        tk.Entry(url_frame, textvariable=self.url_var, font=FONT,
                 bg=PANEL_BG, fg=FG, insertbackground=FG).pack(
            side="left", fill="x", expand=True, padx=(6, 0))

        # Formats come from the SERVER (GET /formats), not a constant here, so a
        # template dropped into server/formats/ shows up in this dropdown. The
        # list is resolved from the on-disk cache (or the built-in eight) first
        # so the window opens instantly and works with no server reachable, then
        # refreshed from the server on a background thread once it's up.
        self.formats = load_cached_formats() or list(BUILTIN_FORMATS)
        self.format_errors = []
        self.dynamic_panel = None

        type_frame = tk.Frame(root, bg=BG)
        type_frame.pack(fill="x", padx=16, pady=(0, 8))
        tk.Label(type_frame, text="format:", bg=BG, fg=FG, font=FONT).pack(side="left")
        self.type_var = tk.StringVar(value="R. Triy")
        self.type_menu = ttk.Combobox(type_frame, textvariable=self.type_var,
                                      values=self._format_labels(), state="readonly", font=FONT)
        self.type_menu.pack(side="left", padx=(6, 0))
        self.type_menu.bind("<<ComboboxSelected>>", lambda e: self._on_type_change())
        tk.Button(type_frame, text="refresh", command=self.refresh_formats,
                  font=FONT_SMALL, bg="#2a3a1e", fg=FG, relief="flat").pack(side="left", padx=(6, 0))

        send_btn = tk.Button(root, text="SEND TO PRINTER", command=self.on_send,
                              bg=ACCENT, fg=BG, font=("Consolas", 11, "bold"),
                              activebackground="#8fce55", relief="flat", pady=6)
        send_btn.pack(fill="x", padx=16, pady=(0, 2))

        self.status_var = tk.StringVar(value="")
        tk.Label(root, textvariable=self.status_var, bg=BG, fg=DIM, font=FONT_SMALL).pack(pady=(0, 8))

        # --- Subject field (R. Triy Memo only) ---
        self.subject_frame = tk.Frame(root, bg=BG)
        tk.Label(self.subject_frame, text="subject (optional):", bg=BG, fg=FG, font=FONT).pack(side="left")
        self.subject_var = tk.StringVar()
        tk.Entry(self.subject_frame, textvariable=self.subject_var, font=FONT,
                 bg=PANEL_BG, fg=FG, insertbackground=FG).pack(side="left", fill="x", expand=True, padx=(6, 0))

        # --- Text mode (R. Triy / R. Triy Memo / C. Maximus / Plain) ---
        self.text_frame = tk.Frame(root, bg=BG)
        self.text_box = tk.Text(self.text_frame, height=14, font=FONT, wrap="word",
                                 bg=PANEL_BG, fg=FG, insertbackground=FG)
        self.text_box.pack(fill="both", expand=True)
        text_btn_row = tk.Frame(self.text_frame, bg=BG)
        text_btn_row.pack(fill="x", pady=(6, 0))
        tk.Button(text_btn_row, text="Clear field", command=self.clear_text_field,
                  font=FONT_SMALL, bg="#2a3a1e", fg=FG, relief="flat").pack(side="right")

        # --- Receipt mode (BENCO Receipt) ---
        self.receipt_frame = tk.Frame(root, bg=BG)

        title_row = tk.Frame(self.receipt_frame, bg=BG)
        title_row.pack(fill="x", pady=(0, 6))
        tk.Label(title_row, text="title:", bg=BG, fg=FG, font=FONT).pack(side="left")
        self.title_var = tk.StringVar(value="BENCO HOLDINGS")
        tk.Entry(title_row, textvariable=self.title_var, font=FONT,
                 bg=PANEL_BG, fg=FG, insertbackground=FG).pack(side="left", fill="x", expand=True, padx=(6, 0))

        header_row = tk.Frame(self.receipt_frame, bg=BG)
        header_row.pack(fill="x")
        for text, w in [("item", 22), ("qty", 6), ("price", 8), ("subtotal", 9)]:
            tk.Label(header_row, text=text, bg=BG, fg=DIM, font=FONT_SMALL, width=w, anchor="w").pack(side="left", padx=2)

        # Scrollable item list, since an imported Mouser/JLC BOM can easily
        # run to dozens or hundreds of rows.
        canvas = tk.Canvas(self.receipt_frame, bg=PANEL_BG, highlightthickness=0, height=280)
        scrollbar = tk.Scrollbar(self.receipt_frame, orient="vertical", command=canvas.yview)
        self.rows_frame = tk.Frame(canvas, bg=PANEL_BG)
        self.rows_frame.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=self.rows_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        btn_row = tk.Frame(self.receipt_frame, bg=BG)
        btn_row.pack(fill="x", pady=6)
        tk.Button(btn_row, text="+ Add Item", command=self.add_item_row,
                  font=FONT_SMALL, bg="#2a3a1e", fg=FG, relief="flat").pack(side="left")
        tk.Button(btn_row, text="Import from Excel...", command=self.import_excel,
                  font=FONT_SMALL, bg="#2a3a1e", fg=FG, relief="flat").pack(side="left", padx=(6, 0))
        tk.Button(btn_row, text="Export to Excel...", command=self.export_excel,
                  font=FONT_SMALL, bg="#2a3a1e", fg=FG, relief="flat").pack(side="left", padx=(6, 0))

        note_row = tk.Frame(self.receipt_frame, bg=BG)
        note_row.pack(fill="x", pady=(4, 4))
        tk.Label(note_row, text="message (optional):", bg=BG, fg=DIM, font=FONT_SMALL).pack(anchor="w")
        self.receipt_note = tk.Text(note_row, height=3, font=FONT, wrap="word",
                                     bg=PANEL_BG, fg=FG, insertbackground=FG)
        self.receipt_note.pack(fill="x")

        closing_row = tk.Frame(self.receipt_frame, bg=BG)
        closing_row.pack(fill="x", pady=(4, 4))
        tk.Label(closing_row, text="closing line:", bg=BG, fg=DIM, font=FONT_SMALL).pack(side="left")
        # Pre-filled with the user's remembered default (their "tagline") if
        # they've set one; otherwise empty, which lets the chosen template apply
        # its own sign-off (the BENCO ones default one, the generic ones print
        # none). Shared across the receipt and both BOM panels (SCOPE_RECEIPT).
        # The ★ button remembers the current value as that default.
        self.closing_var = tk.StringVar(value=remembered_default(SCOPE_RECEIPT, "closing") or "")
        tk.Entry(closing_row, textvariable=self.closing_var, font=FONT,
                 bg=PANEL_BG, fg=FG, insertbackground=FG).pack(side="left", fill="x", expand=True, padx=(6, 0))
        _add_default_star(closing_row, self.closing_var, SCOPE_RECEIPT, "closing", self.status_var.set)

        tax_row = tk.Frame(self.receipt_frame, bg=BG)
        tax_row.pack(fill="x", pady=(4, 0))
        tk.Label(tax_row, text="sales tax (optional, manual):", bg=BG, fg=DIM, font=FONT_SMALL).pack(side="left")
        self.tax_var = tk.StringVar()
        tax_entry = tk.Entry(tax_row, textvariable=self.tax_var, width=8,
                             font=FONT, bg=PANEL_BG, fg=FG, insertbackground=FG)
        tax_entry.pack(side="left", padx=(6, 0))
        tax_entry.bind("<KeyRelease>", lambda e: self.recalc_total())

        total_row = tk.Frame(self.receipt_frame, bg=BG)
        total_row.pack(fill="x", pady=(4, 0))
        self.total_var = tk.StringVar(value="TOTAL: $0.00")
        tk.Label(total_row, textvariable=self.total_var, bg=BG, fg=ACCENT,
                 font=("Consolas", 11, "bold")).pack(side="right")

        # Text mode is the default view (R. Triy is selected on startup)
        self.text_frame.pack(fill="both", expand=True, padx=16, pady=(4, 8))

        self.add_item_row()  # start with one blank row ready to go

        # --- Mouser BOM mode ---
        self.mouser_items = []
        self.mouser_frame = tk.Frame(root, bg=BG)

        mouser_title_row = tk.Frame(self.mouser_frame, bg=BG)
        mouser_title_row.pack(fill="x", pady=(0, 6))
        tk.Label(mouser_title_row, text="title:", bg=BG, fg=FG, font=FONT).pack(side="left")
        self.mouser_title_var = tk.StringVar(value="MOUSER ORDER")
        tk.Entry(mouser_title_row, textvariable=self.mouser_title_var, font=FONT,
                 bg=PANEL_BG, fg=FG, insertbackground=FG).pack(side="left", fill="x", expand=True, padx=(6, 0))

        mouser_header_row = tk.Frame(self.mouser_frame, bg=BG)
        mouser_header_row.pack(fill="x")
        for text, w in [("mfr #", 15), ("qty", 5), ("price", 7), ("tariff", 6), ("total", 8)]:
            tk.Label(mouser_header_row, text=text, bg=BG, fg=DIM, font=FONT_SMALL, width=w, anchor="w").pack(side="left", padx=1)

        mouser_canvas = tk.Canvas(self.mouser_frame, bg=PANEL_BG, highlightthickness=0, height=280)
        mouser_scrollbar = tk.Scrollbar(self.mouser_frame, orient="vertical", command=mouser_canvas.yview)
        self.mouser_rows_frame = tk.Frame(mouser_canvas, bg=PANEL_BG)
        self.mouser_rows_frame.bind("<Configure>", lambda e: mouser_canvas.configure(scrollregion=mouser_canvas.bbox("all")))
        mouser_canvas.create_window((0, 0), window=self.mouser_rows_frame, anchor="nw")
        mouser_canvas.configure(yscrollcommand=mouser_scrollbar.set)
        mouser_canvas.pack(side="left", fill="both", expand=True)
        mouser_scrollbar.pack(side="right", fill="y")

        mouser_btn_row = tk.Frame(self.mouser_frame, bg=BG)
        mouser_btn_row.pack(fill="x", pady=6)
        tk.Button(mouser_btn_row, text="+ Add Item", command=self.add_mouser_row,
                  font=FONT_SMALL, bg="#2a3a1e", fg=FG, relief="flat").pack(side="left")
        tk.Button(mouser_btn_row, text="Import Mouser Order...", command=self.import_mouser_excel,
                  font=FONT_SMALL, bg="#2a3a1e", fg=FG, relief="flat").pack(side="left", padx=(6, 0))
        tk.Button(mouser_btn_row, text="Export to Excel...", command=self.export_mouser_excel,
                  font=FONT_SMALL, bg="#2a3a1e", fg=FG, relief="flat").pack(side="left", padx=(6, 0))

        mouser_shipping_row = tk.Frame(self.mouser_frame, bg=BG)
        mouser_shipping_row.pack(fill="x", pady=(4, 0))
        tk.Label(mouser_shipping_row, text="shipping (optional, manual):",
                 bg=BG, fg=DIM, font=FONT_SMALL).pack(side="left")
        self.mouser_shipping_var = tk.StringVar()
        shipping_entry = tk.Entry(mouser_shipping_row, textvariable=self.mouser_shipping_var, width=8,
                                   font=FONT, bg=PANEL_BG, fg=FG, insertbackground=FG)
        shipping_entry.pack(side="left", padx=(6, 0))
        shipping_entry.bind("<KeyRelease>", lambda e: self.recalc_mouser_total())

        tk.Label(mouser_shipping_row, text="tax:",
                 bg=BG, fg=DIM, font=FONT_SMALL).pack(side="left", padx=(12, 0))
        self.mouser_tax_var = tk.StringVar()
        tax_entry = tk.Entry(mouser_shipping_row, textvariable=self.mouser_tax_var, width=8,
                             font=FONT, bg=PANEL_BG, fg=FG, insertbackground=FG)
        tax_entry.pack(side="left", padx=(6, 0))
        tax_entry.bind("<KeyRelease>", lambda e: self.recalc_mouser_total())

        tk.Label(mouser_shipping_row, text="carrier:",
                 bg=BG, fg=DIM, font=FONT_SMALL).pack(side="left", padx=(12, 0))
        self.mouser_carrier_var = tk.StringVar()
        tk.Entry(mouser_shipping_row, textvariable=self.mouser_carrier_var, width=10,
                 font=FONT, bg=PANEL_BG, fg=FG, insertbackground=FG).pack(side="left", padx=(6, 0))

        mouser_closing_row = tk.Frame(self.mouser_frame, bg=BG)
        mouser_closing_row.pack(fill="x", pady=(4, 4))
        tk.Label(mouser_closing_row, text="closing line:", bg=BG, fg=DIM, font=FONT_SMALL).pack(side="left")
        tk.Entry(mouser_closing_row, textvariable=self.closing_var, font=FONT,
                 bg=PANEL_BG, fg=FG, insertbackground=FG).pack(side="left", fill="x", expand=True, padx=(6, 0))
        _add_default_star(mouser_closing_row, self.closing_var, SCOPE_RECEIPT, "closing", self.status_var.set)

        mouser_total_row = tk.Frame(self.mouser_frame, bg=BG)
        mouser_total_row.pack(fill="x", pady=(4, 0))
        self.mouser_total_var = tk.StringVar(value="ORDER TOTAL: $0.00")
        tk.Label(mouser_total_row, textvariable=self.mouser_total_var, bg=BG, fg=ACCENT,
                 font=("Consolas", 11, "bold")).pack(side="right")

        self.add_mouser_row()  # start with one blank row ready to go

        # --- DigiKey BOM mode ---
        # Intentional mirror of the Mouser panel above: a DigiKey BOM has the
        # exact same schema/layout (per Ben's spec), so it reuses MouserItemRow
        # and the same widget structure, differing only in the default title and
        # the import button/parser. Kept as a parallel panel rather than a shared
        # builder for the same reason the two clients mirror each other - clarity
        # over cleverness in the declarative UI layer.
        self.digikey_items = []
        self.digikey_frame = tk.Frame(root, bg=BG)

        digikey_title_row = tk.Frame(self.digikey_frame, bg=BG)
        digikey_title_row.pack(fill="x", pady=(0, 6))
        tk.Label(digikey_title_row, text="title:", bg=BG, fg=FG, font=FONT).pack(side="left")
        self.digikey_title_var = tk.StringVar(value="DIGIKEY ORDER")
        tk.Entry(digikey_title_row, textvariable=self.digikey_title_var, font=FONT,
                 bg=PANEL_BG, fg=FG, insertbackground=FG).pack(side="left", fill="x", expand=True, padx=(6, 0))

        digikey_header_row = tk.Frame(self.digikey_frame, bg=BG)
        digikey_header_row.pack(fill="x")
        for text, w in [("mfr #", 15), ("qty", 5), ("price", 7), ("tariff", 6), ("total", 8)]:
            tk.Label(digikey_header_row, text=text, bg=BG, fg=DIM, font=FONT_SMALL, width=w, anchor="w").pack(side="left", padx=1)

        digikey_canvas = tk.Canvas(self.digikey_frame, bg=PANEL_BG, highlightthickness=0, height=280)
        digikey_scrollbar = tk.Scrollbar(self.digikey_frame, orient="vertical", command=digikey_canvas.yview)
        self.digikey_rows_frame = tk.Frame(digikey_canvas, bg=PANEL_BG)
        self.digikey_rows_frame.bind("<Configure>", lambda e: digikey_canvas.configure(scrollregion=digikey_canvas.bbox("all")))
        digikey_canvas.create_window((0, 0), window=self.digikey_rows_frame, anchor="nw")
        digikey_canvas.configure(yscrollcommand=digikey_scrollbar.set)
        digikey_canvas.pack(side="left", fill="both", expand=True)
        digikey_scrollbar.pack(side="right", fill="y")

        digikey_btn_row = tk.Frame(self.digikey_frame, bg=BG)
        digikey_btn_row.pack(fill="x", pady=6)
        tk.Button(digikey_btn_row, text="+ Add Item", command=self.add_digikey_row,
                  font=FONT_SMALL, bg="#2a3a1e", fg=FG, relief="flat").pack(side="left")
        tk.Button(digikey_btn_row, text="Import DigiKey Order...", command=self.import_digikey_excel,
                  font=FONT_SMALL, bg="#2a3a1e", fg=FG, relief="flat").pack(side="left", padx=(6, 0))
        tk.Button(digikey_btn_row, text="Export to Excel...", command=self.export_digikey_excel,
                  font=FONT_SMALL, bg="#2a3a1e", fg=FG, relief="flat").pack(side="left", padx=(6, 0))

        digikey_shipping_row = tk.Frame(self.digikey_frame, bg=BG)
        digikey_shipping_row.pack(fill="x", pady=(4, 0))
        tk.Label(digikey_shipping_row, text="shipping (optional, manual):",
                 bg=BG, fg=DIM, font=FONT_SMALL).pack(side="left")
        self.digikey_shipping_var = tk.StringVar()
        dk_shipping_entry = tk.Entry(digikey_shipping_row, textvariable=self.digikey_shipping_var, width=8,
                                     font=FONT, bg=PANEL_BG, fg=FG, insertbackground=FG)
        dk_shipping_entry.pack(side="left", padx=(6, 0))
        dk_shipping_entry.bind("<KeyRelease>", lambda e: self.recalc_digikey_total())

        tk.Label(digikey_shipping_row, text="tax:",
                 bg=BG, fg=DIM, font=FONT_SMALL).pack(side="left", padx=(12, 0))
        self.digikey_tax_var = tk.StringVar()
        dk_tax_entry = tk.Entry(digikey_shipping_row, textvariable=self.digikey_tax_var, width=8,
                                font=FONT, bg=PANEL_BG, fg=FG, insertbackground=FG)
        dk_tax_entry.pack(side="left", padx=(6, 0))
        dk_tax_entry.bind("<KeyRelease>", lambda e: self.recalc_digikey_total())

        tk.Label(digikey_shipping_row, text="carrier:",
                 bg=BG, fg=DIM, font=FONT_SMALL).pack(side="left", padx=(12, 0))
        self.digikey_carrier_var = tk.StringVar()
        tk.Entry(digikey_shipping_row, textvariable=self.digikey_carrier_var, width=10,
                 font=FONT, bg=PANEL_BG, fg=FG, insertbackground=FG).pack(side="left", padx=(6, 0))

        digikey_closing_row = tk.Frame(self.digikey_frame, bg=BG)
        digikey_closing_row.pack(fill="x", pady=(4, 4))
        tk.Label(digikey_closing_row, text="closing line:", bg=BG, fg=DIM, font=FONT_SMALL).pack(side="left")
        tk.Entry(digikey_closing_row, textvariable=self.closing_var, font=FONT,
                 bg=PANEL_BG, fg=FG, insertbackground=FG).pack(side="left", fill="x", expand=True, padx=(6, 0))
        _add_default_star(digikey_closing_row, self.closing_var, SCOPE_RECEIPT, "closing", self.status_var.set)

        digikey_total_row = tk.Frame(self.digikey_frame, bg=BG)
        digikey_total_row.pack(fill="x", pady=(4, 0))
        self.digikey_total_var = tk.StringVar(value="ORDER TOTAL: $0.00")
        tk.Label(digikey_total_row, textvariable=self.digikey_total_var, bg=BG, fg=ACCENT,
                 font=("Consolas", 11, "bold")).pack(side="right")

        self.add_digikey_row()  # start with one blank row ready to go

        # --- BENCO To-Do mode ---
        self.todo_items = []
        self.todo_frame = tk.Frame(root, bg=BG)

        todo_title_row = tk.Frame(self.todo_frame, bg=BG)
        todo_title_row.pack(fill="x", pady=(0, 6))
        tk.Label(todo_title_row, text="title:", bg=BG, fg=FG, font=FONT).pack(side="left")
        self.todo_title_var = tk.StringVar(value="To-Do List")
        tk.Entry(todo_title_row, textvariable=self.todo_title_var, font=FONT,
                 bg=PANEL_BG, fg=FG, insertbackground=FG).pack(side="left", fill="x", expand=True, padx=(6, 0))

        tk.Label(self.todo_frame, text="to-do items (one task per row; bullets added on print):",
                 bg=BG, fg=DIM, font=FONT_SMALL).pack(anchor="w", pady=(0, 4))

        todo_canvas = tk.Canvas(self.todo_frame, bg=PANEL_BG, highlightthickness=0, height=280)
        todo_scrollbar = tk.Scrollbar(self.todo_frame, orient="vertical", command=todo_canvas.yview)
        self.todo_rows_frame = tk.Frame(todo_canvas, bg=PANEL_BG)
        self.todo_rows_frame.bind("<Configure>", lambda e: todo_canvas.configure(scrollregion=todo_canvas.bbox("all")))
        todo_canvas.create_window((0, 0), window=self.todo_rows_frame, anchor="nw")
        todo_canvas.configure(yscrollcommand=todo_scrollbar.set)
        todo_canvas.pack(side="left", fill="both", expand=True)
        todo_scrollbar.pack(side="right", fill="y")

        todo_btn_row = tk.Frame(self.todo_frame, bg=BG)
        todo_btn_row.pack(fill="x", pady=6)
        tk.Button(todo_btn_row, text="+ Add Item", command=self.add_todo_row,
                  font=FONT_SMALL, bg="#2a3a1e", fg=FG, relief="flat").pack(side="left")
        tk.Button(todo_btn_row, text="+ Add Header", command=lambda: self.add_todo_row(is_header=True),
                  font=FONT_SMALL, bg="#2a3a1e", fg=FG, relief="flat").pack(side="left", padx=(6, 0))
        tk.Button(todo_btn_row, text="Import To-Do...", command=self.import_todo_excel,
                  font=FONT_SMALL, bg="#2a3a1e", fg=FG, relief="flat").pack(side="left", padx=(6, 0))
        tk.Button(todo_btn_row, text="Export to Excel...", command=self.export_todo_excel,
                  font=FONT_SMALL, bg="#2a3a1e", fg=FG, relief="flat").pack(side="left", padx=(6, 0))

        # The to-do list has its own closing var (its natural tagline is future
        # tense - "the floor will be clear." on the BENCO template), but the ★
        # writes the SAME "closing" default as the receipt/BOM panels, so one
        # remembered tagline covers everything.
        todo_closing_row = tk.Frame(self.todo_frame, bg=BG)
        todo_closing_row.pack(fill="x", pady=(4, 4))
        tk.Label(todo_closing_row, text="closing line:", bg=BG, fg=DIM, font=FONT_SMALL).pack(side="left")
        self.todo_closing_var = tk.StringVar(value=remembered_default(SCOPE_TODO, "closing") or "")
        tk.Entry(todo_closing_row, textvariable=self.todo_closing_var, font=FONT,
                 bg=PANEL_BG, fg=FG, insertbackground=FG).pack(side="left", fill="x", expand=True, padx=(6, 0))
        _add_default_star(todo_closing_row, self.todo_closing_var, SCOPE_TODO, "closing", self.status_var.set)

        self.add_todo_row()  # start with one blank row ready to go

        # --- Generated panel (any format without a hand-built one above) ---
        # Packed like the others; its CONTENTS are rebuilt each time a
        # server-defined format is selected.
        self.dynamic_frame = tk.Frame(root, bg=BG)

        # Ask the real server what it can print, now that the window exists.
        if self._discover:
            self._schedule_format_refresh()

    # ------------------------------------------------------------------
    # Format discovery
    # ------------------------------------------------------------------
    def _format_labels(self):
        return [f.get("label", f["type"]) for f in self.formats]

    def _format_for_label(self, label):
        for fmt in self.formats:
            if fmt.get("label", fmt["type"]) == label:
                return fmt
        return None

    def current_type(self):
        """The message type behind the selected label. Falls back to the old
        label->type map so a cached/offline label still resolves."""
        fmt = self._format_for_label(self.type_var.get())
        if fmt:
            return fmt["type"]
        return TYPE_MAP.get(self.type_var.get(), "plain")

    def _schedule_format_refresh(self, announce=False):
        """Fetch on a daemon thread and apply on the Tk thread. Never blocks the
        window opening, and a dead server costs nothing but a status line."""
        url = self.url_var.get().strip()

        def work():
            formats, errors, source = resolve_formats(url)
            self.root.after(0, lambda: self._apply_formats(formats, errors, source, announce))

        threading.Thread(target=work, daemon=True).start()

    def refresh_formats(self):
        """The 'refresh' button: re-read the server's format list, so a template
        just dropped into server/formats/ appears without restarting the app."""
        self.status_var.set("checking formats...")
        self._schedule_format_refresh(announce=True)

    def _apply_formats(self, formats, errors, source, announce):
        previous = self.type_var.get()
        self.formats = formats
        self.format_errors = errors
        labels = self._format_labels()
        self.type_menu.configure(values=labels)
        if previous not in labels and labels:
            self.type_var.set(labels[0])
            self._on_type_change()

        if source == "server":
            if announce:
                self.status_var.set(f"{len(formats)} formats available.")
            if errors:
                broken = ", ".join(e.get("file", "?") for e in errors)
                self.status_var.set(f"{len(formats)} formats; {len(errors)} failed to load: {broken}")
        elif announce:
            self.status_var.set(
                "could not reach the server - using the "
                + ("last known" if source == "cache" else "built-in")
                + " format list."
            )

    def _on_type_change(self):
        selected = self.type_var.get()
        self.text_frame.pack_forget()
        self.receipt_frame.pack_forget()
        self.mouser_frame.pack_forget()
        self.digikey_frame.pack_forget()
        self.todo_frame.pack_forget()
        self.subject_frame.pack_forget()
        self.dynamic_frame.pack_forget()

        # Dispatch on the message TYPE, not the display label - labels come from
        # the server now and a template can call itself anything.
        fmt = self._format_for_label(selected)
        msg_type = self.current_type()

        # A format with no hand-built panel gets one generated from the fields
        # its manifest declares.
        if msg_type not in NATIVE_PANEL_TYPES:
            self._build_dynamic_panel(fmt or {"type": msg_type, "fields": []})
            self.dynamic_frame.pack(fill="both", expand=True, padx=16, pady=(4, 8))
            return

        # benco_receipt/benco_todo share their generic counterpart's schema, so
        # they reuse the same panel when the private templates are installed.
        panel_type = PANEL_ALIASES.get(msg_type, msg_type)
        if panel_type == "receipt":
            self.receipt_frame.pack(fill="both", expand=True, padx=16, pady=(4, 8))
        elif panel_type == "mouser_bom":
            self.mouser_frame.pack(fill="both", expand=True, padx=16, pady=(4, 8))
        elif panel_type == "digikey_bom":
            self.digikey_frame.pack(fill="both", expand=True, padx=16, pady=(4, 8))
        elif panel_type == "todo":
            self.todo_frame.pack(fill="both", expand=True, padx=16, pady=(4, 8))
        else:
            if panel_type == "r_triy_memo":
                self.subject_frame.pack(fill="x", padx=16, pady=(0, 4))
            self.text_frame.pack(fill="both", expand=True, padx=16, pady=(4, 8))

    def _build_dynamic_panel(self, fmt):
        """(Re)build the generated panel for `fmt`. Rebuilt on each selection so
        an edited template on the server is reflected after a refresh, rather
        than showing a stale set of fields."""
        if self.dynamic_panel is not None:
            self.dynamic_panel.destroy()
        self.dynamic_panel = DynamicPanel(self.dynamic_frame, self, fmt)
        self.dynamic_panel.frame.pack(fill="both", expand=True)

    def add_item_row(self, name="", qty=1, price=0.0):
        row = ItemRow(self.rows_frame, on_change=self.recalc_total, on_remove=self.remove_item_row, on_move=self.move_item_row)
        if name:
            row.set_data(name, qty, price)
        row.frame.pack(fill="x", pady=1)
        self.item_rows.append(row)
        self.recalc_total()

    def remove_item_row(self, row):
        row.destroy()
        self.item_rows.remove(row)
        self.recalc_total()

    def _move_row(self, row, delta, items):
        """Reorder `row` by `delta` (-1 up / +1 down) within its list, then
        re-pack every row in the new order so the on-screen order follows. Used
        by all four item lists via the move_*_row wrappers below."""
        idx = items.index(row)
        new_idx = idx + delta
        if new_idx < 0 or new_idx >= len(items):
            return  # already at an edge
        items[idx], items[new_idx] = items[new_idx], items[idx]
        for r in items:
            r.frame.pack_forget()
        for r in items:
            r.frame.pack(fill="x", pady=1)

    def move_item_row(self, row, delta):
        self._move_row(row, delta, self.item_rows)

    def move_mouser_row(self, row, delta):
        self._move_row(row, delta, self.mouser_items)

    def move_digikey_row(self, row, delta):
        self._move_row(row, delta, self.digikey_items)

    def move_todo_row(self, row, delta):
        self._move_row(row, delta, self.todo_items)

    def recalc_total(self):
        subtotal = 0.0
        for row in self.item_rows:
            try:
                subtotal += float(row.qty_var.get()) * float(row.price_var.get())
            except ValueError:
                continue
        tax_raw = self.tax_var.get().strip()
        try:
            tax = float(tax_raw) if tax_raw else 0.0
        except ValueError:
            tax = 0.0
        # Mirror the formatter: round the subtotal to a cent, add tax, then round
        # UP to a payable cent, so this preview matches the printed TOTAL.
        total = math.ceil(round((round(subtotal, 2) + tax) * 100, 6)) / 100
        self.total_var.set("TOTAL: ${:.2f}".format(total))

    def import_excel(self):
        path = filedialog.askopenfilename(filetypes=[("Excel files", "*.xlsx *.xls")])
        if not path:
            return
        try:
            items, warnings = import_items_from_xlsx(path)
            meta = read_meta_sheet(path)
        except Exception as e:
            messagebox.showerror("Import failed", str(e))
            return

        for row in list(self.item_rows):
            row.destroy()
        self.item_rows.clear()

        for item in items:
            self.add_item_row(item["name"], item["qty"], item["price"])
        if not items:
            self.add_item_row()

        if meta.get("title"):
            self.title_var.set(str(meta["title"]))
        if meta.get("note"):
            self.receipt_note.delete("1.0", "end")
            self.receipt_note.insert("1.0", str(meta["note"]))
        if meta.get("closing"):
            self.closing_var.set(str(meta["closing"]))
        if meta.get("tax") not in (None, ""):
            self.tax_var.set(str(meta["tax"]))

        self.recalc_total()
        if warnings:
            messagebox.showwarning("Imported with warnings", "\n".join(warnings[:10]))
        else:
            self.status_var.set(f"imported {len(items)} items.")

    def export_excel(self):
        path = filedialog.asksaveasfilename(
            defaultextension=".xlsx",
            filetypes=[("Excel files", "*.xlsx")],
            title="Export receipt to Excel",
        )
        if not path:
            return
        try:
            raw_items = [row.get_raw() for row in self.item_rows]
            clean_items = []
            for item in raw_items:
                try:
                    clean_items.append({
                        "name": item["name"],
                        "qty": float(item["qty"]) if item["qty"] else 0,
                        "price": float(item["price"]) if item["price"] else 0,
                    })
                except ValueError:
                    continue
            tax_raw = self.tax_var.get().strip()
            tax = float(tax_raw) if tax_raw else None
            export_benco_receipt(
                path, clean_items,
                title=self.title_var.get(),
                note=self.receipt_note.get("1.0", "end").strip(),
                closing=self.closing_var.get(),
                tax=tax,
            )
            self.status_var.set(f"exported to {os.path.basename(path)}.")
        except Exception as e:
            messagebox.showerror("Export failed", str(e))

    def add_mouser_row(self, mfr="", desc="", qty=1, price=0.0, tariff=0.0):
        row = MouserItemRow(self.mouser_rows_frame, on_change=self.recalc_mouser_total, on_remove=self.remove_mouser_row, on_move=self.move_mouser_row)
        if mfr:
            row.set_data(mfr, desc, qty, price, tariff)
        row.frame.pack(fill="x", pady=1)
        self.mouser_items.append(row)
        self.recalc_mouser_total()

    def remove_mouser_row(self, row):
        row.destroy()
        self.mouser_items.remove(row)
        self.recalc_mouser_total()

    def recalc_mouser_total(self):
        merch_total = 0.0
        tariff_total = 0.0
        for row in self.mouser_items:
            try:
                qty = float(row.qty_var.get())
                price = float(row.price_var.get())
                tariff_raw = row.tariff_var.get().strip()
                tariff = float(tariff_raw) if tariff_raw else 0.0
                merch_total += qty * price
                tariff_total += qty * tariff
            except ValueError:
                continue

        shipping_raw = self.mouser_shipping_var.get().strip()
        try:
            shipping = float(shipping_raw) if shipping_raw else 0.0
        except ValueError:
            shipping = 0.0

        tax_raw = self.mouser_tax_var.get().strip()
        try:
            tax = float(tax_raw) if tax_raw else 0.0
        except ValueError:
            tax = 0.0

        # Round merchandise to cents but keep the tariff total at 3 decimals
        # (tariffs often land on fractions of a cent), then sum with shipping
        # and tax and round UP to a payable cent - mirroring the formatter's
        # real computation exactly, so this live preview never disagrees with
        # what actually prints.
        raw = round(merch_total, 2) + round(tariff_total, 3) + shipping + tax
        order_total = math.ceil(round(raw * 100, 6)) / 100
        self.mouser_total_var.set("ORDER TOTAL: ${:.2f}".format(order_total))

    def import_mouser_excel(self):
        path = filedialog.askopenfilename(filetypes=[("Excel files", "*.xlsx *.xls")])
        if not path:
            return
        try:
            if not looks_like_mouser_export(path):
                proceed = messagebox.askyesno(
                    "Doesn't look like a Mouser export",
                    "This file doesn't have the header columns a real Mouser order export "
                    "has (Mouser #:, Mfr. #:, etc). Try importing it as a Mouser BOM anyway?"
                )
                if not proceed:
                    return
            items, warnings = import_mouser_bom(path)
            meta = read_meta_sheet(path)
        except Exception as e:
            messagebox.showerror("Import failed", str(e))
            return

        for row in list(self.mouser_items):
            row.destroy()
        self.mouser_items.clear()

        for item in items:
            self.add_mouser_row(item["mfr_number"], item["description"], item["qty"], item["price"], item["tariff"])
        if not items:
            self.add_mouser_row()

        if meta.get("title"):
            self.mouser_title_var.set(str(meta["title"]))
        if meta.get("shipping"):
            self.mouser_shipping_var.set(str(meta["shipping"]))
        if meta.get("carrier"):
            self.mouser_carrier_var.set(str(meta["carrier"]))
        if meta.get("closing"):
            self.closing_var.set(str(meta["closing"]))
        if meta.get("tax") not in (None, ""):
            self.mouser_tax_var.set(str(meta["tax"]))

        self.recalc_mouser_total()
        if warnings:
            messagebox.showwarning("Imported with warnings", "\n".join(warnings[:10]))
        else:
            self.status_var.set(f"imported {len(items)} items.")

    def export_mouser_excel(self):
        path = filedialog.asksaveasfilename(
            defaultextension=".xlsx",
            filetypes=[("Excel files", "*.xlsx")],
            title="Export Mouser BOM to Excel",
        )
        if not path:
            return
        try:
            raw_items = [row.get_raw() for row in self.mouser_items]
            clean_items = []
            for item in raw_items:
                try:
                    clean_items.append({
                        "mfr_number": item["mfr_number"],
                        "description": item["description"],
                        "qty": float(item["qty"]) if item["qty"] else 0,
                        "price": float(item["price"]) if item["price"] else 0,
                        "tariff": float(item["tariff"]) if item["tariff"] else 0,
                    })
                except ValueError:
                    continue
            shipping_raw = self.mouser_shipping_var.get().strip()
            shipping = float(shipping_raw) if shipping_raw else None
            tax_raw = self.mouser_tax_var.get().strip()
            tax = float(tax_raw) if tax_raw else None
            export_mouser_bom(
                path, clean_items,
                title=self.mouser_title_var.get(),
                shipping=shipping,
                carrier=self.mouser_carrier_var.get(),
                closing=self.closing_var.get(),
                tax=tax,
            )
            self.status_var.set(f"exported to {os.path.basename(path)}.")
        except Exception as e:
            messagebox.showerror("Export failed", str(e))
            self.status_var.set(f"imported {len(items)} items.")

    # --- DigiKey BOM handlers: mirror the Mouser ones (same schema), differing
    # only in the parser/fingerprint/title. See the panel comment above. ---
    def add_digikey_row(self, mfr="", desc="", qty=1, price=0.0, tariff=0.0):
        row = MouserItemRow(self.digikey_rows_frame, on_change=self.recalc_digikey_total, on_remove=self.remove_digikey_row, on_move=self.move_digikey_row)
        if mfr:
            row.set_data(mfr, desc, qty, price, tariff)
        row.frame.pack(fill="x", pady=1)
        self.digikey_items.append(row)
        self.recalc_digikey_total()

    def remove_digikey_row(self, row):
        row.destroy()
        self.digikey_items.remove(row)
        self.recalc_digikey_total()

    def recalc_digikey_total(self):
        merch_total = 0.0
        tariff_total = 0.0
        for row in self.digikey_items:
            try:
                qty = float(row.qty_var.get())
                price = float(row.price_var.get())
                tariff_raw = row.tariff_var.get().strip()
                tariff = float(tariff_raw) if tariff_raw else 0.0
                merch_total += qty * price
                tariff_total += qty * tariff
            except ValueError:
                continue

        shipping_raw = self.digikey_shipping_var.get().strip()
        try:
            shipping = float(shipping_raw) if shipping_raw else 0.0
        except ValueError:
            shipping = 0.0

        tax_raw = self.digikey_tax_var.get().strip()
        try:
            tax = float(tax_raw) if tax_raw else 0.0
        except ValueError:
            tax = 0.0

        raw = round(merch_total, 2) + round(tariff_total, 3) + shipping + tax
        order_total = math.ceil(round(raw * 100, 6)) / 100
        self.digikey_total_var.set("ORDER TOTAL: ${:.2f}".format(order_total))

    def import_digikey_excel(self):
        path = filedialog.askopenfilename(filetypes=[("DigiKey / Excel files", "*.csv *.xlsx *.xls")])
        if not path:
            return
        try:
            if not looks_like_digikey_export(path):
                proceed = messagebox.askyesno(
                    "Doesn't look like a DigiKey export",
                    "This file doesn't have the header columns a real DigiKey order export "
                    "has (DigiKey Part #, Manufacturer Part Number, etc). Try importing it as a DigiKey BOM anyway?"
                )
                if not proceed:
                    return
            items, warnings = import_digikey_bom(path)
            meta = read_meta_sheet(path)
        except Exception as e:
            messagebox.showerror("Import failed", str(e))
            return

        for row in list(self.digikey_items):
            row.destroy()
        self.digikey_items.clear()

        for item in items:
            self.add_digikey_row(item["mfr_number"], item["description"], item["qty"], item["price"], item["tariff"])
        if not items:
            self.add_digikey_row()

        if meta.get("title"):
            self.digikey_title_var.set(str(meta["title"]))
        if meta.get("shipping"):
            self.digikey_shipping_var.set(str(meta["shipping"]))
        if meta.get("carrier"):
            self.digikey_carrier_var.set(str(meta["carrier"]))
        if meta.get("closing"):
            self.closing_var.set(str(meta["closing"]))
        if meta.get("tax") not in (None, ""):
            self.digikey_tax_var.set(str(meta["tax"]))

        self.recalc_digikey_total()
        if warnings:
            messagebox.showwarning("Imported with warnings", "\n".join(warnings[:10]))
        else:
            self.status_var.set(f"imported {len(items)} items.")

    def export_digikey_excel(self):
        path = filedialog.asksaveasfilename(
            defaultextension=".xlsx",
            filetypes=[("Excel files", "*.xlsx")],
            title="Export DigiKey BOM to Excel",
        )
        if not path:
            return
        try:
            raw_items = [row.get_raw() for row in self.digikey_items]
            clean_items = []
            for item in raw_items:
                try:
                    clean_items.append({
                        "mfr_number": item["mfr_number"],
                        "description": item["description"],
                        "qty": float(item["qty"]) if item["qty"] else 0,
                        "price": float(item["price"]) if item["price"] else 0,
                        "tariff": float(item["tariff"]) if item["tariff"] else 0,
                    })
                except ValueError:
                    continue
            shipping_raw = self.digikey_shipping_var.get().strip()
            shipping = float(shipping_raw) if shipping_raw else None
            tax_raw = self.digikey_tax_var.get().strip()
            tax = float(tax_raw) if tax_raw else None
            export_digikey_bom(
                path, clean_items,
                title=self.digikey_title_var.get(),
                shipping=shipping,
                carrier=self.digikey_carrier_var.get(),
                closing=self.closing_var.get(),
                tax=tax,
            )
            self.status_var.set(f"exported to {os.path.basename(path)}.")
        except Exception as e:
            messagebox.showerror("Export failed", str(e))

    # --- BENCO To-Do handlers ---
    def add_todo_row(self, text="", is_header=False, numbered=False, checkbox=False, checklist=False):
        row = TodoItemRow(self.todo_rows_frame, on_remove=self.remove_todo_row,
                          on_move=self.move_todo_row, is_header=is_header, numbered=numbered,
                          checkbox=checkbox, checklist=checklist)
        if text:
            row.set_text(text)
        row.frame.pack(fill="x", pady=1)
        self.todo_items.append(row)

    def remove_todo_row(self, row):
        row.destroy()
        self.todo_items.remove(row)

    def import_todo_excel(self):
        path = filedialog.askopenfilename(filetypes=[("To-Do / Excel files", "*.csv *.xlsx *.xls")])
        if not path:
            return
        try:
            items, warnings = import_benco_todo(path)
            meta = read_meta_sheet(path)
        except Exception as e:
            messagebox.showerror("Import failed", str(e))
            return

        for row in list(self.todo_items):
            row.destroy()
        self.todo_items.clear()

        for item in items:
            if isinstance(item, dict):
                self.add_todo_row(item.get("text", ""), is_header=bool(item.get("header")),
                                  numbered=bool(item.get("numbered")),
                                  checkbox=bool(item.get("checkbox")),
                                  checklist=bool(item.get("checklist")))
            else:
                self.add_todo_row(item)
        if not items:
            self.add_todo_row()

        if meta.get("title"):
            self.todo_title_var.set(str(meta["title"]))
        if meta.get("closing"):
            self.todo_closing_var.set(str(meta["closing"]))

        if warnings:
            messagebox.showwarning("Imported with warnings", "\n".join(warnings[:10]))
        else:
            self.status_var.set(f"imported {len(items)} items.")

    def export_todo_excel(self):
        path = filedialog.asksaveasfilename(
            defaultextension=".xlsx",
            filetypes=[("Excel files", "*.xlsx")],
            title="Export to-do list to Excel",
        )
        if not path:
            return
        try:
            items = [row.to_payload_item() for row in self.todo_items]
            export_benco_todo(path, items, title=self.todo_title_var.get(),
                              closing=self.todo_closing_var.get().strip() or None)
            self.status_var.set(f"exported to {os.path.basename(path)}.")
        except Exception as e:
            messagebox.showerror("Export failed", str(e))

    def clear_text_field(self):
        """Wipe the text-template body (and the memo subject, if any). The
        manual counterpart to the old clear-on-send behaviour, now that sent
        text is retained so a repeat print doesn't require retyping it."""
        self.text_box.delete("1.0", "end")
        self.subject_var.set("")
        self.text_box.focus_set()

    def on_send(self):
        display_type = self.type_var.get()
        msg_type = self.current_type()
        panel_type = PANEL_ALIASES.get(msg_type, msg_type)
        try:
            fmt = self._format_for_label(display_type)
            if msg_type not in NATIVE_PANEL_TYPES:
                # A server-defined format: its declared fields, plus whatever the
                # generated panel collected, are all the client needs to know.
                payload = build_dynamic_payload(
                    msg_type, (fmt or {}).get("fields") or [],
                    self.dynamic_panel.values() if self.dynamic_panel else {},
                )
            elif panel_type == "receipt":
                raw_items = [row.get_raw() for row in self.item_rows]
                payload = build_payload(
                    msg_type,
                    text=self.receipt_note.get("1.0", "end"),
                    items=raw_items,
                    title=self.title_var.get(),
                    closing=self.closing_var.get(),
                    tax=self.tax_var.get(),
                )
            elif panel_type == "mouser_bom":
                raw_items = [row.get_raw() for row in self.mouser_items]
                payload = build_payload(
                    msg_type,
                    items=raw_items,
                    title=self.mouser_title_var.get(),
                    shipping=self.mouser_shipping_var.get(),
                    carrier=self.mouser_carrier_var.get(),
                    closing=self.closing_var.get(),
                    tax=self.mouser_tax_var.get(),
                )
            elif panel_type == "digikey_bom":
                raw_items = [row.get_raw() for row in self.digikey_items]
                payload = build_payload(
                    msg_type,
                    items=raw_items,
                    title=self.digikey_title_var.get(),
                    shipping=self.digikey_shipping_var.get(),
                    carrier=self.digikey_carrier_var.get(),
                    closing=self.closing_var.get(),
                    tax=self.digikey_tax_var.get(),
                )
            elif panel_type == "todo":
                payload = build_payload(
                    msg_type,
                    items=[row.to_payload_item() for row in self.todo_items],
                    title=self.todo_title_var.get(),
                    closing=self.todo_closing_var.get(),
                )
            else:
                payload = build_payload(
                    msg_type,
                    self.text_box.get("1.0", "end"),
                    subject=self.subject_var.get() if panel_type == "r_triy_memo" else None,
                )
        except ValueError as e:
            messagebox.showwarning("Nothing to send", str(e))
            return

        self.status_var.set("sending...")
        self.root.update_idletasks()

        try:
            send_print(self.url_var.get().strip(), payload)
            self.status_var.set("printed.")
            # Sent text is deliberately retained now, so a repeat (or a small
            # tweak-and-resend) doesn't mean retyping it. Use the "Clear field"
            # button under the text box to wipe it when a repeat isn't wanted.
        except RuntimeError as e:
            self.status_var.set("failed.")
            messagebox.showerror("Print failed", str(e))


if __name__ == "__main__":
    root = tk.Tk()
    app = PrinterApp(root)
    root.mainloop()
