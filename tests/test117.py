"""v1.17 tests: one core-style Ticket update on customer repairs (status drop-down instead of Move this ticket),
carrier + tracking on Shipped, links on ticket updates (repairs and cores), unsaved-changes warning, "/" for search,
time warning readable in dark themes.
Usage: python test117.py <app dir> <db>"""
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
stage = lambda rid: db.execute('SELECT stage FROM customer_repairs WHERE id=?', (rid,)).fetchone()[0]
def new_ticket(serial):
    cl = db.execute('SELECT client_code FROM clients LIMIT 1').fetchone()[0]
    sales.post('/repairs/new', data={'customer': cl, 'received_date': '2026-11-19', 'model': 'C1-6-D', 'manufacturer': 'GE', 'serial': serial}, headers=H)
    return db.execute('SELECT id FROM customer_repairs WHERE serial=?', (serial,)).fetchone()[0]

# ---- One ticket update box ----
rid = new_ticket('T117-A')
html = page(tech, f'/repairs/{rid}')
check('Move this ticket</h2>' not in html, 'no separate Move this ticket box')
check(html.count('action="/repairs/%d/note"' % rid) == 1 and 'name="status"' in html, 'one form with a status drop-down')
opts = re.findall(r'<option value="([^"]*)">→ ', html)
check(opts == ['In Evaluation', 'At Partner'] or opts == ['In Evaluation'], f'tech sees their moves {opts}')
check('No change (Received)' in html, 'keep-stage option')
check('Admin: any stage' not in html and 'Admin: any stage' in page(sa, f'/repairs/{rid}'), 'admin optgroup only for admins')

# Status only -> a plain stage move
tech.post(f'/repairs/{rid}/note', data={'status': 'In Evaluation', 'work_date': '2026-11-19'}, headers=H)
check(stage(rid) == 'In Evaluation', 'status-only update moves the ticket')
last = db.execute('SELECT * FROM repair_log WHERE repair_id=? ORDER BY id DESC LIMIT 1', (rid,)).fetchone()
check(last['kind'] == 'stage' and last['new_stage'] == 'In Evaluation', 'logged as a stage move')
# Work + status -> one entry with both
n0 = db.execute('SELECT COUNT(*) FROM repair_log WHERE repair_id=?', (rid,)).fetchone()[0]
tech.post(f'/repairs/{rid}/note', data={'note': 'Three dead elements', 'work_start': '09:00', 'work_end': '10:30', 'parts': '40',
                                        'status': 'Eval Complete', 'work_date': '2026-11-19'}, headers=H)
rows = db.execute('SELECT * FROM repair_log WHERE repair_id=? ORDER BY id', (rid,)).fetchall()[n0:]
check(stage(rid) == 'Eval Complete' and len(rows) == 1, f'one log entry {[dict(x) for x in rows]}')
e = rows[0] if rows else {}
check(e and e['kind'] == 'update' and e['old_stage'] == 'In Evaluation' and e['new_stage'] == 'Eval Complete' and e['hours'] == 1.5 and e['parts_cost'] == 40,
      'update carries the stage change, time and cost')
html = page(sa, f'/repairs/{rid}')
check('In Evaluation → Eval Complete' in html and 'Three dead elements' in html, 'work log shows both')
# Not your turn
sales.post(f'/repairs/{rid}/note', data={'status': 'In Repair', 'work_date': '2026-11-19'}, headers=H)
check(stage(rid) == 'Eval Complete' and any("can't move" in m for m in flashes(sales)), 'move not allowed for the role refused')
tech.post(f'/repairs/{rid}/note', data={'status': 'Awaiting Approval', 'note': 'should not save', 'work_date': '2026-11-19'}, headers=H)
check(stage(rid) == 'Eval Complete' and not db.execute("SELECT 1 FROM repair_log WHERE text LIKE '%should not save%'").fetchone(), 'refused update saves nothing')
# Plain update still works; empty refused
sales.post(f'/repairs/{rid}/note', data={'note': 'Called the customer', 'work_date': '2026-11-19'}, headers=H)
check(db.execute("SELECT kind FROM repair_log WHERE text LIKE '%Called the customer%'").fetchone()[0] == 'update' and stage(rid) == 'Eval Complete', 'note without a status')
flashes(sales)
sales.post(f'/repairs/{rid}/note', data={'work_date': '2026-11-19'}, headers=H)
check(any('Write the update' in m for m in flashes(sales)), 'empty update refused')
# Admin any stage
sa.post(f'/repairs/{rid}/note', data={'status': 'Ready to Ship', 'note': 'Admin skip', 'work_date': '2026-11-19'}, headers=H)
check(stage(rid) == 'Ready to Ship', 'admin moves to any stage')

# ---- Shipped needs carrier and tracking ----
html = page(ship, f'/repairs/{rid}')
check('→ Shipped' in html and 'name="carrier"' in html and 'name="tracking_number"' in html, 'shipping fields on the form')
ship.post(f'/repairs/{rid}/note', data={'status': 'Shipped', 'work_date': '2026-11-19'}, headers=H)
check(stage(rid) == 'Ready to Ship' and any('carrier' in m for m in flashes(ship)), 'carrier required')
ship.post(f'/repairs/{rid}/note', data={'status': 'Shipped', 'carrier': 'UPS', 'work_date': '2026-11-19'}, headers=H)
check(stage(rid) == 'Ready to Ship' and any('tracking number' in m for m in flashes(ship)), 'tracking required for UPS')
ship.post(f'/repairs/{rid}/note', data={'status': 'Shipped', 'carrier': 'UPS', 'tracking_number': '1Z999AA10123456784', 'work_date': '2026-11-19'}, headers=H)
t = db.execute('SELECT * FROM customer_repairs WHERE id=?', (rid,)).fetchone()
check(t['stage'] == 'Shipped' and t['carrier'] == 'UPS' and t['tracking_number'] == '1Z999AA10123456784' and t['shipped_at'], 'shipping saved')
check('Shipped by UPS, tracking 1Z999AA10123456784' in db.execute('SELECT text FROM repair_log WHERE repair_id=? ORDER BY id DESC LIMIT 1', (rid,)).fetchone()[0], 'logged')
html = page(sa, f'/repairs/{rid}')
check('https://www.ups.com/track?tracknum=1Z999AA10123456784' in html and 'Track on UPS' in html, 'tracking link on the ticket')
html = page(ship, '/shipping')
check('Recently shipped' in html and f'/repairs/{rid}' in html.split('Recently shipped')[1] and 'ups.com/track' in html, 'recently shipped on the Shipping queue')
# Customer pickup: no tracking needed
rid2 = new_ticket('T117-B')
sa.post(f'/repairs/{rid2}/note', data={'status': 'Ready to Ship', 'work_date': '2026-11-19'}, headers=H)
ship.post(f'/repairs/{rid2}/note', data={'status': 'Shipped', 'carrier': 'Customer pickup', 'work_date': '2026-11-19'}, headers=H)
check(stage(rid2) == 'Shipped', 'customer pickup without tracking')
# Details: Shipping/Sales/Admin correct it, technicians can't
sales.post(f'/repairs/{rid}/update', data={'carrier': 'FedEx', 'tracking_number': '7489 0000 1111'}, headers=H)
t = db.execute('SELECT carrier, tracking_number FROM customer_repairs WHERE id=?', (rid,)).fetchone()
check(tuple(t) == ('FedEx', '7489 0000 1111'), f'sales corrects tracking {tuple(t)}')
tech.post(f'/repairs/{rid}/update', data={'tracking_number': 'HACK'}, headers=H)
check(db.execute('SELECT tracking_number FROM customer_repairs WHERE id=?', (rid,)).fetchone()[0] == '7489 0000 1111', 'tech cannot change tracking')
# Close with a resolution from the same form
sa.post(f'/repairs/{rid}/note', data={'status': 'Closed', 'resolution': 'Repaired', 'note': 'Invoiced', 'work_date': '2026-11-19'}, headers=H)
t = db.execute('SELECT stage, resolution, completed_at FROM customer_repairs WHERE id=?', (rid,)).fetchone()
check(t['stage'] == 'Closed' and t['resolution'] == 'Repaired' and t['completed_at'], 'close with resolution')

# ---- Links on updates ----
sales.post(f'/repairs/{rid2}/note', data={'link': 'javascript:alert(1)', 'work_date': '2026-11-19'}, headers=H)
check(any('Links must start with https://' in m for m in flashes(sales)), 'bad link refused')
sales.post(f'/repairs/{rid2}/note', data={'link': 'https://onedrive.live.com/x?id=1', 'work_date': '2026-11-19'}, headers=H)
check(db.execute('SELECT link FROM repair_log WHERE repair_id=? ORDER BY id DESC LIMIT 1', (rid2,)).fetchone()[0] == 'https://onedrive.live.com/x?id=1', 'link-only update saved')
check('href="https://onedrive.live.com/x?id=1"' in page(tech, f'/repairs/{rid2}'), 'link shown in the work log')
cid = db.execute("SELECT id FROM core_items WHERE stage NOT IN ('Converted to Stock','Returned to Stock') LIMIT 1").fetchone()[0]
tech.post(f'/cores/{cid}/update', data={'body': 'Report attached', 'link': 'https://example.sharepoint.com/r/1'}, headers=H)
check(db.execute('SELECT link FROM core_transactions WHERE core_id=? ORDER BY id DESC LIMIT 1', (cid,)).fetchone()[0] == 'https://example.sharepoint.com/r/1', 'core update link saved')
check('href="https://example.sharepoint.com/r/1"' in page(tech, f'/cores/{cid}') and 'name="link"' in page(tech, f'/cores/{cid}'), 'core link shown')
tech.post(f'/cores/{cid}/update', data={'link': 'ftp://x'}, headers=H)
check(any('Links must start' in m for m in flashes(tech)), 'core bad link refused')

# ---- Customer timeline shows combined updates ----
cl_id = db.execute('SELECT client_id FROM customer_repairs WHERE id=?', (rid,)).fetchone()[0]
check(re.search(r'In Evaluation → Eval Complete', page(sa, f'/clients/{cl_id}')), 'customer timeline lists the stage change from an update')

# ---- Page tools: unsaved warning, "/" search, readable time warning ----
html = page(tech, f'/repairs/{rid2}')
check('data-unsaved' in html and 'beforeunload' in html, 'unsaved-changes warning on the ticket form')
check('data-unsaved' in page(ship, '/inventory/new') and 'data-unsaved' in page(sales, '/repairs/new') and 'data-unsaved' in page(tech, f'/cores/{cid}'), 'other long forms warn too')
check("e.key !== '/'" in html and 'press / on any page' in html, '"/" jumps to search')
check("out.style.color = '#b3261e'" not in html and '.time-bad' in html, 'time warning uses a class')
tech.post('/api/theme', json={'theme': 'dark'}, headers=H)
css = re.search(r'\.time-bad \{[^}]*\}', page(tech, f'/repairs/{rid2}')).group(0)
check('#b3261e' not in css, f'time warning recoloured in dark {css}')
print('FAILS:', len(fails))
