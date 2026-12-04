"""v1.15 tests: Product history, Send to repair / Return to stock, Repair record box removed, converted stock not
flagged against its own core, same-unit customer repairs linked both ways, one Cost box.
Usage: python test115.py <app dir> <db>"""
import os, re, sys
appdir, dbfile = sys.argv[1:3]
os.environ.update(CCM_DB_PATH=dbfile, CCM_SECRET='x' * 32, CCM_SECURE_COOKIES='0', CCM_USERS_FILE=os.devnull)
sys.path.insert(0, appdir); os.chdir(appdir)
import app as A, auth
import testkit as TK  # random test accounts and password for this run (testkit.py)
TK.install(A, auth)
c = TK.conn()
for u, r in [('sgascoine', 'SuperAdmin'), ('admin', 'Admin'), ('sales', 'Sales'), ('shipping', 'Shipping'), ('repair', 'Technician')]:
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
sa, adm, sales, ship, tech = (login(u) for u in ('sgascoine', 'admin', 'sales', 'shipping', 'repair'))
db = TK.conn()
page = lambda cl, p: cl.get(p).get_data(as_text=True)

# ---- Receiving records who did it ----
r = ship.post('/inventory/new', data={'type[]': 'CC', 'manufacturer[]': 'GE', 'product[]': 'C1-6-D', 'serial[]': 'H115-A', 'location[]': 'B1',
                                      'cost[]': '500', 'received_date[]': '2026-11-13'}, headers=H)
u = db.execute("SELECT * FROM units WHERE serial='H115-A'").fetchone()
check(r.status_code == 302 and u['received_by'] == 'shipping', 'received_by recorded')
uid = u['id']
html = page(sa, f'/unit/{uid}')
check('Product history' in html and 'Received on + New Inventory by Shipping' in html, 'history: received line with who')
check('Location history' not in html and 'Repair records' not in html and 'Repair record</h3>' not in html, 'old boxes gone')
check(sa.post(f'/repair/{uid}', data={'type': 'x'}, headers=H).status_code in (404, 405), 'old repair-record route removed')

# ---- Moves keep who moved it ----
ship.post(f'/transfer/{uid}', data={'location': 'B2', 'note': 'Moved to probe shelf'}, headers=H)
m = db.execute('SELECT * FROM movements WHERE unit_id=? ORDER BY id DESC LIMIT 1', (uid,)).fetchone()
check(m['actor'] == 'shipping' and m['note'] == 'Moved to probe shelf', 'movement actor stored separately')
db.execute("INSERT INTO movements(unit_id, old_location, new_location, note, created_at) VALUES (?,?,?,?,?)",
           (uid, 'B2', 'B3', f'Old style note [{TK.USERS["sales"]}]', '2026-01-02 09:00:00'))
db.commit()
html = page(sa, f'/unit/{uid}')
check('Moved B1 → B2 by Shipping' in html and 'Moved B2 → B3 by Sales' in html and 'Old style note' in html and '[sales]' not in html, 'moves in history (old notes parsed)')

# ---- Send to repair ----
check(tech.post(f'/unit/{uid}/send-to-repair', data={'reason': 'x'}, headers=H).status_code == 403, 'technician cannot send to repair')
check('Send to repair' not in page(tech, f'/unit/{uid}'), 'tech has no Send to repair box')
for who in (sa, adm, sales, ship):
    check('Send to repair</h3>' in page(who, f'/unit/{uid}'), 'send box shown')
sales.post(f'/unit/{uid}/send-to-repair', data={'reason': ''}, headers=H)
check(db.execute('SELECT COUNT(*) FROM core_items WHERE source_unit_id=?', (uid,)).fetchone()[0] == 0, 'reason required')
flashes(sales)
r = sales.post(f'/unit/{uid}/send-to-repair', data={'reason': 'Intermittent dropout'}, headers=H)
core = db.execute('SELECT * FROM core_items WHERE source_unit_id=?', (uid,)).fetchone()
u = db.execute('SELECT * FROM units WHERE id=?', (uid,)).fetchone()
check(r.status_code == 302 and core and core['stage'] == 'Needs Repair' and core['original_cost'] == 0 and core['received_by'] == 'sales', f'core opened {dict(core) if core else None}')
check(u['physical_location'] == 'Repair' and u['status'] == 'Active', 'item at Repair, status unchanged')
check(any('Sent to repair as CR-' in f for f in flashes(sales)), 'send message')
ship.post(f'/unit/{uid}/send-to-repair', data={'reason': 'again'}, headers=H)
check(db.execute('SELECT COUNT(*) FROM core_items WHERE source_unit_id=?', (uid,)).fetchone()[0] == 1, 'one open repair at a time')
html = page(sa, f'/unit/{uid}')
check(f"In repair</dt>" in html and core['inventory_code'] in html and 'Already in repair' in html, 'unit shows open repair')
check(re.search(r'Now:</b> Active · Repair · in repair as CR-', html), 'Now line')
check(f"Sent to repair as {core['inventory_code']} by Sales" in html and 'Intermittent dropout' in html, 'history: sent to repair')
cpage = page(sa, f"/cores/{core['id']}")
check('Repair of our stock item' in cpage and 'Repair of a stock item' in cpage, 'core page names the stock item')
check(core['inventory_code'] in page(sa, '/cores'), 'repair core in the open cores list')
check('Same serial' not in page(sa, f'/unit/{uid}'), 'its own repair core is not a duplicate-serial warning')

# Tech works it; convert is refused; Admin returns it
tech.post(f"/cores/{core['id']}/update", data={'body': 'Replaced cable', 'parts': '120', 'other': '15', 'status': 'In Repair'}, headers=H)
tech.post(f"/cores/{core['id']}/update", data={'body': 'Tested OK', 'status': 'Ready for Stock'}, headers=H)
n_units = db.execute('SELECT COUNT(*) FROM units').fetchone()[0]
sa.post(f"/cores/{core['id']}/convert", headers=H)
check(db.execute('SELECT COUNT(*) FROM units').fetchone()[0] == n_units, 'convert refused for a stock item repair')
flashes(sa)
cpage = page(sa, f"/cores/{core['id']}")
check('Return to stock</button>' in cpage and 'Convert to CC Stock' not in cpage, 'return form instead of convert')
check(sales.post(f"/cores/{core['id']}/return", data={'location': 'A3'}, headers=H).status_code == 403, 'sales cannot return to stock')
sa.post(f"/cores/{core['id']}/return", data={'location': 'Repair'}, headers=H)
check(db.execute('SELECT stage FROM core_items WHERE id=?', (core['id'],)).fetchone()[0] == 'Ready for Stock', 'must pick a shelf')
flashes(sa)
sa.post(f"/cores/{core['id']}/return", data={'location': 'a3'}, headers=H)
u = db.execute('SELECT * FROM units WHERE id=?', (uid,)).fetchone()
k = db.execute('SELECT * FROM core_items WHERE id=?', (core['id'],)).fetchone()
check(k['stage'] == 'Returned to Stock' and u['physical_location'] == 'A3' and u['status'] == 'Active', 'back on shelf A3')
check(abs(u['cost'] - 635) < 0.001, f'repair costs added to cost {u["cost"]}')
check(db.execute('SELECT COUNT(*) FROM units').fetchone()[0] == n_units, 'same stock item, not a new one')
adj = db.execute("SELECT * FROM cost_adjustments WHERE page=? ORDER BY id DESC LIMIT 1", (f'/unit/{uid}',)).fetchone()
check(adj and adj['old_value'] == 500 and adj['new_value'] == 635 and core['inventory_code'] in adj['reason'], 'cost change recorded')
check(core['inventory_code'] not in page(sa, '/cores'), 'returned core leaves the open list')
check(f"{core['inventory_code']}" in page(sa, '/cores?stage=Returned%20to%20Stock'), 'Returned to Stock filter')
tech.post(f"/cores/{core['id']}/update", data={'body': 'late note'}, headers=H)
check(db.execute('SELECT COUNT(*) FROM core_transactions WHERE core_id=? AND description=?', (core['id'], 'late note')).fetchone()[0] == 0, 'returned core locked')
html = page(sa, f'/unit/{uid}')
check('Back from repair' in html and 'QC sign-off by' in html and 'Moved Repair → A3' in html, 'history: repair work and return')
check('$500.00 → $635.00' in html, 'cost box shows the repair cost change')
# newest first
titles = re.findall(r'<div class="ev">\s*<b>(?:<a [^>]+>)?([^<]+)', html)
pos = lambda t: next((i for i, x in enumerate(titles) if x.startswith(t)), -1)
check(titles and titles[0].startswith('Back from repair') and pos('Sent to repair') > 0 and pos('Received on') > pos('Sent to repair')
      and titles[-1].startswith('Moved B2 → B3'), f'newest first {titles}')

# ---- Costs only for roles that see costs ----
html = page(tech, f'/unit/{uid}')
check('Product history' in html and '$' not in html.split('Product history')[1].split('</main>')[0] and '<h3>Cost</h3>' not in html, 'tech: history without amounts, no Cost box')
html = page(ship, f'/unit/{uid}')
check('<h3>Cost</h3>' not in html and 'Repair costs from' not in html, 'shipping: no costs')
html = page(sales, f'/unit/{uid}')
check('<h3>Cost</h3>' in html and '$635.00' in html and 'Adjust cost</button>' not in html, 'sales: Cost box without the form')
html = page(adm, f'/unit/{uid}')
check('<h3>Cost</h3>' in html and 'Adjust cost</button>' in html and 'Cost adjustments' not in html, 'admin: one Cost box with the form')

# ---- Converted core: no duplicate-serial flag, linked both ways ----
conv = db.execute("SELECT * FROM core_items WHERE converted_unit_id IS NOT NULL AND TRIM(COALESCE(serial,''))<>'' LIMIT 1").fetchone()
check(conv is not None, 'demo has a converted core')
html = page(sa, f"/unit/{conv['converted_unit_id']}")
check('Came from</dt>' in html and conv['inventory_code'] in html, 'came-from link')
warn = html.split('Same serial number on other records')[1].split('</div>')[0] if 'Same serial number on other records' in html else ''
check(conv['inventory_code'] not in warn, 'own core not flagged as duplicate serial')
check(f"Received as core {conv['inventory_code']}" in html and 'Converted to stock as' in html, 'history: core origin and conversion')
# the original v1.15 report: convert a core whose serial is unique -> no warning at all
r = ship.post('/inventory/new', data={'type[]': 'CR', 'manufacturer[]': 'Philips', 'product[]': 'C5-1', 'serial[]': 'H115-CORE', 'location[]': 'C1',
                                      'cost[]': '400', 'received_date[]': '2026-11-13'}, headers=H)
k = db.execute("SELECT * FROM core_items WHERE serial='H115-CORE'").fetchone()
check(k['received_by'] == 'shipping', 'core received_by')
tech.post(f"/cores/{k['id']}/update", data={'body': 'Fixed', 'parts': '50', 'status': 'Ready for Stock'}, headers=H)
sa.post(f"/cores/{k['id']}/convert", headers=H)
newu = db.execute("SELECT * FROM units WHERE serial='H115-CORE'").fetchone()
html = page(sa, f"/unit/{newu['id']}")
check('Same serial number on other records' not in html, 'converted core: no duplicate warning')
check('Received as core' in html and 'by Shipping' in html, 'converted item history names the receiver')

# ---- Same unit back as a customer repair ----
cl = db.execute('SELECT client_code, name FROM clients LIMIT 1').fetchone()
sales.post('/repairs/new', data={'customer': cl['client_code'], 'received_date': '2026-11-13', 'manufacturer': 'GE', 'model': 'C1-6-D',
                                 'serial': 'h115-a', 'location': 'Repair'}, headers=H)
rp = db.execute("SELECT * FROM customer_repairs WHERE UPPER(serial)='H115-A'").fetchone()
html = page(sa, f'/unit/{uid}')
check('Same unit came in as a customer repair' in html and f"/repairs/{rp['id']}" in html, 'unit flags same-unit RP')
check(f"Came in as customer repair {rp['inventory_code']}" in html, 'history: customer repair line')
rpage = page(sa, f"/repairs/{rp['id']}")
check('Same unit as our stock item' in rpage and f'/unit/{uid}' in rpage, 'RP ticket links back to the stock item')
# same serial, different product: stays a plain warning
sales.post('/repairs/new', data={'customer': cl['client_code'], 'received_date': '2026-11-13', 'manufacturer': 'Philips', 'model': 'X7-2T',
                                 'serial': 'H115-A', 'location': 'Repair'}, headers=H)
rp2 = db.execute("SELECT * FROM customer_repairs WHERE serial='H115-A' AND model='X7-2T'").fetchone()
html = page(sa, f'/unit/{uid}')
warn = html.split('Same serial number on other records')[1].split('</div>')[0] if 'Same serial number on other records' in html else ''
check(f"/repairs/{rp2['id']}" in warn and f"/repairs/{rp2['id']}" not in html.split('Product history')[1], 'different product: warning only')
check('Same unit as our stock item' not in page(sa, f"/repairs/{rp2['id']}"), 'different product: no link back')

# ---- Sold items can't be sent ----
db.execute("UPDATE units SET status='Sold archive' WHERE id=?", (newu['id'],)); db.commit()
sa.post(f"/unit/{newu['id']}/send-to-repair", data={'reason': 'x'}, headers=H)
check(db.execute('SELECT COUNT(*) FROM core_items WHERE source_unit_id=?', (newu['id'],)).fetchone()[0] == 0, 'sold item not sent')
print('FAILS:', len(fails))
