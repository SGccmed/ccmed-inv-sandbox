"""v1.19 tests: Shipping can close Shipped repair tickets; + New Inventory is in the Inventory sidebar group.
Usage: python test119.py <app dir> <db>"""
import os, re, sys
appdir, dbfile = sys.argv[1:3]
os.environ.update(CCM_DB_PATH=dbfile, CCM_SECRET='x' * 32, CCM_SECURE_COOKIES='0', CCM_USERS_FILE=os.devnull)
sys.path.insert(0, appdir); os.chdir(appdir)
import app as A, auth
import testkit as TK  # random test accounts and password for this run (testkit.py)
TK.install(A, auth)
c = TK.conn()
for u, r in [('sgascoine', 'SuperAdmin'), ('sales', 'Sales'), ('shipping', 'Shipping'), ('repair', 'Technician')]:
    try: auth.create_user(c, u, TK.PASSWORD, u.title(), roles=r)
    except ValueError: pass
c.commit(); c.close()
TK.remap()
H = {'Origin': 'http://localhost'}
fails = []
def check(cond, msg):
    if not cond: fails.append(msg); print('FAIL', msg)
def login(u):
    cl = A.app.test_client(); cl.post('/login', data={'username': u, 'password': TK.PASSWORD}, headers=H); return cl
sa, sales, ship, tech = (login(u) for u in ('sgascoine', 'sales', 'shipping', 'repair'))
db = TK.conn()
page = lambda cl, p: cl.get(p).get_data(as_text=True)
stage = lambda rid: db.execute('SELECT stage FROM customer_repairs WHERE id=?', (rid,)).fetchone()[0]
group = lambda html, sec: re.search(r'data-sec="%s".*?</div>\s*</div>' % sec, html, re.S).group(0)

# ---- Shipping closes a Shipped ticket ----
rid = db.execute("SELECT id FROM customer_repairs WHERE stage='Ready to Ship' LIMIT 1").fetchone()[0]
ship.post(f'/repairs/{rid}/note', data={'status': 'Shipped', 'carrier': 'UPS', 'tracking_number': '1Z119', 'work_date': '2026-11-20'}, headers=H)
check(stage(rid) == 'Shipped', 'shipped')
html = page(ship, f'/repairs/{rid}')
check('<option value="Closed">→ Closed' in html and 'Admin: any stage' not in html, 'Shipping sees → Closed (and no admin group)')
check('Shipping or Admin: close the ticket' in html, 'guide text mentions Shipping')
check('<b>Not closed</b>' in page(ship, '/shipping'), 'Recently shipped marks it Not closed')
for who in (sales, tech):
    who.post(f'/repairs/{rid}/note', data={'status': 'Closed', 'work_date': '2026-11-20'}, headers=H)
    check(stage(rid) == 'Shipped', 'sales / tech still cannot close')
ship.post(f'/repairs/{rid}/note', data={'status': 'Closed', 'resolution': 'Repaired', 'note': 'Delivered', 'work_date': '2026-11-20'}, headers=H)
t = db.execute('SELECT stage, resolution, completed_at FROM customer_repairs WHERE id=?', (rid,)).fetchone()
check(t['stage'] == 'Closed' and t['resolution'] == 'Repaired' and t['completed_at'], f'Shipping closed it {tuple(t)}')
check('<b>Not closed</b>' not in page(ship, '/shipping').split(f'/repairs/{rid}"')[1].split('</tr>')[0], 'Recently shipped now says Closed')
# Shipping can't reopen or close other stages
html = page(ship, f'/repairs/{rid}')
check('→ ' not in html.split('name="status"')[1].split('</select>')[0], 'no moves on a closed ticket for Shipping')
other = db.execute("SELECT id FROM customer_repairs WHERE stage='In Evaluation' LIMIT 1").fetchone()[0]
ship.post(f'/repairs/{other}/note', data={'status': 'Closed', 'work_date': '2026-11-20'}, headers=H)
check(stage(other) == 'In Evaluation', 'Shipping cannot close tickets at other stages')
# Admin adds the invoice number after closing
sa.post(f'/repairs/{rid}/update', data={'invoice_number': 'INV-119'}, headers=H)
check(db.execute('SELECT invoice_number FROM customer_repairs WHERE id=?', (rid,)).fetchone()[0] == 'INV-119', 'invoice # after closing')

# ---- + New Inventory in the Inventory group ----
for cl in (sa, ship):
    html = page(cl, '/inventory')
    inv = group(html, 'inventory')
    check('href="/inventory/new"' in inv and inv.index('/inventory/new') < inv.index('href="/inventory"'), '+ New Inventory first in Inventory')
    check('/inventory/new' not in group(html, 'shipping'), 'not in Shipping')
    html = page(cl, '/inventory/new')
    check('ccm-sec here" data-sec="inventory"' in html and 'ccm-sec here" data-sec="shipping"' not in html, 'receiving page highlights Inventory')
for cl in (sales, tech):
    check('/inventory/new' not in page(cl, '/inventory'), 'no + New Inventory without receive')
check('data-sec="shipping"' in page(sales, '/inventory') and 'data-sec="shipping"' not in page(tech, '/inventory'), 'Shipping group per role unchanged')
print('FAILS:', len(fails))
