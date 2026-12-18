"""v1.38 tests: loaners on customer repair tickets (Customer needs a loaner on + New Repair Ticket and on the ticket, Loan out a
stock item from the ticket, Shipping → Outbound Loaners to ship and Shipped, the late warning and the Loaner column), the
rep's email when their sale ships, stock requests ticked off on receiving, and overdue expected arrivals (red + Home tile).
Usage: python test138.py <app dir> <db>"""
import json, os, re, sys
appdir, dbfile = sys.argv[1:3]
os.environ.update(CCM_DB_PATH=dbfile, CCM_SECRET='x' * 32, CCM_SECURE_COOKIES='0', CCM_USERS_FILE=os.devnull)
for k in ('CCM_MAIL_TENANT_ID', 'CCM_MAIL_CLIENT_ID', 'CCM_MAIL_CLIENT_SECRET', 'CCM_MAIL_FROM', 'CCM_MAIL_MODE', 'CCM_MAIL_SECRET_EXPIRES'):
    os.environ.pop(k, None)
sys.path.insert(0, appdir); os.chdir(appdir)
import app as A, auth, choices, mail
import testkit as TK
TK.install(A, auth)
c = TK.conn()
for u, r, e in [('admin', 'Admin', None), ('sales', 'Sales', 'rep@ccmed.example'), ('shipping', 'Shipping', None), ('repair', 'Technician', None)]:
    try: auth.create_user(c, u, TK.PASSWORD, u.title(), roles=r)
    except ValueError: pass
    c.execute('UPDATE users SET email=?, email_asked=1 WHERE username=?', (e, u))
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
shelf = choices.PLACES[0]
unit = lambda uid: q1('SELECT * FROM units WHERE id=?', uid)

# A fake Microsoft, so emails are captured and nothing leaves the machine
mail.ASYNC = False
calls = []
def fake_http(method, url, data=None, headers=None):
    calls.append({'url': url, 'data': data})
    return (200, json.dumps({'access_token': 't', 'expires_in': 3600})) if 'login.' in url else (202, '')
mail._http = fake_http
os.environ.update(CCM_MAIL_TENANT_ID='t', CCM_MAIL_CLIENT_ID='c', CCM_MAIL_CLIENT_SECRET='s', CCM_MAIL_FROM='inventory@ccmed.example')
def sent():
    return [json.loads(x['data']) for x in calls if 'graph.microsoft.com' in x['url']]

cl1 = db.execute("SELECT * FROM clients WHERE status='Active' ORDER BY id LIMIT 1").fetchone()
free = [r[0] for r in db.execute("""SELECT id FROM units u WHERE status='Active' AND voided_at IS NULL AND inventory_code IS NOT NULL
        AND NOT EXISTS (SELECT 1 FROM core_items k WHERE k.source_unit_id=u.id AND k.stage NOT IN ('Converted to Stock','Returned to Stock','Archived','Voided'))
        AND NOT EXISTS (SELECT 1 FROM stock_marks m WHERE m.unit_id=u.id) ORDER BY id LIMIT 3""")]
u1, u2, u3 = free

# ---------------- + New Repair Ticket with "Customer needs a loaner" ----------------
check('name="loaner"' in page(sales, '/repairs/new'), 'new ticket form: loaner tick')
r = sales.post('/repairs/new', data={'kind': 'customer', 'customer': cl1['client_code'], 'manufacturer': '', 'model': 'Test probe', 'serial': 'DMLOAN1',
               'received_date': '2026-12-01', 'loaner': '1'}, headers=H)
t = q1("SELECT * FROM customer_repairs WHERE serial='DMLOAN1'")
check(t and t['loaner_requested'] == 1, 'ticket created with a loaner needed')
html = page(sales, f"/repairs/{t['id']}")
check('id="loaner"' in html and 'The customer needs a loaner' in html and 'action="/repairs/%d/loaner"' % t['id'] in html, 'ticket: Loaner box with the form')
check(unit(u1)['inventory_code'] in html.split('id="dl-loanable"')[1].split('</datalist>')[0], 'stock items offered')
html = page(sales, '/repairs?queue=open')
check(re.search(r'data-col="loaner"><span class="pill yellow">needed', html), 'list: Loaner column shows needed')
check('id="loaner"' not in page(tech, f"/repairs/{t['id']}"), 'technician: no Loaner box')
check(tech.post(f"/repairs/{t['id']}/loaner", data={'item': unit(u1)['inventory_code']}, headers=H).status_code == 403, 'technician cannot loan out')
sales.post(f"/repairs/{t['id']}/loaner-request", headers=H)
check(q1('SELECT loaner_requested FROM customer_repairs WHERE id=?', t['id'])[0] == 0, 'switched off')
sales.post(f"/repairs/{t['id']}/loaner-request", headers=H)
check(q1('SELECT loaner_requested FROM customer_repairs WHERE id=?', t['id'])[0] == 1, 'switched back on')

# ---------------- Loan out from the ticket ----------------
sales.post('/sales/mark', data={'item': unit(u3)['inventory_code'], 'kind': 'reserved', 'customer': cl1['client_code']}, headers=H)
sales.post(f"/repairs/{t['id']}/loaner", data={'item': unit(u3)['inventory_code']}, headers=H)
check(q1("SELECT COUNT(*) FROM loaners WHERE repair_id=?", t['id'])[0] == 0 and any('Pick the item' in m for m in flashes(sales)), 'reserved item refused')
shelf_before = unit(u1)['physical_location']
sales.post(f"/repairs/{t['id']}/loaner", data={'item': unit(u1)['inventory_code'], 'due_date': '2027-01-15'}, headers=H)
l = q1("SELECT * FROM loaners WHERE repair_id=?", t['id'])
check(l and l['ship_status'] == 'To ship' and l['client_id'] == cl1['id'] and l['unit_id'] == u1 and l['due_date'] == '2027-01-15', 'loan created for the ticket')
check(unit(u1)['status'] == 'On loan' and unit(u1)['physical_location'] == shelf_before, 'item On loan, still on its shelf')
check('going out' in q1("SELECT text FROM repair_log WHERE repair_id=? ORDER BY id DESC LIMIT 1", t['id'])[0], 'ticket work log')
sales.post(f"/repairs/{t['id']}/loaner", data={'item': unit(u2)['inventory_code']}, headers=H)
check(q1("SELECT COUNT(*) FROM loaners WHERE repair_id=?", t['id'])[0] == 1, 'one loaner at a time')
html = page(sales, f"/repairs/{t['id']}")
check(l['code'] in html and 'waiting in Shipping' in html and 'action="/repairs/%d/loaner"' % t['id'] not in html, 'ticket shows the loan')
check(l['code'] not in page(ship, '/shipping?tab=inbound').split('Also coming back')[1], 'not "coming back" before it ships')

# ---------------- Shipping → Outbound ----------------
html = page(ship, '/shipping?tab=outbound')
check('Loaners to ship' in html and l['code'] in html and f"/loaners/{l['id']}/ship" in html and (shelf_before or '') in html, 'Loaners to ship with the Shipped form')
check(f"/loaners/{l['id']}/ship" not in page(sales, '/shipping?tab=outbound'), 'Sales: no Shipped form')
check(sales.post(f"/loaners/{l['id']}/ship", data={'carrier': 'UPS', 'tracking': '1Z'}, headers=H).status_code == 403, 'Sales cannot mark shipped')
ship.post(f"/loaners/{l['id']}/ship", data={'carrier': 'UPS', 'tracking': '', 'back': '/shipping?tab=outbound'}, headers=H)
check(q1('SELECT ship_status FROM loaners WHERE id=?', l['id'])[0] == 'To ship', 'tracking required')
r = ship.post(f"/loaners/{l['id']}/ship", data={'carrier': 'UPS', 'tracking': '1ZLOAN', 'back': '/shipping?tab=outbound'}, headers=H)
x = q1('SELECT * FROM loaners WHERE id=?', l['id'])
check(x['ship_status'] == 'Shipped' and x['tracking'] == '1ZLOAN' and unit(u1)['physical_location'] == 'Loan' and r.headers['Location'].endswith('/shipping?tab=outbound'), 'loaner shipped')
check('Loaner %s shipped by UPS' % l['code'] in q1("SELECT text FROM repair_log WHERE repair_id=? ORDER BY id DESC LIMIT 1", t['id'])[0], 'ticket work log: shipped')
html = page(ship, '/shipping?tab=outbound')
check('1ZLOAN' in html.split('Recently shipped')[1], 'in Recently shipped')
check(l['code'] in page(ship, '/shipping?tab=inbound').split('Also coming back')[1], 'now "coming back"')

# ---------------- late: the repair shipped back, the loaner is still out ----------------
db.execute("UPDATE customer_repairs SET stage='Ready to Ship' WHERE id=?", (t['id'],)); db.commit()
ship.post(f"/repairs/{t['id']}/note", data={'status': 'Shipped', 'carrier': 'FedEx', 'tracking_number': 'FX1'}, headers=H)
html = page(sales, f"/repairs/{t['id']}")
check('get the loaner back' in html, 'ticket: red reminder')
check(re.search(r'data-col="loaner"><a href="/loaners/%d"[^>]*a23b3b' % l['id'], page(sales, '/repairs?queue=all')) and 'get it back' in page(sales, '/repairs?queue=all'), 'list: red, get it back')
sales.post(f"/loaners/{l['id']}/return", data={'location': shelf, 'returned_date': '2026-12-18'}, headers=H)
check(q1('SELECT status FROM loaners WHERE id=?', l['id'])[0] == 'Returned', 'loaner returned')
check('get the loaner back' not in page(sales, f"/repairs/{t['id']}") and 'Earlier loaners' in page(sales, f"/repairs/{t['id']}"), 'reminder cleared')

# ---------------- the rep's email when their sale ships ----------------
sales.post('/sales/new', data={'item': unit(u2)['inventory_code'], 'customer': cl1['client_code'], 'price': '10', 'rep': TK.USERS['sales']}, headers=H)
s = q1('SELECT * FROM sales WHERE unit_id=?', u2)
calls.clear()
ship.post(f"/sales/{s['id']}/ship", data={'carrier': 'UPS', 'tracking': '1ZSALE'}, headers=H)
m = sent()
check(len(m) == 1 and m[0]['message']['toRecipients'][0]['emailAddress']['address'] == 'rep@ccmed.example'
      and s['code'] in m[0]['message']['subject'] and '1ZSALE' in m[0]['message']['body']['content'], 'rep emailed when the sale ships')

# ---------------- stock requests ticked off on receiving ----------------
p = db.execute("SELECT * FROM products WHERE active=1 AND category LIKE '%probe%' ORDER BY id LIMIT 1").fetchone() or db.execute("SELECT * FROM products WHERE active=1 ORDER BY id LIMIT 1").fetchone()
sales.post(f"/products/{p['id']}/request-item", data={'note': 'need one'}, headers=H)
open_before = q1("SELECT COUNT(*) FROM stock_requests WHERE product_id=? AND status='Open'", p['id'])[0]
oldest = q1("SELECT id FROM stock_requests WHERE product_id=? AND status='Open' ORDER BY id LIMIT 1", p['id'])
check(open_before >= 1, 'stock request opened')
calls.clear()
data = {'type[]': ['CC'], 'manufacturer[]': [p['manufacturer']], 'product[]': [p['model']], 'serial[]': ['DMREQ0001'], 'location[]': [shelf],
        'cost[]': [''], 'condition[]': ['Used'], 'notes[]': [''], 'customer[]': [''], 'rma[]': [''], 'technician[]': [''], 'received_date[]': [''],
        'product_id[]': [str(p['id'])]}
r = adm.post('/inventory/new', data=data, headers=H)
check(r.status_code == 302 and q1("SELECT COUNT(*) FROM stock_requests WHERE product_id=? AND status='Open'", p['id'])[0] == open_before - 1
      and q1('SELECT status FROM stock_requests WHERE id=?', oldest['id'])[0] == 'Closed', 'oldest open request ticked off')
check(any('ticked off' in m for m in flashes(adm)), 'flash says so')
check(any('Stock request closed' in x['message']['subject'] for x in sent()), 'requester emailed')

# ---------------- overdue arrivals ----------------
ship.post('/shipping/arrivals/new', data={'kind': 'purchase', 'vendor': 'Late Vendor', 'po': 'PO-LATE', 'expected_date': '2020-01-01',
          'l_type': ['CC'], 'l_model': ['Something'], 'l_qty': ['1']}, headers=H)
check(q1("SELECT COUNT(*) FROM arrivals WHERE po='PO-LATE'")[0] == 1, 'late arrival added')
html = page(ship, '/shipping?tab=inbound')
check('overdue' in html and 'a23b3b' in html.split('PO-LATE')[0].split('<tr>')[-1] + html.split('PO-LATE')[1].split('</tr>')[0], 'red on the Inbound tab')
check('Arrivals overdue' in page(ship, '/') and 'Arrivals overdue' not in page(tech, '/'), 'Home tile (not for technicians)')

db.close()
print('FAILS:', len(fails))
sys.exit(1 if fails else 0)
