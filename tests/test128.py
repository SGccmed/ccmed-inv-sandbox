"""v1.28 tests: Import data redesign.

One start page for Excel sheets or a database file (restore moved here; safety snapshot ticked, skipping needs the
second confirmation for both), the guided Excel import (overview, a step per tab with ✓ / ⚑ / ⚑ levels, fields matched
to a sample, a "looks right" tick before Next, All issues, Review & import), nothing saved before the last step, the
single import being all or nothing, rows left out by choice, no snapshot when it was skipped, restores listed with the
uploads, permissions, and the sticky table headers in a box with no padding (the floating-header fix).
Uses make_fake_sheets.py (beside this file). Usage: python test128.py <app dir> <db>"""
import io, os, re, sqlite3, sys, tempfile
from collections import Counter
from pathlib import Path
HERE = Path(__file__).resolve().parent
appdir, dbfile = sys.argv[1:3]
os.environ.update(CCM_DB_PATH=dbfile, CCM_SECRET='x' * 32, CCM_SECURE_COOKIES='0', CCM_USERS_FILE=os.devnull)
sys.path.insert(0, appdir); os.chdir(appdir)
import app as A, auth
import importer as IM, loaners as LN
import testkit as TK  # random test accounts and password for this run (testkit.py)
TK.install(A, auth)
sys.path.insert(0, str(HERE))
import make_fake_sheets
c = TK.conn()
for u, r, name in [('sgascoine', 'SuperAdmin', 'Owner'), ('admin', 'Admin', 'Ada Admin'), ('sales', 'Sales', 'Dana Sales'),
                   ('shipping', 'Shipping', 'Sam Ship'), ('repair', 'Technician', 'Riley Repair')]:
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
adm, sa, sales, tech = login('admin'), login('sgascoine'), login('sales'), login('repair')
page = lambda cl, p: cl.get(p).get_data(as_text=True)
work = Path(tempfile.mkdtemp())
names = make_fake_sheets.build(work)
counts_now = lambda: (q1('SELECT COUNT(*) FROM units')[0], q1('SELECT COUNT(*) FROM clients')[0], q1('SELECT COUNT(*) FROM core_items')[0],
                      q1('SELECT COUNT(*) FROM loaners')[0], q1('SELECT COUNT(*) FROM customer_repairs')[0])

def upload(cl, **extra):
    data = {'files': [(io.BytesIO((work / n).read_bytes()), n) for n in names]}
    data.update(extra)
    r = cl.post('/admin/import', data=data, headers=H, content_type='multipart/form-data')
    m = re.search(r'/admin/import/(\d+)$', r.headers.get('Location', ''))
    return r, int(m.group(1)) if m else None

def defaults(html):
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

def walk(cl, bid):
    """Go through every step with the defaults, ticking "looks right"; returns the step URLs."""
    html = page(cl, f'/admin/import/{bid}')
    url = re.search(r'class="btn" href="([^"]+)">(?:Start|Continue)', html).group(1)
    seen = []
    while '/review' not in url:
        seen.append(url)
        html = page(cl, url)
        data = defaults(html); data.update(go='next', confirmed='yes')
        r = cl.post(url, data=data, headers=H)
        url = r.headers['Location']
    return seen

# ---- Start page: Excel or database file, snapshot ticked, 5-second confirmation ----
html = page(adm, '/admin/import')
check('Excel sheets (.xlsx)' in html and 'Database file (.db)' in html, 'start page offers Excel sheets and a database file')
check('name="safety" value="yes" checked' in html and 'Yes, skip it (5)' in html and 'id="skipyes" disabled' in html and 'setInterval' in html,
      'safety snapshot ticked; skipping unlocks after 5 seconds')
check('action="/admin/import"' in html and "form.action = db ? '/admin/restore' : '/admin/import'" in html, 'one form: Excel → /admin/import, database → /admin/restore')
check('action="/admin/restore"' in page(adm, '/admin/import?source=db') and 'I understand this replaces all current data' in page(adm, '/admin/import?source=db'),
      'Database file: posts to the restore, with its confirmation')
check(sa.get('/admin/restore').headers.get('Location', '').endswith('/admin/import?source=db'), 'old Restore page opens Import data')
check('href="/admin/import?source=db"' in page(adm, '/products/admin') and 'href="/admin/restore"' not in page(adm, '/products/admin'), 'Admin Mode links to Import data for restores')
for who, cl in (('sales', sales), ('tech', tech)):
    check(cl.get('/admin/import').status_code == 403 and cl.get('/admin/import?source=db').status_code == 403, f'{who}: no Import data')

# ---- Skipping the snapshot needs the confirmation (Excel too) ----
before = counts_now()
n_batches = q1('SELECT COUNT(*) FROM import_batches')[0]
r, bid = upload(adm)
check(bid is None and q1('SELECT COUNT(*) FROM import_batches')[0] == n_batches, 'Excel without the snapshot and without the confirmation: refused')
check(any('Confirm skipping the safety snapshot' in m for m in flashes(adm)), 'refusal explains')
r, nosnap = upload(adm, skip_confirm='yes')
check(nosnap and q1('SELECT safety FROM import_batches WHERE id=?', nosnap)[0] == 0, 'confirmed skip: upload marked "no snapshot"')
r, bid = upload(adm, safety='yes')
check(bid and q1('SELECT safety FROM import_batches WHERE id=?', bid)[0] == 1, 'with the snapshot: upload marked')

# ---- Overview: tiles, issues, steps ----
html = page(adm, f'/admin/import/{bid}')
check('Ready to import' in html and 'Problems' in html and 'Tabs with no changes' in html, 'overview tiles')
check('Issues to look at' in html and 'Open all issues' in html, 'overview issues')
check(html.count('class="stepper"') == 1 and 'Review &amp; import' in html and '/customers' in html, 'stepper with the steps, Customers and Review')
check('Left out' in html and 'Totals or a count' in html, 'tabs left out are listed with the reason')

# ---- A step: levels, fields matched to a sample, rows in a box without padding ----
f = q1("SELECT * FROM import_files WHERE batch_id=? AND kind='stock_us'", bid)
html = page(adm, f'/admin/import/{bid}/step/{f["id"]}')
check(all(x in html for x in ('class="lv ok"', 'class="lv ck"', 'Issues in this tab', 'Fields and a sample of the data', 'Every row')), 'step page sections and levels')
check('name="map_1"' in html and re.search(r'name="map_1".*?value="model" selected', html, re.S), 'each sheet column has its field (MODULE → Model)')
check(re.search(r'class="maprow".*?</tr>\s*<tr>\s*<td>.*?DMUS0001', html, re.S), 'sample rows under the fields')
check('id="confirmed"' in html and 'The fields and samples look right' in html, '"looks right" tick')
check('class="rowsbox"' in html and 'panel tablewrap' not in html, 'rows scroll in a box without padding (no padded .panel.tablewrap)')
css = open(Path(appdir) / 'imports.html').read()
rb = re.search(r'\.rowsbox \{(.*?)\}', css, re.S).group(1)
check('padding' not in rb and 'overflow: auto' in rb and re.search(r'\.rowsbox th,\s*\.xscroll th \{[^}]*position: sticky;[^}]*top: 0', css), 'sticky header CSS: top 0, no padding on the scroll box')
check('panel tablewrap' not in open(Path(appdir) / 'loaners.html').read(), 'loaners list: same fix')
r = adm.post(f'/admin/import/{bid}/step/{f["id"]}', data={**defaults(html), 'go': 'save', 'map_2': 'model'}, headers=H)
check(any('same field' in m for m in flashes(adm)), 'two columns to one field: refused')
check(adm.get(f'/admin/import/{bid}/file/{f["id"]}/columns').headers['Location'].endswith(f'/step/{f["id"]}'), 'v1.27 links open the step')

# ---- Leave a row out (from All issues) ----
loans = q1("SELECT * FROM import_files WHERE batch_id=? AND kind='loaners' AND TRIM(sheet)='Loaners'", bid)
html = page(adm, f'/admin/import/{bid}/issues')
check('No customer' in html and 'class="lv pr"' in html, 'All issues lists the problems')
check('Do you mean' in html and 'name="pick_' in html, 'All issues has the customer questions')
key = next(k for k in re.findall(r'name="row\|%d\|([^"]+)"' % loans['id'], html) if 'dmln0003' in k.lower())
r = adm.post(f'/admin/import/{bid}/issues', data={f'row|{loans["id"]}|{key}': '1', f'out|{loans["id"]}|{key}': 'out'}, headers=H)
html = page(adm, f'/admin/import/{bid}/step/{loans["id"]}')
check('Left out (your choice)' in html and re.search(r'<option value="out" selected>', html), 'left-out row shows as your choice')
html = page(adm, f'/admin/import/{bid}/issues?sev=pr')
check('class="lv pr"' in html.split('class="rowsbox"')[1] and 'class="lv ck"' not in html.split('class="rowsbox"')[1], 'filter: problems only')

# ---- Not every step checked: no import ----
html = page(adm, f'/admin/import/{bid}/review')
check('Not every step is checked' in html and re.search(r'<button class="btn" disabled', html), 'review: button off until every step is checked')
r = adm.post(f'/admin/import/{bid}/run', headers=H)
check(any('Go through every step' in m for m in flashes(adm)) and counts_now() == before, 'run refused, nothing saved')

walk(adm, bid)
check(counts_now() == before, 'every step checked: still nothing saved')
html = page(adm, f'/admin/import/{bid}/review')
check('Take snapshot and import' in html and 'Not every step is checked' not in html, 'review ready')

# ---- All or nothing: a failure part-way saves nothing ----
real = LN.create_loan
def broken(*a, **k):
    raise RuntimeError('test: loan step fails')
LN.create_loan = broken
import contextlib
with contextlib.redirect_stderr(io.StringIO()):          # the error page logs this expected failure; keep the output clean
    r = adm.post(f'/admin/import/{bid}/run', headers=H)
LN.create_loan = real
check(r.status_code == 302 and '/error' in r.headers.get('Location', ''), f'failure goes to the error page ({r.status_code})')
check(counts_now() == before and not q1('SELECT finished_at FROM import_batches WHERE id=?', bid)[0], 'failure part-way: nothing saved, upload not marked imported')
r = adm.post(f'/admin/import/{bid}/run', headers=H)
fl = flashes(adm)
check(any(m.startswith('Imported:') for m in fl), f'second try imports {fl}')
check(q1('SELECT backup_file FROM import_batches WHERE id=?', bid)[0], 'snapshot taken')
check(q1('SELECT COUNT(*) FROM loaners WHERE serial=?', 'DMLN0003')[0] == 0 and q1('SELECT COUNT(*) FROM loaners WHERE serial=?', 'DMUS0003')[0] == 1, 'row left out by choice is not imported; the rest is')
r = adm.post(f'/admin/import/{bid}/run', headers=H)
check(any('already imported' in m for m in flashes(adm)), 'an upload imports once')
check(adm.get(f'/admin/import/{bid}/review').status_code == 302 and adm.get(f'/admin/import/{bid}/issues').status_code == 302, 'imported: steps closed')

# ---- The upload without a snapshot ----
check(nosnap and q1('SELECT finished_at FROM import_batches WHERE id=?', nosnap)[0] is None, 'other upload untouched')
db.execute("UPDATE import_files SET kind='skip', state='skipped' WHERE batch_id=? AND kind NOT IN ('stock_us', 'skip')", (nosnap,)); db.commit()
walk(adm, nosnap)
html = page(adm, f'/admin/import/{nosnap}/review')
check('Import without a snapshot' in html and 'Safety snapshot: skipped' in html, 'review says no snapshot')
adm.post(f'/admin/import/{nosnap}/run', headers=H)
check(q1('SELECT finished_at FROM import_batches WHERE id=?', nosnap)[0] and q1('SELECT backup_file FROM import_batches WHERE id=?', nosnap)[0] is None,
      'imported without taking a snapshot')
check('No changes in this tab' not in page(adm, '/admin/import') , 'start page fine after imports')

# ---- Restores are listed with the uploads ----
tmp = Path(tempfile.mkdtemp()) / 'copy.db'
src = sqlite3.connect(dbfile); dst = sqlite3.connect(tmp); src.backup(dst); dst.execute('DELETE FROM users'); dst.commit(); dst.close(); src.close()
r = sa.post('/admin/restore', data={'file': (io.BytesIO(tmp.read_bytes()), 'copy.db'), 'confirm': 'yes', 'skip_confirm': 'yes'}, headers=H,
            content_type='multipart/form-data')
check(r.status_code == 302, f'restore without the snapshot ({r.status_code})')
html = page(sa, '/admin/import')
check('Database restore' in html and 'copy.db' in html, 'restore listed under Recent imports and restores')
check('Excel upload #' in html, 'uploads listed too (they came back with the restored file)')

# ---- Permissions on the new pages ----
b2 = q1('SELECT MAX(id) FROM import_batches')[0]
for p in (f'/admin/import/{b2}', f'/admin/import/{b2}/issues', f'/admin/import/{b2}/review', f'/admin/import/{b2}/customers'):
    check(sales.get(p).status_code == 403, f'sales {p} 403')
check(sales.post(f'/admin/import/{b2}/run', headers=H).status_code == 403, 'sales cannot run an import')
print('FAILS:', len(fails))
