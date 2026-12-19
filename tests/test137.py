"""v1.37 tests: sale actions on the Sales page (item pickers, who can use them, My sales / Everyone), the Return module
(only items in a sale that isn't returned), the item page's read-only Sale line, Shipping's quick Shipped form for customer
repairs (posts the ticket update and moves it to Shipped), and one Recently shipped list for repairs and stock orders.
Usage: python test137.py <app dir> <db>"""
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
for u, r in [('admin', 'Admin'), ('sales', 'Sales'), ('sales2', 'Sales'), ('shipping', 'Shipping'), ('repair', 'Technician')]:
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
db = TK.conn()
q1 = lambda sql, *a: db.execute(sql, a).fetchone()
page = lambda cl, p: cl.get(p).get_data(as_text=True)
adm, sales, sales2, ship, tech = login('admin'), login('sales'), login('sales2'), login('shipping'), login('repair')
S1, S2 = TK.USERS['sales'], TK.USERS['sales2']
shelf = choices.PLACES[0]
unit = lambda uid: q1('SELECT * FROM units WHERE id=?', uid)
item = lambda uid: unit(uid)['inventory_code'] or f'#{uid}'
def datalist(html, name):
    if name in ('dl-forsale', 'dl-markable'):          # v1.39: Manufacturer → Model → item pickers carry their list as JSON
        key = 'sell' if name == 'dl-forsale' else 'mark'
        return html.split(f'id="pool-{key}"')[1].split('</script>')[0]
    return html.split(f'id="{name}"')[1].split('</datalist>')[0]
free = [r[0] for r in db.execute("""SELECT id FROM units u WHERE status='Active' AND voided_at IS NULL AND serial IS NOT NULL AND inventory_code IS NOT NULL
        AND NOT EXISTS (SELECT 1 FROM core_items k WHERE k.source_unit_id=u.id AND k.stage NOT IN ('Converted to Stock','Returned to Stock','Archived','Voided'))
        AND NOT EXISTS (SELECT 1 FROM stock_marks m WHERE m.unit_id=u.id)
        AND NOT EXISTS (SELECT 1 FROM loaners l WHERE l.unit_id=u.id AND l.status='Open') ORDER BY id LIMIT 3""")]
u1, u2, u3 = free
cl1 = db.execute("SELECT * FROM clients WHERE status='Active' ORDER BY id LIMIT 1").fetchone()

# ---------------- who can use the Sales page actions ----------------
for who in (ship, tech):
    for path in ('/sales/new', '/sales/mark', '/sales/return', f'/sales/clear/{u1}'):
        check(who.post(path, data={'item': item(u1)}, headers=H).status_code == 403, f'{path}: refused for Shipping / Technician')
html = page(sales, '/sales')
check(item(u1) in datalist(html, 'dl-forsale') and item(u1) in datalist(html, 'dl-markable'), 'pickers list an item in stock')

# ---------------- pick by serial, My sales / Everyone ----------------
r = sales.post('/sales/new', data={'item': unit(u1)['serial'], 'customer': cl1['client_code'], 'price': '900', 'rep': S1}, headers=H)
s1 = q1('SELECT * FROM sales WHERE unit_id=?', u1)
check(r.status_code == 302 and s1 and s1['rep'] == 'sales', 'sold, item picked by its serial')   # the test kit's db shows account labels
sales2.post('/sales/new', data={'item': item(u2), 'customer': cl1['client_code'], 'price': '450', 'rep': S2}, headers=H)
s2 = q1('SELECT * FROM sales WHERE unit_id=?', u2)
table = lambda html: html.split('class="tablewrap"')[1].split('</table>')[0]    # the sales table (the return picker lists every sale)
mine = page(sales, '/sales?show=all')
check(s1['code'] in table(mine) and s2['code'] not in table(mine) and 'My sales' in mine, 'Sales: My sales by default')
everyone = table(page(sales, '/sales?show=all&who=all'))
check(s1['code'] in everyone and s2['code'] in everyone, 'Everyone shows all')
check(s2['code'] in table(page(adm, '/sales?show=all')), 'Admins see everyone by default')
html = page(sales, '/sales')
check(item(u1) not in datalist(html, 'dl-forsale') and item(u1) in datalist(html, 'dl-sold'), 'sold item: out of the sale list, in the return list')
check(item(u3) not in datalist(html, 'dl-sold'), 'return list: only sold items')
r = sales.post('/sales/new', data={'item': 'NOT-A-CODE', 'customer': cl1['client_code'], 'price': '1'}, headers=H)
check(r.status_code == 400 and 'Pick the item from the list' in r.get_data(as_text=True), 'unknown item refused')

# ---------------- item page: read-only Sale line ----------------
html = page(sales, f'/unit/{u1}')
check('id="sale"' in html and s1['code'] in html and 'action="/sales' not in html and 'href="/sales"' in html, 'item page: read-only line with a link')
check('id="sale"' not in page(sales, f'/unit/{u3}'), 'item page: nothing while simply for sale')

# ---------------- Return module ----------------
r = sales.post('/sales/return', data={'item': item(u3), 'reason': 'x', 'location': shelf}, headers=H)
check(r.status_code == 400 and 'Pick the item from the list of sold items' in r.get_data(as_text=True), 'return: unsold item refused')
r = sales.post('/sales/return', data={'item': item(u1), 'reason': '', 'location': shelf}, headers=H)
check(r.status_code == 400 and 'Say why' in r.get_data(as_text=True) and q1('SELECT status FROM sales WHERE id=?', s1['id'])[0] == 'To ship', 'return: reason required')
r = sales.post('/sales/return', data={'item': item(u1) + ' · ' + (unit(u1)['product_raw'] or ''), 'reason': 'customer cancelled', 'location': shelf}, headers=H)
check(r.status_code == 302 and q1('SELECT status FROM sales WHERE id=?', s1['id'])[0] == 'Returned' and unit(u1)['status'] == 'Active', 'returned from the Sales page')
check(item(u1) not in datalist(page(sales, '/sales'), 'dl-sold'), 'returned item leaves the return list')

# ---------------- Mark module ----------------
r = sales.post('/sales/mark', data={'item': item(u3), 'kind': 'reserved', 'customer': ''}, headers=H)
check(r.status_code == 400 and 'Pick the customer' in r.get_data(as_text=True), 'reserve needs a customer')
sales.post('/sales/mark', data={'item': item(u3), 'kind': 'reserved', 'customer': cl1['client_code'], 'rep': S1}, headers=H)
check(q1('SELECT kind FROM stock_marks WHERE unit_id=?', u3)[0] == 'reserved', 'reserved from the Sales page')
r = sales.post('/sales/mark', data={'item': item(u3), 'kind': 'nfs', 'reason': 'demo'}, headers=H)
check(r.status_code == 400 and q1('SELECT kind FROM stock_marks WHERE unit_id=?', u3)[0] == 'reserved', 'already marked: clear first')
sales.post(f'/sales/clear/{u3}', headers=H)
check(q1('SELECT * FROM stock_marks WHERE unit_id=?', u3) is None, 'cleared from the Sales page')

# ---------------- Shipping: quick Shipped for customer repairs ----------------
rts = db.execute("SELECT * FROM customer_repairs WHERE stage='Ready to Ship' AND voided_at IS NULL").fetchall()
check(rts, 'demo data has a repair ready to ship')
t = rts[0]
html = page(ship, '/shipping?tab=outbound')
check(f'action="/repairs/{t["id"]}/note"' in html and 'name="tracking_number"' in html, 'Shipping: quick Shipped form on ready repairs')
check(f'action="/repairs/{t["id"]}/note"' not in page(sales, '/shipping?tab=outbound'), 'Sales: no Shipped form on repairs')
r = ship.post(f"/repairs/{t['id']}/note", data={'back': '/shipping?tab=outbound', 'status': 'Shipped', 'carrier': 'FedEx', 'tracking_number': ''}, headers=H)
check(q1('SELECT stage FROM customer_repairs WHERE id=?', t['id'])[0] == 'Ready to Ship' and r.headers['Location'].endswith('/shipping?tab=outbound'), 'tracking required, back to the queue')
r = ship.post(f"/repairs/{t['id']}/note", data={'back': '/shipping?tab=outbound', 'status': 'Shipped', 'carrier': 'FedEx', 'tracking_number': '7788 9900'}, headers=H)
x = q1('SELECT * FROM customer_repairs WHERE id=?', t['id'])
check(x['stage'] == 'Shipped' and x['carrier'] == 'FedEx' and x['tracking_number'] == '7788 9900' and x['shipped_at'], 'repair shipped with carrier and tracking')
check(r.headers['Location'].endswith('/shipping?tab=outbound'), 'comes back to the queue')
lg = q1("SELECT * FROM repair_log WHERE repair_id=? ORDER BY id DESC LIMIT 1", t['id'])
check(lg and 'Shipped by FedEx, tracking 7788 9900' in (lg['text'] or ''), 'ticket update in the work log')
r = ship.post(f"/repairs/{t['id']}/note", data={'back': 'https://evil.example/', 'note': 'x'}, headers=H)
check('evil' not in r.headers['Location'], 'back only goes to the Shipping queue')

# ---------------- one Recently shipped list ----------------
import time; time.sleep(1.1)   # so the two shipments have different times
ship.post(f"/sales/{s2['id']}/ship", data={'carrier': 'UPS', 'tracking': '1ZQUICK'}, headers=H)
html = page(ship, '/shipping?tab=outbound')
recent = html.split('Recently shipped')[1]
check(html.count('Recently shipped') == 1 and '7788 9900' in recent and '1ZQUICK' in recent and s2['code'] in recent and (x['inventory_code'] or x['rma']) in recent,
      'one Recently shipped list with both kinds')
check(recent.index('1ZQUICK') < recent.index('7788 9900'), 'newest first')
check('Stock orders shipped recently' not in html, 'no second list')

db.close()
print('FAILS:', len(fails))
sys.exit(1 if fails else 0)
