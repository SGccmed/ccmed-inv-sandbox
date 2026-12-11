"""v1.09 tests: home, favorites, view-as, tech limits, sorting, cost adjustments, start/end time.
Usage: python test109.py <app dir> <db>"""
import os, sys, re, json
appdir, dbfile = sys.argv[1:3]
os.environ.update(CCM_DB_PATH=dbfile, CCM_SECRET='x' * 32, CCM_SECURE_COOKIES='0', CCM_USERS_FILE=os.devnull)
sys.path.insert(0, appdir); os.chdir(appdir)
import app as A, auth
import testkit as TK  # random test accounts and password for this run (testkit.py)
TK.install(A, auth)
c = TK.conn()
for u, r, n in [('sgascoine', 'SuperAdmin', 'Sebastian'), ('admin2', 'Admin', 'Ada Admin'), ('sales', 'Sales', 'Sam Sales'),
                ('shipping', 'Shipping', ''), ('repair', 'Technician', 'Riley Repair')]:
    try: auth.create_user(c, u, TK.PASSWORD, n, roles=r)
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
def body(cl, url):
    r = cl.get(url); return r.status_code, r.get_data(as_text=True)
sa, adm, sales, ship, tech = (login(u) for u in ('sgascoine', 'admin2', 'sales', 'shipping', 'repair'))
db = TK.conn()

# ---- Home page ----
for who, cl in [('sa', sa), ('adm', adm), ('sales', sales), ('ship', ship), ('tech', tech)]:
    st, b = body(cl, '/')
    check(st == 200 and 'Traceback' not in b, f'{who} home {st}')
    check('My open tickets' in b, f'{who} home tile')
    check('class="ccm-brand"' in b, f'{who} brand link')
st, b = body(tech, '/'); check('Waiting on Repair team' in b and 'Cores to work on' in b, 'tech tiles')
check('Cores ready to convert' not in b, 'tech sees convert tile')
st, b = body(sa, '/'); check('Cores ready to convert' in b, 'admin convert tile')
r = sa.get('/?view=Sold%20archive'); check(r.status_code == 302 and r.headers['Location'].startswith('/inventory?view=Sold'), f'old link redirect {r.headers.get("Location")}')
for p in ['/inventory', '/repairs', '/cores', '/clients', '/products', '/inventory/new', '/unit/1', '/repairs/1', '/cores/1', '/clients/1', '/products/1', '/search?q=GE&all=1']:
    st, b = body(sa, p); check(st == 200, f'sa {p} {st}')
    check('class="ccm-brand"' in b and 'href="/"' in b, f'brand link on {p}')

# ---- Favorites and recent ----
r = sa.post('/api/favorite', json={'url': '/repairs/1', 'label': 'RP ticket one'}, headers=H); check(r.json == {'fav': True}, f'fav on {r.json}')
check(sa.get('/api/favorite?url=/repairs/1').json == {'fav': True}, 'fav state')
r = sa.post('/api/page-visit', json={'url': '/cores/2', 'label': 'Core two'}, headers=H); check(r.json['ok'], 'visit ok')
r = sa.post('/api/page-visit', json={'url': '/inventory?view=All', 'label': 'list'}, headers=H); check(not r.json['ok'], 'list not recent')
r = sa.post('/api/page-visit', json={'url': '//evil.com/x', 'label': 'x'}, headers=H); check(not r.json['ok'], 'bad url')
st, b = body(sa, '/'); check('RP ticket one' in b and 'Core two' in b, 'home shows fav + recent')
st, b = body(tech, '/'); check('RP ticket one' not in b, 'favorites per user')
r = sa.post('/api/favorite', json={'url': '/repairs/1'}, headers=H); check(r.json == {'fav': False}, 'fav off')

# ---- View as ----
check(tech.post('/view-as', data={'role': 'Admin'}, headers=H).status_code == 403, 'tech view-as blocked')
check(adm.post('/view-as', data={'role': 'Technician'}, headers=H).status_code == 403, 'admin view-as blocked')
r = sa.post('/view-as', data={'role': 'Technician', 'next': '//evil.com'}, headers=H); check(r.headers['Location'] == '/', 'view-as open redirect')
st, b = body(sa, '/unit/1'); check('<h3>Cost</h3>' not in b and 'Viewing as Technician' in b, 'view-as tech hides cost (v1.15: no Cost box)')
check(sa.get('/users').status_code == 403, 'view-as tech blocks users page')
st, b = body(sa, '/inventory?view=Sold%20archive'); check(st == 302 or 'Sold Archive' not in b, 'view-as restricted list')
sa.post('/view-as', data={'role': ''}, headers=H)
st, b = body(sa, '/unit/1'); check('Hidden for your role' not in b and 'Viewing as' not in b and 'View as…' in b, 'back to superadmin')

# ---- Technician limits ----
sold = db.execute("SELECT id FROM units WHERE status='Sold archive' LIMIT 1").fetchone()[0]
rental = db.execute("SELECT id, serial FROM units WHERE status IN ('Rental','On loan') LIMIT 1").fetchone()
for v in ['Sold archive', 'On loan', 'Rental']:
    r = tech.get('/inventory?view=' + v); check(r.status_code == 302, f'tech list {v} {r.status_code}'); flashes(tech)
st, b = body(tech, '/inventory?view=All')
check(st == 200 and 'Sold archive</span>' not in b and '>Rental<' not in b and '>On loan<' not in b, 'tech All excludes restricted')
check('Sold Archive' not in b and 'Loaners' not in b, 'tech nav hides lists')
st, b = body(tech, f'/unit/{sold}'); check(st == 200, 'tech can open a sold record')
st, b = body(tech, f'/unit/{rental["id"]}'); check('Transfer location' not in b, 'tech transfer hidden on rental')
tech.post(f'/transfer/{rental["id"]}', data={'location': 'A1'}, headers=H)
check(db.execute('SELECT status FROM units WHERE id=?', (rental['id'],)).fetchone()[0] in ('Rental', 'On loan'), 'tech moved rental')
flashes(tech)
active = db.execute("SELECT id FROM units WHERE status='Active' LIMIT 1").fetchone()[0]
tech.post(f'/transfer/{active}', data={'location': 'B2'}, headers=H)
check(db.execute('SELECT physical_location FROM units WHERE id=?', (active,)).fetchone()[0] == 'B2', 'tech shelf move')
r = tech.get('/api/search?q=' + (rental['serial'] or 'zzz')); check(all('/unit/%d' % rental['id'] != x.get('url') for x in (r.json if isinstance(r.json, list) else r.json.get('results', []))), 'tech suggest hides rental')
st, b = body(tech, '/search?q=' + (rental['serial'] or 'zzz') + '&all=1'); check(f'/unit/{rental["id"]}"' not in b, 'tech search hides rental')
st, b = body(sales, '/search?q=' + (rental['serial'] or 'zzz') + '&all=1'); check(f'/unit/{rental["id"]}' in b or st == 302, 'sales search sees rental')
st, b = body(tech, '/products'); check(st == 200, 'tech products')
st, b = body(tech, '/inventory?view=Active'); check(st == 200 and '$' not in b.split('<table')[1].split('</table>')[0], 'tech no prices in list')

# ---- Sorting ----
st, b = body(sa, '/inventory?view=All&sort=serial&dir=desc')
serials = re.findall(r'<td class="serial">([^<]*)</td>', b)
check(serials == sorted(serials, key=str.lower, reverse=True), 'inventory sort serial desc')
check('Serial Number ▼' in b, 'sort arrow')
st, b = body(sa, '/inventory?view=All&sort=bogus;DROP&dir=x'); check(st == 200, 'bad sort ignored')
st, b = body(tech, '/inventory?view=All&sort=cost'); check(st == 200, 'tech cost sort ignored')
st, b = body(sa, '/repairs?queue=open&sort=received&dir=asc'); check(st == 200 and 'Received ▲' in b, 'repairs sort received')
rows = re.findall(r'<td data-col="received">([A-Z][a-z]{2} \d{1,2}, 20\d\d)</td>', b)   # v1.34: cells carry data-col
from datetime import datetime
ds = [datetime.strptime(x, '%b %d, %Y') for x in rows]; check(ds == sorted(ds) and len(ds) > 3, f'received order {rows[:5]}')
for k in ['ticket', 'rma', 'client', 'rep', 'equipment', 'serial', 'stage', 'team', 'assigned', 'in_stage', 'total']:
    for d in ('asc', 'desc'):
        st, b = body(sa, f'/repairs?queue=open&sort={k}&dir={d}'); check(st == 200 and 'Traceback' not in b, f'repairs sort {k} {d}')
for k in ['core', 'product', 'serial', 'location', 'status', 'in_status', 'last', 'hours', 'cost']:
    st, b = body(sa, f'/cores?stage=all&sort={k}&dir=desc'); check(st == 200, f'cores sort {k}')

# ---- Cost adjustments ----
uid = active
old = db.execute('SELECT cost FROM units WHERE id=?', (uid,)).fetchone()[0]
check(sales.post('/adjust-cost', data={'kind': 'unit', 'record_id': uid, 'amount': '1', 'reason': 'x', 'back': f'/unit/{uid}'}, headers=H).status_code == 403, 'sales adjust blocked')
check(tech.post('/adjust-cost', data={'kind': 'unit', 'record_id': uid, 'amount': '1', 'reason': 'x'}, headers=H).status_code == 403, 'tech adjust blocked')
adm.post('/adjust-cost', data={'kind': 'unit', 'record_id': uid, 'amount': '1200', 'reason': '', 'back': f'/unit/{uid}'}, headers=H)
check(any('reason is required' in m for m in flashes(adm)), 'reason required')
adm.post('/adjust-cost', data={'kind': 'unit', 'record_id': uid, 'amount': '-5', 'reason': 'x', 'back': f'/unit/{uid}'}, headers=H)
check(any("can't be negative" in m for m in flashes(adm)), 'negative rejected')
r = adm.post('/adjust-cost', data={'kind': 'unit', 'record_id': uid, 'amount': '$1,234.50', 'reason': 'Invoice was wrong', 'back': 'https://evil.com'}, headers=H)
check(r.headers['Location'] == '/', 'adjust back redirect safe')
check(db.execute('SELECT cost FROM units WHERE id=?', (uid,)).fetchone()[0] == 1234.5, 'unit cost adjusted')
st, b = body(adm, f'/unit/{uid}'); check('Invoice was wrong' in b and '$1,234.50' in b and 'Adjust cost' in b, 'unit history shown')
st, b = body(sales, f'/unit/{uid}'); check('Invoice was wrong' in b and 'Adjust cost' not in b, 'sales sees history, no form')
st, b = body(tech, f'/unit/{uid}'); check('Invoice was wrong' not in b and 'Cost adjustments' not in b, 'tech no history')
core = db.execute("SELECT id, original_cost FROM core_items WHERE stage='In Repair' LIMIT 1").fetchone()
tx = db.execute('SELECT id FROM core_transactions WHERE core_id=? AND parts_cost>0 LIMIT 1', (core['id'],)).fetchone()
adm.post('/adjust-cost', data={'pick': f'core:{core["id"]}', 'amount': '500', 'reason': 'Supplier credit', 'back': f'/cores/{core["id"]}'}, headers=H)
check(db.execute('SELECT original_cost FROM core_items WHERE id=?', (core['id'],)).fetchone()[0] == 500, 'core cost adjusted')
if tx:
    adm.post('/adjust-cost', data={'pick': f'core_parts:{tx["id"]}', 'amount': '10', 'reason': 'Typo', 'back': f'/cores/{core["id"]}'}, headers=H)
    check(db.execute('SELECT parts_cost FROM core_transactions WHERE id=?', (tx['id'],)).fetchone()[0] == 10, 'core parts adjusted')
st, b = body(adm, f'/cores/{core["id"]}'); check('Supplier credit' in b and 'What to adjust' in b, 'core adjust history')
conv = db.execute("SELECT id FROM core_items WHERE stage='Converted to Stock' LIMIT 1").fetchone()[0]
adm.post('/adjust-cost', data={'pick': f'core:{conv}', 'amount': '5', 'reason': 'x', 'back': f'/cores/{conv}'}, headers=H)
check(any('already stock' in m for m in flashes(adm)), 'converted core blocked')
rq = db.execute('SELECT id FROM customer_repairs WHERE quoted_price IS NOT NULL LIMIT 1').fetchone()[0]
adm.post('/adjust-cost', data={'kind': 'repair_quote', 'record_id': rq, 'amount': '777', 'reason': 'Discount approved', 'back': f'/repairs/{rq}'}, headers=H)
check(db.execute('SELECT quoted_price FROM customer_repairs WHERE id=?', (rq,)).fetchone()[0] == 777, 'quote adjusted')
st, b = body(tech, f'/repairs/{rq}'); check('Discount approved' in b and '777' not in b, 'tech sees reason, not amount')
st, b = body(sa, f'/repairs/{rq}'); check('Adjust quoted price' in b and '$777.00' in b, 'admin sees quote adjust')

# ---- Repair ticket updates with time ----
rid = db.execute("SELECT id FROM customer_repairs WHERE stage='In Repair' LIMIT 1").fetchone()[0]
tech.post(f'/repairs/{rid}/note', data={'work_date': '2026-11-05', 'work_start': '09:00', 'work_end': '10:45', 'note': '1. Tested\n2. Fixed', 'parts': '45', 'other': ''}, headers=H)
check(any('Update posted' in m for m in flashes(tech)), 'repair update posted')
e = db.execute("SELECT * FROM repair_log WHERE repair_id=? ORDER BY id DESC LIMIT 1", (rid,)).fetchone()
check(e['kind'] == 'update' and e['hours'] == 1.75 and e['parts_cost'] == 45 and e['work_start'] == '09:00', f'update row {dict(e)}')
tech.post(f'/repairs/{rid}/note', data={'work_start': '11:00', 'work_end': '10:00', 'note': 'x'}, headers=H)
check(any('after the start' in m for m in flashes(tech)), 'end before start rejected')
tech.post(f'/repairs/{rid}/note', data={'work_start': '11:00', 'note': 'x'}, headers=H)
check(any('both a start and an end' in m for m in flashes(tech)), 'start only rejected')
tech.post(f'/repairs/{rid}/note', data={'parts': '-3', 'note': 'x'}, headers=H)
check(any('negative' in m for m in flashes(tech)), 'negative part rejected')
st, b = body(tech, f'/repairs/{rid}')
check('9:00 AM–10:45 AM (1.75 hrs)' in b and 'Costs recorded' in b and 'Parts $45.00' not in b, 'tech log view')
check('data-time="start"' in b and 'Ticket update — <span class="signer">Riley Repair</span>' in b, 'tech update form')
check('Time logged: 1.75 hrs' in b or 'Time logged:' in b, 'time logged card')
st, b = body(sales, f'/repairs/{rid}'); check('Parts $45.00' in b, 'sales sees cost')
adm.post(f'/repairs/{rid}/note', data={'note': 'On behalf', 'technician': 'repair'}, headers=H)
check(db.execute("SELECT actor FROM repair_log WHERE repair_id=? ORDER BY id DESC LIMIT 1", (rid,)).fetchone()[0] == 'repair', 'admin on behalf')
check(sales.post(f'/repairs/{rid}/note', data={'note': 'Called client'}, headers=H).status_code == 302, 'sales can post')

# ---- Tighter tech edits ----
t0 = db.execute('SELECT * FROM customer_repairs WHERE id=?', (rid,)).fetchone()
tech.post(f'/repairs/{rid}/update', data={'serial': 'HACK', 'model': 'HACK', 'rma': 'RMA-HACK', 'customer': 'x', 'location': 't1', 'eval_findings': 'Found it'}, headers=H)
t1 = db.execute('SELECT * FROM customer_repairs WHERE id=?', (rid,)).fetchone()
check(t1['serial'] == t0['serial'] and t1['model'] == t0['model'] and t1['rma'] == t0['rma'] and t1['client_id'] == t0['client_id'], 'tech equipment/client locked')
check(t1['location'] == 'T1' and 'Found it' in (t1['eval_findings'] or ''), 'tech location + eval saved')
st, b = body(tech, f'/repairs/{rid}'); check(re.search(r'name="serial"[^>]*readonly', b) is not None, 'serial readonly for tech')
ship.post(f'/repairs/{rid}/update', data={'serial': 'SN-FIXED'}, headers=H)
check(db.execute('SELECT serial FROM customer_repairs WHERE id=?', (rid,)).fetchone()[0] == 'SN-FIXED', 'shipping corrects serial')

# ---- Tech creates own ticket ----
st, b = body(tech, '/repairs/new'); check(st == 200 and re.search(r'<option value="repair" selected>', b), 'tech new ticket defaults to self')
cl = db.execute('SELECT client_code, name FROM clients LIMIT 1').fetchone()
r = tech.post('/repairs/new', data={'customer': f"{cl['client_code']} · {cl['name']}", 'received_date': '2026-11-05', 'serial': 'TECH-NEW-1', 'model': 'L1'}, headers=H)
new = db.execute("SELECT * FROM customer_repairs WHERE serial='TECH-NEW-1'").fetchone()
check(new is not None and new['assigned_to'] == 'repair', 'tech ticket created and assigned')
st, b = body(tech, '/repairs'); check('+ New Repair Ticket' in b, 'tech sees new ticket button')

# ---- Core start/end ----
cid = db.execute("SELECT id FROM core_items WHERE stage='Needs Repair' LIMIT 1").fetchone()[0]
tech.post(f'/cores/{cid}/update', data={'work_date': '2026-11-05', 'work_start': '13:00', 'work_end': '13:30', 'body': '', 'status': 'Needs Repair'}, headers=H)
u = db.execute('SELECT * FROM core_transactions WHERE core_id=? ORDER BY id DESC LIMIT 1', (cid,)).fetchone()
check(u['hours'] == 0.5 and u['work_start'] == '13:00', 'core time-only update')
tech.post(f'/cores/{cid}/update', data={'work_start': '13:00', 'work_end': '12:00', 'body': 'x', 'status': 'Needs Repair'}, headers=H)
check(any('after the start' in m for m in flashes(tech)), 'core bad time rejected')
st, b = body(tech, f'/cores/{cid}'); check('1:00 PM–1:30 PM (0.50 hrs)' in b and 'Time logged: 0.50 hrs' in b, 'core time shown')
st, b = body(tech, '/cores'); check('Hours' in b, 'cores hours column')
print('FAILS:', len(fails))
