"""v1.35 tests: a reason is required to reopen a closed repair ticket; expected arrivals (Shipping → Inbound): add a
purchase or a customer repair, Receive fills + New Inventory, part and full receiving, edit, cancel, who can do what,
and the "also coming back" list.
Usage: python test135.py <app dir> <db>"""
import os, re, sys
appdir, dbfile = sys.argv[1:3]
os.environ.update(CCM_DB_PATH=dbfile, CCM_SECRET='x' * 32, CCM_SECURE_COOKIES='0', CCM_USERS_FILE=os.devnull)
for k in ('CCM_MAIL_TENANT_ID', 'CCM_MAIL_CLIENT_ID', 'CCM_MAIL_CLIENT_SECRET', 'CCM_MAIL_FROM'):
    os.environ.pop(k, None)
sys.path.insert(0, appdir); os.chdir(appdir)
import app as A, auth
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

# ---------------- reopen needs a reason ----------------
t = q1("SELECT * FROM customer_repairs WHERE stage='Closed' AND voided_at IS NULL ORDER BY id LIMIT 1")
html = page(adm, f"/repairs/{t['id']}")
check('name="reopen_reason"' in html and 'reopen it with a reason' in html, 'closed ticket: reason box for Admins')
check('name="reopen_reason"' not in page(sales, f"/repairs/{t['id']}"), 'Sales: no reopen box')
adm.post(f"/repairs/{t['id']}/note", data={'status': 'In Repair', 'note': ''}, headers=H)
check(q1('SELECT stage FROM customer_repairs WHERE id=?', t['id'])[0] == 'Closed' and any('Say why' in m for m in flashes(adm)), 'reopen without a reason refused')
adm.post(f"/repairs/{t['id']}/move", data={'stage': 'In Repair'}, headers=H)
check(q1('SELECT stage FROM customer_repairs WHERE id=?', t['id'])[0] == 'Closed', 'old move route refused too')
adm.post(f"/repairs/{t['id']}/note", data={'status': 'In Repair', 'reopen_reason': 'Same fault <again>'}, headers=H)
x = q1('SELECT * FROM customer_repairs WHERE id=?', t['id'])
check(x['stage'] == 'In Repair' and x['resolution'] is None, 'reopened with a reason')
lg = q1("SELECT text FROM repair_log WHERE repair_id=? ORDER BY id DESC LIMIT 1", t['id'])[0]
check('Reopened. Reason: Same fault &lt;again&gt;' in lg, f'reason in the work log (escaped): {lg}')
adm.post(f"/repairs/{t['id']}/note", data={'status': 'Closed', 'resolution': 'Repaired'}, headers=H)
adm.post(f"/repairs/{t['id']}/move", data={'stage': 'Ready to Ship', 'reopen_reason': 'Ship again'}, headers=H)
check(q1('SELECT stage FROM customer_repairs WHERE id=?', t['id'])[0] == 'Ready to Ship' and 'Reopened. Reason: Ship again' in
      q1("SELECT text FROM repair_log WHERE repair_id=? ORDER BY id DESC LIMIT 1", t['id'])[0], 'move route with a reason')

# ---------------- expected arrivals ----------------
check(tech.get('/shipping/arrivals/new').status_code == 403 and tech.get('/shipping?tab=inbound').status_code == 403, 'technicians: no access')
html = page(sales, '/shipping?tab=inbound')
check('Expected arrivals' in html and 'href="/shipping/arrivals/new"' in html and 'Also coming back' in html, 'Inbound tab')
loan = q1("SELECT code FROM loaners WHERE status='Open' LIMIT 1")
check(loan is None or loan[0] in html, 'open loans listed as coming back')
owed = q1("SELECT code FROM owed_cores WHERE status='Open' LIMIT 1")
check(owed is None or owed[0] in html, 'open owed cores listed as coming back')

p = q1('SELECT * FROM products WHERE active=1 AND manufacturer IS NOT NULL ORDER BY id LIMIT 1')
base = {'kind': 'purchase', 'vendor': 'Demo Parts Co', 'po': 'PO-5001', 'expected_date': '2026-12-20', 'carrier': 'UPS', 'tracking': '1ZDEMO9'}
r = sales.post('/shipping/arrivals/new', data=dict(base, vendor=''), headers=H)
check(r.status_code == 400 and 'which vendor' in r.get_data(as_text=True), 'vendor required')
r = sales.post('/shipping/arrivals/new', data=dict(base, l_model=['C5-1'], l_qty=['0'], l_type=['CC']), headers=H)
check(r.status_code == 400 and 'quantity' in r.get_data(as_text=True) and 'value="C5-1"' in r.get_data(as_text=True), 'bad qty refused, lines kept')
r = sales.post('/shipping/arrivals/new', data=dict(base, l_model=['X'], l_manufacturer=['Nope Inc'], l_qty=['1'], l_type=['CC']), headers=H)
check(r.status_code == 400, 'unlisted manufacturer refused')
r = sales.post('/shipping/arrivals/new', data=dict(base, l_type=['CC', 'CR', 'CC'], l_manufacturer=[p['manufacturer'], '', ''], l_model=[p['model'], 'Old probe', ''],
                                                   **{'product_id[]': [str(p['id']), '', '']}, l_serial=['', 'DMCORE77', ''], l_qty=['3', '1', '1'], l_cost=['120', '', '']), headers=H)
a = q1('SELECT * FROM arrivals ORDER BY id DESC LIMIT 1')
check(r.status_code == 302 and a['code'] == f"EA-{a['id']:05d}" and a['status'] == 'Expected' and a['po'] == 'PO-5001', 'purchase arrival added')
lines = db.execute('SELECT * FROM arrival_lines WHERE arrival_id=? ORDER BY id', (a['id'],)).fetchall()
check(len(lines) == 2 and lines[0]['qty'] == 3 and lines[0]['product_id'] == p['id'] and lines[0]['cost'] == 120 and lines[1]['type'] == 'CR', 'two lines (blank one ignored)')
html = page(sales, '/shipping?tab=inbound')
check(a['code'] in html and '0 of 4' in html and 'Demo Parts Co' in html, 'listed on the Inbound tab')
check('href="/inventory/new?arrival=' not in page(sales, f"/shipping/arrivals/{a['id']}") and 'href="/inventory/new?arrival=' in page(ship, f"/shipping/arrivals/{a['id']}"),
      'Receive button only with receiving rights')
check('$120.00' not in page(ship, f"/shipping/arrivals/{a['id']}") and '$120.00' in page(sales, f"/shipping/arrivals/{a['id']}"), 'unit cost only for cost roles')

# receive 2 of the 3 stock units now
html = page(ship, f"/inventory/new?arrival={a['id']}")
check(html.count('name="arrival_line[]" value="') == 4 and a['code'] in html and 'PO PO-5001' in html, 'Receive: 4 rows filled in')
check(html.count(f'name="arrival_line[]" value="{lines[0]["id"]}"') == 3 and 'value="DMCORE77"' in html, 'rows per unit, serial carried')
def row(line, typ, model, serial, loc, mfr='', pid='', customer='', rma=''):
    return dict(type=typ, manufacturer=mfr, product=model, serial=serial, location=loc, cost='', condition='Used', notes='', customer=customer,
                rma=rma, technician='', received_date='', product_id=pid, arrival_line=str(line))
def post_rows(cl, aid, rows):
    data = {'arrival_id': str(aid)}
    for k in rows[0]:
        data[k + '[]'] = [r[k] for r in rows]
    return cl.post('/inventory/new', data=data, headers=H)
r = post_rows(ship, a['id'], [row(lines[0]['id'], 'CC', p['model'], 'DMEA0001', 'A1', p['manufacturer'], str(p['id'])),
                               row(lines[0]['id'], 'CC', p['model'], 'DMEA0002', 'A1', p['manufacturer'], str(p['id']))])
a2 = q1('SELECT * FROM arrivals WHERE id=?', a['id'])
check(r.status_code == 302 and a2['status'] == 'Part received' and q1('SELECT received_qty FROM arrival_lines WHERE id=?', lines[0]['id'])[0] == 2,
      'part received')
got = [x[0] for x in db.execute('SELECT code FROM arrival_received WHERE arrival_id=?', (a['id'],))]
check(len(got) == 2 and all(q1('SELECT id FROM units WHERE inventory_code=?', g_) for g_ in got), 'new stock codes linked')
html = page(ship, f"/inventory/new?arrival={a['id']}")
check(html.count('name="arrival_line[]" value="') == 2, 'next Receive: only what is left (2 rows)')
r = post_rows(ship, a['id'], [row(lines[0]['id'], 'CC', p['model'], 'DMEA0003', 'A2', p['manufacturer'], str(p['id'])),
                               row(lines[1]['id'], 'CR', 'Old probe', 'DMCORE77', 'T1')])
check(q1('SELECT status FROM arrivals WHERE id=?', a['id'])[0] == 'Received', 'fully received')
html = page(sales, f"/shipping/arrivals/{a['id']}")
check('Received as' in html and '3 of 3' in html and '1 of 1' in html and 'Received 2' in html, 'detail: received items and log')
check(a['code'] not in page(sales, '/shipping?tab=inbound'), 'received arrival leaves the Inbound list')
r = ship.get(f"/inventory/new?arrival={a['id']}")
check(r.status_code == 302, 'cannot receive it again')

# a problem on the receiving form keeps the arrival
a3 = None
sales.post('/shipping/arrivals/new', data=dict(base, po='PO-5002', l_type=['CC'], l_manufacturer=[''], l_model=['Mystery'], **{'product_id[]': ['']}, l_qty=['1']), headers=H)
a3 = q1('SELECT * FROM arrivals ORDER BY id DESC LIMIT 1')
l3 = q1('SELECT id FROM arrival_lines WHERE arrival_id=?', a3['id'])[0]
r = post_rows(ship, a3['id'], [row(l3, 'CC', 'Mystery', 'DMX1', 'Shelf 99')])
check(r.status_code == 400 and a3['code'] in r.get_data(as_text=True) and f'value="{l3}"' in r.get_data(as_text=True), 'receiving problem: form back with the arrival')
check(q1('SELECT status FROM arrivals WHERE id=?', a3['id'])[0] == 'Expected', 'nothing ticked off on a problem')

# edit and cancel
sales.post(f"/shipping/arrivals/{a3['id']}/edit", data={'vendor': 'Demo Parts Co', 'po': 'PO-5002B', 'expected_date': '2026-12-24', 'carrier': 'FedEx', 'tracking': '7788', 'notes': ''}, headers=H)
check(q1('SELECT po, carrier FROM arrivals WHERE id=?', a3['id'])[:] == ('PO-5002B', 'FedEx') and 'PO #: PO-5002 → PO-5002B' in page(sales, f"/shipping/arrivals/{a3['id']}"), 'edit logged')
sales.post(f"/shipping/arrivals/{a3['id']}/cancel", data={'reason': ''}, headers=H)
check(q1('SELECT status FROM arrivals WHERE id=?', a3['id'])[0] == 'Expected', 'cancel needs a reason')
sales.post(f"/shipping/arrivals/{a3['id']}/cancel", data={'reason': 'Vendor cancelled the order'}, headers=H)
check(q1('SELECT status, close_reason FROM arrivals WHERE id=?', a3['id'])[:] == ('Cancelled', 'Vendor cancelled the order'), 'cancelled')

# customer repair on its way
cust = q1('SELECT * FROM clients WHERE voided_at IS NULL ORDER BY id LIMIT 1')
label = f"{cust['client_code']} · {cust['name']}"
used_rma = q1('SELECT rma FROM customer_repairs LIMIT 1')[0]
r = sales.post('/shipping/arrivals/new', data={'kind': 'repair', 'customer': 'Nobody', 'l_model': ['C5-1']}, headers=H)
check(r.status_code == 400 and 'customer' in r.get_data(as_text=True), 'repair: customer required')
r = sales.post('/shipping/arrivals/new', data={'kind': 'repair', 'customer': label, 'rma': used_rma, 'l_model': ['C5-1']}, headers=H)
check(r.status_code == 400 and 'already used' in r.get_data(as_text=True), 'repair: RMA already used refused')
sales.post('/shipping/arrivals/new', data={'kind': 'repair', 'customer': label, 'rma': 'RMA-EA-77', 'l_manufacturer': ['Philips'], 'l_model': ['C5-1'],
                                           'l_serial': ['DMCUST1'], 'expected_date': '2026-12-15'}, headers=H)
ar = q1('SELECT * FROM arrivals ORDER BY id DESC LIMIT 1')
check(ar['kind'] == 'repair' and ar['client_id'] == cust['id'] and q1('SELECT type, qty FROM arrival_lines WHERE arrival_id=?', ar['id'])[:] == ('RP', 1), 'repair arrival added')
lr = q1('SELECT id FROM arrival_lines WHERE arrival_id=?', ar['id'])[0]
html = page(ship, f"/inventory/new?arrival={ar['id']}")
check(f'value="{label}"' in html and 'value="RMA-EA-77"' in html and 'value="DMCUST1"' in html, 'Receive: RP row with customer, RMA, serial')
post_rows(ship, ar['id'], [row(lr, 'RP', 'C5-1', 'DMCUST1', 'Repair', 'Philips', customer=label, rma='RMA-EA-77')])
tk = q1("SELECT * FROM customer_repairs WHERE rma='RMA-EA-77'")
check(tk and tk['client_id'] == cust['id'] and q1('SELECT status FROM arrivals WHERE id=?', ar['id'])[0] == 'Received', 'repair ticket created, arrival received')
check(f'/repairs/{tk["id"]}' in page(sales, f"/shipping/arrivals/{ar['id']}"), 'detail links the ticket')

before = q1('SELECT COUNT(*) FROM error_log')[0]
for cl in (adm, sales, ship):
    for pth in ['/shipping?tab=inbound', f"/shipping/arrivals/{a['id']}", f"/shipping/arrivals/{a3['id']}", '/shipping/arrivals/new', '/shipping/arrivals/new?kind=repair']:
        check(cl.get(pth).status_code == 200, f'opens {pth}')
check(q1('SELECT COUNT(*) FROM error_log')[0] == before, 'no errors logged')
print(f'FAILS: {len(fails)}')
