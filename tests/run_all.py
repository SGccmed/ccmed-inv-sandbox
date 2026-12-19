"""Run every CC Medical test against a copy of the app.

Usage:
    python tests/run_all.py            (from the repo folder; the app is the folder above tests/)
    python run_all.py <app folder>

<app folder> is a checkout of the repo (or an unzipped update laid over one). Nothing in it is changed:
the app is copied to a temporary folder, demo data is built with seed_demo.py, and each test gets its own
fresh copy of that database. Prints PASS/FAIL per suite and exits non-zero if anything failed.

Needs: pip install -r requirements.txt (Flask, openpyxl, nh3, tzdata ...). Python 3.11+.
"""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SUITES = [
    ('test105.py', 'v1.05 repair tickets: stages, permissions, queues, work log', []),
    ('test106.py', 'v1.06 search and Salesforce IDs', [str(HERE / 'salesforce_demo_export.txt')]),
    ('test107.py', 'v1.07 core ticket updates, Pacific dates', []),
    ('test109.py', 'v1.09 home, favorites, view-as, tech limits, sorting, cost adjustments, start/end time', []),
    ('test110.py', 'v1.10 location and manufacturer pick lists', []),
    ('test110b.py', 'v1.10 manufacturers locked to the list', []),
    ('test111.py', 'v1.11 Customer wording, supplier removed, README secrets removed', []),
    ('test112.py', 'v1.12 shared sidebar, counts, inventory view picker, admin stock value', []),
    ('test113.py', 'v1.13 product list, product stock page, edit page, stock requests', []),
    ('test114.py', 'v1.14 drop-downs, live customers, product linking, Needs review, forms keep input', []),
    ('test115.py', 'v1.15 product history, send to repair / return to stock, cost box, same-unit links', []),
    ('test116.py', 'v1.16 icon sidebar, shipping queue, light / dark / OLED themes', []),
    ('test117.py', 'v1.17 one ticket update on repairs, shipping tracking, links, unsaved warning', []),
    ('test118.py', 'v1.18 restore: safety copy on by default, skipping needs a second confirmation', []),
    ('test119.py', 'v1.19 Shipping closes Shipped tickets; + New Inventory in the Inventory group', []),
    ('test120.py', 'v1.20 partner repairs: Returning from Partner, post-approval choices, inspection, tracking edits', []),
    ('test121.py', 'v1.21 Shipped shown as Admin / Shipping, company logo in the sidebar', []),
    ('test122.py', 'v1.22 UI/UX: sidebar top and scroll bar, sticky table headers, copy buttons, toasts', []),
    ('test123.py', 'v1.23 eval report: tab, photos, print page, Draft/Final/Sent, quote, reports to write', []),
    ('test125.py', 'v1.25 repair quotation layout (checklist / findings), staff emails, quote fields, + New repair quote', []),
    ('test126.py', 'v1.26 quotation print without browser header/footer, watermark on top, form in print order', []),
    ('test127.py', 'v1.27 Import data (old sheets, guided since v1.28, re-imports), loaner records', []),
    ('test128.py', 'v1.28 Import data redesign: start page (Excel or database), guided steps, nothing saved before the end, all or nothing', []),
    ('test129.py', 'v1.29 email through Microsoft 365: Admin → Email, test email, staging guard, stock request emails, staff accounts file', []),
    ('test130.py', 'v1.30 stock requests (one unit, Request a product, Admins emailed), one Repairs area, + New Repair Ticket for customer or core repairs', []),
    ('test131.py', 'v1.31 owed cores with staff reminder emails, cores owed to vendors, returns to vendors', []),
    ('test132.py', 'v1.32 fixing mistakes: edit stock items (Shipping typed fields, Admin list fields), void / un-void, SuperAdmin delete', []),
    ('test133.py', 'v1.33 two-step sign-in for Admins (emailed code), password reset by email, Admin reset with a typed phrase', []),
    ('test134.py', 'v1.34 Customer Repairs and Core Repairs split again; Customize stage boxes and columns per person', []),
    ('test135.py', 'v1.35 reason required to reopen a repair ticket; expected arrivals (Shipping → Inbound) and receiving them', []),
    ('test136.py', 'v1.36 selling stock: Reserved / Not for sale, sales, prices private, Shipping → Outbound, packing slip, returns', []),
    ('test137.py', 'v1.37 Sales page modules (sell, hold, return), My sales, quick Shipped for repairs, one Recently shipped list', []),
    ('test138.py', 'v1.38 loaners on repair tickets (request, loan out, Outbound, late warning, Loaner column), rep email on ship, requests closed on receiving, overdue arrivals', []),
    ('test139.py', 'v1.39 RMA-MMDDYY-NNN, Unassigned flag, Open box, Sales Manufacturer → Model → item, Outbound layout and packing slips', []),
    ('test124.py', 'v1.24 crash test: error page, unknown stages, Needs review rules, every page and form with junk', []),
]


def main():
    if len(sys.argv) > 2:
        print(__doc__); return 2
    src = Path(sys.argv[1]).resolve() if len(sys.argv) == 2 else HERE.parent
    if not (src / 'app.py').exists():
        print(f'{src} has no app.py'); return 2
    work = Path(tempfile.mkdtemp(prefix='ccm-tests-'))
    app = work / 'app'
    shutil.copytree(src, app, ignore=shutil.ignore_patterns('.git', '.github', 'tests', '__pycache__', '*.db', 'users.env'))
    demo = work / 'demo.db'
    env = {**os.environ, 'CCM_USERS_FILE': os.devnull, 'CCM_SECRET': 'x' * 32}
    r = subprocess.run([sys.executable, 'seed_demo.py', str(demo)], cwd=app, env=env, capture_output=True, text=True)
    if r.returncode:
        print('seed_demo.py failed:\n' + r.stdout + r.stderr); return 1
    failed = 0
    for script, about, extra in SUITES:
        db = work / (script + '.db')
        shutil.copy(demo, db)
        r = subprocess.run([sys.executable, str(HERE / script), str(app), str(db), *extra], env=env, capture_output=True, text=True)
        out = (r.stdout + r.stderr).strip().splitlines()
        last = out[-1] if out else ''
        ok = r.returncode == 0 and last == 'FAILS: 0'
        failed += not ok
        print(f"{'PASS' if ok else 'FAIL'}  {script:12} {about}")
        if not ok:
            for line in out:
                if line.startswith('FAIL') or 'Error' in line or 'Traceback' in line or line.startswith('  '):
                    print('      ' + line)
    shutil.rmtree(work, ignore_errors=True)
    print('All suites passed.' if not failed else f'{failed} suite(s) failed.')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
