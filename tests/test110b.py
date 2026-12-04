"""v1.10 (part 2) tests: manufacturers are locked to the list. Usage: python test110b.py <app dir> <db>"""
import os, sys
appdir, dbfile = sys.argv[1:3]
os.environ.update(CCM_DB_PATH=dbfile, CCM_SECRET='x' * 32, CCM_SECURE_COOKIES='0', CCM_USERS_FILE=os.devnull)
sys.path.insert(0, appdir); os.chdir(appdir)
import app as A, auth, choices
import testkit as TK  # random test accounts and password for this run (testkit.py)
TK.install(A, auth)
c = TK.conn()
for u, r in [('sgascoine', 'SuperAdmin'), ('sales', 'Sales'), ('shipping', 'Shipping')]:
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
def flashes(cl):
    with cl.session_transaction() as s: return [m for _, m in s.pop('_flashes', [])]
adm, sales, ship = login('sgascoine'), login('sales'), login('shipping')
db = TK.conn()

# check_manufacturer: blank ok, listed/variant tidied, unchanged old kept, anything else refused
check(choices.check_manufacturer('') == ('', None), 'blank ok')
check(choices.check_manufacturer('cannon tosh') == ('Canon/Toshiba', None), 'variant tidied')
check(choices.check_manufacturer('Mindray')[1] is not None, 'unlisted refused')
check(choices.check_manufacturer('Mindray', 'Mindray') == ('Mindray', None), 'unchanged old value kept')
check(choices.check_manufacturer('Mindray', 'GE')[1] is not None, 'changed to unlisted refused')

# Receiving: one bad row stops the whole form (nothing saved)
r = ship.post('/inventory/new', data={'type[]': ['CC', 'CC'], 'product[]': ['M-OK', 'M-BAD'], 'manufacturer[]': ['GE', 'Mindray'],
                                      'serial[]': ['M111A', 'M111B'], 'location[]': ['A1', 'A2'], 'received_date[]': ['2026-11-13', '2026-11-13']}, headers=H)
check(r.status_code == 400 and 'Item 2' in r.get_data(as_text=True) and 'not one of the manufacturers' in r.get_data(as_text=True), f'receive refused {r.status_code}')
check(db.execute("SELECT COUNT(*) FROM units WHERE product_raw IN ('M-OK','M-BAD')").fetchone()[0] == 0, 'nothing saved')
r = ship.post('/inventory/new', data={'type[]': 'CC', 'product[]': 'M-BLANK', 'manufacturer[]': '', 'location[]': 'A1', 'received_date[]': '2026-11-13'}, headers=H)
check(r.status_code == 302, 'blank manufacturer still allowed')

# Repair tickets
cl = db.execute('SELECT client_code, name FROM clients LIMIT 1').fetchone()
r = sales.post('/repairs/new', data={'customer': f"{cl['client_code']} · {cl['name']}", 'received_date': '2026-11-13', 'model': 'M-RP',
                                 'serial': 'M111C', 'manufacturer': 'Esaote'}, headers=H)
check('not one of the manufacturers' in r.get_data(as_text=True), 'new ticket refused')
check(db.execute("SELECT COUNT(*) FROM customer_repairs WHERE model='M-RP'").fetchone()[0] == 0, 'ticket not created')
rid = db.execute("SELECT id FROM customer_repairs WHERE stage<>'Closed' LIMIT 1").fetchone()[0]
db.execute("UPDATE customer_repairs SET manufacturer='Mindray' WHERE id=?", (rid,)); db.commit()
sales.post(f'/repairs/{rid}/update', data={'manufacturer': 'Mindray', 'part_number': 'PN-111'}, headers=H)
t = db.execute('SELECT manufacturer, part_number FROM customer_repairs WHERE id=?', (rid,)).fetchone()
check(tuple(t) == ('Mindray', 'PN-111'), f'old make kept while saving other fields {tuple(t)}')
flashes(sales)
sales.post(f'/repairs/{rid}/update', data={'manufacturer': 'Hitachi'}, headers=H)
check(any('not one of the manufacturers' in m for m in flashes(sales)), 'ticket change refused')
check(db.execute('SELECT manufacturer FROM customer_repairs WHERE id=?', (rid,)).fetchone()[0] == 'Mindray', 'ticket unchanged')
sales.post(f'/repairs/{rid}/update', data={'manufacturer': 'philips'}, headers=H)
check(db.execute('SELECT manufacturer FROM customer_repairs WHERE id=?', (rid,)).fetchone()[0] == 'Philips', 'ticket fixed to listed make')

# Product catalog
r = adm.post('/products/request', data={'request_type': 'New Product', 'category': 'PRB', 'manufacturer': 'Mindray', 'model': 'ZZ-111'}, headers=H)
check(r.status_code == 400, 'product request refused')
r = adm.post('/products/request', data={'request_type': 'Part Number', 'category': 'PRB', 'manufacturer': '', 'part_number': 'PN-ONLY'}, headers=H)
check(r.status_code == 302, 'product request blank make ok')
p = db.execute('SELECT * FROM products WHERE id=1').fetchone()
form = {k: (p[k] if p[k] is not None else '') for k in ('category', 'manufacturer', 'model', 'display_name', 'short_description', 'technical_specs', 'description_source', 'spec_source', 'review_status')}
form['active'] = '1'
r = adm.post('/products/1/edit', data={**form, 'manufacturer': 'Mindray'}, headers=H)
check(r.status_code == 400, 'product edit refused')
r = adm.post('/products/1/edit', data={**form, 'manufacturer': 'acuson'}, headers=H)
check(r.status_code == 302 and db.execute('SELECT manufacturer FROM products WHERE id=1').fetchone()[0] == 'Siemens/Acuson', 'product edit tidy')

# The page script carries the locked message
body = adm.get('/inventory/new').get_data(as_text=True)
check('Pick a manufacturer from the list' in body and 'can still be saved' not in body, 'page script message')
print('FAILS:', len(fails))
