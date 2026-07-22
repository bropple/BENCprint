"""Real runtime smoke test using a headless X server (Xvfb) - actually
instantiates the Tkinter app, drives it programmatically, and checks the
live UI state. Catches widget-configuration bugs a syntax check can't."""
import tkinter as tk
import unittest.mock as mock
import os as _os_path
import tempfile as _tempfile

# Isolate user preferences to a throwaway config dir, so the app neither reads
# the developer's real remembered defaults nor writes to them. printer_logic
# resolves the prefs path from XDG_CONFIG_HOME on each call, so this is enough.
_os_path.environ['XDG_CONFIG_HOME'] = _tempfile.mkdtemp(prefix='bencprint-cfg-')

REAL_MOUSER_FILE = _os_path.path.join(_os_path.path.dirname(__file__), '..', 'test-data', 'mouser_sample.xlsx')
from printer_gui import PrinterApp

failures = 0
def assert_(cond, msg):
    global failures
    if not cond:
        print('FAIL:', msg)
        failures += 1
    else:
        print('ok:', msg)

root = tk.Tk()
app = PrinterApp(root, discover=False)
root.update()

# 1. App launches with one blank item row already present
assert_(len(app.item_rows) == 1, 'app starts with exactly one blank item row ready to go')

# 2. Text mode is the default view (R. Triy selected on startup)
assert_(app.text_frame.winfo_ismapped(), 'text box is visible by default (R. Triy is the startup selection)')
assert_(not app.receipt_frame.winfo_ismapped(), 'item table is hidden by default')

# 3. Switching to BENCO Receipt swaps the visible panel
app.type_var.set("Receipt")
app._on_type_change()
root.update()
assert_(app.receipt_frame.winfo_ismapped(), 'switching to BENCO Receipt shows the item table')
assert_(not app.text_frame.winfo_ismapped(), 'switching to BENCO Receipt hides the text box')

# 4. Switching back to Plain restores the text box
app.type_var.set("Plain")
app._on_type_change()
root.update()
assert_(app.text_frame.winfo_ismapped(), 'switching back to Plain restores the text box')
assert_(not app.receipt_frame.winfo_ismapped(), 'switching back to Plain hides the item table')

# 5. Adding items actually grows the row list and updates the live total correctly
app.type_var.set("Receipt")
app._on_type_change()
row0 = app.item_rows[0]
row0.name_var.set("Resistor 10k")
row0.qty_var.set("100")
row0.price_var.set("0.02")
row0.update_subtotal()
app.recalc_total()
root.update()
assert_(row0.subtotal_var.get() == "$2.00", 'live subtotal computes correctly as the user types (100 x $0.02 = $2.00)')
assert_(app.total_var.get() == "TOTAL: $2.00", 'grand total updates live to match the single row')

app.add_item_row()
assert_(len(app.item_rows) == 2, 'Add Item genuinely adds a new row')
row1 = app.item_rows[1]
row1.name_var.set("MCU")
row1.qty_var.set("3")
row1.price_var.set("4.50")
row1.update_subtotal()
app.recalc_total()
root.update()
assert_(app.total_var.get() == "TOTAL: $15.50", 'grand total correctly sums multiple rows (2.00 + 13.50 = 15.50)')

# 6. Removing a row updates the total correctly
app.remove_item_row(row1)
root.update()
assert_(len(app.item_rows) == 1, 'removing a row actually removes it from the tracked list')
assert_(app.total_var.get() == "TOTAL: $2.00", 'grand total correctly drops back down after removing a row')

# 7. build_payload wiring from real widget state produces a correct, sendable payload
from printer_logic import build_payload
raw_items = [row.get_raw() for row in app.item_rows]
payload = build_payload("Receipt", items=raw_items, title=app.title_var.get())
assert_(payload["items"][0]["qty"] == 100.0, 'real widget-sourced data converts to correct numeric types for the payload')
assert_(payload["title"] == "BENCO HOLDINGS", 'default title flows through correctly from the UI field')

# 16. Subject field is hidden by default (R. Triy is the startup type)
assert_(not app.subject_frame.winfo_ismapped(), 'subject field is hidden for the default R. Triy type')

# 17. Selecting R. Triy Memo shows the subject field; other types keep it hidden
app.type_var.set("R. Triy Memo")
app._on_type_change()
root.update()
assert_(app.subject_frame.winfo_ismapped(), 'subject field appears when R. Triy Memo is selected')
assert_(app.text_frame.winfo_ismapped(), 'the text box is still shown alongside it for the memo body')

app.type_var.set("C. Maximus")
app._on_type_change()
root.update()
assert_(not app.subject_frame.winfo_ismapped(), 'subject field is correctly hidden again for C. Maximus')

# 18. A real end-to-end payload build with the subject field actually filled in
app.type_var.set("R. Triy Memo")
app._on_type_change()
app.subject_var.set("Stapler Anomaly")
app.text_box.delete("1.0", "end")
app.text_box.insert("1.0", "The stapler was six inches from its usual position.")
root.update()
from printer_logic import build_payload as _bp
test_payload = _bp("R. Triy Memo", app.text_box.get("1.0", "end"), subject=app.subject_var.get())
assert_(test_payload.get("subject") == "Stapler Anomaly", "real widget-sourced subject text flows correctly into the payload")

# 19. Send button position is independent of which content panel is showing
app.type_var.set("R. Triy")
app._on_type_change()
root.update()
y_text_mode = app.root.children[list(app.root.children.keys())[0]] if False else None
# find the actual send button widget by its text to check its y-position
def find_button(widget, text):
    for child in widget.winfo_children():
        if isinstance(child, tk.Button) and child.cget("text") == text:
            return child
        found = find_button(child, text)
        if found:
            return found
    return None

btn = find_button(root, "SEND TO PRINTER")
assert_(btn is not None, "send button widget can be located")
y_in_text_mode = btn.winfo_y()

app.type_var.set("Receipt")
app._on_type_change()
root.update()
y_in_receipt_mode = btn.winfo_y()

assert_(y_in_text_mode == y_in_receipt_mode, "send button stays at the exact same position whether the text box or the (taller) item table is showing")

# 20. Button position survives an actual window resize
root.geometry("900x900")
root.update()
y_after_resize = btn.winfo_y()
assert_(y_after_resize == y_in_text_mode, "send button position is unchanged after resizing the window larger")

root.geometry("680x400")
root.update()
y_after_shrink = btn.winfo_y()
assert_(y_after_shrink == y_in_text_mode, "send button position is unchanged after resizing the window smaller")

# 20b. Sent text is RETAINED after a successful send (not auto-cleared), and
# the Clear field button wipes it on demand. Drive on_send with the network
# boundary mocked so no real request goes out.
app.type_var.set("R. Triy Memo")
app._on_type_change()
root.update()
app.text_box.delete("1.0", "end")
app.text_box.insert("1.0", "noted and filed.")
app.subject_var.set("Q3 floor report")
with mock.patch("printer_gui.send_print", return_value={"status": "printed"}):
    app.on_send()
root.update()
assert_(app.text_box.get("1.0", "end").strip() == "noted and filed.",
        "text is retained in the box after a successful send (no more auto-clear)")
assert_(app.subject_var.get() == "Q3 floor report",
        "memo subject is retained after send too")

app.clear_text_field()
root.update()
assert_(app.text_box.get("1.0", "end").strip() == "",
        "Clear field button empties the text box on demand")
assert_(app.subject_var.get() == "",
        "Clear field button also clears the memo subject")

root.destroy()

# 21. Mouser BOM panel is hidden by default, appears when selected
root2 = tk.Tk()
app2 = PrinterApp(root2, discover=False)
root2.update()
assert_(not app2.mouser_frame.winfo_ismapped(), 'Mouser BOM panel hidden by default')
app2.type_var.set("Mouser BOM")
app2._on_type_change()
root2.update()
assert_(app2.mouser_frame.winfo_ismapped(), 'Mouser BOM panel appears when selected')
assert_(not app2.text_frame.winfo_ismapped() and not app2.receipt_frame.winfo_ismapped(), 'other panels correctly hidden when Mouser BOM is active')
assert_(len(app2.mouser_items) == 1, 'Mouser BOM panel starts with one blank row')

# 22. Live total math works correctly on the real widgets, including tariff
row = app2.mouser_items[0]
row.mfr_var.set("5000")
row.qty_var.set("3")
row.price_var.set("0.32")
row.tariff_var.set("0.048")
row.update_total()
app2.recalc_mouser_total()
root2.update()
assert_(row.total_var.get() == "$1.104", 'per-row live total keeps the tariff to 3 decimals, matching the printed line (3 x (0.32+0.048) = 1.104)')
assert_(app2.mouser_total_var.get() == "ORDER TOTAL: $1.11", 'grand total carries the 3-decimal tariff through then rounds up (0.96+0.144=1.104 -> $1.11), matching the receipt')

# 23. REAL FILE: importing the actual Mouser .xls through the real GUI import button works end to end
with mock.patch('tkinter.filedialog.askopenfilename', return_value=REAL_MOUSER_FILE):
    app2.import_mouser_excel()
root2.update()
assert_(len(app2.mouser_items) == 4, 'importing a Mouser export through the actual GUI button produces a row per item')
assert_(app2.mouser_items[0].mfr_var.get() == 'ADS1115IDGSR', 'the first imported row has the correct MFR# in the live widget')

# 24. Sending a real Mouser BOM payload from live widget state builds correctly
raw_items_test = [r.get_raw() for r in app2.mouser_items]
test_payload = build_payload("Mouser BOM", items=raw_items_test, title=app2.mouser_title_var.get())
assert_(len(test_payload["items"]) == 4, 'building the payload from live GUI state preserves every item')

root2.destroy()

# 25. Shipping field updates the live total correctly, matching the formatter's real computation
root3 = tk.Tk()
app3 = PrinterApp(root3, discover=False)
app3.type_var.set("Mouser BOM")
app3._on_type_change()
row = app3.mouser_items[0]
row.mfr_var.set("X")
row.qty_var.set("1")
row.price_var.set("10.00")
row.tariff_var.set("1.00")
row.update_total()
app3.mouser_shipping_var.set("5.00")
app3.recalc_mouser_total()
root3.update()
assert_(app3.mouser_total_var.get() == "ORDER TOTAL: $16.00", "live total correctly includes shipping (10+1+5=16.00)")

app3.mouser_tax_var.set("1.50")
app3.recalc_mouser_total()
root3.update()
assert_(app3.mouser_total_var.get() == "ORDER TOTAL: $17.50", "live total also folds in the manual sales tax (10+1+5+1.50=17.50)")
app3.mouser_tax_var.set("")  # clear so the real-invoice check below is unaffected

# 26. REAL INVOICE, END TO END THROUGH THE LIVE GUI: import real file, set real shipping, confirm exact match
with mock.patch('tkinter.filedialog.askopenfilename', return_value=REAL_MOUSER_FILE):
    app3.import_mouser_excel()
root3.update()
# merch 31.62 + tariff 4.968 + shipping 7.99 = 44.578, rounded UP to 44.58
app3.mouser_shipping_var.set("7.99")
app3.recalc_mouser_total()
root3.update()
assert_(app3.mouser_total_var.get() == "ORDER TOTAL: $44.58", "END TO END via the live GUI: import + shipping field produce the same order total the formatter prints")

root3.destroy()

# 27. Export button prompts a real Save-As dialog (asksaveasfilename, not a silent write)
root4 = tk.Tk()
app4 = PrinterApp(root4, discover=False)
app4.type_var.set("Receipt")
app4._on_type_change()
app4.item_rows[0].name_var.set("Widget")
app4.item_rows[0].qty_var.set("2")
app4.item_rows[0].price_var.set("5.00")
app4.item_rows[0].update_subtotal()
app4.title_var.set("EXPORT TEST")
app4.receipt_note.insert("1.0", "A note.")
app4.tax_var.set("0.83")
app4.recalc_total()
# 2 x $5.00 = $10.00 subtotal + $0.83 tax, rounded up -> $10.83
assert_(app4.total_var.get() == "TOTAL: $10.83", "BENCO live total includes the manual sales tax (10.00 + 0.83 = 10.83)")

with mock.patch('tkinter.filedialog.asksaveasfilename', return_value='/tmp/gui_export_test.xlsx') as mock_save:
    app4.export_excel()
assert_(mock_save.called, 'export_excel actually calls the real Save-As dialog function')
call_kwargs = mock_save.call_args[1]
assert_(call_kwargs.get('defaultextension') == '.xlsx', 'Save-As dialog defaults to .xlsx extension')
assert_('filetypes' in call_kwargs, 'Save-As dialog specifies real Excel filetypes for the picker')

import os as _os
assert_(_os.path.exists('/tmp/gui_export_test.xlsx'), 'export_excel actually writes a real file to the chosen path')

# 28. Full round trip through the live GUI: export, clear, reimport, confirm exact restoration
for row in list(app4.item_rows):
    row.destroy()
app4.item_rows.clear()
app4.add_item_row()
app4.title_var.set("")
app4.receipt_note.delete("1.0", "end")
app4.tax_var.set("")

with mock.patch('tkinter.filedialog.askopenfilename', return_value='/tmp/gui_export_test.xlsx'):
    app4.import_excel()
root4.update()
assert_(app4.item_rows[0].name_var.get() == "Widget", "reimported item name matches the original exactly")
assert_(app4.item_rows[0].qty_var.get() == "2.0" or float(app4.item_rows[0].qty_var.get()) == 2.0, "reimported quantity matches the original exactly")
assert_(app4.title_var.get() == "EXPORT TEST", "reimported title matches the original exactly, restored from the Meta sheet")
assert_(app4.receipt_note.get("1.0", "end").strip() == "A note.", "reimported note matches the original exactly, restored from the Meta sheet")
assert_(float(app4.tax_var.get()) == 0.83, "reimported BENCO sales tax matches the original, restored from the Meta sheet")

_os.remove('/tmp/gui_export_test.xlsx')

# 29. Same full round trip for Mouser BOM, using real widget state
app4.type_var.set("Mouser BOM")
app4._on_type_change()
app4.mouser_items[0].mfr_var.set("5000")
app4.mouser_items[0].desc_var.set("TEST DESC")
app4.mouser_items[0].qty_var.set("3")
app4.mouser_items[0].price_var.set("0.32")
app4.mouser_items[0].tariff_var.set("0.048")
app4.mouser_items[0].update_total()
app4.mouser_title_var.set("MOUSER EXPORT TEST")
app4.mouser_shipping_var.set("9.39")
app4.mouser_tax_var.set("2.15")

with mock.patch('tkinter.filedialog.asksaveasfilename', return_value='/tmp/gui_mouser_export_test.xlsx'):
    app4.export_mouser_excel()
assert_(_os.path.exists('/tmp/gui_mouser_export_test.xlsx'), 'export_mouser_excel writes a real file')

for row in list(app4.mouser_items):
    row.destroy()
app4.mouser_items.clear()
app4.add_mouser_row()
app4.mouser_title_var.set("")
app4.mouser_shipping_var.set("")
app4.mouser_tax_var.set("")

with mock.patch('tkinter.filedialog.askopenfilename', return_value='/tmp/gui_mouser_export_test.xlsx'):
    app4.import_mouser_excel()
root4.update()
assert_(app4.mouser_items[0].mfr_var.get() == "5000", "reimported MFR# matches the original exactly")
assert_(app4.mouser_items[0].desc_var.get() == "TEST DESC", "reimported description matches the original exactly")
assert_(app4.mouser_title_var.get() == "MOUSER EXPORT TEST", "reimported Mouser title matches the original, restored from Meta sheet")
assert_(app4.mouser_shipping_var.get() == "9.39", "reimported shipping matches the original exactly, restored from Meta sheet")
assert_(float(app4.mouser_tax_var.get()) == 2.15, "reimported Mouser sales tax matches the original, restored from Meta sheet")

_os.remove('/tmp/gui_mouser_export_test.xlsx')
root4.destroy()

# 30. Carrier field exists and flows correctly through send + export + reimport
root5 = tk.Tk()
app5 = PrinterApp(root5, discover=False)
app5.type_var.set("Mouser BOM")
app5._on_type_change()
row5 = app5.mouser_items[0]
row5.mfr_var.set("5000")
row5.qty_var.set("1")
row5.price_var.set("1.00")
row5.update_total()
app5.mouser_shipping_var.set("9.39")
app5.mouser_carrier_var.set("FedEx")
root5.update()

test_payload5 = build_payload("Mouser BOM", items=[r.get_raw() for r in app5.mouser_items],
                               title=app5.mouser_title_var.get(), shipping=app5.mouser_shipping_var.get(),
                               carrier=app5.mouser_carrier_var.get())
assert_(test_payload5.get("carrier") == "FedEx", "carrier flows correctly from live widget state into a real payload")

with mock.patch('tkinter.filedialog.asksaveasfilename', return_value='/tmp/gui_carrier_test.xlsx'):
    app5.export_mouser_excel()

for r in list(app5.mouser_items):
    r.destroy()
app5.mouser_items.clear()
app5.add_mouser_row()
app5.mouser_carrier_var.set("")
app5.mouser_shipping_var.set("")

with mock.patch('tkinter.filedialog.askopenfilename', return_value='/tmp/gui_carrier_test.xlsx'):
    app5.import_mouser_excel()
root5.update()
assert_(app5.mouser_carrier_var.get() == "FedEx", "carrier survives a full export+reimport round trip through the live GUI")

import os as _os2
_os2.remove('/tmp/gui_carrier_test.xlsx')
root5.destroy()

# 31. Closing field defaults correctly and flows through send + export + reimport
root6 = tk.Tk()
app6 = PrinterApp(root6, discover=False)
assert_(app6.closing_var.get() == "", "closing field starts empty - the chosen template supplies its own sign-off")

app6.type_var.set("Mouser BOM")
app6._on_type_change()
row6 = app6.mouser_items[0]
row6.mfr_var.set("X")
row6.qty_var.set("1")
row6.price_var.set("1.00")
row6.update_total()
app6.closing_var.set("custom sign-off.")
root6.update()

test_payload6 = build_payload("Mouser BOM", items=[r.get_raw() for r in app6.mouser_items], closing=app6.closing_var.get())
assert_(test_payload6.get("closing") == "custom sign-off.", "custom closing flows correctly from live widget into a real payload")

with mock.patch('tkinter.filedialog.asksaveasfilename', return_value='/tmp/gui_closing_test.xlsx'):
    app6.export_mouser_excel()
app6.closing_var.set("a custom sign-off.")
with mock.patch('tkinter.filedialog.askopenfilename', return_value='/tmp/gui_closing_test.xlsx'):
    app6.import_mouser_excel()
root6.update()
assert_(app6.closing_var.get() == "custom sign-off.", "custom closing survives a full export+reimport round trip through the live GUI")

import os as _os3
_os3.remove('/tmp/gui_closing_test.xlsx')
root6.destroy()

# 32. DigiKey BOM panel: imports the real DigiKey .csv end to end, computes the
# live total, and round-trips tax/shipping through export + reimport.
REAL_DIGIKEY_FILE = _os_path.path.join(_os_path.path.dirname(__file__), '..', 'test-data', 'digikey_sample.csv')
root7 = tk.Tk()
app7 = PrinterApp(root7, discover=False)
app7.type_var.set("DigiKey BOM")
app7._on_type_change()
root7.update()
assert_(app7.digikey_frame.winfo_ismapped(), 'selecting DigiKey BOM shows the DigiKey panel')
assert_(not app7.mouser_frame.winfo_ismapped(), 'the Mouser panel is hidden when DigiKey is selected')

with mock.patch('tkinter.filedialog.askopenfilename', return_value=REAL_DIGIKEY_FILE):
    app7.import_digikey_excel()
root7.update()
assert_(len(app7.digikey_items) == 3, 'importing the real DigiKey .csv through the live GUI produces all 3 items')
assert_(app7.digikey_items[0].mfr_var.get() == "CL10B104KB8NNNC", 'the first DigiKey row has the correct MFR# in the live widget')

# live total: merch = 10*0.10 + 5*3.79 + 2*0.21 = 1.00 + 18.95 + 0.42 = 20.37; + shipping 5 + tax 0.50 = 25.87
app7.digikey_shipping_var.set("5.00")
app7.digikey_tax_var.set("0.50")
app7.recalc_digikey_total()
root7.update()
assert_(app7.digikey_total_var.get() == "ORDER TOTAL: $25.87", "DigiKey live total = merch 20.37 + shipping 5 + tax 0.50 = 25.87")

with mock.patch('tkinter.filedialog.asksaveasfilename', return_value='/tmp/gui_digikey_test.xlsx'):
    app7.export_digikey_excel()
for row in list(app7.digikey_items):
    row.destroy()
app7.digikey_items.clear()
app7.add_digikey_row()
app7.digikey_shipping_var.set("")
app7.digikey_tax_var.set("")
with mock.patch('tkinter.filedialog.askopenfilename', return_value='/tmp/gui_digikey_test.xlsx'):
    app7.import_digikey_excel()
root7.update()
assert_(app7.digikey_items[0].mfr_var.get() == "CL10B104KB8NNNC", "reimported DigiKey MFR# matches the original")
assert_(float(app7.digikey_shipping_var.get()) == 5.0, "reimported DigiKey shipping restored from Meta sheet")
assert_(float(app7.digikey_tax_var.get()) == 0.50, "reimported DigiKey sales tax restored from Meta sheet")
_os3.remove('/tmp/gui_digikey_test.xlsx')
root7.destroy()

# 33. BENCO To-Do panel: shows on selection, adds/imports task rows, builds a
# payload of task strings, and round-trips through export + reimport.
root8 = tk.Tk()
app8 = PrinterApp(root8, discover=False)
app8.type_var.set("To-Do List")
app8._on_type_change()
root8.update()
assert_(app8.todo_frame.winfo_ismapped(), 'selecting BENCO To-Do shows the to-do panel')
assert_(not app8.mouser_frame.winfo_ismapped(), 'the Mouser panel is hidden when To-Do is selected')

app8.todo_items[0].set_text("Clear the floor")
app8.add_todo_row("Feed the BENCbuddy")
app8.add_todo_row("File everything")
root8.update()
assert_(len(app8.todo_items) == 3, 'Add Item grows the to-do row list')
payload8 = build_payload("To-Do List", items=[r.to_payload_item() for r in app8.todo_items], title=app8.todo_title_var.get())
assert_(payload8["items"] == ["Clear the floor", "Feed the BENCbuddy", "File everything"], 'live to-do rows build a payload of task strings')
assert_(payload8.get("title") == "To-Do List", 'the default to-do title flows into the payload')

# A SECTION HEADER row: distinct kind, contributes a {text,header,numbered} dict.
app8.add_todo_row("BENCH", is_header=True, numbered=True)
root8.update()
hdr_row = app8.todo_items[-1]
assert_(hdr_row.is_header and hdr_row.to_payload_item() == {"text": "BENCH", "header": True, "numbered": True, "checkbox": False, "checklist": False},
        'an "+ Add Header" row yields a {text, header, numbered} payload item')
payload8b = build_payload("To-Do List", items=[r.to_payload_item() for r in app8.todo_items])
assert_(payload8b["items"][-1] == {"text": "BENCH", "header": True, "numbered": True, "checkbox": False, "checklist": False}, 'the header dict flows into the live payload alongside task strings')
app8.remove_todo_row(hdr_row)  # remove so the reorder/round-trip checks below stay task-only

# Reorder WITHOUT retyping: move the first row (its text intact) down one slot.
first_row = app8.todo_items[0]
app8.move_todo_row(first_row, 1)
root8.update()
assert_([r.get_text() for r in app8.todo_items] == ["Feed the BENCbuddy", "Clear the floor", "File everything"],
        'moving a row down reorders the entries (values move with the row, no retyping)')
assert_(app8.todo_items[1] is first_row, 'the exact same row widget (with its text) is what moved')
app8.move_todo_row(app8.todo_items[0], -1)  # already at top -> no-op
root8.update()
assert_(app8.todo_items[0].get_text() == "Feed the BENCbuddy", 'moving the top row up is a no-op (edge)')
# put it back for the round-trip check below
app8.move_todo_row(app8.todo_items[1], -1)
root8.update()
assert_([r.get_text() for r in app8.todo_items] == ["Clear the floor", "Feed the BENCbuddy", "File everything"], 'restored original order')

app8.todo_title_var.set("MY LIST")
with mock.patch('tkinter.filedialog.asksaveasfilename', return_value='/tmp/gui_todo_test.xlsx'):
    app8.export_todo_excel()
for r in list(app8.todo_items):
    r.destroy()
app8.todo_items.clear()
app8.add_todo_row()
app8.todo_title_var.set("")
with mock.patch('tkinter.filedialog.askopenfilename', return_value='/tmp/gui_todo_test.xlsx'):
    app8.import_todo_excel()
root8.update()
assert_([r.get_text() for r in app8.todo_items] == ["Clear the floor", "Feed the BENCbuddy", "File everything"], 'to-do tasks survive a full export+reimport round trip through the live GUI')
assert_(app8.todo_title_var.get() == "MY LIST", 'the to-do title survives export+reimport, restored from the Meta sheet')
_os3.remove('/tmp/gui_todo_test.xlsx')
root8.destroy()

# --------------------------------------------------------------------------
# Generated panels for server-defined formats
#
# Formats are drop-in files on the server, so the app has to build a usable
# panel for one it has never seen. These drive the real widgets, same as the
# rest of this file - the panel is built, filled, reordered and sent for real.
# --------------------------------------------------------------------------
import printer_gui  # noqa: E402
from printer_logic import BUILTIN_FORMATS  # noqa: E402

SERVER_FORMAT = {
    'type': 'shop_note', 'label': 'Shop Note', 'order': 5,
    'description': 'a note from the shop floor',
    'fields': [
        {'name': 'title', 'kind': 'line', 'default': 'NOTE'},
        {'name': 'text', 'kind': 'multiline', 'required': True},
        {'name': 'shipping', 'kind': 'money'},
        {'name': 'tax', 'kind': 'money'},
        {'name': 'items', 'kind': 'items', 'label': 'parts', 'totals': 'bom', 'columns': [
            {'name': 'mfr_number', 'label': 'MFR #', 'kind': 'text', 'width': 16},
            {'name': 'description', 'kind': 'text', 'width': 26},
            {'name': 'qty', 'kind': 'number', 'width': 6},
            {'name': 'price', 'kind': 'money', 'width': 8},
            {'name': 'tariff', 'kind': 'money', 'width': 8},
        ]},
        {'name': 'todo', 'kind': 'todo_items'},
    ],
}

root9 = tk.Tk()
# No on-disk cache, so this genuinely exercises the built-in fallback rather
# than whatever a previous run happened to leave in ~/.cache.
with mock.patch('printer_gui.load_cached_formats', return_value=None):
    app9 = PrinterApp(root9, discover=False)

# The built-ins are offered before the server has said anything.
assert_(set(app9._format_labels()) == {f['label'] for f in BUILTIN_FORMATS},
        'with no server contacted, the built-in format list is offered (the app always opens)')

# The server answers, adding a format this app has never seen.
app9._apply_formats(list(BUILTIN_FORMATS) + [SERVER_FORMAT], [], 'server', False)
assert_('Shop Note' in app9._format_labels(), "a server-defined format joins the dropdown")

app9.type_var.set('Shop Note')
app9._on_type_change()
assert_(app9.dynamic_panel is not None, 'selecting a server-defined format builds a generated panel')
assert_(app9.dynamic_frame.winfo_manager() == 'pack' and app9.text_frame.winfo_manager() == '',
        'the generated panel is shown and the text panel hidden')

panel = app9.dynamic_panel
assert_(set(panel.vars) == {'title', 'shipping', 'tax'} and set(panel.text_widgets) == {'text'},
        'each declared field kind became the right kind of widget')
assert_(panel.vars['title'].get() == 'NOTE', "a field's declared default is pre-filled")
assert_(len(panel.item_rows['items']) == 1 and len(panel.todo_rows['todo']) == 1,
        'the item table and to-do list each start with one blank row, like the hand-built panels')

# Rows behave like every other row list in this app.
row_a = panel.item_rows['items'][0]
row_b = panel.add_item_row('items')
assert_(len(panel.item_rows['items']) == 2, 'a row can be added to a generated table')
app9._move_row(row_b, -1, panel.item_rows['items'])
assert_(panel.item_rows['items'][0] is row_b, 'generated rows reorder with the shared _move_row')
panel.remove_item_row('items', row_b)
assert_(panel.item_rows['items'] == [row_a], 'a generated row can be removed')

# Live totals must agree with what the server will actually print.
row_a.vars['mfr_number'].set('X')
row_a.vars['qty'].set('4')
row_a.vars['price'].set('2.15')
row_a.vars['tariff'].set('0.817')
panel.vars['shipping'].set('7.99')
panel._recalc_all()
assert_(row_a.total_var.get() == '$11.868',
        "a generated row's line total keeps 3-decimal tariff precision, like the printed receipt")
# merch 8.60 + tariff 3.268 + shipping 7.99 = 19.858 -> rounds UP to 19.86
assert_(panel.total_vars['items'].get() == 'ORDER TOTAL: $19.86',
        'the generated order total rounds UP once at the end, matching the formatter')

# Sending routes through build_dynamic_payload, not the eight-format branch.
panel.text_widgets['text'].insert('1.0', 'sweep the bay')
panel.todo_rows['todo'][0].set_text('mop up')
sent = {}
with mock.patch.object(printer_gui, 'send_print', lambda url, payload, **kw: sent.update(payload)):
    app9.on_send()
assert_(sent.get('type') == 'shop_note' and sent.get('text') == 'sweep the bay',
        'a server-defined format sends a payload built from its declared fields')
assert_(sent.get('title') == 'NOTE' and sent.get('shipping') == 7.99,
        'declared defaults and money fields make it into the payload')
assert_(sent['items'] == [{'mfr_number': 'X', 'description': '', 'qty': 4.0, 'price': 2.15, 'tariff': 0.817}],
        'the generated item table sends clean numeric items')
assert_(sent['todo'] == ['mop up'], 'the generated to-do rows send in the shape the server expects')

# A required field that is empty is caught before anything is sent.
panel.text_widgets['text'].delete('1.0', 'end')
warned = {}
with mock.patch.object(printer_gui.messagebox, 'showwarning', lambda t, m: warned.update(msg=m)), \
     mock.patch.object(printer_gui, 'send_print', lambda *a, **k: warned.update(sent=True)):
    app9.on_send()
assert_('cannot be empty' in warned.get('msg', '') and 'sent' not in warned,
        'an empty required field on a generated panel blocks the send with a clear warning')

# Switching back to a hand-built panel still works after a generated one.
app9.type_var.set('Mouser BOM')
app9._on_type_change()
assert_(app9.mouser_frame.winfo_manager() == 'pack' and app9.dynamic_frame.winfo_manager() == '',
        'switching from a generated panel back to a hand-built one restores it cleanly')

# A format that disappears from the server falls back to a still-valid selection.
app9.type_var.set('Shop Note')
app9._apply_formats(list(BUILTIN_FORMATS), [], 'server', False)
assert_(app9.type_var.get() in app9._format_labels(),
        'if the selected format is removed from the server, the picker falls back to a valid one')

root9.destroy()

# --------------------------------------------------------------------------
# To-do checklists: a header's own box, and its section's bullet style
# --------------------------------------------------------------------------
root10 = tk.Tk()
app10 = PrinterApp(root10, discover=False)
app10.type_var.set("To-Do List")
app10._on_type_change()
root10.update()

for row in list(app10.todo_items):
    app10.remove_todo_row(row)
app10.add_todo_row("SHOP FLOOR", is_header=True)
app10.add_todo_row("sweep the bay")
root10.update()

hdr = app10.todo_items[0]
assert_(hasattr(hdr, 'checkbox_var') and hasattr(hdr, 'checklist_var'),
        'a header row exposes both new switches alongside numbered')

# box and checklist are independent; numbered and checklist are not.
hdr.checkbox_var.set(True)
hdr.checklist_var.set(True)
hdr._checklist_picked()
root10.update()
assert_(hdr.numbered_var.get() is False,
        'ticking checklist unticks numbered - they are one setting (the task bullet)')
assert_(hdr.checkbox_var.get() is True,
        "the header's own box is independent of the task bullet style")

hdr.numbered_var.set(True)
hdr._numbered_picked()
root10.update()
assert_(hdr.checklist_var.get() is False, 'ticking numbered unticks checklist, the other way round')

hdr.checklist_var.set(True)
hdr._checklist_picked()
assert_(hdr.to_payload_item() == {"text": "SHOP FLOOR", "header": True, "numbered": False,
                                  "checkbox": True, "checklist": True},
        'a header row yields the full {text, header, numbered, checkbox, checklist} payload item')

payload10 = build_payload("To-Do List",
                          items=[r.to_payload_item() for r in app10.todo_items],
                          title=app10.todo_title_var.get())
assert_(payload10["items"][0]["checkbox"] is True and payload10["items"][0]["checklist"] is True,
        'the checklist switches flow through the live payload the app actually sends')

# The switches survive an Excel round trip through the real GUI handlers.
import os as _os4  # noqa: E402
from excel_import import export_benco_todo as _exp_todo  # noqa: E402
_todo_path = '/tmp/gui_todo_checklist.xlsx'
_exp_todo(_todo_path, [r.to_payload_item() for r in app10.todo_items], title='CHECKS')
with mock.patch('printer_gui.filedialog.askopenfilename', return_value=_todo_path):
    app10.import_todo_excel()
root10.update()
restored = app10.todo_items[0]
assert_(restored.is_header and restored.checkbox_var.get() and restored.checklist_var.get(),
        'a boxed checklist header survives export + reimport back into the live UI')
assert_(app10.todo_items[1].get_text() == 'sweep the bay',
        'its task came back with it')
_os4.remove(_todo_path)

root10.destroy()

# --------------------------------------------------------------------------
# Remembered taglines: TWO separate ones (receipt/BOM vs to-do), persisted
# --------------------------------------------------------------------------
from printer_logic import remember_default, remembered_default, SCOPE_RECEIPT, SCOPE_TODO

# A brand-new app (clean config dir) starts with empty closing fields.
root11 = tk.Tk()
app11 = PrinterApp(root11, discover=False)
assert_(app11.closing_var.get() == "" and app11.todo_closing_var.get() == "",
        "with nothing remembered, both closing fields start empty")

# Remember two DIFFERENT taglines - one per scope - then open a FRESH app.
remember_default(SCOPE_RECEIPT, "closing", "the floor is clear.")
remember_default(SCOPE_TODO, "closing", "the floor will be clear.")
root11.destroy()

root12 = tk.Tk()
app12 = PrinterApp(root12, discover=False)
assert_(app12.closing_var.get() == "the floor is clear.",
        "the receipt/BOM panels pre-fill their own remembered tagline")
assert_(app12.todo_closing_var.get() == "the floor will be clear.",
        "the to-do panel pre-fills its own, DIFFERENT remembered tagline")

# The ★ button writes to the right scope: click the to-do one, receipt untouched.
app12.type_var.set("To-Do List")
app12._on_type_change()
root12.update()
app12.todo_closing_var.set("all filed.")
todo_star = find_button(app12.todo_frame, "★")
assert_(todo_star is not None, "the to-do panel has its own ★ button")
todo_star.invoke()
assert_(remembered_default(SCOPE_TODO, "closing") == "all filed.",
        "clicking the to-do ★ saves under the to-do scope")
assert_(remembered_default(SCOPE_RECEIPT, "closing") == "the floor is clear.",
        "and does NOT disturb the receipt/BOM tagline - the two are independent")

# A generated format remembers under its own type (its own scope).
app12._apply_formats(list(BUILTIN_FORMATS) + [{
    'type': 'note', 'label': 'Note', 'fields': [
        {'name': 'closing', 'kind': 'line', 'default': 'template default'},
    ],
}], [], 'server', False)
app12.type_var.set('Note')
app12._on_type_change()
assert_(app12.dynamic_panel.vars['closing'].get() == "template default",
        "a generated format with no saved default of its own shows the template default")
remember_default("note", "closing", "noted.")
app12._on_type_change()   # rebuilds the generated panel
assert_(app12.dynamic_panel.vars['closing'].get() == "noted.",
        "a generated format pre-fills its OWN scope's remembered default")

# Clearing a scope makes fresh apps start blank there, others untouched.
remember_default(SCOPE_RECEIPT, "closing", "")
assert_(remembered_default(SCOPE_RECEIPT, "closing") is None, "an empty value clears that scope")
root12.destroy()

root13 = tk.Tk()
app13 = PrinterApp(root13, discover=False)
assert_(app13.closing_var.get() == "", "once cleared, the receipt closing field is empty again")
assert_(app13.todo_closing_var.get() == "all filed.", "but the to-do tagline still persists")
root13.destroy()

print('\n' + ('ALL GUI SMOKE TESTS PASSED (v17 - two remembered taglines)' if failures == 0 else str(failures) + ' TEST(S) FAILED'))
exit(0 if failures == 0 else 1)
