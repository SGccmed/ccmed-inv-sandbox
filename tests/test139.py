"""v1.39 tests: RMA numbers RMA-MMDDYY-NNN, the yellow Unassigned flag on repair tickets (a comment doesn't assign), Open box
condition, the Sales page's Manufacturer → Model → item pickers, Shipping → Outbound's shared layout (no code column, item first,
condition, packing slips for loaners and repairs) and one Recently shipped list without a code column.
Usage: python test139.py <app dir> <db>"""
import json, os, re, sys
from datetime import date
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
db = TK.conn()
q1 = lambda sql, *a: db.execute(sql, a).fetchone()
page = lambda cl, p: cl.get(p).get_data(as_text=True)
adm, sales, ship, tech = login('admin'), login('sales'), login('shipping'), login('repair')
cl1 = db.execute("SELECT * FROM clients WHERE status='Active' ORDER BY id LIMIT 1").fetchone()
day = date.today().strftime('%m%d%y')

# ---------------- RMA numbers ----------------
for n, serial in enumerate(['DMRMA1', 'DMRMA2'], 1):
    sales.post('/repairs/new', data={'kind': 'customer', 'customer': cl1['client_code'], 'model': 'Probe', 'serial': serial, 'received_date': '2026-12-01',
               'assigned_to': ''}, headers=H)
t1, t2 = q1("SELECT * FROM customer_repairs WHERE serial='DMRMA1'"), q1("SELECT * FROM customer_repairs WHERE serial='DMRMA2'")
check(t1['rma'] == f'RMA-{day}-001' and t2['rma'] == f'RMA-{day}-002', f"RMA-MMDDYY-NNN numbering ({t1['rma']}, {t2['rma']})")
check(f'RMA-{day}-003' in page(sales, '/repairs/new'), 'the next number is suggested on the form')

# ---------------- Unassigned ----------------
check(not t1['assigned_to'], 'ticket created unassigned')
html = page(tech, f"/repairs/{t1['id']}")
check("isn't assigned to anyone" in html, 'yellow flag for a technician')
check('href="#assign"' in page(adm, f"/repairs/{t1['id']}"), 'Admins get a link to the Assigned to box')
tech.post(f"/repairs/{t1['id']}/note", data={'note': 'Looked at it'}, headers=H)
check(not q1('SELECT assigned_to FROM customer_repairs WHERE id=?', t1['id'])[0], 'a comment does not assign the ticket')
check("isn't assigned to anyone" in page(tech, f"/repairs/{t1['id']}"), 'still flagged after a comment')
check(re.search(r'data-col="assigned"><span class="pill yellow"[^>]*>Unassigned', page(adm, '/repairs?queue=all')), 'list: Unassigned in yellow')

# ---------------- Open box ----------------
check('Open box' in page(adm, '/inventory/new'), 'Open box condition on + New Inventory')

# ---------------- Sales: Manufacturer → Model → item ----------------
html = page(sales, '/sales')
pool = json.loads(html.split('id="pool-sell"')[1].split('>', 1)[1].split('</script>')[0])
check(pool and all({'mfr', 'model', 'pick', 'label'} <= set(p) for p in pool), 'sell picker list has manufacturer, model, item text')
check('select data-casc="sell" data-level="mfr"' in html and 'name="item" data-casc="sell" data-level="item"' in html, 'three linked menus')
p = next(x for x in pool if 'S/N' in x['pick'])
check(re.match(r'^[^·]+ · .*S/N .+ · (CC-|#)', p['pick']), f"item text is condition · (DOM ·) S/N · code ({p['pick']})")
r = sales.post('/sales/new', data={'item': p['label'], 'customer': cl1['client_code'], 'price': '10'}, headers=H)
check(r.status_code == 302 and q1('SELECT status FROM units WHERE id=?', p['id'])[0] == 'Sold archive', 'sold through the menus')
r = sales.post('/sales/new', data={'item': pool[-1]['label'], 'customer': '', 'price': '10'}, headers=H)
check(r.status_code == 400 and f'data-keep="{pool[-1]["label"]}"' in r.get_data(as_text=True).replace('&#34;', '"'), 'a problem keeps the picked item')

# ---------------- Shipping → Outbound ----------------
s = q1('SELECT * FROM sales WHERE unit_id=?', p['id'])
db.execute("UPDATE customer_repairs SET stage='Ready to Ship' WHERE id=?", (t2['id'],)); db.commit()
free = q1("""SELECT id, inventory_code FROM units u WHERE status='Active' AND voided_at IS NULL AND inventory_code IS NOT NULL
             AND NOT EXISTS (SELECT 1 FROM stock_marks m WHERE m.unit_id=u.id)
             AND NOT EXISTS (SELECT 1 FROM core_items k WHERE k.source_unit_id=u.id AND k.stage NOT IN ('Converted to Stock','Returned to Stock','Archived','Voided'))""")
sales.post(f"/repairs/{t1['id']}/loaner", data={'item': free['inventory_code']}, headers=H)
loan = q1('SELECT * FROM loaners WHERE repair_id=?', t1['id'])
html = page(ship, '/shipping?tab=outbound')
heads = re.findall(r'<tr><th>(.*?)</tr>', html)
check(heads and all(h.startswith('Item</th>') for h in heads), 'every outbound table starts with Item (no code column)')
check(html.count('<th>Condition</th>') == 3 and html.count('class="ob-ship"') >= 3, 'condition column and one-line Shipped forms')
check(f'title="{s["code"]}"' in html and f'title="{loan["code"]}"' in html, 'codes kept as a hover on the item')
check(f"/loaners/{loan['id']}/slip" in html and f"/repairs/{t2['id']}/slip" in html and f"/sales/{s['id']}/slip" in html, 'packing slips on all three')
for path, label in [(f"/loaners/{loan['id']}/slip", 'Loaner'), (f"/repairs/{t2['id']}/slip", 'Repair')]:
    slip = page(ship, path)
    check('Packing slip' in slip and label in slip and cl1['name'] in slip and '$' not in slip, f'{label} packing slip, no prices')
    check(tech.get(path).status_code == 403, f'{label} slip: not for technicians')
ship.post(f"/sales/{s['id']}/ship", data={'carrier': 'UPS', 'tracking': '1Z139'}, headers=H)
recent = page(ship, '/shipping?tab=outbound').split('Recently shipped')[1]
check('<th>What</th>' not in recent and '1Z139' in recent and f'title="{s["code"]}"' in recent, 'Recently shipped: item first, no code column')

db.close()
print('FAILS:', len(fails))
sys.exit(1 if fails else 0)
