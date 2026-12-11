"""v1.30 tests: stock requests (always one unit, Request a product on the main Product Database page, Admins emailed)
and one Repairs area (Customer repairs | Core repairs switch, + New Report, + New Repair Ticket with a Customer or Core
choice: one of our stock items found by serial / CC code / model, or a new core).
Usage: python test130.py <app dir> <db>"""
import json, os, re, sys
appdir, dbfile = sys.argv[1:3]
os.environ.update(CCM_DB_PATH=dbfile, CCM_SECRET='x' * 32, CCM_SECURE_COOKIES='0', CCM_USERS_FILE=os.devnull,
                  CCM_MAIL_TENANT_ID='t', CCM_MAIL_CLIENT_ID='c', CCM_MAIL_CLIENT_SECRET='s', CCM_MAIL_FROM='inventory@ccmed.example')
os.environ.pop('CCM_MAIL_MODE', None)
os.environ['CCM_TWO_STEP'] = 'off'   # v1.33: this test isn't about sign-in (test133 is); email is set up here, so Admins would get a code
sys.path.insert(0, appdir); os.chdir(appdir)
import app as A, auth, mail
import testkit as TK  # random test accounts and password for this run (testkit.py)
TK.install(A, auth)
c = TK.conn()
for u, r, name in [('sgascoine', 'SuperAdmin', 'Owner'), ('admin', 'Admin', 'Ada Admin'), ('sales', 'Sales', 'Dana Sales'),
                   ('shipping', 'Shipping', 'Sam Ship'), ('repair', 'Technician', 'Riley Repair')]:
    try: auth.create_user(c, u, TK.PASSWORD, name, roles=r)
    except ValueError: pass
for u, e in [('admin', 'ada@ccmed.example'), ('sales', 'dana@ccmed.example'), ('repair', 'riley@ccmed.example')]:
    c.execute('UPDATE users SET email=?, email_asked=1 WHERE username=?', (e, u))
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
page = lambda cl, p: cl.get(p).get_data(as_text=True)
adm, sa, sales, ship, tech = login('admin'), login('sgascoine'), login('sales'), login('shipping'), login('repair')
mail.ASYNC = False
sent = []
mail._http = lambda m, u, d=None, h=None: (200, json.dumps({'access_token': 'x', 'expires_in': 3600})) if 'login.' in u else (sent.append(json.loads(d)) or (202, ''))

# ---- Stock requests ----
prod = q1("SELECT id, model, display_name FROM products WHERE active=1 ORDER BY id LIMIT 1")
html = page(tech, '/products')
check('id="new-request"' in html and 'action="/products/request-item"' in html and 'id="dl-products"' in html, 'Request a product box on the Product Database page (all roles)')
check('<th class="num">Qty</th>' not in html, 'no Qty column')
check('name="quantity"' not in page(sales, f"/products/{prod['id']}"), 'no quantity on Request this item')
n0 = q1('SELECT COUNT(*) FROM stock_requests')[0]
sent.clear()
r = tech.post('/products/request-item', data={'product': prod['model'], 'product_id': str(prod['id']), 'note': 'Demo bench'}, headers=H)
row = q1('SELECT * FROM stock_requests ORDER BY id DESC LIMIT 1')
check(r.status_code == 302 and r.headers['Location'].endswith('/products#requests') and row['product_id'] == prod['id'] and row['quantity'] == 1
      and row['note'] == 'Demo bench' and row['requested_by'] == 'repair', 'request from the list page: one unit, note, who')
to = sorted(x['emailAddress']['address'] for x in sent[0]['message']['toRecipients']) if sent else []
check(to == ['ada@ccmed.example'], f'emailed to Admins only: {to}')
check(any(prod['display_name'] in m for m in flashes(tech)), 'confirmation names the product')
r = sales.post('/products/request-item', data={'product': prod['display_name'].lower(), 'product_id': ''}, headers=H)
check(q1('SELECT product_id FROM stock_requests ORDER BY id DESC LIMIT 1')[0] == prod['id'] and q1('SELECT COUNT(*) FROM stock_requests')[0] == n0 + 2,
      'typed product name (any capitals) matches without picking')
n1 = q1('SELECT COUNT(*) FROM stock_requests')[0]
r = sales.post('/products/request-item', data={'product': 'Not A Real Model 9000', 'product_id': '', 'note': 'keep me'}, headers=H)
check(r.headers['Location'].endswith('#new-request') and q1('SELECT COUNT(*) FROM stock_requests')[0] == n1 and any('Pick the product' in m for m in flashes(sales)),
      'unknown product refused')
html = page(sales, '/products')
check('value="Not A Real Model 9000"' in html and 'value="keep me"' in html, 'refused form comes back with what was typed')
other = q1("SELECT id FROM products WHERE active=1 AND id<>? ORDER BY id LIMIT 1", prod['id'])[0]
sales.post('/products/request-item', data={'product': 'Something else typed', 'product_id': str(other)}, headers=H); flashes(sales)
check(q1('SELECT COUNT(*) FROM stock_requests')[0] == n1, 'box changed after picking: the stale pick is not used')
check(sales.post(f"/products/{prod['id']}/request-item", data={'note': 'from product page'}, headers=H).status_code == 302
      and q1('SELECT quantity, note FROM stock_requests ORDER BY id DESC LIMIT 1')[:] == (1, 'from product page'), 'Request this item: one unit')

# ---- One Repairs area ----
html = page(adm, '/repairs')
check('class="kindswitch"' in html and '>Customer repairs<span>' in html and 'href="/repairs?type=core"' in html, 'switch on the Customer repairs list')
html = page(adm, '/repairs?type=core')
check('<h1>Core repairs</h1>' in html and 'class="on" href="/repairs?type=core"' in html and '/repairs?type=core&stage=' in html, 'Core repairs under /repairs')
check('href="/repairs/new?kind=core"' in html, 'core list: + New Repair Ticket (core)')
check(page(adm, '/cores').count('<h1>Core repairs</h1>') == 1, 'old /cores links still work')
check('<h1>New report</h1>' in page(sales, '/repairs/quote/new'), '+ New Report page title')

# ---- + New Repair Ticket: who sees the core choice ----
check('value="core"' not in page(tech, '/repairs/new'), 'technicians: customer repairs only (no send to repair / receive)')
html = page(ship, '/repairs/new?kind=core')
check('value="core" checked' in html and 'value="stock"' in html and 'value="new"' in html, 'shipping: core repair, stock item or new core')
html = page(sales, '/repairs/new')
check('value="core"' in html and 'value="stock"' in html and 'value="new"' not in html, 'sales: core repair from a stock item only')

# ---- Stock lookup ----
unit = q1("SELECT * FROM units WHERE status='Active' AND COALESCE(serial,'')<>'' AND COALESCE(inventory_code,'')<>'' AND id NOT IN (SELECT source_unit_id FROM core_items WHERE source_unit_id IS NOT NULL) ORDER BY id LIMIT 1")
sold = q1("SELECT * FROM units WHERE status='Sold archive' AND COALESCE(serial,'')<>'' LIMIT 1")
check(tech.get('/api/stock-lookup?q=' + unit['serial']).status_code == 403, 'lookup: not for technicians')
check(any(x['id'] == unit['id'] for x in ship.get('/api/stock-lookup?q=' + unit['serial'].lower()).get_json()['results']), 'lookup by serial (any capitals)')
check(any(x['id'] == unit['id'] for x in ship.get('/api/stock-lookup?q=' + unit['inventory_code']).get_json()['results']), 'lookup by CC code')
if sold:
    check(not any(x['id'] == sold['id'] for x in ship.get('/api/stock-lookup?q=' + sold['serial']).get_json()['results']), 'sold items not offered')

# ---- Core repair from a stock item ----
r = ship.post('/repairs/new', data={'kind': 'core', 'core_source': 'stock', 'unit_id': str(unit['id']), 'stock_label': 'X', 'reason': ''}, headers=H)
check(r.status_code == 400 and 'wrong with it' in r.get_data(as_text=True) and 'value="core" checked' in r.get_data(as_text=True), 'reason required; form comes back on Core')
r = ship.post('/repairs/new', data={'kind': 'core', 'core_source': 'stock', 'unit_id': str(unit['id']), 'reason': 'Dead elements'}, headers=H)
core = q1('SELECT * FROM core_items WHERE source_unit_id=? ORDER BY id DESC LIMIT 1', unit['id'])
check(r.status_code == 302 and core and r.headers['Location'].endswith(f"/cores/{core['id']}") and core['stage'] == 'Needs Repair'
      and core['product_raw'] == unit['product_raw'] and core['serial'] == unit['serial'] and 'Dead elements' in core['notes'], 'core opened from the stock item, product filled in')
check(q1('SELECT physical_location FROM units WHERE id=?', unit['id'])[0] == 'Repair', 'stock item moved to Repair')
hit = next(x for x in ship.get('/api/stock-lookup?q=' + unit['inventory_code']).get_json()['results'] if x['id'] == unit['id'])
check(hit['open_core'], 'lookup marks an item already in repair')
r = ship.post('/repairs/new', data={'kind': 'core', 'core_source': 'stock', 'unit_id': str(unit['id']), 'reason': 'again'}, headers=H)
check(r.status_code == 400 and 'already has an open repair' in r.get_data(as_text=True), 'one open repair per item')
check(tech.post('/repairs/new', data={'kind': 'core', 'core_source': 'stock', 'unit_id': str(unit['id']), 'reason': 'x'}, headers=H).status_code == 400,
      'technician cannot send stock to repair from the form')

# ---- New core ----
n = q1('SELECT COUNT(*) FROM core_items')[0]
for bad, why in (({'core_model': ''}, 'Enter the model'), ({'core_location': 'Mars'}, 'location from the list'), ({'core_cost': '-5'}, 'negative'),
                 ({'core_manufacturer': 'Acme Probes'}, 'manufacturer')):
    data = {'kind': 'core', 'core_source': 'new', 'core_model': 'C5-1', 'core_manufacturer': 'Philips', 'core_serial': 'DMNEWCORE1', 'core_location': 'f3', 'core_cost': '150'}
    data.update(bad)
    r = ship.post('/repairs/new', data=data, headers=H)
    check(r.status_code == 400 and why in r.get_data(as_text=True) and q1('SELECT COUNT(*) FROM core_items')[0] == n, f'new core refused: {why}')
r = ship.post('/repairs/new', data={'kind': 'core', 'core_source': 'new', 'core_model': 'C5-1', 'core_manufacturer': 'philips', 'core_serial': 'DMNEWCORE1',
                                    'core_location': 'f3', 'core_cost': '$1,150.50', 'core_notes': 'Bought broken'}, headers=H)
k = q1("SELECT * FROM core_items WHERE serial='DMNEWCORE1'")
check(r.status_code == 302 and k and k['inventory_code'].startswith('CR-') and k['manufacturer'] == 'Philips' and k['location'] == 'F3'
      and k['original_cost'] == 1150.5 and k['stage'] == 'Needs Repair' and k['received_by'] == 'shipping', 'new core created')
check(sales.post('/repairs/new', data={'kind': 'core', 'core_source': 'new', 'core_model': 'C5-1'}, headers=H).status_code == 400, 'sales cannot add new cores')

# ---- Customer repairs still work from the same form ----
cl = q1('SELECT client_code, name FROM clients ORDER BY id LIMIT 1')
r = sales.post('/repairs/new', data={'kind': 'customer', 'customer': f"{cl['client_code']} · {cl['name']}", 'model': 'C1-6-D', 'serial': 'DMRT130',
                                     'received_date': '2026-12-01'}, headers=H)
check(r.status_code == 302 and q1("SELECT stage FROM customer_repairs WHERE serial='DMRT130'")[0] == 'Received', 'customer repair from the same form')
print('FAILS:', len(fails))
