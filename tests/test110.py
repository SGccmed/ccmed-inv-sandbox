"""v1.10 tests: location and manufacturer pick lists. Usage: python test110.py <app dir> <db>"""
import os, sys, re
appdir, dbfile = sys.argv[1:3]
os.environ.update(CCM_DB_PATH=dbfile, CCM_SECRET='x' * 32, CCM_SECURE_COOKIES='0', CCM_USERS_FILE=os.devnull)
sys.path.insert(0, appdir); os.chdir(appdir)
import app as A, auth, choices
import testkit as TK  # random test accounts and password for this run (testkit.py)
TK.install(A, auth)
c = TK.conn()
for u, r, n in [('sgascoine', 'SuperAdmin', 'Sebastian'), ('sales', 'Sales', 'Sam Sales'), ('shipping', 'Shipping', 'Pat Ship'),
                ('repair', 'Technician', 'Riley Repair')]:
    try: auth.create_user(c, u, TK.PASSWORD, n, roles=r)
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
adm, sales, ship, tech = (login(u) for u in ('sgascoine', 'sales', 'shipping', 'repair'))
db = TK.conn()

# ---- The lists ----
want = ['A1', 'A2', 'A3', 'A4', 'B1', 'B2', 'B3', 'B4', 'C1', 'C2', 'C3', 'C4', 'T1', 'UG', '2D', 'Loan', 'Rental', 'Repair', 'ACER', 'LEN', 'INT', 'PBO',
        'F3', 'F4', 'F5']   # v1.27: core shelves F3-F5
check(choices.LOCATIONS == want, f'locations {choices.LOCATIONS}')
check('Loan' not in choices.PLACES and 'Rental' not in choices.PLACES and len(choices.PLACES) == 23, 'places')
check(choices.MANUFACTURERS == ['GE', 'Philips', 'Canon/Toshiba', 'SonoSite', 'BK', 'Siemens/Acuson', 'Samsung', 'Stryker', 'Olympus', 'Ventec', 'BD'], 'manufacturers')   # v1.27
for typed, out in [('a1', 'A1'), (' c4 ', 'C4'), ('loan', 'Loan'), ('LOANER', 'Loan'), ('rental', 'Rental'), ('repair', 'Repair'),
                   ('2d', '2D'), ('pbo', 'PBO'), ('D1', None), ('B1/R2', None), ('R1', None), ('', None)]:
    check(choices.location(typed) == out, f'location({typed!r}) = {choices.location(typed)!r}')
for typed, out in [('ge', 'GE'), ('PHILIPS', 'Philips'), ('Cannon-Tosh', 'Canon/Toshiba'), ('toshiba', 'Canon/Toshiba'),
                   ('Fujifilm/SonoSite', 'SonoSite'), ('sonosite', 'SonoSite'), ('Siemens-Acu', 'Siemens/Acuson'), ('Siemens', 'Siemens/Acuson'),
                   ('acuson', 'Siemens/Acuson'), ('bk medical', 'BK'), ('Samsung Medison', 'Samsung'), ('Mindray', None), ('  Esaote  ', None), ('', None)]:
    check(choices.manufacturer(typed) == out, f'manufacturer({typed!r}) = {choices.manufacturer(typed)!r}')
check(A.classify('LOANER') == ('On loan', 'Loan') and A.classify('rental') == ('Rental', 'Rental') and A.classify('A1') == ('Active', 'A1'), 'classify known')
check(A.classify('D1')[0] == 'Active' and A.classify('BACK ROOM')[0] == 'Needs review' and A.classify('SOLD')[0] == 'Sold archive', 'classify legacy')

# ---- Pages carry the drop-downs ----
body = adm.get('/inventory/new').get_data(as_text=True)
check('<datalist id="dl-locations">' in body and '<option value="PBO">' in body and '<option value="Siemens/Acuson">' in body, 'datalists on receiving')
check('data-combo="dl-locations" data-strict' in body and 'name="manufacturer[]" value="" data-combo="dl-manufacturers" data-strict' in body, 'receiving fields (v1.14: app drop-downs)')
uid = db.execute("SELECT id FROM units WHERE status='Active' LIMIT 1").fetchone()[0]
body = adm.get(f'/unit/{uid}').get_data(as_text=True)
check('name="location" data-combo="dl-locations" data-strict' in body, 'transfer list for admin')
body = tech.get(f'/unit/{uid}').get_data(as_text=True)
check('name="location" data-combo="dl-places" data-strict' in body, 'transfer list for tech (no Loan/Rental)')
body = adm.get('/repairs/new').get_data(as_text=True)
check('data-combo="dl-places" data-strict' in body and 'data-combo="dl-manufacturers" data-strict' in body, 'new ticket fields')
rid = db.execute("SELECT id FROM customer_repairs WHERE stage<>'Closed' LIMIT 1").fetchone()[0]
body = adm.get(f'/repairs/{rid}').get_data(as_text=True)
check(re.search(r'name="location" value="[^"]*" data-combo="dl-places" data-strict data-current=', body) is not None, 'ticket details location')
check(re.search(r'name="manufacturer" value="[^"]*" data-combo="dl-manufacturers" data-strict data-current=', body) is not None, 'ticket details manufacturer')
body = adm.get('/products/1/edit').get_data(as_text=True)   # v1.13: the edit form has its own page
check('name="manufacturer" value=' in body and 'data-combo="dl-manufacturers" data-strict data-current=' in body, 'product edit manufacturer')
for p in ['/', '/inventory', '/cores', '/repairs', '/clients', '/products', '/search?q=GE&all=1']:
    r = adm.get(p); check(r.status_code == 200 and 'Traceback' not in r.get_data(as_text=True), f'{p} {r.status_code}')

# ---- Receiving ----
def receive(cl, **cols):
    base = {'type[]': 'CC', 'product[]': 'TEST-1', 'serial[]': 'T110-' + str(len(fails)) + cols.get('serial[]', ''), 'received_date[]': '2026-11-13'}
    base.update(cols)
    return cl.post('/inventory/new', data=base, headers=H)
r = receive(ship, **{'manufacturer[]': 'cannon-tosh', 'location[]': 'b2', 'product[]': 'RECV-OK'})
check(r.status_code == 302, f'receive ok {r.status_code} {r.get_data(as_text=True)[:200]}')
u = db.execute("SELECT * FROM units WHERE product_raw='RECV-OK'").fetchone()
check(u['manufacturer'] == 'Canon/Toshiba' and u['physical_location'] == 'B2' and u['status'] == 'Needs review', f'received unit {dict(u)}')   # v1.14: model not in catalog
receive(ship, **{'location[]': 'Rental', 'product[]': 'RECV-RENTAL'})
check(tuple(db.execute("SELECT status, physical_location FROM units WHERE product_raw='RECV-RENTAL'").fetchone()) == ('Rental', 'Rental'), 'rental receive status')
receive(ship, **{'location[]': 'loan', 'product[]': 'RECV-LOAN'})
check(db.execute("SELECT status FROM units WHERE product_raw='RECV-LOAN'").fetchone()[0] == 'On loan', 'loan receive status')
r = receive(ship, **{'location[]': 'Back room', 'product[]': 'RECV-BAD'})
check(r.status_code == 400 and 'not one of the locations' in r.get_data(as_text=True), 'bad location refused')
check(db.execute("SELECT COUNT(*) FROM units WHERE product_raw='RECV-BAD'").fetchone()[0] == 0, 'bad location not saved')
r = receive(ship, **{'type[]': 'CR', 'location[]': 'Loan', 'product[]': 'CORE-LOAN'})
check(r.status_code == 400 and 'only for stock' in r.get_data(as_text=True), 'core on loan refused')
receive(ship, **{'type[]': 'CR', 'location[]': 'repair', 'product[]': 'CORE-OK', 'manufacturer[]': 'bk'})
core = db.execute("SELECT * FROM core_items WHERE product_raw='CORE-OK'").fetchone()
check(core and core['location'] == 'Repair' and core['manufacturer'] == 'BK', 'core receive tidy')
receive(ship, **{'location[]': '', 'product[]': 'RECV-NOLOC'})
check(db.execute("SELECT COUNT(*) FROM units WHERE product_raw='RECV-NOLOC'").fetchone()[0] == 1, 'blank location still allowed')
# RP row: client from the list, location from places
cl = db.execute('SELECT client_code, name FROM clients LIMIT 1').fetchone()
r = receive(ship, **{'type[]': 'RP', 'customer[]': f"{cl['client_code']} · {cl['name']}", 'location[]': 'rental', 'product[]': 'RP-BAD'})
check(r.status_code == 400, 'repair on rental refused')
receive(ship, **{'type[]': 'RP', 'customer[]': f"{cl['client_code']} · {cl['name']}", 'location[]': 'ug', 'manufacturer[]': 'siemens', 'product[]': 'RP-OK'})
t = db.execute("SELECT * FROM customer_repairs WHERE model='RP-OK'").fetchone()
check(t and t['location'] == 'UG' and t['manufacturer'] == 'Siemens/Acuson', 'repair receive tidy')

# ---- Transfers ----
adm.post(f'/transfer/{uid}', data={'location': 'pbo', 'note': 'x'}, headers=H)
check(tuple(db.execute('SELECT physical_location, status FROM units WHERE id=?', (uid,)).fetchone()) == ('PBO', 'Active'), 'transfer to PBO')
adm.post(f'/transfer/{uid}', data={'location': 'Shelf 9'}, headers=H)
check(any('Pick a location' in m for m in flashes(adm)), 'transfer bad location refused')
check(db.execute('SELECT physical_location FROM units WHERE id=?', (uid,)).fetchone()[0] == 'PBO', 'bad transfer not saved')
ship.post(f'/transfer/{uid}', data={'location': 'Loan'}, headers=H)
check(tuple(db.execute('SELECT physical_location, status FROM units WHERE id=?', (uid,)).fetchone()) == ('Loan', 'On loan'), 'transfer to Loan sets On loan')
check(any('status now On loan' in m for m in flashes(ship)), 'status change flash')
ship.post(f'/transfer/{uid}', data={'location': 'A3'}, headers=H)
check(tuple(db.execute('SELECT physical_location, status FROM units WHERE id=?', (uid,)).fetchone()) == ('A3', 'Active'), 'back to shelf = Active')
tech.post(f'/transfer/{uid}', data={'location': 'Rental'}, headers=H)
check(db.execute('SELECT status FROM units WHERE id=?', (uid,)).fetchone()[0] == 'Active', 'tech cannot move to Rental')
check(any('Shipping or Sales' in m for m in flashes(tech)), 'tech rental message')
tech.post(f'/transfer/{uid}', data={'location': 't1'}, headers=H)
check(db.execute('SELECT physical_location FROM units WHERE id=?', (uid,)).fetchone()[0] == 'T1', 'tech shelf move')

# ---- Repair tickets ----
r = sales.post('/repairs/new', data={'customer': f"{cl['client_code']} · {cl['name']}", 'received_date': '2026-11-13', 'model': 'NT-1',
                                     'serial': 'NT110', 'manufacturer': 'philips', 'location': 'Shelf'}, headers=H)
check(r.status_code == 400 and 'location from the list' in r.get_data(as_text=True), 'new ticket bad location')
sales.post('/repairs/new', data={'customer': f"{cl['client_code']} · {cl['name']}", 'received_date': '2026-11-13', 'model': 'NT-2',
                                 'serial': 'NT111', 'manufacturer': 'philips', 'location': 'int'}, headers=H)
t = db.execute("SELECT * FROM customer_repairs WHERE model='NT-2'").fetchone()
check(t and t['location'] == 'INT' and t['manufacturer'] == 'Philips', 'new ticket tidy')
# old location kept when not changed; bad new one refused; good one tidied
db.execute("UPDATE customer_repairs SET location='R1', manufacturer='Fujifilm/SonoSite' WHERE id=?", (t['id'],)); db.commit()
sales.post(f"/repairs/{t['id']}/update", data={'location': 'R1', 'manufacturer': 'Fujifilm/SonoSite', 'model': 'NT-2b'}, headers=H)
t2 = db.execute('SELECT * FROM customer_repairs WHERE id=?', (t['id'],)).fetchone()
check(t2['location'] == 'R1' and t2['manufacturer'] == 'Fujifilm/SonoSite' and t2['model'] == 'NT-2b', f'unchanged old values kept {dict(t2)}')
flashes(sales)
sales.post(f"/repairs/{t['id']}/update", data={'location': 'Somewhere'}, headers=H)
check(any('location from the list' in m for m in flashes(sales)), 'ticket bad location refused')
sales.post(f"/repairs/{t['id']}/update", data={'location': 'Loan'}, headers=H)
check(db.execute('SELECT location FROM customer_repairs WHERE id=?', (t['id'],)).fetchone()[0] == 'R1', 'ticket Loan refused')
flashes(sales)
sales.post(f"/repairs/{t['id']}/update", data={'location': 'repair', 'manufacturer': 'acuson'}, headers=H)
t3 = db.execute('SELECT * FROM customer_repairs WHERE id=?', (t['id'],)).fetchone()
check(t3['location'] == 'Repair' and t3['manufacturer'] == 'Siemens/Acuson', f'ticket tidy on change {dict(t3)}')

# ---- Product catalog ----
adm.post('/products/request', data={'request_type': 'New Product', 'category': 'PRB', 'manufacturer': 'cannon', 'model': 'ZZ-110'}, headers=H)
check(db.execute("SELECT manufacturer FROM product_requests WHERE model='ZZ-110'").fetchone()[0] == 'Canon/Toshiba', 'product request tidy')
print('FAILS:', len(fails))
