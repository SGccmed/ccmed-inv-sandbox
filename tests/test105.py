"""Functional tests for v1.05 repair tickets. Usage: python test105.py <app dir> <db file>"""
import os, sys, shutil, sqlite3, re
appdir, dbfile = sys.argv[1], sys.argv[2]
os.environ['CCM_DB_PATH'] = dbfile
os.environ['CCM_SECRET'] = 'x' * 32
os.environ['CCM_SECURE_COOKIES'] = '0'
os.environ['CCM_USERS_FILE'] = os.devnull
sys.path.insert(0, appdir)
os.chdir(appdir)
import app as A, auth
import testkit as TK  # random test accounts and password for this run (testkit.py)
TK.install(A, auth)

c = TK.conn()
for u, roles in [('sgascoine', 'SuperAdmin'), ('admin', 'Admin'), ('sales', 'Sales'), ('shipping', 'Shipping'), ('repair', 'Technician'), ('sales2', 'Sales')]:
    try:
        auth.create_user(c, u, TK.PASSWORD, u.title(), roles=roles)
    except ValueError:
        pass
c.commit(); c.close()
TK.remap()

H = {'Origin': 'http://localhost'}
fails = []
def check(cond, msg):
    if not cond:
        fails.append(msg); print('FAIL', msg)

def client(user):
    cl = A.app.test_client()
    r = cl.post('/login', data={'username': user, 'password': TK.PASSWORD}, headers=H)
    check(r.status_code in (302, 303), f'login {user} {r.status_code}')
    return cl

def stage_of(rid):
    c = TK.conn(); s = c.execute('SELECT stage, resolution FROM customer_repairs WHERE id=?', (rid,)).fetchone(); c.close(); return tuple(s)

c = TK.conn()
ids = [r[0] for r in c.execute('SELECT id FROM customer_repairs ORDER BY id')]
c.close()
pages = ['/repairs', '/repairs?queue=mine', '/repairs?queue=Sales', '/repairs?queue=Repair%20team', '/repairs?queue=Shipping',
         '/repairs?queue=Admin', '/repairs?queue=open', '/repairs?queue=closed', '/repairs?stage=At%20Partner',
         '/repairs?q=DEMO', '/repairs?rep=sales', '/repairs?tech=repair', '/repairs/new', '/inventory/new', '/clients', '/clients/1',
         '/', '/cores'] + [f'/repairs/{i}' for i in ids]
for user in ['sgascoine', 'admin', 'sales', 'shipping', 'repair']:
    cl = client(user)
    for p in pages:
        r = cl.get(p)
        if user in ('repair',) and p.startswith('/clients'):
            check(r.status_code in (403, 302), f'{user} {p} should be blocked, got {r.status_code}')
            continue
        if (p == '/inventory/new' and user in ('sales', 'repair')) or (p == '/repairs/new' and user == 'repair'):
            continue
        check(r.status_code == 200, f'{user} GET {p} -> {r.status_code}')
        body = r.get_data(as_text=True)
        check('Traceback' not in body and 'Internal Server Error' not in body, f'{user} {p} error page')
        if p.startswith('/repairs/') and p[9:].isdigit() and user in ('repair', 'shipping'):
            check('Quoted price' not in body, f'{user} sees price on {p}')

# ---- stage moves and permissions ----
c = TK.conn()
def find(stage):
    return c.execute('SELECT id FROM customer_repairs WHERE stage=? ORDER BY id LIMIT 1', (stage,)).fetchone()[0]
rec, ec, aa, ship, unrep, war = find('Received'), find('Eval Complete'), find('Awaiting Approval'), find('Shipped'), find('Unrepairable'), None
war = c.execute('SELECT id FROM customer_repairs WHERE warranty=1').fetchone()
c.close()
tech, sales, shipc, adm = client('repair'), client('sales'), client('shipping'), client('admin')
# Sales can't start an eval (repair team's turn)
sales.post(f'/repairs/{rec}/move', data={'stage': 'In Evaluation'}, headers=H)
check(stage_of(rec)[0] == 'Received', 'sales moved a Received ticket')
tech.post(f'/repairs/{rec}/move', data={'stage': 'In Evaluation', 'note': 'starting'}, headers=H)
check(stage_of(rec)[0] == 'In Evaluation', 'tech could not start eval')
# Tech can't skip ahead
tech.post(f'/repairs/{rec}/move', data={'stage': 'Closed'}, headers=H)
check(stage_of(rec)[0] == 'In Evaluation', 'tech skipped to Closed')
# Non-warranty Eval Complete can't skip to Approved, even for Sales
sales.post(f'/repairs/{ec}/move', data={'stage': 'Approved'}, headers=H)
check(stage_of(ec)[0] == 'Eval Complete', 'non-warranty skipped quote')
if war:
    sales.post(f'/repairs/{war[0]}/move', data={'stage': 'Approved'}, headers=H)
    check(stage_of(war[0])[0] == 'Approved', 'warranty could not skip to Approved')
sales.post(f'/repairs/{aa}/move', data={'stage': 'Declined'}, headers=H)
check(stage_of(aa) == ('Declined', 'Declined'), f'declined resolution {stage_of(aa)}')
shipc.post(f'/repairs/{aa}/move', data={'stage': 'Ready to Ship'}, headers=H)
check(stage_of(aa)[0] == 'Declined', 'shipping moved Declined (sales turn)')
# Shipped -> Closed by Shipping or Admin (v1.19: Shipping may close; Sales still can't)
sales.post(f'/repairs/{ship}/move', data={'stage': 'Closed'}, headers=H)
check(stage_of(ship)[0] == 'Shipped', 'sales closed a ticket')
adm.post(f'/repairs/{ship}/move', data={'stage': 'Closed'}, headers=H)
check(stage_of(ship) == ('Closed', 'Repaired'), f'admin close {stage_of(ship)}')
sales.post(f'/repairs/{unrep}/move', data={'stage': 'Closed'}, headers=H)
check(stage_of(unrep) == ('Closed', 'Exchanged'), f'exchange close {stage_of(unrep)}')
# Admin override reopen
# v1.35: reopening a closed ticket needs a reason
adm.post(f'/repairs/{ship}/move', data={'stage': 'Received', 'note': 'reopen test'}, headers=H)
check(stage_of(ship)[0] == 'Closed', f'reopen without reason refused {stage_of(ship)}')
adm.post(f'/repairs/{ship}/move', data={'stage': 'Received', 'note': 'reopen test', 'reopen_reason': 'customer reports same fault'}, headers=H)
check(stage_of(ship) == ('Received', None), f'reopen {stage_of(ship)}')

# ---- field permissions ----
tech.post(f'/repairs/{ec}/update', data={'quoted_price': '999', 'eval_findings': 'Tech findings', 'model': 'X1', 'warranty_form': '1'}, headers=H)
c = TK.conn(); r = c.execute('SELECT * FROM customer_repairs WHERE id=?', (ec,)).fetchone(); c.close()
check(r['eval_findings'] == 'Tech findings', 'tech eval not saved')
check(r['quoted_price'] != 999, 'tech changed price')
check(r['model'] != 'X1', 'tech changed model (v1.09: equipment corrections are Shipping/Sales/Admin)')
sales.post(f'/repairs/{ec}/update', data={'quoted_price': '$1,250.50', 'estimate_number': 'EST-1', 'eval_findings': 'sales overwrite', 'invoice_number': 'INV-X', 'warranty_form': '1'}, headers=H)
c = TK.conn(); r = c.execute('SELECT * FROM customer_repairs WHERE id=?', (ec,)).fetchone(); c.close()
check(r['quoted_price'] == 1250.5 and r['estimate_number'] == 'EST-1', 'sales price not saved')
check(r['eval_findings'] == 'Tech findings', 'sales overwrote eval')
check(not r['invoice_number'], 'sales set invoice')
tech.post(f'/repairs/{ec}/note', data={'note': 'Called client'}, headers=H)
c = TK.conn(); last = c.execute('SELECT actor, kind, text FROM repair_log WHERE repair_id=? ORDER BY id DESC LIMIT 1', (ec,)).fetchone(); c.close()
check(tuple(last) == ('repair', 'update', 'Called client'), f'note log {tuple(last)}')
r = tech.get(f'/repairs/{ec}'); body = r.get_data(as_text=True)
check('Called client' in body and 'Repair' in body, 'note not shown')
check('1250' not in body, 'tech sees price in log/page')

# ---- new ticket with blank RMA, and receiving form RP row ----
r = sales.post('/repairs/new', data={'customer': 'CL-00001', 'rma': '', 'received_date': '2026-10-30', 'serial': 'ABC123', 'assigned_to': 'repair'}, headers=H)
check(r.status_code == 302, f'new ticket {r.status_code}')
c = TK.conn(); t = c.execute('SELECT * FROM customer_repairs ORDER BY id DESC LIMIT 1').fetchone(); c.close()
check(re.match(r'RMA-\d{6}-\d{3}$', t['rma']) and t['stage'] == 'Received' and t['assigned_to'] == 'repair', f'new ticket {dict(t)}')
adm2 = client('sgascoine')
form = {'type[]': ['RP', 'RP', 'CC'], 'product[]': ['C5-1', 'L12', 'EPIQ'], 'customer[]': ['CL-00002', 'CL-00003', ''], 'rma[]': ['', '', ''],
        'technician[]': ['repair', '', ''], 'manufacturer[]': ['Philips', 'GE', 'Philips'], 'serial[]': ['S1', 'S2', 'S3'], 'location[]': ['Repair', 'Repair', 'A1'],
        'supplier[]': ['', '', 'X'], 'cost[]': ['', '', '100'], 'condition[]': ['', '', 'Used'], 'notes[]': ['n', '', ''], 'received_date[]': ['', '', '']}
r = adm2.post('/inventory/new', data=form, headers=H)
check(r.status_code == 302, f'receiving {r.status_code} {r.get_data(as_text=True)[:200]}')
c = TK.conn(); last2 = c.execute('SELECT rma, assigned_to, stage, model FROM customer_repairs ORDER BY id DESC LIMIT 2').fetchall(); c.close()
check(len({x['rma'] for x in last2}) == 2 and all(x['stage'] == 'Received' for x in last2), f'receiving RP {[dict(x) for x in last2]}')
# duplicate RMA
r = sales.post('/repairs/new', data={'customer': 'CL-00001', 'rma': t['rma'], 'received_date': '2026-10-30'}, headers=H)
check(r.status_code == 400 and 'already used' in r.get_data(as_text=True), 'dup rma refused, form sent back (v1.14)')

# client timeline uses the work log
r = adm.get('/clients/2'); body = r.get_data(as_text=True)
check('Received' in body or 'received' in body, 'client timeline')
print('FAILS:', len(fails))
