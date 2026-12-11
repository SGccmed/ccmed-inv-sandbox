"""Demo copies of the office's old Excel sheets, for trying Admin -> Import data on the sandbox.

Small (about 20-40 rows a sheet) but shaped like the real files: same file names (with DEMO_ in front), tabs and
columns, and the same kinds of messiness, so every import screen has something to show:
    - SOLD / LOANER / PENDING / RENTAL in the location column, an unknown location, a stray marker cell
    - a duplicated row, missing costs, barcode text in serial cells, a make that isn't on the list
    - customer names typed several ways ("Do you mean ...?"), a customer that's only a number
    - open records more than 6 months old (they come in archived)
    - an item at a vendor whose serial matches an open customer repair (linked instead of a new core)
    - loaners whose serials match LOANER stock rows (linked to the stock item)
    - tabs the import leaves out on purpose (Count, Analysis)
    - owed cores (reminder columns already ticked), a core owed to a vendor, parts returns (credited and open) (v1.31)
Every customer, serial, estimate, PO and price is made up. Model names are ordinary product model numbers.
Dates are relative to the day the script runs, so "6 months old" stays true.

Usage: python make_demo_sheets.py <output folder>     (writes the .xlsx files there and prints their names)
Unlike make_fake_sheets.py (tiny, for test127.py), these are meant to be opened and imported by people.
"""
import random
import sys
from datetime import date, timedelta
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font

TODAY = date.today()
rnd = random.Random(1204)          # same sheets every run (apart from the dates)


def ago(days):
    return TODAY - timedelta(days=days)


def book(path, tabs):
    wb = Workbook()
    wb.remove(wb.active)
    for title, rows in tabs:
        ws = wb.create_sheet(title)
        for r in rows:
            ws.append(list(r))
        for cell in ws[1]:
            cell.font = Font(bold=True)
        for col in ws.columns:
            ws.column_dimensions[col[0].column_letter].width = max(10, min(40, max(len(str(c.value or '')) for c in col) + 2))
    wb.save(path)
    return path.name


# ---------- Made-up people and places ----------
CUSTOMERS = ['Demo Valley Imaging', 'Sample Regional Hospital', 'Pretend Mobile Ultrasound', 'Mock Urgent Care',
             'Fictional Ortho Partners', 'Example Vet Hospital', 'Placeholder Cardiology Group', 'Testbrook Medical Center']
# The same customers typed the way people really type them: these should show "Do you mean ...?"
VARIANTS = {'Demo Valley Imaging': ['demo valley imaging ', 'Demo Valley Imaging Inc'],
            'Sample Regional Hospital': ['Sample Regional Hosp', 'Sample Regonal Hospital'],
            'Testbrook Medical Center': ['Testbrook Med Ctr']}
REPS = ['DANA', 'Lee', 'Morgan', 'Sam']
VENDORS_TYPED = ['Gurus', 'GURUS', 'gurus ', 'Lenard', 'lenard ', '2D', '2d', 'Acertara', 'Probo', 'Avante West']

US_MODELS = ['C1-6-D', 'ML6-15-D', 'IC5-9-D', '9L-D', 'M5Sc-D', '6S-D', 'X5-1C', 'C5-1', 'L12-3', 'eL18-4', 'S5-1',
             'X7-2T', 'C10-3V COMPACT', 'L12-3 COMPACT', 'HFL38XP', 'rC60xi', 'L38xi', '4C1', '9L4', 'PVT-375BT']
SHELVES = ['A1', 'A2', 'A3', 'A4', 'B1', 'B2', 'B3', 'B4', 'C1', 'C2', 'C3', 'T1', 'UG', '2D']
INFO = [None, None, 'OEM REFURB', 'NEW OPEN BOX', 'REFURB', 'USED - GOOD']


def serial(prefix, n):
    return f'DM{prefix}{n:04d}'


def build(out):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    names = []

    # ---------- 1. Ultrasound stock (tab Location + Count + Analysis) ----------
    rows = [['Location', 'MODULE ', 'SERIAL ', 'COST ', 'DOM ', 'INFO ', 'Column1', 'Column2', 'Column3', 'Column4'],
            [None] * 10 + ['GE']]                     # a stray marker cell above the data, like the real sheet
    loaner_serials = []
    plan = ['shelf'] * 18 + ['SOLD'] * 5 + ['LOANER'] * 4 + ['PENDING'] * 2 + ['RENTAL'] + ['B1/R2', 'LAB DEMO']
    for i, where in enumerate(plan, 1):
        model = rnd.choice(US_MODELS)
        sn = serial('US', i)
        loc = rnd.choice(SHELVES) if where == 'shelf' else where
        cost = rnd.randrange(600, 9000, 50) if rnd.random() > 0.12 else None      # some costs missing
        dom = rnd.choice([f'{rnd.randint(2014, 2025)}-{rnd.randint(1, 12):02d}', rnd.randint(2014, 2024), None])
        if where == 'LOANER':
            loaner_serials.append((model, sn))
        rows.append([loc, model + rnd.choice(['', ' ']), sn + rnd.choice(['', '', ' ']), cost, dom, rnd.choice(INFO)])
    rows.append(rows[3][:])                          # the same row typed twice
    rows.append(['A2', 'SIEMENS Z6MS', 82017010, 4200, 2018, 'OEM REFURB'])      # a number as the serial
    count = [['Module', 'Location', 'Count'], ['C1-6-D', 'A1', 2], ['X5-1C', 'A4', 1], ['ML6-15-D', 'B2', 3]]
    analysis = [[None, 'Inventory Data Analysis Dashboard'], [None, 'Metric', 'Value', 'Notes'],
                [None, 'Total Records', len(plan)], [None, 'Total value', '=SUM(Location!D:D)']]
    names.append(book(out / 'DEMO_Inventory_Ultrasound.xlsx', [('Location', rows), ('Count', count), ('Analysis', analysis)]))

    # ---------- 2. Other (non-ultrasound) stock ----------
    other = [
        ('Philips', 'MP5', 'MP5 865024', 'NBP SpO2 ECG', 40),
        ('Philips', 'MX450', 'MX450 866060', 'ECG SpO2', 350),
        ('Philips', 'MMX', 'MMX CO2 867040', None, 85),
        ('GE', 'PDM', 'PDM 2066', 'Masimo', None),
        ('GE', 'CARESCAPE B450', 'B450', 'NBP', 900),
        ('Stryker', 'System 7 Dual Trigger Rotary', '7205', None, 100),
        ('Stryker', 'System 8 Sagittal Saw', '8208', None, 450),
        ('Olympus', 'Light source', 'CLV-190', None, 1200),
        ('BD / Caesarea Medical', 'Pump', 'BodyGuard 323', None, 45),
        ('BD', 'Alaris pump module', '8100', None, 60),
        ('Ventec', 'VOCSN', 'VOCSN V+Pro', None, 650),
        ('Welch Allyn', 'Spot vital signs', 'VSM 6000', None, 210),           # a make that isn't on the list
    ]
    rows = [['Location', 'Make', 'Name', 'Model', 'Serial Number', 'Options', 'Cost', 'Notes']]
    for i in range(1, 23):
        make, name, model, opts, cost = other[(i - 1) % len(other)]
        sn = serial('OT', i)
        if i % 7 == 0:
            sn = f'PN:DEMO{i:03d} SN:{sn} SRV:865024^'                          # barcode text in the serial cell
        elif i % 9 == 0:
            sn = f'0100884838083578 21{sn}'                                       # GS1 barcode
        rows.append(['Sold' if i % 5 == 0 else None, make, name, model, sn, opts, cost,
                     f'DOM {rnd.randint(2012, 2022)}' if i % 4 == 0 else None])
    names.append(book(out / 'DEMO_Non_Ultrasound_Inventory.xlsx', [('Inventory', rows), ('Count', [['Count']])]))

    # ---------- 3. Cores on shelves (columns are shelves, cells are core models, no serials) ----------
    f3 = ['C10-3V COMPACT BAD', 'X5-1C', 'L15-7IO COMPACT', 'C1-6-D', 'ML6-15-D BAD', 'IC5-9-D', 'C5-1']
    f4 = ['IC5-9-D', 'L4-12T-RS (BAD)', '9L-D', 'M5Sc-D', 'S5-1', 'eL18-4']
    f5 = ['ACUSON 9L4', 'ZONARE C6-2', '4C1', 'rC60xi', 'HFL38XP BAD']
    rows = [['F3', 'F4', 'F5']] + [[a, b, c] for a, b, c in zip(f3 + [None] * 7, f4 + [None] * 7, f5 + [None] * 7)]
    rows = [r for r in rows if any(r)]
    names.append(book(out / 'DEMO_Core_Locations.xlsx', [('Sheet1', rows)]))

    # ---------- 4. Customer repairs at vendors ----------
    rows = [['Date', 'Satus ', 'Customer ', 'Est #', 'Item', 'Serial Number', 'Repair Vendor', 'CC Med PO#']]
    linked_serial = serial('RP', 3)                  # also appears on the "our items at vendors" sheet
    plan = [(12, 'Open'), (9, 'Open'), (20, 'Open'), (5, 'Open'), (33, 'Open'), (60, 'Close'), (75, 'Close'),
            (90, 'Close'), (14, 'Open'), (3, 'Open'), (240, 'Open'), (300, 'Open'), (45, 'Close'), (7, 'Open')]
    for i, (days, status) in enumerate(plan, 1):
        cust = rnd.choice(CUSTOMERS)
        if cust in VARIANTS and rnd.random() < 0.5:
            cust = rnd.choice(VARIANTS[cust])
        est = 3100 + i if rnd.random() > 0.15 else 'NO EST'
        po = 6200 + i if rnd.random() > 0.3 else None
        rows.append([ago(days), status, cust, est, rnd.choice(US_MODELS), serial('RP', i), rnd.choice(VENDORS_TYPED), po])
    rows.append([ago(6), 'Open', 626, 'NO EST', 'C5-1', serial('RP', 99), 'Probo', None])       # a number as the customer
    names.append(book(out / 'DEMO_Outsourced_Customer_Repairs.xlsx', [('Sheet1', rows)]))

    # ---------- 5. Our own items at vendors ----------
    rows = [['Date', 'Satus ', 'Ownership', 'Item', 'Repair Company', 'Serial Number', 'RMA#', 'Repair PO']]
    plan = [(10, 'open'), (18, 'open'), (25, 'open'), (40, 'closed'), (55, 'closed'), (8, 'open'), (260, 'open'),
            (70, 'closed'), (4, 'open'), (15, 'open'), (None, 'closed'), (30, 'open')]
    for i, (days, status) in enumerate(plan, 1):
        rma = rnd.choice([None, 85031000 + i, f'SRN {i}'])
        rows.append([ago(days) if days else None, status, rnd.choice(['CC Medical', 'cc medical', 'CC Medical ']),
                     rnd.choice(US_MODELS), rnd.choice(VENDORS_TYPED), serial('CV', i), rma, 4500 + i if i % 3 else None])
    rows.append([ago(6), 'open', 'cc medical', 'X7-2T', 'gurus', linked_serial, None, None])   # same serial as an open customer repair
    names.append(book(out / 'DEMO_CC_Medical_Outsource_Repairs.xlsx', [('Sheet1', rows)]))

    # ---------- 6. Loaners (tabs Loaners + Completed) ----------
    rows = [['Date', 'Status', 'EST #', 'Customer', 'Rep', 'Item ', 'Serial ', 'Notes ']]
    for i, (model, sn) in enumerate(loaner_serials, 1):                     # loans of the LOANER stock rows
        rows.append([ago(5 + i * 6), 'Open', 2400 + i, CUSTOMERS[i % len(CUSTOMERS)], rnd.choice(REPS), model, sn, None])
    rows += [
        [ago(40), 'Open', 'yes ', 'Mock Urgent Care', 'Lee', 'C1-6-D', serial('LN', 1), 'kept while theirs is at Gurus'],
        [ago(21), 'Open', 2450, 'demo valley imaging ', 'DANA', 'L12-3', serial('LN', 2), None],
        [ago(250), 'Open', 2300, 'Old Demo Clinic', 'Sam', '9L-D', serial('LN', 3), 'never came back?'],
        [ago(2), 'Open', 2460, None, 'Morgan', 'C5-1', serial('LN', 4), 'customer to be filled in'],
    ]
    done = [['Date', 'Status', 'Estimate', 'Customer', 'Rep', 'Item ', 'Serial ', 'Estimate number', 'Notes ']]
    for i in range(1, 7):
        done.append([ago(60 + i * 15), 'Closed', None, rnd.choice(CUSTOMERS), rnd.choice(REPS), rnd.choice(US_MODELS),
                     serial('LC', i), 2200 + i, f"rec'd {ago(40 + i * 15):%-m/%-d}"])
    names.append(book(out / 'DEMO_Loaners_to_Customers.xlsx', [('Loaners ', rows), ('Completed', done)]))

    # ---------- Owed cores, cores owed to vendors, returns to vendors (imported since v1.31) ----------
    names.append(book(out / 'DEMO_Customer_Owed_Cores.xlsx', [
        ('Customer owed cores', [['Date ', 'Status ', 'Customer ', 'PO#', 'RMA#', 'Item', 'Due Date', 'Notes ', '15 day EM', '30 day EM', 'Final EM'],
                                 [ago(20), 'Open', 'Demo Valley Imaging', 'PO-DEMO-1', '7001c', 'X5-1C', ago(-10), None, 'x', None, None],
                                 [ago(35), 'Open', 'Mock Urgent Care', 'PO-DEMO-2', '7002c', 'C1-6-D', ago(5), 'reminded', 'x', 'x', None]]),
        ('Cores owed to Vendor', [['Date ', 'Status ', 'Vendor ', 'PO#', 'ITEM', 'DUE DATE', 'TRACKING BACK TO VENDOR', 'Notes'],
                                  [ago(12), 'Open', 'Demo Parts Co', 5606, 'C5-1', ago(-18), None, None]]),
    ]))
    names.append(book(out / 'DEMO_ALL_PARTS_RETURNS.xlsx', [
        ('Sheet1', [['Date', 'Status', 'PO#', 'RMA#', 'Credit Memo', 'Model', 'SN', 'Tracking', 'Notes'],
                    [ago(15), 'Credited', 7001, 'RMA-DEMO-1', 'CM-DEMO-1', 'C5-1', serial('RT', 1), '1ZDEMO0001', None],
                    [ago(4), 'Open', 7002, 'RMA-DEMO-2', None, 'X5-1C', serial('RT', 2), None, 'waiting on credit']]),
    ]))
    return names


if __name__ == '__main__':
    if len(sys.argv) != 2:
        print(__doc__); sys.exit(2)
    for n in build(sys.argv[1]):
        print(n)
