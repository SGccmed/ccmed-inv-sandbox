"""Fake look-alikes of the office's old Excel sheets, for the v1.27 import tests (test127.py).

Same file names (with FAKE_ in front), tabs and columns as the real sheets the owner shared on Dec 4, 2026, and the
same kinds of messiness (SOLD / LOANER / PENDING in the location column, a stray marker cell above the data,
barcode text in serial cells, vendor names spelled three ways, a customer that's only a number, a typo in a
customer name, open records more than 6 months old, summary tabs). Every name, serial and number is made up.

Usage: python make_fake_sheets.py <output folder>     (writes the .xlsx files there and prints their names)
"""
import sys
from datetime import date, timedelta
from pathlib import Path

from openpyxl import Workbook

TODAY = date.today()


def ago(days):
    return TODAY - timedelta(days=days)


def book(path, tabs):
    wb = Workbook()
    wb.remove(wb.active)
    for title, rows in tabs:
        ws = wb.create_sheet(title)
        for r in rows:
            ws.append(list(r))
    wb.save(path)
    return path.name


def build(out):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    names = []
    # Ultrasound stock: tab Location (with a lone marker cell in the second row), Count and Analysis tabs.
    names.append(book(out / 'FAKE_Inventory_Ultrasound.xlsx', [
        ('Location', [
            ['Location', 'MODULE ', 'SERIAL ', 'COST ', 'DOM ', 'INFO ', 'Column1', 'Column2', 'Column3', 'Column4'],
            [None] * 10 + ['GE'],
            ['B1', 'ML6-15-D ', 'DMUS0001', 2000, '2016-06'],
            ['SOLD', 'ML6-15-D ', 'DMUS0002', 2000, '2016-03'],
            ['LOANER', 'IC5-9-D', 'DMUS0003', 1350],
            ['PENDING', 'X5-1C', 'DMUS0004'],
            ['B1/R2', 'C5-1 COMPACT', 'DMUS0005'],
            ['A4', 'X5-1C', 'DMUS0006 ', 8500, '2026-11', 'OEM REFURB'],
            ['C2', 'SIEMENS Z6MS', 82017010, 8500, 2018],
            ['A1', 'L12-3 COMPACT', 'DMUS0008', None, None, 'NEW OPEN BOX'],
            ['LAB DEMO', 'C10-3V COMPACT', 'DMUS0009'],
            ['A1', 'HFL38XP-20', 'DMUS0010', 3142.5, 2014],
            ['B1', 'ML6-15-D ', 'DMUS0001', 2000, '2016-06'],          # the same row twice
        ]),
        ('Count', [['Module', 'Location', 'Count', 'Column1', None, 'Total counted (this tab)', 0], ['X5-1C', 'A4', 2]]),
        ('Analysis', [[None, 'Inventory Data Analysis Dashboard'], [None, 'Metric', 'Value', 'Notes'], [None, 'Total Records', 0]]),
    ]))
    # Other (non-ultrasound) stock.
    names.append(book(out / 'FAKE_11-24_Non_Ultrasound_Inventory_Copy.xlsx', [
        ('Inventory', [
            ['Location', 'Make', 'Name', 'Model', 'Serial Number', 'Options', 'Cost', 'Notes'],
            ['Sold', 'Philips', 'MP5', 'MP5 865024', 'PN:M8105A SN:DE00000001 SRV:865024^', 'NBP SpO2 ECG', 40],
            [None, 'Philips', '\xa0', 'MMX CO2 867040', '010088483808357821DEFAKE00029086704091867040', '\xa0', 85],
            ['SOLD', 'GE', 'PDM', None, 'SAFAKE0003GA', 'Masimo'],
            [None, 'Stryker', 'System 7 Dual Trigger Rotary 7205', '\xa0', 1532900001, '\xa0', 100, '\xa0'],
            [None, 'BD / Caesarea Medical', 'Pump', 'DEMO-PUMP-1', 'DMOTH0005', None, 45, 'DOM 2017'],
            [None, 'Ventec', None, 'VOCSN', 'DMOTH0006', None, 650],
        ]),
        ('Count', [['Cou']]),
    ]))
    # Customer units at repair partners.
    names.append(book(out / 'FAKE_Outsourced_Customer_Repairs_-_New_Copy.xlsx', [
        ('Sheet1', [
            ['Date', 'Satus ', 'Customer ', 'Est #', 'Item', 'Serial Number', 'Repair Vendor', 'CC Med PO#'],
            [ago(20), 'Open', 'Demo Valley Imaging', 2824, 'X8-2t', 'DMRP0001', 'Gurus', 5941],
            [ago(18), 'Open', 'demo valley imaging ', 2825, '6vt-d', 'DMRP0002', 'GURUS', None],
            [ago(40), 'Close', 'Fakeview Health Center', 2826, 'L12-3', 'DMRP0003', 'lenard', 2882],
            [ago(15), 'Open', 'Fakeview Helth Center', 2827, 'PVT-375BT', 'DMRP0004', '2D', None],
            [ago(300), 'Open', 'Stale Clinic', 2700, 'X7-2T COMPACT', 'DMRP0005', 'Acertara', None],
            [ago(10), 'Open', 626, 'NO EST', 'C5-1', 'DMRP0006', 'Probo', 'unrepairable'],
        ]),
    ]))
    # Our own items at repair vendors.
    names.append(book(out / 'FAKE_CC_Medical_Outsource_Repairs_Copy.xlsx', [
        ('Sheet1', [
            ['Date', 'Satus ', 'Ownership', 'Item', 'Repair Company', 'Serial Number', 'RMA#', 'Repair PO'],
            [None, 'closed', 'CC Medical ', 'P21XP / P14563-20', 'Lenard ', 'DMCV0001', 850312612, 4123],
            [ago(12), 'open', 'cc medical', 'x8-2t', 'gurus', 'DMCV0002', None, 4592],
            [ago(9), 'open', 'cc medical', 'X8-2T COMPACT', '2d', 'DMRP0001', None, None],
            [ago(250), 'open', 'cc medical', 'RIC5-9-D', 'Dat', 'DMCV0004', 'SRN 1', None],
            [ago(5), 'open cc', 'demo owner', '4vc-d', 'avante west', 'DMCV0005', None, 4700],
        ]),
    ]))
    # Loaners (two tabs; the second one has an empty "Estimate" column and an "Estimate number" column).
    names.append(book(out / 'FAKE_Loaners_to_Customers_Copy.xlsx', [
        ('Loaners ', [
            ['Date', 'Status', 'EST #', 'Customer', 'Rep', 'Item ', 'Serial ', 'Notes '],
            [ago(14), 'Open', 2401, 'Demo Valley Imaging', 'DANA', 'IC5-9-D', 'DMUS0003', None],
            [ago(30), 'Open', 'yes ', 'Fakeview Health Center', 'Lee', 'x5-1c', 'DMNOUNIT1', 'kept loaner'],
            [ago(260), 'Open', 2300, 'Stale Clinic', 'DANA', 'C1-6-D', 'DMLN0003', None],
            [None, 'Closed', 2200, 'Brand New Hospital', 'Zed', 'L12-3 COMPACT', 'DMUS0008', 'returned 9/29'],
            [ago(3), 'Open', 2402, None, 'DANA', 'C5-1', 'DMLN0005', None],
        ]),
        ('Completed', [
            ['Date', 'Status', 'Estimate', 'Customer', 'Rep', 'Item ', 'Serial ', 'Estimate number', 'Notes '],
            [None, 'closed', None, 'Completed Clinic', None, 'L2-9-D', 'DMLN0006', 'yes ', "rec'd 6/30"],
        ]),
    ]))
    # Owed cores, cores owed to vendors, returns to vendors (imported since v1.31).
    names.append(book(out / 'FAKE_Customer_Owed_Cores_Copy.xlsx', [
        ('Customer owed cores', [['Date ', 'Status ', 'Customer ', 'PO#', 'RMA#', 'Item', 'Due Date', 'Notes ', '15 day EM'],
                                 [ago(20), 'Open', 'Demo Valley Imaging', 'PO-1', '1c', 'x5-1c', ago(-10), None, 'x']]),
        ('Cores owed to Vendor', [['Date ', 'Status ', 'Vendor ', 'PO#', 'ITEM', 'DUE DATE'], [ago(5), 'Open', 'Fake Parts Co', 5606, 'Panel', ago(-10)]]),
    ]))
    names.append(book(out / 'FAKE_ALL_PARTS_RETURNS_-_SHARED_Copy.xlsx', [
        ('Sheet1', [['Date', 'Status', 'PO#', 'RMA#', 'Credit Memo', 'Model', 'SN', 'Tracking', 'Notes'], [ago(5), 'Credited', None, 1, 'CR1', 'C5-1', 'DMRT0001', '1', None]]),
    ]))
    # Cores on shelves: each column is a shelf, each cell a core model (no serials).
    names.append(book(out / 'FAKE_11-2_Core_Locations_Copy.xlsx', [
        ('Sheet1', [
            ['F3', 'F4', 'F5', None, 12],
            ['C10-3V COMPACT BAD', 'IC5-9-D', 'ACUSON 9L4'],
            ['X5-1C ', 'L4-12T-RS ( BAD) ', None],
            ['L15-7IO COMPACT', None, 'ZONARE C6-2'],
        ]),
    ]))
    return names


if __name__ == '__main__':
    if len(sys.argv) != 2:
        print(__doc__); sys.exit(2)
    for n in build(sys.argv[1]):
        print(n)
