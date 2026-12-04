"""v1.20 tests: partner repairs (Returning from Partner with inbound tracking, post-approval At Partner choices,
additional eval still possible), send to a tech for inspection, tracking at a glance and editable.
Usage: python test120.py <app dir> <db>"""
import os, re, sys
appdir, dbfile = sys.argv[1:3]
os.environ.update(CCM_DB_PATH=dbfile, CCM_SECRET='x' * 32, CCM_SECURE_COOKIES='0', CCM_USERS_FILE=os.devnull)
sys.path.insert(0, appdir); os.chdir(appdir)
import app as A, auth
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
sa, sales, ship, tech = (login(u) for u in ('sgascoine', 'sales', 'shipping', 'repair'))
db = TK.conn()
page = lambda cl, p: cl.get(p).get_data(as_text=True)
row = lambda rid: db.execute('SELECT * FROM customer_repairs WHERE id=?', (rid,)).fetchone()
post = lambda cl, rid, **d: cl.post(f'/repairs/{rid}/note', data={'work_date': '2026-11-20', **d}, headers=H)
def options(html):
    sel = html.split('name="status"')[1].split('</select>')[0]
    return re.findall(r'<option value="([^"]*)">', sel), sel

# The demo's outsourced ticket: At Partner after approval
rid = db.execute("SELECT id FROM customer_repairs WHERE stage='At Partner'").fetchone()[0]
check(db.execute("SELECT 1 FROM repair_log WHERE repair_id=? AND new_stage='Approved'", (rid,)).fetchone(), 'demo ticket was approved')
opts, sel = options(page(sales, f'/repairs/{rid}'))
check('Returning from Partner' in opts and 'Shipped' in opts, f'post-approval choices {opts}')
check('Additional eval / re-quote' in sel and sel.index('Returning from Partner') < sel.index('Additional eval'), 'Eval Complete listed apart, after the ways back')
check('Approved already' in page(sales, f'/repairs/{rid}'), 'tip text')
# Shipping can send it back too; tracking required
opts, _ = options(page(ship, f'/repairs/{rid}'))
check(set(opts) >= {'Returning from Partner', 'Shipped'} and 'Eval Complete' not in opts, f'shipping choices {opts}')
check(post(tech, rid, status='Returning from Partner', carrier='UPS', tracking_number='X') and row(rid)['stage'] == 'At Partner', 'tech cannot')
post(ship, rid, status='Returning from Partner', carrier='FedEx')
check(row(rid)['stage'] == 'At Partner' and any('tracking number' in m for m in flashes(ship)), 'partner tracking required')
post(ship, rid, status='Returning from Partner', carrier='FedEx', tracking_number='7489 2222')
t = row(rid)
check(t['stage'] == 'Returning from Partner' and t['inbound_carrier'] == 'FedEx' and t['inbound_tracking'] == '7489 2222'
      and t['inbound_shipped_at'] and not t['tracking_number'] and not t['shipped_at'], f'inbound saved, outbound untouched {dict(t)}')
check('Partner shipped it back by FedEx, tracking 7489 2222' in db.execute('SELECT text FROM repair_log WHERE repair_id=? ORDER BY id DESC LIMIT 1', (rid,)).fetchone()[0], 'logged')
html = page(ship, f'/repairs/{rid}')
check('Back from partner:' in html and 'fedex.com/fedextrack/?trknbr=7489%202222' in html and 'Edit tracking' in html, 'tracking at a glance')
html = page(ship, '/shipping?tab=inbound')
check('Repairs returning from a partner' in html and f'/repairs/{rid}"' in html and 'Inbound (1)' in html, 'Inbound tab lists it')
check('Returning from Partner' in page(ship, '/repairs?queue=Shipping'), "in Shipping's queue")
# Arrived: Ready to Ship or In Repair (inspection)
opts, sel = options(page(ship, f'/repairs/{rid}'))
check(opts[1:] == ['Ready to Ship', 'In Repair'] and 'send to a tech for inspection' in sel, f'arrival choices {opts}')
check(sales.get(f'/repairs/{rid}') and options(page(sales, f'/repairs/{rid}'))[0] == [''], 'sales has no moves here (Shipping turn)')
post(ship, rid, status='In Repair', note='Partner repair: please check elements')
check(row(rid)['stage'] == 'In Repair', 'sent to a tech for inspection')
post(tech, rid, status='Repair Complete', note='Inspected, all elements pass')
post(sales, rid, status='Ready to Ship')
opts, sel = options(page(ship, f'/repairs/{rid}'))
check(opts[1:] == ['Shipped', 'In Repair'], f'Ready to Ship can also go to inspection {opts}')
post(ship, rid, status='Shipped', carrier='UPS', tracking_number='1Z120')
t = row(rid)
check(t['stage'] == 'Shipped' and t['tracking_number'] == '1Z120' and t['inbound_tracking'] == '7489 2222', 'both trackings kept')
html = page(ship, f'/repairs/{rid}')
check('Shipped to customer:' in html and 'Back from partner:' in html and 'id="shipping-details"' in html, 'both shown')
# Correct tracking after Shipped (Ticket details)
ship.post(f'/repairs/{rid}/update', data={'tracking_number': '1Z120FIX', 'inbound_tracking': '7489 3333'}, headers=H)
t = row(rid)
check(t['tracking_number'] == '1Z120FIX' and t['inbound_tracking'] == '7489 3333', 'tracking corrected after shipping')
check('partner tracking number: 7489 2222 → 7489 3333' in db.execute("SELECT text FROM repair_log WHERE repair_id=? AND kind='edit' ORDER BY id DESC LIMIT 1", (rid,)).fetchone()[0], 'correction logged')
tech.post(f'/repairs/{rid}/update', data={'inbound_tracking': 'HACK'}, headers=H)
check(row(rid)['inbound_tracking'] == '7489 3333', 'tech cannot change tracking')

# Before approval: Eval Complete is the normal first choice; a second eval after approval still works
cl_code = db.execute('SELECT client_code FROM clients LIMIT 1').fetchone()[0]
sales.post('/repairs/new', data={'customer': cl_code, 'received_date': '2026-11-20', 'model': 'C1-6-D', 'manufacturer': 'GE', 'serial': 'T120'}, headers=H)
r2 = db.execute("SELECT id FROM customer_repairs WHERE serial='T120'").fetchone()[0]
post(sales, r2, status='At Partner')
opts, sel = options(page(sales, f'/repairs/{r2}'))
check(opts[1] == 'Eval Complete' and 'Additional eval' not in sel and ("partner&#39;s evaluation is in" in sel or "partner's evaluation is in" in sel), f'first trip {opts}')
for s_, who in (('Eval Complete', sales), ('Awaiting Approval', sales), ('Approved', sales), ('At Partner', sales), ('Eval Complete', sales)):
    post(who, r2, status=s_)
check(row(r2)['stage'] == 'Eval Complete', 'additional eval after approval still possible')
print('FAILS:', len(fails))
