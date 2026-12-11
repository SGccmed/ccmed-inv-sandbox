"""v1.31 tests: owed cores (OC-), cores owed to vendors (VO-), returns to vendors (VR-): pages, who can see them, sidebar,
reminder emails to staff only (15 / 30 days, final on the due date or day 45), ticking by hand, Mark received with a core
repair ticket, close / reopen, vendor steps (tracking and credit memo required).
Usage: python test131.py <app dir> <db>"""
import json, os, sys
from datetime import date, timedelta
appdir, dbfile = sys.argv[1:3]
os.environ.update(CCM_DB_PATH=dbfile, CCM_SECRET='x' * 32, CCM_SECURE_COOKIES='0', CCM_USERS_FILE=os.devnull)
for k in ('CCM_MAIL_TENANT_ID', 'CCM_MAIL_CLIENT_ID', 'CCM_MAIL_CLIENT_SECRET', 'CCM_MAIL_FROM', 'CCM_MAIL_MODE'):
    os.environ.pop(k, None)
sys.path.insert(0, appdir); os.chdir(appdir)
import app as A, auth, mail, owed
import testkit as TK  # random test accounts and password for this run (testkit.py)
TK.install(A, auth)
c = TK.conn()
for u, r, name in [('sgascoine', 'SuperAdmin', 'Owner'), ('admin', 'Admin', 'Ada Admin'), ('sales', 'Sales', 'Dana Sales'),
                   ('sales2', 'Sales', 'Other Sales'), ('shipping', 'Shipping', 'Sam Ship'), ('repair', 'Technician', 'Riley Repair')]:
    try: auth.create_user(c, u, TK.PASSWORD, name, roles=r)
    except ValueError: pass
for u, e in [('admin', 'ada@ccmed.example'), ('sales', 'dana@ccmed.example'), ('sales2', 'other@ccmed.example'), ('repair', 'riley@ccmed.example')]:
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
owed._last_check = 9e18          # no automatic checks during the test; check_reminders() is called directly
today = date.today()
ago = lambda n: (today - timedelta(days=n)).isoformat()

cust = q1("SELECT id, client_code, name FROM clients ORDER BY id LIMIT 1")
db.execute("UPDATE clients SET account_owner='sales' WHERE id=?", (cust['id'],)); db.commit()
label = f"{cust['client_code']} · {cust['name']}"
ticket = q1("SELECT id, inventory_code, rma FROM customer_repairs ORDER BY id LIMIT 1")

# ---- who sees what ----
for cl, who in [(adm, 'Admin'), (sales, 'Sales'), (ship, 'Shipping'), (sa, 'SuperAdmin')]:
    html = page(cl, '/owed-cores')
    check('<h1 style="margin-bottom:4px">Owed cores</h1>' in html and 'href="/owed-cores"' in html and 'href="/vendor-returns"' in html,
          f'{who}: Owed cores page and both sidebar links')
check(tech.get('/owed-cores').status_code == 403 and tech.get('/vendor-returns').status_code == 403, 'technicians: no access')
check('href="/owed-cores"' not in page(tech, '/'), 'technicians: no sidebar link')
html = page(ship, '/owed-cores')
i = html.find('data-sec="shipping"')
check(i > 0 and html.find('href="/owed-cores"', i) > 0 and html.find('href="/vendor-returns"', i) > 0, 'links sit in the Shipping group')

# ---- new owed core ----
r = sales.post('/owed-cores/new', data={'customer': 'Nobody Real', 'model': 'C5-1'}, headers=H)
check(r.status_code == 400 and 'Pick the customer' in r.get_data(as_text=True) and 'value="C5-1"' in r.get_data(as_text=True),
      'unknown customer refused, form kept')
r = sales.post('/owed-cores/new', data={'customer': label, 'model': 'C5-1', 'repair': 'RP-000000-999'}, headers=H)
check(r.status_code == 400 and 'No repair ticket' in r.get_data(as_text=True), 'unknown repair ticket refused')
r = sales.post('/owed-cores/new', data={'customer': label, 'model': 'C5-1', 'owed_date': ago(1), 'due_date': ago(5)}, headers=H)
check(r.status_code == 400 and 'before the day it was owed' in r.get_data(as_text=True), 'due before owed refused')
r = sales.post('/owed-cores/new', data={'customer': label, 'model': 'Philips C5-1', 'serial': 'DMOC001', 'po': 'PO-77', 'rma': '7228c',
                                         'repair': (ticket['rma'] or ticket['inventory_code']).lower(), 'owed_date': ago(16), 'notes': 'Exchange'}, headers=H)
o = q1("SELECT * FROM owed_cores ORDER BY id DESC LIMIT 1")
check(r.status_code == 302 and o['code'] == f"OC-{o['id']:05d}" and o['client_id'] == cust['id'] and o['repair_id'] == ticket['id']
      and o['status'] == 'Open' and o['rma'] == '7228c' and o['owed_date'] == ago(16), 'owed core created with customer, repair link (RMA, any capitals)')
oid = o['id']
html = page(sales, f'/owed-cores/{oid}')
check(o['code'] in html and 'Mark received' in html and 'Close without the core' in html and 'name="rem15_at"' in html, 'record page')
check('Reminder emails start once email is set up' in page(sales, '/owed-cores'), 'list says emails wait for email setup')
html = page(sales, '/owed-cores')
n_open = q1("SELECT COUNT(*) FROM owed_cores WHERE status='Open'")[0]
check(o['code'] in html and f'>Open ({n_open})<' in html, 'listed under Open')
check('<span class="ccm-count ' in html and 'title="Open owed cores' in html and f'>{n_open}</span>' in html, 'sidebar count')

# ---- reminders: nothing without email setup ----
check(owed.check_reminders(TK.conn) == 0 and q1('SELECT rem15_at FROM owed_cores WHERE id=?', oid)[0] is None, 'no email setup: nothing sent or stamped')
os.environ.update(CCM_MAIL_TENANT_ID='t', CCM_MAIL_CLIENT_ID='c', CCM_MAIL_CLIENT_SECRET='s', CCM_MAIL_FROM='inventory@ccmed.example')
sent = []
mail._http = lambda m, u, d=None, h=None: (200, json.dumps({'access_token': 'x', 'expires_in': 3600})) if 'login.' in u else (sent.append(json.loads(d)) or (202, ''))
n = owed.check_reminders(TK.conn, 'http://localhost/')
o = q1('SELECT * FROM owed_cores WHERE id=?', oid)
to = sorted(x['emailAddress']['address'] for x in sent[0]['message']['toRecipients']) if sent else []
check(n == 1 and o['rem15_at'] and not o['rem30_at'] and not o['remfinal_at'], '15-day reminder sent and stamped')
check(to == ['ada@ccmed.example', 'dana@ccmed.example'], f"to the customer's rep and Admins only: {to}")
subj = sent[0]['message']['subject'] if sent else ''
body = sent[0]['message']['body']['content'] if sent else ''
check('15-day reminder' in subj and o['code'] in subj and cust['name'] in subj and '[STAGING]' in subj, f'subject: {subj}')
check('7228c' in body and '/owed-cores/' in body and 'still owes us a core' in body, 'email body: RMA, link')
sent.clear()
check(owed.check_reminders(TK.conn, 'http://localhost/') == 0 and not sent, 'each reminder only once')
check('15-day reminder emailed to' in page(sales, f'/owed-cores/{oid}'), 'logged on the record')
# 35 days owed, due date in 5 days: the 30-day one
db.execute('UPDATE owed_cores SET owed_date=?, due_date=? WHERE id=?', (ago(35), (today + timedelta(days=5)).isoformat(), oid)); db.commit()
owed.check_reminders(TK.conn, 'http://localhost/')
o = q1('SELECT * FROM owed_cores WHERE id=?', oid)
check(len(sent) == 1 and '30-day' in sent[0]['message']['subject'] and o['rem30_at'] and not o['remfinal_at'], '30-day reminder')
# due date reached: final
sent.clear()
db.execute('UPDATE owed_cores SET due_date=? WHERE id=?', (today.isoformat(), oid)); db.commit()
owed.check_reminders(TK.conn, 'http://localhost/')
o = q1('SELECT * FROM owed_cores WHERE id=?', oid)
check(len(sent) == 1 and sent[0]['message']['subject'].startswith('[STAGING] Final reminder') and o['remfinal_at'], 'final reminder on the due date')
sent.clear()
db.execute('UPDATE owed_cores SET owed_date=?, due_date=NULL WHERE id=?', (ago(60), oid)); db.commit()
check(owed.check_reminders(TK.conn, 'http://localhost/') == 0 and not sent, 'nothing after the final one')

# a second one, 50 days owed, no due date, nothing sent: one email (final), all three stamped
r = adm.post('/owed-cores/new', data={'customer': label, 'model': 'L12-5', 'owed_date': ago(50)}, headers=H)
o2 = q1("SELECT * FROM owed_cores ORDER BY id DESC LIMIT 1")
check(owed.final_due(o2) == today - timedelta(days=50 - owed.FINAL_DAY), 'final due on day 45 with no due date')
owed.check_reminders(TK.conn, 'http://localhost/')
o2 = q1('SELECT * FROM owed_cores WHERE id=?', o2['id'])
check(len(sent) == 1 and 'Final' in sent[0]['message']['subject'] and o2['rem15_at'] and o2['rem30_at'] and o2['remfinal_at'],
      'missed reminders: one email (the latest), all stamped')
# a failed send is put back to try again
sent.clear()
r = adm.post('/owed-cores/new', data={'customer': label, 'model': 'X5-1', 'owed_date': ago(20)}, headers=H)
o3 = q1("SELECT * FROM owed_cores ORDER BY id DESC LIMIT 1")
good = mail._http
mail._http = lambda m, u, d=None, h=None: (200, json.dumps({'access_token': 'x', 'expires_in': 3600})) if 'login.' in u else (500, '{"error":{"message":"down"}}')
owed.check_reminders(TK.conn, 'http://localhost/')
check(q1('SELECT rem15_at FROM owed_cores WHERE id=?', o3['id'])[0] is None, 'failed send: not stamped, tried again next time')
mail._http = good
owed.check_reminders(TK.conn, 'http://localhost/')
check(q1('SELECT rem15_at FROM owed_cores WHERE id=?', o3['id'])[0] is not None and len(sent) == 1, 'sent at the next check')
# hourly check from a page load
sent.clear()
db.execute("UPDATE owed_cores SET rem15_at=NULL WHERE id=?", (o3['id'],)); db.commit()
owed._last_check = 0
page(sales, '/')
check(len(sent) == 1 and owed._last_check > 0, 'page load runs the check (first time after start-up)')
page(sales, '/')
check(len(sent) == 1, 'not again within the hour')
owed._last_check = 9e18

# ---- ticking by hand ----
r = ship.post(f"/owed-cores/{o3['id']}/reminders", data={'rem15_at': 'yes', 'rem30_at': 'yes'}, headers=H)
x = q1('SELECT * FROM owed_cores WHERE id=?', o3['id'])
check(x['rem30_at'] and x['rem15_at'] and not x['remfinal_at'], 'tick 30-day by hand')
ship.post(f"/owed-cores/{o3['id']}/reminders", data={'rem30_at': 'yes'}, headers=H)
check(q1('SELECT rem15_at FROM owed_cores WHERE id=?', o3['id'])[0] is None, 'untick')
check('15-day unticked' in page(ship, f"/owed-cores/{o3['id']}"), 'ticks logged')

# ---- edit ----
r = sales.post(f'/owed-cores/{oid}/edit', data={'customer': label, 'model': 'Philips C5-1', 'serial': 'DMOC001', 'repair': '', 'po': 'PO-78', 'rma': '7228c',
                                                 'owed_date': ago(60), 'due_date': '', 'notes': 'Exchange'}, headers=H)
x = q1('SELECT * FROM owed_cores WHERE id=?', oid)
check(x['po'] == 'PO-78' and x['repair_id'] is None and 'PO #: PO-77 → PO-78' in page(sales, f'/owed-cores/{oid}'), 'edit logged, repair link removed')

# ---- receive with a core ticket ----
r = sales.post(f'/owed-cores/{oid}/receive', data={'make_core': 'yes', 'location': 'A1'}, headers=H)
check(q1('SELECT status FROM owed_cores WHERE id=?', oid)[0] == 'Open' and any('receiving rights' in m for m in flashes(sales)),
      'Sales can mark received but not open a core ticket')
r = ship.post(f'/owed-cores/{oid}/receive', data={'make_core': 'yes', 'location': 'Shelf 99'}, headers=H)
check(q1('SELECT status FROM owed_cores WHERE id=?', oid)[0] == 'Open', 'bad location refused')
r = ship.post(f'/owed-cores/{oid}/receive', data={'make_core': 'yes', 'location': 't1', 'manufacturer': 'philips', 'serial': 'DMOC001-B',
                                                    'received_date': ago(1), 'note': 'Cracked lens'}, headers=H)
x = q1('SELECT * FROM owed_cores WHERE id=?', oid)
core = q1('SELECT * FROM core_items WHERE id=?', x['core_id']) if x['core_id'] else None
check(x['status'] == 'Received' and x['received_date'] == ago(1) and core and core['stage'] == 'Needs Repair' and core['location'] == 'T1'
      and core['manufacturer'] == 'Philips' and core['serial'] == 'DMOC001-B' and x['code'] in (core['notes'] or ''), 'received: core repair ticket opened')
html = page(ship, f'/owed-cores/{oid}')
check(core['inventory_code'] in html and 'Reopen' in html, 'record shows the core and Reopen')
r = sales.post(f"/owed-cores/{o2['id']}/receive", data={}, headers=H)
check(q1('SELECT status, core_id FROM owed_cores WHERE id=?', o2['id'])[:] == ('Received', None), 'received without a core ticket')

# ---- close / reopen ----
sales.post(f"/owed-cores/{o3['id']}/close", data={'reason': ''}, headers=H)
check(q1('SELECT status FROM owed_cores WHERE id=?', o3['id'])[0] == 'Open', 'close needs a reason')
sales.post(f"/owed-cores/{o3['id']}/close", data={'reason': 'Customer paid for it'}, headers=H)
check(q1('SELECT status, closed_reason FROM owed_cores WHERE id=?', o3['id'])[:] == ('Closed', 'Customer paid for it'), 'closed with reason')
sales.post(f"/owed-cores/{o3['id']}/reopen", data={'reason': 'Wrong one'}, headers=H)
check(q1('SELECT status FROM owed_cores WHERE id=?', o3['id'])[0] == 'Open', 'reopened')

# ---- cores owed to vendors ----
r = ship.post('/vendor-returns/new', data={'type': 'cores', 'vendor': '', 'model': 'Panel'}, headers=H)
check(r.status_code == 400 and 'which vendor' in r.get_data(as_text=True), 'vendor required for a core owed to a vendor')
r = ship.post('/vendor-returns/new', data={'type': 'cores', 'vendor': 'Fake Parts Co', 'model': 'Panel', 'link_code': 'CC-NOPE'}, headers=H)
check(r.status_code == 400 and 'No stock item or core' in r.get_data(as_text=True), 'unknown linked record refused')
r = ship.post('/vendor-returns/new', data={'type': 'cores', 'vendor': 'Fake Parts Co', 'model': 'Panel', 'po': '5606', 'due_date': ago(2),
                                            'link_code': core['inventory_code'].lower()}, headers=H)
v = q1("SELECT * FROM vendor_items ORDER BY id DESC LIMIT 1")
check(v['kind'] == 'core' and v['code'] == f"VO-{v['id']:05d}" and v['link_code'] == core['inventory_code'], 'VO record with a linked core')
html = page(ship, '/vendor-returns')
n_vo = q1("SELECT COUNT(*) FROM vendor_items WHERE kind='core' AND status IN ('Open','Shipped')")[0]
check(v['code'] in html and 'class="late"' in html and f'Cores owed to vendors ({n_vo})' in html, 'list: overdue in red, tab count')
html = page(ship, f"/vendor-returns/{v['id']}")
check(f'href="/cores/{core["id"]}"' in html and 'Mark shipped' in html, 'record page links the core')
ship.post(f"/vendor-returns/{v['id']}/status", data={'to': 'Shipped', 'tracking': ''}, headers=H)
check(q1('SELECT status FROM vendor_items WHERE id=?', v['id'])[0] == 'Open' and any('tracking' in m for m in flashes(ship)), 'Shipped needs tracking')
ship.post(f"/vendor-returns/{v['id']}/status", data={'to': 'Credited'}, headers=H)
check(q1('SELECT status FROM vendor_items WHERE id=?', v['id'])[0] == 'Open', 'no Credited step for a vendor core')
ship.post(f"/vendor-returns/{v['id']}/status", data={'to': 'Shipped', 'tracking': '1Z999'}, headers=H)
ship.post(f"/vendor-returns/{v['id']}/status", data={'to': 'Closed'}, headers=H)
check(q1('SELECT status, tracking FROM vendor_items WHERE id=?', v['id'])[:] == ('Closed', '1Z999'), 'Open → Shipped → Closed')

# ---- returns to vendors ----
r = sales.post('/vendor-returns/new', data={'type': 'returns', 'model': 'X5-1 cable', 'serial': 'DMVR01', 'rma': 'R-9'}, headers=H)
vr = q1("SELECT * FROM vendor_items ORDER BY id DESC LIMIT 1")
check(vr['kind'] == 'return' and vr['code'].startswith('VR-'), 'VR record (vendor optional)')
sales.post(f"/vendor-returns/{vr['id']}/status", data={'to': 'Shipped', 'tracking': '7712'}, headers=H)
sales.post(f"/vendor-returns/{vr['id']}/status", data={'to': 'Credited', 'credit_memo': ''}, headers=H)
check(q1('SELECT status FROM vendor_items WHERE id=?', vr['id'])[0] == 'Shipped', 'credit memo required')
sales.post(f"/vendor-returns/{vr['id']}/status", data={'to': 'Credited', 'credit_memo': 'CM-1'}, headers=H)
check(q1('SELECT status, credit_memo FROM vendor_items WHERE id=?', vr['id'])[:] == ('Credited', 'CM-1'), 'credited')
html = page(sales, '/vendor-returns?type=returns&show=credited')
check(vr['code'] in html and 'CM-1' in html, 'Credited tab')
sales.post(f"/vendor-returns/{vr['id']}/edit", data={'model': 'X5-1 cable', 'serial': 'DMVR01', 'rma': 'R-10', 'credit_memo': 'CM-1', 'tracking': '7712',
                                                       'item_date': vr['item_date']}, headers=H)
check('RMA #: R-9 → R-10' in page(sales, f"/vendor-returns/{vr['id']}"), 'edit logged')
check(tech.get(f"/vendor-returns/{vr['id']}").status_code == 403, 'tech: no record pages')
html = page(sales, '/vendor-returns?q=DMVR01&type=returns&show=all')
check(vr['code'] in html, 'search by serial')

# every new page opens for every role that may see it, no errors logged
before = q1('SELECT COUNT(*) FROM error_log')[0]
for cl in (adm, sales, ship):
    for p in ['/owed-cores?show=all', '/owed-cores?show=received', f'/owed-cores/{oid}', f"/owed-cores/{o2['id']}", '/vendor-returns?type=cores&show=all',
              '/vendor-returns?type=returns', f"/vendor-returns/{v['id']}", f"/vendor-returns/{vr['id']}"]:
        check(cl.get(p).status_code == 200, f'opens {p}')
check(q1('SELECT COUNT(*) FROM error_log')[0] == before, 'no errors logged')

print(f'FAILS: {len(fails)}')
