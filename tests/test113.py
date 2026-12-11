"""v1.13 tests: cleaner product list, product page = stock by status, admin edit page, stock requests.
Usage: python test113.py <app dir> <db>"""
import os, re, sys
appdir, dbfile = sys.argv[1:3]
os.environ.update(CCM_DB_PATH=dbfile, CCM_SECRET='x' * 32, CCM_SECURE_COOKIES='0', CCM_USERS_FILE=os.devnull)
sys.path.insert(0, appdir); os.chdir(appdir)
import app as A, auth, product_database as P
import testkit as TK  # random test accounts and password for this run (testkit.py)
TK.install(A, auth)
c = TK.conn()
for u, r in [('sgascoine', 'SuperAdmin'), ('sales', 'Sales'), ('sales2', 'Sales'), ('shipping', 'Shipping'), ('repair', 'Technician')]:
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
adm, sales, sales2, ship, tech = (login(u) for u in ('sgascoine', 'sales', 'sales2', 'shipping', 'repair'))
db = TK.conn()

# ---- Linking stock to products ----
total, linked = db.execute('SELECT COUNT(*), COUNT(product_id) FROM units').fetchone()
check(total and linked == total, f'demo stock linked {linked}/{total}')
m = P.product_matcher(db)
pid_c16 = db.execute("SELECT id FROM products WHERE display_name='GE C1-6-D'").fetchone()[0]
for mfr, text, want in [('GE', 'C1-6-D', pid_c16), (None, 'GE C1-6-D REFURB', pid_c16), ('GE', 'c1 6 d', pid_c16),
                        ('Philips', 'C1-6-D', None), (None, 'C1-6-D', None), ('GE', 'Unknown Thing', None)]:
    check(m(mfr, text) == want, f'match({mfr!r}, {text!r}) = {m(mfr, text)}')
r = ship.post('/inventory/new', data={'type[]': 'CC', 'manufacturer[]': 'GE', 'product[]': 'C1-6-D', 'serial[]': 'T113-NEW', 'location[]': 'B3',
                                      'received_date[]': '2026-11-13'}, headers=H)
check(r.status_code == 302 and db.execute("SELECT product_id FROM units WHERE serial='T113-NEW'").fetchone()[0] == pid_c16, 'received unit linked')
uid = db.execute("SELECT id FROM units WHERE serial='T113-NEW'").fetchone()[0]
check(f'href="/products/{pid_c16}">GE C1-6-D</a>' in adm.get(f'/unit/{uid}').get_data(as_text=True), 'unit page links its product')
check('<datalist id="dl-products">' in adm.get('/inventory/new').get_data(as_text=True), 'receiving suggests models')

# ---- Product list ----
html = sales.get('/products').get_data(as_text=True)
check('OEM Part Numbers' not in html and '<th class="num">Available</th>' in html and 'On loan / rental' in html, 'list columns (sales)')
check('<th>Review</th>' not in html, 'review column hidden from sales')
check('<th>Review</th>' in adm.get('/products').get_data(as_text=True), 'review column for admin')
html = tech.get('/products').get_data(as_text=True)
check('On loan / rental' not in html and '>Sold<' not in html, 'tech list: available only')
avail = db.execute("SELECT COUNT(*) FROM units WHERE product_id=? AND status='Active'", (pid_c16,)).fetchone()[0]
html = adm.get('/products?q=C1-6-D').get_data(as_text=True)
check(re.search(rf'GE C1-6-D</strong></a>.*?<span class="pill green">{avail}</span>', html, re.S) is not None, f'available count {avail}')
html = adm.get('/products?instock=1').get_data(as_text=True)
check('<span class="zero">0</span>' not in html.split('placeholder="Model, manufacturer or OEM part number"')[1], 'in-stock filter')   # v1.30: the product table, after the request boxes
html = adm.get('/products?mfr=BK').get_data(as_text=True)
check('BK bk5000' in html and 'GE C1-6-D' not in html.split('placeholder="Model, manufacturer or OEM part number"')[1], 'manufacturer filter')   # v1.30: the Request box lists every product

# ---- Product page: stock by group, filters ----
pid = db.execute("""SELECT product_id FROM units WHERE product_id IS NOT NULL GROUP BY product_id
                    ORDER BY SUM(status='Active') DESC LIMIT 1""").fetchone()[0]
html = sales.get(f'/products/{pid}').get_data(as_text=True)
check('Request this item' in html and '>Stock</a>' in html and '>Details</a>' in html, 'product page tabs and request button')
name = db.execute('SELECT display_name, manufacturer FROM products WHERE id=?', (pid,)).fetchone()
check(f'<h1>{name[0]}</h1>' in html, 'product name shown (sidebar variables must not hide the product)')
check(f'value="{name[0]}"' in adm.get(f'/products/{pid}/edit').get_data(as_text=True), 'edit form filled in')
check('Manufacturer description' not in html and 'Edit product' not in html and 'Admin: Edit Product' not in html, 'details and edit not on the stock tab')
rows = re.findall(r'<a href="/unit/(\d+)">', html)
want = [r[0] for r in db.execute("SELECT id FROM units WHERE product_id=? AND status='Active' ORDER BY COALESCE(physical_location,location_raw) COLLATE NOCASE, serial", (pid,))]
check(rows == [str(x) for x in want] and rows, f'available units sorted by location {rows} vs {want}')
loc = db.execute("SELECT COALESCE(physical_location,location_raw) FROM units WHERE product_id=? AND status='Active' LIMIT 1", (pid,)).fetchone()[0]
html = sales.get(f'/products/{pid}?loc={loc}').get_data(as_text=True)
check(all(f'<td>{loc}</td>' in seg for seg in html.split('<a href="/unit/')[1:]), 'location filter')
one = db.execute("SELECT serial FROM units WHERE product_id=? AND status='Active' LIMIT 1", (pid,)).fetchone()[0]
html = sales.get(f'/products/{pid}?sn={one[2:7].lower()}').get_data(as_text=True)
check(one in html and len(re.findall(r'<a href="/unit/', html)) >= 1, 'serial filter')
html = sales.get(f'/products/{pid}?sort=serial').get_data(as_text=True)
sers = re.findall(r'<td>(DM[A-Z0-9]+)</td>', html)
check(sers == sorted(sers, key=str.lower), 'sort by serial')
sold_pid = db.execute("SELECT product_id FROM units WHERE status='Sold archive' AND product_id IS NOT NULL LIMIT 1").fetchone()[0]
html = sales.get(f'/products/{sold_pid}?group=sold').get_data(as_text=True)
check('Sold archive</span>' in html and 'Active</span>' not in html, 'sold group')
html = tech.get(f'/products/{sold_pid}?group=sold').get_data(as_text=True)
check('Sold archive</span>' not in html and 'On loan / rental' not in html, 'tech sees available only')
html = sales.get(f'/products/{pid}?tab=details').get_data(as_text=True)
check('Manufacturer description' in html and 'Change history' in html and 'name="short_description"' not in html, 'details tab read-only')

# ---- Admin edit page ----
check('Edit product' in adm.get(f'/products/{pid}').get_data(as_text=True), 'admin edit button')
check(sales.get(f'/products/{pid}/edit').status_code == 403, 'sales cannot edit')
html = adm.get(f'/products/{pid}/edit').get_data(as_text=True)
check('name="short_description"' in html and '/parts/add' in html and 'Done editing' in html, 'edit page has the forms')
probe = db.execute("SELECT id FROM products WHERE category='PRB' LIMIT 1").fetchone()[0]
sysid = db.execute("SELECT id FROM products WHERE category='SYS' LIMIT 1").fetchone()[0]
check(sales.post(f'/products/{probe}/compatibility', data={'system_id': sysid}, headers=H).status_code == 403, 'compatibility is admin-only now')
r = adm.post(f'/products/{probe}/compatibility', data={'system_id': sysid}, headers=H)
check(r.status_code == 302 and r.headers['Location'].endswith(f'/products/{probe}/edit'), 'compatibility returns to edit page')

# ---- Stock requests ----
cl = db.execute("SELECT id, client_code, name, account_owner FROM clients WHERE account_owner='sales' LIMIT 1").fetchone()
r = sales2.post(f'/products/{pid}/request-item', data={'customer': f"{cl['client_code']} · {cl['name']}", 'note': 'Needed Friday'}, headers=H)
check(r.status_code == 302 and any('Request sent' in m for m in flashes(sales2)), 'request sent')
req = db.execute("SELECT * FROM stock_requests ORDER BY id DESC LIMIT 1").fetchone()
check(req['product_id'] == pid and req['quantity'] == 1 and req['client_id'] == cl['id'] and req['requested_by'] == 'sales2' and req['status'] == 'Open', f'request row {dict(req)}')
tech.post(f'/products/{pid}/request-item', data={}, headers=H)
treq = db.execute("SELECT * FROM stock_requests ORDER BY id DESC LIMIT 1").fetchone()
check(treq['requested_by'] == 'repair' and treq['client_id'] is None, 'tech can request without customer')
for bad in [{'customer': 'Nobody Inc'}]:   # v1.30: no quantity any more
    n0 = db.execute('SELECT COUNT(*) FROM stock_requests').fetchone()[0]
    sales.post(f'/products/{pid}/request-item', data=bad, headers=H); flashes(sales)
    check(db.execute('SELECT COUNT(*) FROM stock_requests').fetchone()[0] == n0, f'bad request refused {bad}')
html = ship.get('/products').get_data(as_text=True)
check('Needed Friday' in html and cl['name'] in html and 'Open requests' in html, 'requests listed on product database page')
check(f'/products/requests/{req["id"]}/close' not in html, 'shipping cannot close someone else\'s request')
check(ship.post(f'/products/requests/{req["id"]}/close', headers=H).status_code == 403, 'shipping close refused')
check(f'/products/requests/{req["id"]}/close' in sales.get('/products').get_data(as_text=True), "customer's rep sees the checkbox")
check(f'/products/requests/{treq["id"]}/close' in tech.get('/products').get_data(as_text=True), 'requester sees the checkbox')
sales.post(f'/products/requests/{req["id"]}/close', headers=H)
row = db.execute('SELECT * FROM stock_requests WHERE id=?', (req['id'],)).fetchone()
check(row['status'] == 'Closed' and row['closed_by'] == 'sales' and row['closed_at'], "rep closed it")
adm.post(f'/products/requests/{treq["id"]}/close', headers=H)
check(db.execute('SELECT status FROM stock_requests WHERE id=?', (treq['id'],)).fetchone()[0] == 'Closed', 'admin closes any')
html = adm.get('/products').get_data(as_text=True)
check('Needed Friday' not in html.split('<h2>')[1] or 'hide closed' in html, 'closed request leaves the open list')
check('Needed Friday' in adm.get('/products?closed=1').get_data(as_text=True), 'show recently closed')
check('Suggest a new product' in html, 'catalog suggestion button renamed')
print('FAILS:', len(fails))
