"""v1.14 tests: app-drawn drop-downs, live customer list, product suggestions / direct linking,
unknown model -> Needs review (cleared when the product is added), forms keep what was typed on errors.
Usage: python test114.py <app dir> <db>"""
import os, re, sys
appdir, dbfile = sys.argv[1:3]
os.environ.update(CCM_DB_PATH=dbfile, CCM_SECRET='x' * 32, CCM_SECURE_COOKIES='0', CCM_USERS_FILE=os.devnull)
sys.path.insert(0, appdir); os.chdir(appdir)
import app as A, auth, product_database as P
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
def flashes(cl):
    with cl.session_transaction() as s: return [m for _, m in s.pop('_flashes', [])]
adm, sales, ship, tech = (login(u) for u in ('sgascoine', 'sales', 'shipping', 'repair'))
db = TK.conn()

# ---- A customer to look for (made the normal way, owned by the 'sales' rep) ----
r = adm.post('/clients/new', data={'name': 'Just A Demo Hospital', 'account_type': 'Hospital', 'status': 'Active', 'account_owner': 'sales'}, headers=H)
cust = db.execute("SELECT * FROM clients WHERE name='Just A Demo Hospital'").fetchone()
check(cust is not None, 'customer created')
label = f"{cust['client_code']} · {cust['name']}"

# ---- Pages use the app's drop-downs, no browser datalist for customers ----
uid = db.execute("SELECT id FROM units WHERE status='Active' LIMIT 1").fetchone()[0]
rid = db.execute("SELECT id FROM customer_repairs WHERE stage<>'Closed' LIMIT 1").fetchone()[0]
pid1 = db.execute("SELECT id FROM products WHERE active=1 LIMIT 1").fetchone()[0]
for p in ['/inventory/new', '/repairs/new', f'/repairs/{rid}', f'/products/{pid1}', f'/unit/{uid}', f'/products/{pid1}/edit']:
    body = adm.get(p).get_data(as_text=True)
    check(not re.search(r'<input[^>]* list="', body), f'{p}: no browser list= left')
    check('id="client-list"' not in body, f'{p}: no customer datalist')
    check('function setupCombos' in body and 'data-combo=' in body, f'{p}: drop-down script and fields')
for p in ['/inventory/new', '/repairs/new', f'/products/{pid1}']:
    check('data-combo="customers" data-strict' in adm.get(p).get_data(as_text=True), f'{p}: customer box is strict')
body = adm.get('/inventory/new').get_data(as_text=True)
check('No customer by that name' in body and '+ Add new customer' in body and 'Not in the Product Database' in body, 'page script messages')
check('data-add-customer="1"' in body, 'admin sees Add new customer link')
check('data-add-customer=""' in tech.get('/repairs/new').get_data(as_text=True), 'tech: no Add new customer link (no customer editing)')
check(re.search(r'<option value="[^"]+" data-id="\d+" data-name="[^"]+" data-mfr="[^"]*" data-type="(System|Probe|Part / accessory)">', body), 'product suggestions carry name/manufacturer/type')
check('name="product_id[]"' in body and 'data-catalog-note' in body, 'receiving model box links products')
check('data-combo="dl-products"' in adm.get('/repairs/new').get_data(as_text=True), 'repair ticket model suggestions')
check(re.search(r'name="customer" value="[^"]*" required data-combo="customers" data-strict data-current=', adm.get(f'/repairs/{rid}').get_data(as_text=True)), 'ticket customer keeps old value')

# ---- Live customer list ----
def api(cl, q):
    r = cl.get('/api/customers', query_string={'q': q}); return r.status_code, (r.get_json() or {}).get('results', [])
for q in ['just a demo', 'JUSTADEMO', '  just  a demo hosp ', label, cust['client_code'].lower()]:
    st, res = api(sales, q)
    check(st == 200 and [x['label'] for x in res] == [label], f'lookup {q!r} -> {[x["label"] for x in res]}')
st, res = api(tech, 'just a demo')
check(res and res[0]['rep'] == 'Sales' and res[0]['code'] == cust['client_code'] and res[0]['name'] == cust['name'], f'rows show name, rep, code {res[:1]}')
st, res = api(sales, 'zzz-nobody')
check(st == 200 and res == [], 'no match -> empty')
st, res = api(sales, '')
check(len(res) == min(50, db.execute("SELECT COUNT(*) FROM clients WHERE status<>'Inactive'").fetchone()[0]), 'blank lists everyone (up to 50)')
adm.post('/clients/new', data={'name': 'Brand New Clinic 114', 'account_type': 'Clinic', 'status': 'Active'}, headers=H)
check([x['name'] for x in api(sales, 'brand new clinic')[1]] == ['Brand New Clinic 114'], 'new customer shows up straight away')
db.execute("UPDATE clients SET status='Inactive' WHERE name='Brand New Clinic 114'"); db.commit()
check(api(sales, 'brand new clinic')[1] == [], 'inactive customers left out')
anon = A.app.test_client()
check(anon.get('/api/customers?q=a').status_code in (302, 401), 'login required')

# ---- New Inventory keeps the form on a problem ----
n0 = db.execute('SELECT COUNT(*) FROM units').fetchone()[0]
form = {'type[]': ['CC', 'RP'], 'manufacturer[]': ['GE', 'Philips'], 'product[]': ['C1-6-D', 'X7-2T'], 'serial[]': ['K114A', 'K114B'],
        'location[]': ['B3', 'Repair'], 'cost[]': ['125', ''], 'condition[]': ['Used', ''], 'notes[]': ['first note', 'second note'],
        'customer[]': ['', 'nobody here'], 'rma[]': ['', ''], 'technician[]': ['', 'repair'], 'received_date[]': ['2026-11-12', '2026-11-12'],
        'product_id[]': ['', '']}
r = ship.post('/inventory/new', data=form, headers=H)
body = r.get_data(as_text=True)
check(r.status_code == 400 and '<form method="post" id="entryform"' in body, f'error comes back as the form, not a bare page ({r.status_code})')
check('Item 2' in body and 'no customer called' in body and 'Nothing was saved yet' in body, 'error message names the item')
for v in ['K114A', 'K114B', 'first note', 'second note', 'value="nobody here"', 'value="125"', 'value="2026-11-12"', 'value="X7-2T"']:
    check(v in body, f'kept {v}')
check(len(re.findall(r'<div class="row[ "]', body)) == 2 and 'row row-error' in body, 'both rows back, problem row outlined')
check(re.search(r'<option value="RP" selected>', body) and re.search(r'<option selected>Used</option>', body), 'type and condition kept')
check(re.search(r'<option value="repair" selected>', body), 'technician kept')
check(db.execute('SELECT COUNT(*) FROM units').fetchone()[0] == n0, 'nothing saved')
form['customer[]'] = ['', 'just a demo']        # partial text: the page fills it in; the server still wants an exact one
check(ship.post('/inventory/new', data=form, headers=H).status_code == 400, 'partial name refused by the server')
form['customer[]'] = ['', 'just a demo hospital']
r = ship.post('/inventory/new', data=form, headers=H)
check(r.status_code == 302, f'exact name (any case) accepted {r.status_code}')
t = db.execute("SELECT client_id FROM customer_repairs WHERE serial='K114B'").fetchone()
check(t and t[0] == cust['id'], 'ticket on the right customer')
r = ship.post('/inventory/new', data={'type[]': 'RP', 'product[]': 'L12', 'customer[]': label, 'location[]': 'Repair', 'received_date[]': '2026-11-12'}, headers=H)
check(r.status_code == 302, 'picked label accepted')
r = ship.post('/inventory/new', data={'type[]': 'CC', 'product[]': 'X', 'location[]': 'Shelf 9'}, headers=H)
check(r.status_code == 400 and 'not one of the locations' in r.get_data(as_text=True) and 'value="Shelf 9"' in r.get_data(as_text=True), 'bad location kept for fixing')

# ---- Product suggestions link directly; unknown models go to Needs review ----
prod = db.execute("SELECT id, model, manufacturer, display_name FROM products WHERE active=1 AND manufacturer='Philips' LIMIT 1").fetchone()
other = db.execute("SELECT id FROM products WHERE active=1 AND manufacturer<>'Philips' LIMIT 1").fetchone()[0]
def receive(**cols):
    base = {'type[]': 'CC', 'received_date[]': '2026-11-13'}; base.update(cols)
    return ship.post('/inventory/new', data=base, headers=H)
receive(**{'product[]': prod['model'], 'product_id[]': str(prod['id']), 'manufacturer[]': '', 'serial[]': 'PICK-1', 'location[]': 'A1'})
u = db.execute("SELECT * FROM units WHERE serial='PICK-1'").fetchone()
check(u['product_id'] == prod['id'] and u['manufacturer'] == 'Philips' and u['status'] == 'Active' and not u['review'], f'picked product linked, manufacturer filled {dict(u)}')
receive(**{'product[]': 'Totally Custom Probe', 'product_id[]': str(other), 'manufacturer[]': 'Philips', 'serial[]': 'PICK-2', 'location[]': 'A1'})
u = db.execute("SELECT * FROM units WHERE serial='PICK-2'").fetchone()
check(u['product_id'] is None, 'product_id for another manufacturer ignored')
check(u['status'] == 'Needs review' and u['review'] == P.NOT_IN_CATALOG, f'unknown model -> Needs review {u["status"]} {u["review"]}')
receive(**{'product[]': 'Totally Custom Probe', 'manufacturer[]': 'Philips', 'serial[]': 'PICK-3', 'location[]': 'Loan'})
u = db.execute("SELECT * FROM units WHERE serial='PICK-3'").fetchone()
check(u['status'] == 'On loan' and u['review'] == P.NOT_IN_CATALOG, 'loan keeps its status but is flagged')
receive(**{'product[]': 'Totally Custom Probe', 'manufacturer[]': 'Philips', 'serial[]': 'PICK-4', 'location[]': 'A2'})
pid4 = db.execute("SELECT id FROM units WHERE serial='PICK-4'").fetchone()[0]
db.execute("UPDATE units SET review=review||'; Missing cost' WHERE id=?", (pid4,)); db.commit()
receive(**{'product[]': prod['model'], 'manufacturer[]': 'Philips', 'serial[]': 'PICK-5', 'location[]': 'A1'})
check(db.execute("SELECT status FROM units WHERE serial='PICK-5'").fetchone()[0] == 'Active', 'typed catalog model is not flagged')
html = adm.get('/inventory?view=Needs%20review').get_data(as_text=True)
check('PICK-2' in html, 'shows in the Needs review list')
# The product gets added to the catalog -> the flag clears and the item takes its location's status again.
db.execute("INSERT INTO products(category,manufacturer,model,display_name,active) VALUES ('PRB','Philips','Totally Custom Probe','Philips Totally Custom Probe',1)")
P.link_units(db); db.commit()
for serial, want_status, want_review in [('PICK-2', 'Active', ''), ('PICK-3', 'On loan', ''), ('PICK-4', 'Needs review', 'Missing cost')]:
    u = db.execute('SELECT status, review, product_id FROM units WHERE serial=?', (serial,)).fetchone()
    check(u['product_id'] and u['status'] == want_status and u['review'] == want_review, f'{serial} after catalog add {tuple(u)}')

# ---- New repair ticket keeps the form ----
r = sales.post('/repairs/new', data={'customer': 'just a dem', 'rma': 'RMA-T114', 'manufacturer': 'GE', 'model': 'C2-9', 'serial': 'RT114',
                                     'location': 'Repair', 'received_date': '2026-11-10', 'assigned_to': 'repair', 'notes': 'Cracked lens'}, headers=H)
body = r.get_data(as_text=True)
check(r.status_code == 400 and 'Pick the customer from the list' in body, 'bad customer: form sent back')
for v in ['value="just a dem"', 'value="RMA-T114"', 'value="C2-9"', 'value="RT114"', 'value="2026-11-10"', 'Cracked lens', '<option value="repair" selected>']:
    check(v in body, f'ticket form kept {v}')
check(db.execute("SELECT COUNT(*) FROM customer_repairs WHERE serial='RT114'").fetchone()[0] == 0, 'no ticket made')
r = sales.post('/repairs/new', data={'customer': label, 'manufacturer': 'GE', 'model': 'C2-9', 'serial': 'RT114', 'received_date': '2026-11-10'}, headers=H)
check(r.status_code == 302 and db.execute("SELECT client_id FROM customer_repairs WHERE serial='RT114'").fetchone()[0] == cust['id'], 'fixed ticket saved')

# ---- Request this item keeps the form ----
r = sales.post(f'/products/{pid1}/request-item', data={'quantity': '3', 'customer': 'nobody at all', 'note': 'For the Fresno demo'}, headers=H)
check(r.status_code == 302 and r.headers['Location'].endswith('#request'), 'request problem goes back to the form')
body = sales.get(f'/products/{pid1}').get_data(as_text=True)
check('request-form open' in body and 'value="3"' in body and 'value="nobody at all"' in body and 'value="For the Fresno demo"' in body, 'request form open with values')
check('Pick the customer from the list' in body, 'request message shown')
body = sales.get(f'/products/{pid1}').get_data(as_text=True)
check('request-form open' not in body and 'For the Fresno demo' not in body, 'kept values used once')
print('FAILS:', len(fails))
