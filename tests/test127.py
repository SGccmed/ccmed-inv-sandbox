"""v1.27 tests: Admin → Import data (old Excel sheets, preview first) and loaner records.

Uses fake look-alikes of the office's sheets (make_fake_sheets.py, beside this file): detection of each tab, steps in
order, column and location mapping, every kind of row (stock, other stock, cores on shelves, customers with
"Do you mean", repairs at vendors, our items at vendors, loaners), stale records archived, backup before the
first import, the import log, a second import of the same sheets (the app wins, differences logged), who can
use it, and the loaner pages (loan out, return, customer tab, stock item box, sidebar count).
v1.28: the import is guided (one step per tab, Customers, Review & import) and nothing is saved until the last step, so
the checks go through the steps first and look at the data after the single import (changed on purpose).
Usage: python test127.py <app dir> <db>"""
import io, os, re, sqlite3, sys, tempfile
from collections import Counter
from pathlib import Path
HERE = Path(__file__).resolve().parent
appdir, dbfile = sys.argv[1:3]
os.environ.update(CCM_DB_PATH=dbfile, CCM_SECRET='x' * 32, CCM_SECURE_COOKIES='0', CCM_USERS_FILE=os.devnull)
sys.path.insert(0, appdir); os.chdir(appdir)
import app as A, auth
import testkit as TK  # random test accounts and password for this run (testkit.py)
TK.install(A, auth)
sys.path.insert(0, str(HERE))
import make_fake_sheets
c = TK.conn()
for u, r, name in [('sgascoine', 'SuperAdmin', 'Owner'), ('admin', 'Admin', 'Ada Admin'), ('sales', 'Sales', 'Dana Sales'),
                   ('sales2', 'Sales', 'Lee Rep'), ('shipping', 'Shipping', 'Sam Ship'), ('repair', 'Technician', 'Riley Repair')]:
    try: auth.create_user(c, u, TK.PASSWORD, name, roles=r)
    except ValueError: pass
c.commit(); c.close()
TK.remap()
H = {'Origin': 'http://localhost'}
fails = []
def check(cond, msg):
    if not cond: fails.append(msg); print('FAIL', msg)
def login(u):
    cl = A.app.test_client(); cl.post('/login', data={'username': u, 'password': TK.PASSWORD}, headers=H); return cl
def flashes(cl):
    with cl.session_transaction() as s: return [m for _, m in s.pop('_flashes', [])]
db = TK.conn()
q1 = lambda sql, *a: db.execute(sql, a).fetchone()
adm, sa, sales, ship, tech = login('admin'), login('sgascoine'), login('sales'), login('shipping'), login('repair')
page = lambda cl, p: cl.get(p).get_data(as_text=True)
work = Path(tempfile.mkdtemp())
names = make_fake_sheets.build(work)

def upload(cl, safety='yes'):
    data = {'safety': safety, 'files': [(io.BytesIO((work / n).read_bytes()), n) for n in names]}
    if safety != 'yes':
        data['skip_confirm'] = 'yes'
    r = cl.post('/admin/import', data=data, headers=H, content_type='multipart/form-data')
    return r, int(r.headers['Location'].rstrip('/').split('/')[-1]) if r.status_code == 302 and '/admin/import/' in r.headers.get('Location', '') else None

def tab(bid, filename_part, sheet=None):
    for f in db.execute('SELECT * FROM import_files WHERE batch_id=? ORDER BY id', (bid,)):
        if filename_part in f['filename'] and (sheet is None or f['sheet'].strip() == sheet):
            return f
    return None

def defaults(html):
    """The form's current choices, as a browser would post them."""
    data = {}
    for m in re.finditer(r'<select name="([^"]+)"[^>]*>(.*?)</select>', html, re.S):
        sel = re.search(r'<option value="([^"]*)" selected|<option selected>([^<]*)<', m.group(2))
        data[m.group(1)] = (sel.group(1) if sel.group(1) is not None else sel.group(2)) if sel else ''
    for m in re.finditer(r'<input type="checkbox" name="([^"]+)" value="([^"]*)"[^>]* checked', html):
        data[m.group(1)] = m.group(2)
    for m in re.finditer(r'<input type="radio"[^>]*name="([^"]+)" value="([^"]*)" checked', html):
        data[m.group(1)] = m.group(2)
    for m in re.finditer(r'<input type="hidden" name="([^"]+)" value="([^"]*)"', html):
        data.setdefault(m.group(1), m.group(2))
    m = re.search(r'name="limit"[^>]*value="(\d+)"', html)
    if m: data['limit'] = m.group(1)
    return data

# v1.28: one guided step per tab; nothing is saved until the last step (Review & import).
def step(cl, bid, f, go='save', confirm=True, **changes):
    url = f'/admin/import/{bid}/step/{f["id"]}'
    html = page(cl, url)
    data = defaults(html); data.update(go=go, **changes)
    if confirm: data['confirmed'] = 'yes'
    else: data.pop('confirmed', None)
    return cl.post(url, data=data, headers=H), html

def preview(cl, bid, f):
    """Counts of what each row will do (from the step's Every row table) and the step page."""
    html = page(cl, f'/admin/import/{bid}/step/{f["id"]}')
    return Counter(re.findall(r'<td><span class="pill (new|archive|link|exists|problem|skip)">', html)), html

def customers(cl, bid, go='next'):
    html = page(cl, f'/admin/import/{bid}/customers')
    data = defaults(html); data['go'] = go
    return cl.post(f'/admin/import/{bid}/customers', data=data, headers=H), html

def run(cl, bid):
    r = cl.post(f'/admin/import/{bid}/run', headers=H)
    return r, flashes(cl)

saved = lambda: (q1('SELECT COUNT(*) FROM units WHERE import_key IS NOT NULL')[0], q1('SELECT COUNT(*) FROM clients')[0],
                 q1('SELECT COUNT(*) FROM core_items WHERE import_key IS NOT NULL')[0], q1('SELECT COUNT(*) FROM loaners WHERE import_key IS NOT NULL')[0],
                 q1('SELECT COUNT(*) FROM customer_repairs WHERE import_key IS NOT NULL')[0])

# ---- Who can use it ----
for who, cl, want in (('sales', sales, 403), ('shipping', ship, 403), ('tech', tech, 403), ('admin', adm, 200), ('superadmin', sa, 200)):
    check(cl.get('/admin/import').status_code == want, f'{who} /admin/import -> {want}')
check('href="/admin/import"' in page(adm, '/') and 'href="/admin/import"' not in page(sales, '/'), 'Import data in the Admin sidebar group only')
check(tech.get('/loaners').status_code == 403 and sales.get('/loaners').status_code == 200, 'loaners: not for technicians')

# ---- Upload and detection ----
before = saved()
r, bid = upload(adm)
check(bid is not None, f'upload -> batch ({r.status_code})')
kinds = {(f['filename'].split('FAKE_')[1][:22], f['sheet'].strip()): (f['kind'], f['state'], f['note'] or '') for f in db.execute('SELECT * FROM import_files WHERE batch_id=?', (bid,))}
want = {('Inventory_Ultrasound.xl', 'Location'): 'stock_us', ('Inventory_Ultrasound.xl', 'Count'): 'skip', ('Inventory_Ultrasound.xl', 'Analysis'): 'skip',
        ('11-24_Non_Ultrasound_In', 'Inventory'): 'stock_other', ('Outsourced_Customer_Rep', 'Sheet1'): 'repairs_vendor',
        ('CC_Medical_Outsource_Re', 'Sheet1'): 'cores_vendor', ('Loaners_to_Customers_Co', 'Loaners'): 'loaners', ('Loaners_to_Customers_Co', 'Completed'): 'loaners',
        ('Customer_Owed_Cores_Cop', 'Customer owed cores'): 'owed_cores', ('Customer_Owed_Cores_Cop', 'Cores owed to Vendor'): 'vendor_cores',
        ('ALL_PARTS_RETURNS_-_SHA', 'Sheet1'): 'vendor_returns', ('11-2_Core_Locations_Cop', 'Sheet1'): 'cores_shelf'}
for key, kind in want.items():
    got = next((v for k, v in kinds.items() if k[0].startswith(key[0][:18]) and k[1] == key[1]), None)
    check(got and got[0] == kind, f'{key} detected as {got}, want {kind}')
check('Totals' in kinds.get(next(k for k in kinds if k[1] == 'Count'), ('', '', ''))[2], 'summary tabs left out with the reason')
html = page(adm, f'/admin/import/{bid}')
check('Start the guided import' in html and 'Files and tabs' in html, 'overview page')

# ---- Ultrasound stock: fields + sample, location values, every row ----
f = tab(bid, 'Inventory_Ultrasound', 'Location')
r, html = step(adm, bid, f, go='save', confirm=False)
check('LAB DEMO' in html and 'B1/R2' in html and 'Keep as typed' in html, 'location values listed')
vals = re.findall(r'<tr>\s*<td>([^<]+)</td><td>\d+</td>\s*<td><select name="(val_\d+)"', html)
lab = next(v for raw, v in vals if raw == 'LAB DEMO')
r, _ = step(adm, bid, f, go='save', confirm=False, **{lab: 'A2'})
check(r.status_code == 302, 'step saved')
counts, html = preview(adm, bid, f)
check(counts.get('new') == 10 and counts.get('skip') == 1, f'stock preview counts {counts}')
check('Nothing has been saved' in html and saved() == before, 'preview saves nothing')
r, _ = step(adm, bid, f, go='next', confirm=False)
check(any('samples look right' in m for m in flashes(adm)), 'Next needs the "looks right" tick')
r, _ = step(adm, bid, f, go='next')
check(r.status_code == 302 and '/step/' in r.headers['Location'], 'Next goes to the next step')

# ---- Other stock ----
f = tab(bid, 'Non_Ultrasound', 'Inventory')
counts, html = preview(adm, bid, f)
check(counts.get('new') == 6, f'other stock preview {counts}')
step(adm, bid, f, go='next')

# ---- Cores on shelves (limit) ----
f = tab(bid, 'Core_Locations')
step(adm, bid, f, go='save', limit='3')
counts, html = preview(adm, bid, f)
check(counts.get('new') == 3 and counts.get('skip') == 4, f'cores on shelves preview (limit 3) {counts}')
step(adm, bid, f, go='next', limit='3')

# ---- Customers ----
r, html = customers(adm, bid)
check('Matches CL-' in html and 'Demo Valley Imaging' in html, 'existing customer matched (any capitals)')
check(re.search(r'Fakeview Helth Center</b>.*?Do you mean <b>Fakeview Health Center', html, re.S), 'typo: Do you mean …?')
check(re.search(r'<b>626</b>.*?with a note to check', html, re.S), 'number-only customer flagged')
check(r.status_code == 302 and saved() == before, 'customers saved as answers only: nobody created yet')

# ---- Customer repairs at vendors ----
f = tab(bid, 'Outsourced_Customer')
counts, html = preview(adm, bid, f)
check(counts.get('new') == 5 and counts.get('archive') == 1, f'repairs preview {counts}')
step(adm, bid, f, go='next')

# ---- Our items at vendors ----
f = tab(bid, 'CC_Medical_Outsource')
counts, html = preview(adm, bid, f)
check(counts.get('new') == 3 and counts.get('archive') == 1 and counts.get('link') == 1, f'our items at vendors preview {counts}')
step(adm, bid, f, go='next')

# ---- Loaners ----
f = tab(bid, 'Loaners', 'Loaners')
counts, html = preview(adm, bid, f)
check(counts.get('new') == 3 and counts.get('archive') == 1 and counts.get('problem') == 1, f'loaners preview {counts}')
check('Rep &#34;Zed&#34; has no account' in html or 'Rep "Zed" has no account' in html, 'rep without an account is pointed out')
m_ = re.search(r'S/N DMUS0003.*?</tr>', html, re.S)
check(m_ and 'No stock item' not in m_.group(0), 'loan of a stock item from step 1 is linked before anything is saved')
step(adm, bid, f, go='next')
step(adm, bid, tab(bid, 'Loaners', 'Completed'), go='next')

# ---- v1.31: owed cores, cores owed to vendors, returns to vendors ----
f = tab(bid, 'Customer_Owed', 'Customer owed cores')
counts, html = preview(adm, bid, f)
check(counts.get('new') == 1 and 'Customer owed cores' in html, f'owed cores preview {counts}')
step(adm, bid, f, go='next')
f = tab(bid, 'Customer_Owed', 'Cores owed to Vendor')
counts, html = preview(adm, bid, f)
check(counts.get('new') == 1, f'cores owed to vendors preview {counts}')
step(adm, bid, f, go='next')
f = tab(bid, 'ALL_PARTS', 'Sheet1')
counts, html = preview(adm, bid, f)
check(counts.get('new') == 1, f'returns to vendors preview {counts}')
step(adm, bid, f, go='next')
check(saved() == before, 'every step checked and still nothing saved')

# ---- Review & import ----
html = page(adm, f'/admin/import/{bid}/review')
check('Take snapshot and import' in html and 'Not every step is checked' not in html, 'review page ready')
check(q1('SELECT backup_file FROM import_batches WHERE id=?', bid)[0] is None, 'no snapshot until the import')
r, fl = run(adm, bid)
check(r.status_code == 302 and any(m.startswith('Imported:') for m in fl), f'imported {fl}')
b = q1('SELECT * FROM import_batches WHERE id=?', bid)
check(b['backup_file'] and b['backup_file'].startswith(f'before-import-{bid}-'), 'snapshot taken before the import')
r = adm.get(f'/admin/import/{bid}/backup')
check(r.status_code == 200 and r.data[:15] == b'SQLite format 3', 'snapshot downloads')
bk = Path(tempfile.mkdtemp()) / 'b.db'; bk.write_bytes(r.data)
bc = sqlite3.connect(bk)
check(bc.execute('SELECT COUNT(*) FROM users').fetchone()[0] == 0 and bc.execute('SELECT COUNT(*) FROM units WHERE import_key IS NOT NULL').fetchone()[0] == 0,
      'snapshot: data from before the import, no accounts')
bc.close()
u = lambda s: q1("SELECT * FROM units WHERE serial=?", s)
check(u('DMUS0001')['physical_location'] == 'B1' and u('DMUS0001')['status'] == 'Active' and u('DMUS0001')['cost'] == 2000 and u('DMUS0001')['dom'] == '2016-06', 'shelf row')
check(u('DMUS0002')['status'] == 'Sold archive' and not u('DMUS0002')['physical_location'], 'SOLD -> Sold archive')
check(u('DMUS0003')['status'] == 'On loan' and u('DMUS0003')['physical_location'] == 'Loan', 'LOANER -> On loan')
check(u('DMUS0004')['status'] == 'Pending review', 'PENDING -> Pending review')
check(u('DMUS0005')['physical_location'] == 'B1/R2' and 'not on the location list' in (u('DMUS0005')['review_flags'] or ''), 'unknown location kept and flagged')
check(u('DMUS0006')['condition'] == 'Refurbished (OEM)' and u('DMUS0006')['manufacturer'] == 'Philips', 'condition and manufacturer from the model')
check(u('82017010') and u('82017010')['manufacturer'] == 'Siemens/Acuson', 'number serial, Siemens from the model text')
check(u('DMUS0009')['physical_location'] == 'A2', 'mapped location value')
check(u('DMUS0010')['manufacturer'] == 'SonoSite' and u('DMUS0010')['cost'] == 3142.5, 'SonoSite model, cents kept')
check(re.match(r'CC-\d{6}-\d{3}', u('DMUS0001')['inventory_code'] or ''), 'imported stock gets CC codes')
check('Imported from' in page(sa, f"/unit/{u('DMUS0001')['id']}"), 'product history says where it came from')
check(adm.get(f'/admin/import/{bid}/step/{tab(bid, "Inventory_Ultrasound", "Location")["id"]}').status_code == 302, 'imported upload: steps are closed')
check(u('DE00000001') and 'PN:M8105A' in (u('DE00000001')['notes'] or ''), 'serial pulled out of PN/SN text')
check(u('DEFAKE0002') is not None, 'serial pulled out of a GS1 barcode')
check(u('DMOTH0005')['manufacturer'] == 'BD' and u('DMOTH0005')['dom'] == '2017', 'BD alias, DOM from the notes')
check(q1("SELECT category FROM products WHERE manufacturer='Stryker'") and q1("SELECT category FROM products WHERE manufacturer='Stryker'")[0] == 'OTH', 'missing models added as Patient monitoring / Other')
check(u('DMOTH0006')['product_id'] is not None, 'other stock linked to its new product')
cores = db.execute("SELECT * FROM core_items WHERE import_key LIKE 'cores_shelf|%' ORDER BY id").fetchall()
check(len(cores) == 3 and cores[0]['location'] == 'F3' and 'BAD' in cores[0]['notes'] and cores[0]['product_raw'] == 'C10-3V COMPACT', 'shelf cores: location, BAD note, clean model')
fake = q1("SELECT id FROM clients WHERE name='Fakeview Health Center'")
check(fake and not q1("SELECT 1 FROM clients WHERE name='Fakeview Helth Center'"), 'typo merged into one customer')
check('Check this customer' in (q1("SELECT notes FROM clients WHERE name='626'")['notes'] or ''), '626 created with a check note')
t = lambda s: q1('SELECT * FROM customer_repairs WHERE serial=?', s)
dv = q1("SELECT id FROM clients WHERE name='Demo Valley Imaging'")[0]
check(t('DMRP0001')['stage'] == 'At Partner' and t('DMRP0001')['partner'] == 'Gurus' and t('DMRP0001')['partner_po'] == '5941'
      and t('DMRP0001')['estimate_number'] == '2824' and t('DMRP0001')['client_id'] == dv, 'open repair At Partner with vendor, PO, estimate, customer')
check(t('DMRP0002')['client_id'] == dv and t('DMRP0002')['partner'] == 'Gurus', 'same customer and vendor in other capitals')
check(t('DMRP0003')['stage'] == 'Closed' and t('DMRP0003')['partner'] == 'Lenard', 'closed repair kept as history')
check(t('DMRP0004')['client_id'] == fake[0], 'typo row on the merged customer')
check(t('DMRP0005')['stage'] == 'Closed' and 'archived' in (q1("SELECT text FROM repair_log WHERE repair_id=? AND kind='stage' ORDER BY id DESC", t('DMRP0005')['id'])[0] or ''), 'stale open repair archived')
check('PO column: unrepairable' in (t('DMRP0006')['notes'] or ''), 'words in the PO column kept as a note')
check('Repair partner' in page(ship, f"/repairs/{t('DMRP0001')['id']}"), 'ticket shows the repair partner')
k = lambda s: q1('SELECT * FROM core_items WHERE serial=?', s)
check(k('DMCV0001')['stage'] == 'Archived' and k('DMCV0001')['vendor'] == 'Lenard' and k('DMCV0001')['vendor_rma'] == '850312612', 'closed vendor repair archived as history')
check(k('DMCV0002')['stage'] == 'At Vendor' and k('DMCV0002')['vendor'] == 'Gurus' and k('DMCV0002')['vendor_po'] == '4592', 'open: At Vendor')
check(k('DMRP0001') is None and 'outsource-repairs sheet' in ' '.join(x[0] for x in db.execute("SELECT text FROM repair_log WHERE repair_id=?", (t('DMRP0001')['id'],))),
      'same serial as an open customer repair: linked, no core')
check(k('DMCV0004')['stage'] == 'Archived', 'stale open vendor repair archived')
check(k('DMCV0005')['vendor'] == 'Avante West' and 'demo owner' in (k('DMCV0005')['notes'] or ''), 'vendor spelling, ownership note')
html = page(tech, f"/cores/{k('DMCV0002')['id']}")
check('At vendor' in html and 'name="vendor_po"' in html, 'core page: At vendor box')
tech.post(f"/cores/{k('DMCV0002')['id']}/vendor", data={'vendor': 'Gurus', 'vendor_po': '4592', 'vendor_rma': 'RMA-77'}, headers=H)
check(k('DMCV0002')['vendor_rma'] == 'RMA-77', 'tech records the vendor RMA')
tech.post(f"/cores/{k('DMCV0001')['id']}/update", data={'body': 'late'}, headers=H)
check(any("can't be changed" in m for m in flashes(tech)), 'archived core is closed')
L = lambda s: q1('SELECT * FROM loaners WHERE serial=?', s)
check(L('DMUS0003')['status'] == 'Open' and L('DMUS0003')['unit_id'] == u('DMUS0003')['id'] and L('DMUS0003')['rep'] == 'sales', 'open loan linked to the stock item, rep matched by name')
check(L('DMNOUNIT1')['unit_id'] is None and 'Estimate column: yes' in L('DMNOUNIT1')['notes'], 'loan with no stock item, "yes" estimate noted')
check(L('DMLN0003')['status'] == 'Archived', 'stale open loan archived')
check(L('DMUS0008')['status'] == 'Returned' and L('DMUS0008')['rep'] == 'Zed', 'returned loan; unknown rep kept as text')
check(L('DMLN0006') and L('DMLN0006')['status'] == 'Returned' and L('DMLN0006')['customer'] == 'Completed Clinic', 'Completed tab imported')
check(re.match(r'LN-\d{5}$', L('DMUS0003')['code']), 'loan codes LN-')
oc = q1("SELECT * FROM owed_cores WHERE rma='1c'")
check(oc and oc['status'] == 'Open' and oc['client_id'] == dv and oc['code'].startswith('OC-') and oc['model'] == 'x5-1c' and oc['po'] == 'PO-1',
      'owed core imported for the customer')
check(oc and oc['rem15_at'] and not oc['rem30_at'] and not oc['remfinal_at'], '15 day EM on the sheet counts as sent')
vo = q1("SELECT * FROM vendor_items WHERE kind='core' AND import_key IS NOT NULL")
check(vo and vo['code'].startswith('VO-') and vo['vendor'] == 'Fake Parts Co' and vo['po'] == '5606' and vo['status'] == 'Open', 'core owed to a vendor imported')
vr = q1("SELECT * FROM vendor_items WHERE kind='return' AND import_key IS NOT NULL")
check(vr and vr['code'].startswith('VR-') and vr['status'] == 'Credited' and vr['credit_memo'] == 'CR1' and vr['serial'] == 'DMRT0001', 'credited return imported')
check(q1('SELECT finished_at FROM import_batches WHERE id=?', bid)[0], 'upload marked imported')

# ---- Import log ----
html = page(adm, f'/admin/import/{bid}/log')
check('Import log' in html and 'pill new' in html and 'pill customer' in html, 'import log lists rows and customers')
check(f'/admin/import/{bid}' in page(adm, '/admin/import'), 'upload listed on the Import data page')
check('imported' in page(adm, f'/admin/import/{bid}') and 'download it' in page(adm, f'/admin/import/{bid}'), 'finished upload: summary and snapshot link')

# ---- Re-import: the app wins, differences logged ----
uid = u('DMUS0001')['id']
ship.post(f'/transfer/{uid}', data={'location': 'A3'}, headers=H)
r, bid2 = upload(adm)
f = tab(bid2, 'Inventory_Ultrasound', 'Location')
counts, html = preview(adm, bid2, f)
check(counts.get('exists') == 10 and not counts.get('new'), f're-import: every stock row already here {counts}')
check('Differs: location: app A3, sheet B1' in html, 'difference shown')
check('No changes in this tab' in html, 're-import: the tab is flagged as having no changes')
html = page(adm, f'/admin/import/{bid2}/customers')
check('Do you mean <b>' not in html and html.count('Matches CL-') == 7, 're-import: every customer name matches now (decisions remembered)')
n_clients = q1('SELECT COUNT(*) FROM clients')[0]
for part, sheet in (('Inventory_Ultrasound', 'Location'), ('Non_Ultrasound', 'Inventory'), ('Core_Locations', None), ('Outsourced_Customer', None),
                    ('CC_Medical_Outsource', None), ('Loaners', 'Loaners'), ('Loaners', 'Completed'),
                    ('Customer_Owed', 'Customer owed cores'), ('Customer_Owed', 'Cores owed to Vendor'), ('ALL_PARTS', None)):
    g_ = tab(bid2, part, sheet)
    if part in ('Outsourced_Customer', 'CC_Medical_Outsource', 'Loaners', 'Customer_Owed', 'ALL_PARTS'):
        counts, _ = preview(adm, bid2, g_)
        check(not counts.get('new') and not counts.get('archive'), f're-import {part} {sheet}: nothing new {counts}')
    step(adm, bid2, g_, go='save')
customers(adm, bid2)
r, fl = run(adm, bid2)
check(u('DMUS0001')['physical_location'] == 'A3', 'app value kept')
check('location: app A3' in page(adm, f'/admin/import/{bid2}/log?action=diff'), 'difference in the import log')
check(q1('SELECT COUNT(*) FROM clients')[0] == n_clients and q1("SELECT COUNT(*) FROM loaners WHERE import_key IS NOT NULL")[0] == 5, 'no duplicates after the second import')

# ---- Loaner pages: loan out, return, customer tab, stock item box, sidebar ----
active = q1("SELECT * FROM units WHERE status='Active' AND import_key IS NULL ORDER BY id LIMIT 1")
html = page(ship, f"/unit/{active['id']}")
check('Loan out</button>' in html, 'stock item: Loan out box')
check('Loan out</button>' not in page(tech, f"/unit/{active['id']}"), 'technicians: no Loan out')
cl = q1('SELECT client_code, name, id FROM clients WHERE name=?', 'Demo Valley Imaging')
check(tech.post(f"/unit/{active['id']}/loan-out", data={'customer': cl['client_code']}, headers=H).status_code == 403, 'tech cannot loan out')
r = ship.post(f"/unit/{active['id']}/loan-out", data={'customer': 'nobody at all'}, headers=H)
fl = flashes(ship)
check(any('Pick the customer' in m for m in fl) and not q1("SELECT 1 FROM loaners WHERE unit_id=? AND status='Open'", active['id']), f'customer from the list {r.status_code} {fl}')
r = ship.post(f"/unit/{active['id']}/loan-out", data={'customer': cl['client_code'], 'rep': 'sales', 'estimate': 'EST-9', 'due_date': '2027-01-15'}, headers=H)
loan = q1("SELECT * FROM loaners WHERE unit_id=? AND status='Open'", active['id'])
x = q1('SELECT * FROM units WHERE id=?', active['id'])
check(loan and x['status'] == 'On loan' and x['physical_location'] == 'Loan' and r.headers['Location'].endswith(f"/loaners/{loan['id']}"), 'loaned out: item On loan at Loan')
check(f'On loan to <b>{cl["name"]}</b>' in page(sales, f"/unit/{active['id']}"), 'stock item shows the open loan')
check(loan['code'] in page(sales, f"/clients/{cl['id']}") and 'Loaners (' in page(sales, f"/clients/{cl['id']}"), 'customer page Loaners tab')
html = page(sales, '/loaners')
check(loan['code'] in html and 'Days out' in html, 'loaners list')
n_open = q1("SELECT COUNT(*) FROM loaners WHERE status='Open'")[0]
check(re.search(r'<span>Loaners</span><span class="ccm-count"[^>]*>%d</span>' % n_open, page(sales, '/')), 'sidebar Loaners count = open loans')
ship.post(f"/loaners/{loan['id']}/return", data={'returned_date': '2026-12-01'}, headers=H)
check(any('shelf' in m for m in flashes(ship)) and q1('SELECT status FROM loaners WHERE id=?', loan['id'])[0] == 'Open', 'return needs a shelf')
ship.post(f"/loaners/{loan['id']}/return", data={'returned_date': '2026-12-01', 'location': 'b2', 'note': 'All good'}, headers=H)
x = q1('SELECT * FROM units WHERE id=?', active['id'])
check(q1('SELECT status FROM loaners WHERE id=?', loan['id'])[0] == 'Returned' and x['status'] == 'Active' and x['physical_location'] == 'B2', 'returned: item back on B2, Active')
check('Back from loan' in page(sa, f"/unit/{active['id']}"), 'product history: back from loan')
ship.post(f"/loaners/{loan['id']}/edit", data={'rep': 'sales2', 'estimate': 'EST-10', 'due_date': 'not a date'}, headers=H)
check(any('YYYY-MM-DD' in m for m in flashes(ship)), 'bad date refused')
ship.post(f"/loaners/{loan['id']}/edit", data={'rep': 'sales2', 'estimate': 'EST-10', 'due_date': '2027-01-20'}, headers=H)
check(q1('SELECT estimate, rep FROM loaners WHERE id=?', loan['id'])[0] == 'EST-10' and 'estimate #: EST-9 → EST-10' in page(sales, f"/loaners/{loan['id']}"), 'edit logged')
check(tech.post(f"/loaners/{loan['id']}/edit", data={'estimate': 'x'}, headers=H).status_code == 403, 'tech cannot edit loans')
for p in ('/loaners?show=returned', '/loaners?show=archived', '/loaners?show=all&q=DM', '/loaners/999999'):
    r = sales.get(p); check(r.status_code in (200, 404), f'{p} {r.status_code}')
print('FAILS:', len(fails))
