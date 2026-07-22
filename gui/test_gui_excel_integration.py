import tkinter as tk
import openpyxl
import unittest.mock as mock
from printer_gui import PrinterApp

failures = 0
def assert_(cond, msg):
    global failures
    if not cond:
        print('FAIL:', msg)
        failures += 1
    else:
        print('ok:', msg)

# Build a realistic Mouser-style test file
wb = openpyxl.Workbook()
ws = wb.active
ws.append(['Mouser #', 'Description', 'Order Qty.', 'Unit Price'])
ws.append(['71-CRCW060310K0FKEA', '10K Ohm Resistor 1% 0603', 500, 0.015])
ws.append(['80-C0603C104K5R', '0.1uF Ceramic Capacitor 0603', 200, 0.032])
ws.append(['595-STM32F103C8T6', 'STM32F103 MCU', 4, 3.85])
wb.save('mouser_test.xlsx')

root = tk.Tk()
app = PrinterApp(root)
app.type_var.set("BENCO Receipt")
app._on_type_change()
root.update()

# Simulate the file picker returning our test file, since there's no real
# dialog to click in a headless test - only the picker itself is mocked,
# the actual import_excel logic and all the GUI state changes are real.
with mock.patch('tkinter.filedialog.askopenfilename', return_value='mouser_test.xlsx'):
    app.import_excel()
root.update()

assert_(len(app.item_rows) == 3, 'importing a real 3-item Mouser-style file produces exactly 3 rows in the live UI')
assert_(app.item_rows[0].name_var.get() == '10K Ohm Resistor 1% 0603', 'imported row correctly uses Description as the name, not the Mouser part number')
assert_(app.item_rows[0].qty_var.get() == '500.0', 'imported quantity lands correctly in the row')
assert_(app.total_var.get() == 'TOTAL: $29.30', 'grand total after import is correct - AND price precision genuinely preserved (500x0.015 + 200x0.032 + 4x3.85 = 29.30)')

root.destroy()
import os
os.remove('mouser_test.xlsx')

print('\n' + ('ALL GUI EXCEL INTEGRATION TESTS PASSED' if failures == 0 else str(failures) + ' TEST(S) FAILED'))
exit(0 if failures == 0 else 1)
