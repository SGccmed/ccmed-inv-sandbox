"""v1.36 tests: selling stock. Reserved and Not for sale marks, Record a sale (ship or pick up), prices and invoice #s only
for Admin and Sales, stock orders in Shipping → Outbound, Mark shipped, packing slip without prices, edit a sale, returns
and cancelled sales, Product history lines, and who can do what.
Usage: python test136.py <app dir> <db>"""
import os, re, sys
appdir, dbfile = sys.argv[1:3]
os.environ.update(CCM_DB_PATH=dbfile, CCM_SECRET='x' * 32, CCM_SECURE_COOKIES='0', CCM_USERS_FILE=os.devnull)
for k in ('CCM_MAIL_TENANT_ID', 'CCM_MAIL_CLIENT_ID', 'CCM_MAIL_CLIENT_SECRET', 'CCM_MAIL_FROM'):
    os.environ.pop(k, None)
sys.path.insert(0, appdir); os.chdir(appdir)
import app as A, auth, choices
import testkit as TK
TK.install(A, auth)
c = TK.conn()
for u, r in [('admin', 'Admin'), ('sales', 'Sales'), ('shipping', 'Shipping'), ('repair', 'Technician')]:
    try: auth.create_user(c, u, TK.PASSWORD, u.title(), roles=r)
    except ValueError: pass
c.execute('UPDATE users SET email_asked=1'); c.commit(); c.close()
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
adm, sales, ship, tech = login('admin'), login('sales'), login('shipping'), login('repair')
SALES_USER = TK.USERS['sales']

def free_units(n):
    return [r[0] for r in db.execute("""SELECT id FROM units u WHERE status='Active' AND voided_at IS NULL
        AND NOT EXISTS (SELECT 1 FROM core_items k WHERE k.source_unit_id=u.id AND k.stage NOT IN ('Converted to Stock','Returned to Stock','Archived','Voided'))
        AND NOT EXISTS (SELECT 1 FROM loaners l WHERE l.unit_id=u.id AND l.status='Open') ORDER BY id LIMIT ?""", (n,))]
u1, u2, u3, u4 = free_units(4)
cl1, cl2 = db.execute("SELECT * FROM clients WHERE status='Active' ORDER BY id LIMIT 2").fetchall()
shelf = choices.PLACES[0]
unit = lambda uid: q1('SELECT * FROM units WHERE id=?', uid)

# ---------------- who sees the Sale box ----------------
html = page(sales, f'/unit/{u1}')
check('id="sale"' in html and f'action="/unit/{u1}/sell"' in html and 'In stock and for sale' in html, 'Sales: Sale box with Record a sale')
check(f'action="/unit/{u1}/sell"' not in page(ship, f'/unit/{u1}'), 'Shipping: no Record a sale')
check('id="sale"' not in page(tech, f'/unit/{u1}'), 'Technician: no Sale box')
check(tech.get('/sales').status_code == 403 and ship.get('/sales').status_code == 403, '/sales: Admin and Sales only')
tech.post(f'/unit/{u1}/sell', data={'customer': cl1['client_code'], 'price': '10'}, headers=H)
ship.post(f'/unit/{u1}/sell', data={'customer': cl1['client_code'], 'price': '10'}, headers=H)
check(unit(u1)['status'] == 'Active', 'Technician and Shipping cannot sell')

# ---------------- Reserved ----------------
sales.post(f'/unit/{u1}/reserve', data={'customer': cl1['client_code'], 'rep': SALES_USER, 'hold_until': '2026-01-31', 'note': 'quote Q-1'}, headers=H)
m = q1('SELECT * FROM stock_marks WHERE unit_id=?', u1)
check(m and m['kind'] == 'reserved' and m['client_id'] == cl1['id'] and m['hold_until'] == '2026-01-31', 'reserved')
html = page(sales, '/inventory?q=' + (unit(u1)['inventory_code'] or ''))
check('Reserved (expired)' in html, 'stock list: Reserved pill, expired hold')
html = page(sales, f'/unit/{u1}')
check('Reserved' in html and cl1['name'] in html and 'hold expired' in html and 'Clear the hold' in html, 'item page: hold shown')
check('Reserved for ' + cl1['name'] in page(sales, f'/unit/{u1}'), 'reservation in the Product history')
sales.post(f'/unit/{u1}/loan-out', data={'customer': cl2['client_code']}, headers=H)
check(unit(u1)['status'] == 'Active' and any('reserved for' in x for x in flashes(sales)), 'reserved: loan out refused')
sales.post(f'/unit/{u1}/sell', data={'customer': cl2['client_code'], 'price': '100'}, headers=H)
check(unit(u1)['status'] == 'Active' and any('Clear the hold first' in x for x in flashes(sales)), 'reserved: sale to someone else refused')
check(cl1['name'] in page(sales, '/sales') and 'Reserved items' in page(sales, '/sales'), '/sales lists reserved items')

# ---------------- Record a sale (ship) ----------------
sales.post(f'/unit/{u1}/sell', data={'customer': cl1['client_code'], 'price': '', 'delivery': 'ship'}, headers=H)
check(unit(u1)['status'] == 'Active' and any('price' in x for x in flashes(sales)), 'price required')
r = sales.post(f'/unit/{u1}/sell', data={'customer': cl1['client_code'], 'rep': SALES_USER, 'price': '$1,250.00', 'invoice': 'INV-77',
               'po': 'PO-55', 'delivery': 'ship', 'ship_to': '1 Test Way\nSpringfield', 'notes': '<script>x</script>'}, headers=H)
s1 = q1('SELECT * FROM sales WHERE unit_id=?', u1)
check(s1 and s1['code'] == f"SL-{s1['id']:05d}" and s1['status'] == 'To ship' and s1['price'] == 1250.0 and s1['invoice'] == 'INV-77', 'sale recorded')
check(unit(u1)['status'] == 'Sold archive' and q1('SELECT * FROM stock_marks WHERE unit_id=?', u1) is None, 'item Sold, hold cleared')
check(r.status_code == 302 and f"/sales/{s1['id']}" in r.headers['Location'], 'goes to the sale page')
html = page(sales, f"/sales/{s1['id']}")
check('1,250.00' in html and 'INV-77' in html and '&lt;script&gt;' in html and '<script>x' not in html, 'Sales: price, invoice, notes escaped')
html = page(ship, f"/sales/{s1['id']}")
check(s1['code'] in html and '1,250' not in html and 'INV-77' not in html and 'Mark shipped' in html, 'Shipping: sale without price or invoice')
check(tech.get(f"/sales/{s1['id']}").status_code == 403, 'Technician: no sale page')
html = page(ship, f'/unit/{u1}')
check(s1['code'] in html and '1,250' not in html and 'INV-77' not in html, 'Shipping: item page and history without price')
check('1,250.00' in page(adm, f'/unit/{u1}'), 'Admin: price in the history')
slip = page(ship, f"/sales/{s1['id']}/slip")
check('Packing slip' in slip and s1['code'] in slip and 'PO-55' in slip and '1 Test Way' in slip and '$' not in slip and 'INV-77' not in slip,
      'packing slip: no prices')

# ---------------- Shipping → Outbound ----------------
html = page(ship, '/shipping?tab=outbound')
check('Stock orders to ship' in html and s1['code'] in html and (unit(u1)['physical_location'] or '') in html and f"/sales/{s1['id']}/ship" in html,
      'outbound: order with shelf and Shipped form')
check('Shipping marks it shipped' in page(sales, '/shipping?tab=outbound'), 'Sales: no Shipped form')
n = A.app.jinja_env.globals  # sidebar count
check(re.search(r'title="Repairs and stock orders ready to ship">\d+', html) is not None, 'sidebar ship count')
sales.post(f"/sales/{s1['id']}/ship", data={'carrier': 'UPS', 'tracking': '1Z1'}, headers=H)
check(q1('SELECT status FROM sales WHERE id=?', s1['id'])[0] == 'To ship', 'Sales cannot mark shipped')
ship.post(f"/sales/{s1['id']}/ship", data={'carrier': 'UPS', 'tracking': ''}, headers=H)
check(q1('SELECT status FROM sales WHERE id=?', s1['id'])[0] == 'To ship' and any('tracking' in x for x in flashes(ship)), 'tracking required')
ship.post(f"/sales/{s1['id']}/ship", data={'carrier': 'UPS', 'tracking': '1Z999', 'back': '/shipping?tab=outbound'}, headers=H)
x = q1('SELECT * FROM sales WHERE id=?', s1['id'])
check(x['status'] == 'Shipped' and x['tracking'] == '1Z999' and x['shipped_at'], 'shipped')
html = page(ship, '/shipping?tab=outbound')
check('Stock orders shipped recently' in html and '1Z999' in html, 'recently shipped list')
check('shipped · UPS 1Z999' in page(sales, f'/unit/{u1}'), 'shipped in the Product history')

# ---------------- edit (price stays private) ----------------
sales.post(f"/sales/{s1['id']}/edit", data={'price': '1300', 'invoice': 'INV-78', 'po': 'PO-55', 'sale_date': x['sale_date'], 'rep': SALES_USER,
           'ship_to': '1 Test Way\nSpringfield', 'notes': 'n'}, headers=H)
x = q1('SELECT * FROM sales WHERE id=?', s1['id'])
check(x['price'] == 1300 and x['invoice'] == 'INV-78', 'edited')
check('1,300.00' in page(sales, f"/sales/{s1['id']}"), 'edit logged with the price for Sales')
html = page(ship, f"/sales/{s1['id']}") + page(ship, f'/unit/{u1}')
check('1,300' not in html and '1,250' not in html and 'INV-78' not in html, 'edit line without price for Shipping')
ship.post(f"/sales/{s1['id']}/edit", data={'price': '1', 'sale_date': x['sale_date']}, headers=H)
check(q1('SELECT price FROM sales WHERE id=?', s1['id'])[0] == 1300, 'Shipping cannot edit a sale')

# ---------------- return ----------------
ship.post(f"/sales/{s1['id']}/return", data={'reason': 'DOA', 'location': shelf}, headers=H)
check(q1('SELECT status FROM sales WHERE id=?', s1['id'])[0] == 'Shipped', 'Shipping cannot record a return')
sales.post(f"/sales/{s1['id']}/return", data={'reason': 'DOA', 'location': ''}, headers=H)
check(q1('SELECT status FROM sales WHERE id=?', s1['id'])[0] == 'Shipped' and any('shelf' in x for x in flashes(sales)), 'return needs a shelf')
sales.post(f"/sales/{s1['id']}/return", data={'reason': 'DOA on arrival', 'location': shelf}, headers=H)
x = q1('SELECT * FROM sales WHERE id=?', s1['id'])
check(x['status'] == 'Returned' and x['return_reason'] == 'DOA on arrival', 'returned')
check(unit(u1)['status'] == 'Active' and unit(u1)['physical_location'] == shelf, 'item back in stock on the shelf')
html = page(sales, f'/unit/{u1}')
check('returned by the customer' in html and f'Returned from sale {s1["code"]}' in html and 'was returned' in html, 'return in the history')
sales.post(f"/sales/{s1['id']}/return", data={'reason': 'again', 'location': shelf}, headers=H)
check(any('already returned' in x for x in flashes(sales)), 'second return refused')

# ---------------- pick-up sale, cancel before shipping ----------------
sales.post(f'/unit/{u2}/sell', data={'customer': cl2['client_code'], 'price': '500', 'delivery': 'pickup'}, headers=H)
s2 = q1('SELECT * FROM sales WHERE unit_id=?', u2)
check(s2['status'] == 'Picked up' and s2['shipped_at'] and unit(u2)['status'] == 'Sold archive', 'pick-up sale skips shipping')
check(s2['code'] not in page(ship, '/shipping?tab=outbound'), 'pick-up not in Outbound')
sales.post(f'/unit/{u3}/sell', data={'customer': cl2['client_code'], 'price': '75', 'delivery': 'ship'}, headers=H)
s3 = q1('SELECT * FROM sales WHERE unit_id=?', u3)
check('Cancel the sale' in page(sales, f"/sales/{s3['id']}"), 'not shipped yet: Cancel the sale')
sales.post(f"/sales/{s3['id']}/return", data={'reason': 'changed their mind', 'location': shelf}, headers=H)
check(q1('SELECT status FROM sales WHERE id=?', s3['id'])[0] == 'Returned' and unit(u3)['status'] == 'Active', 'cancelled sale')
check('cancelled before shipping' in page(sales, f'/unit/{u3}'), 'cancel in the history')
sales.post(f'/unit/{u2}/sell', data={'customer': cl2['client_code'], 'price': '1'}, headers=H)
check(q1('SELECT COUNT(*) FROM sales WHERE unit_id=?', u2)[0] == 1, 'sold item cannot be sold again')

# ---------------- Not for sale ----------------
sales.post(f'/unit/{u4}/not-for-sale', data={'reason': ''}, headers=H)
check(q1('SELECT * FROM stock_marks WHERE unit_id=?', u4) is None, 'Not for sale needs a reason')
sales.post(f'/unit/{u4}/not-for-sale', data={'reason': 'loaner'}, headers=H)
check(q1('SELECT kind FROM stock_marks WHERE unit_id=?', u4)[0] == 'nfs', 'marked Not for sale')
sales.post(f'/unit/{u4}/sell', data={'customer': cl1['client_code'], 'price': '5'}, headers=H)
check(unit(u4)['status'] == 'Active' and any('Not for sale' in x for x in flashes(sales)), 'Not for sale: sale refused')
check('Not for sale' in page(sales, '/inventory?q=' + (unit(u4)['inventory_code'] or '')), 'stock list: Not for sale pill')
sales.post(f'/unit/{u4}/loan-out', data={'customer': cl1['client_code']}, headers=H)
check(unit(u4)['status'] == 'On loan', 'Not for sale can still be loaned out')
sales.post(f'/unit/{u4}/clear-mark', data={'reason': 'back in the pool'}, headers=H)
check(q1('SELECT * FROM stock_marks WHERE unit_id=?', u4) is None and 'Not for sale cleared' in page(sales, f'/unit/{u4}'), 'cleared')

# ---------------- in repair ----------------
adm.post(f'/unit/{u3}/send-to-repair', data={'reason': 'noisy'}, headers=H)
sales.post(f'/unit/{u3}/sell', data={'customer': cl1['client_code'], 'price': '5'}, headers=H)
check(unit(u3)['status'] == 'Active' and any('in repair' in x for x in flashes(sales)), 'item in repair cannot be sold')

check(s1['code'] in page(sales, '/sales?show=returned') and s2['code'] in page(sales, '/sales?show=done'), '/sales tabs')
db.close()
print('FAILS:', len(fails))
sys.exit(1 if fails else 0)
