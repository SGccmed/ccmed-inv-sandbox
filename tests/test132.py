"""v1.32 tests: fixing mistakes. Edit a stock item after receiving (Shipping: typed fields only; Admin: list fields too;
reason required; Product history), void / un-void stock items, cores, repair tickets and customers (refused while in
use, hidden from lists, counts and search, changes refused while voided), permanent delete (SuperAdmin, voided only,
typed code, refused while linked, delete log), Voided records page.
Usage: python test132.py <app dir> <db>"""
import os, sys
appdir, dbfile = sys.argv[1:3]
os.environ.update(CCM_DB_PATH=dbfile, CCM_SECRET='x' * 32, CCM_SECURE_COOKIES='0', CCM_USERS_FILE=os.devnull)
for k in ('CCM_MAIL_TENANT_ID', 'CCM_MAIL_CLIENT_ID', 'CCM_MAIL_CLIENT_SECRET', 'CCM_MAIL_FROM'):
    os.environ.pop(k, None)
sys.path.insert(0, appdir); os.chdir(appdir)
import app as A, auth
import testkit as TK
TK.install(A, auth)
c = TK.conn()
for u, r in [('sgascoine', 'SuperAdmin'), ('admin', 'Admin'), ('sales', 'Sales'), ('shipping', 'Shipping'), ('repair', 'Technician')]:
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
sa, adm, sales, ship, tech = login('sgascoine'), login('admin'), login('sales'), login('shipping'), login('repair')

# ---------------- edit a stock item ----------------
u = q1("SELECT * FROM units WHERE status='Active' AND serial IS NOT NULL ORDER BY id LIMIT 1")
uid = u['id']
html = page(ship, f'/unit/{uid}')
check('Fix a mistake: edit details' in html and 'name="serial"' in html and 'name="manufacturer"' not in html and '(Admin)' in html,
      'Shipping: typed fields editable, list fields read-only')
check('Fix a mistake' not in page(sales, f'/unit/{uid}') and 'Fix a mistake' not in page(tech, f'/unit/{uid}'), 'Sales / Technicians: no fix box')
check(tech.post(f'/unit/{uid}/edit', data={'serial': 'X', 'reason': 'x'}, headers=H).status_code == 403, 'tech refused')
ship.post(f'/unit/{uid}/edit', data={'serial': 'DMFIXED01', 'reason': ''}, headers=H)
check(q1('SELECT serial FROM units WHERE id=?', uid)[0] == u['serial'] and any('reason' in m for m in flashes(ship)), 'reason required')
ship.post(f'/unit/{uid}/edit', data={'serial': 'DMFIXED01', 'dom': '2024-05', 'condition': u['condition'] or '', 'notes': u['notes'] or '',
                                     'manufacturer': 'Samsung', 'product_raw': 'Hacked model', 'reason': 'Serial mistyped at receiving'}, headers=H)
x = q1('SELECT * FROM units WHERE id=?', uid)
check(x['serial'] == 'DMFIXED01' and x['dom'] == '2024-05', 'Shipping changed serial and DOM')
check(x['manufacturer'] == u['manufacturer'] and x['product_raw'] == u['product_raw'], 'Shipping list-field values ignored by the server')
html = page(adm, f'/unit/{uid}')
check(f"Serial changed: {u['serial']} → DMFIXED01" in html and 'Reason: Serial mistyped at receiving' in html, 'change in the Product history')
check(q1("SELECT COUNT(*) FROM record_changes WHERE kind='unit' AND record_id=? AND action='edit'", uid)[0] == 2, 'two fields logged')
check('name="manufacturer"' in html and 'dl-products' in html, 'Admin: list fields editable')
adm.post(f'/unit/{uid}/edit', data={'manufacturer': 'Mystery Make', 'product_raw': u['product_raw'], 'reason': 'x'}, headers=H)
check(q1('SELECT manufacturer FROM units WHERE id=?', uid)[0] == u['manufacturer'], 'unlisted manufacturer refused')
p = q1('SELECT * FROM products WHERE active=1 AND manufacturer IS NOT NULL ORDER BY id LIMIT 1')
adm.post(f'/unit/{uid}/edit', data={'manufacturer': p['manufacturer'], 'product_raw': p['model'], 'product_id': p['id'], 'reason': 'Wrong model picked'}, headers=H)
x = q1('SELECT * FROM units WHERE id=?', uid)
check(x['product_raw'] == p['model'] and x['product_id'] == p['id'] and x['manufacturer'] == p['manufacturer'], 'Admin: model linked to the catalog product')
adm.post(f'/unit/{uid}/edit', data={'serial': 'DMFIXED01', 'reason': 'nothing'}, headers=H)
check(any('No changes' in m for m in flashes(adm)), 'no change, nothing logged')

# ---------------- void a stock item ----------------
loaned = q1("SELECT unit_id FROM loaners WHERE status='Open' LIMIT 1")[0]
adm.post(f'/void/unit/{loaned}', data={'reason': 'test'}, headers=H)
check(q1('SELECT voided_at FROM units WHERE id=?', loaned)[0] is None and any('open loan' in m for m in flashes(adm)), 'item on an open loan: refused')
check(ship.post(f'/void/unit/{uid}', data={'reason': 'x'}, headers=H).status_code == 403, 'Shipping cannot void')
adm.post(f'/void/unit/{uid}', data={'reason': ''}, headers=H)
check(q1('SELECT voided_at FROM units WHERE id=?', uid)[0] is None, 'void needs a reason')
before_active = page(adm, '/inventory')
adm.post(f'/void/unit/{uid}', data={'reason': 'Entered twice'}, headers=H)
x = q1('SELECT * FROM units WHERE id=?', uid)
check(x['status'] == 'Voided' and x['voided_at'] and x['void_reason'] == 'Entered twice', 'item voided')
html = page(adm, f'/unit/{uid}')
check('fx-banner' in html and 'Entered twice' in html and 'Un-void' in html, 'banner and Un-void on the page')
check(f'href="/unit/{uid}"' not in page(adm, '/inventory?view=All') and f'href="/unit/{uid}"' not in page(adm, '/inventory'), 'hidden from inventory lists')
flashes(adm)
check(f'href="/unit/{uid}"' not in page(adm, '/search?q=DMFIXED01&all=1'), 'hidden from search')
ship.post(f'/transfer/{uid}', data={'location': 'A1', 'note': 'x'}, headers=H)
check(q1('SELECT status FROM units WHERE id=?', uid)[0] == 'Voided' and any('voided' in m for m in flashes(ship)), 'changes refused while voided')
check(q1('SELECT review_flags FROM units WHERE id=?', uid)[0] in (None, ''), 'not in Needs Review')
check('Voided by' in page(adm, f'/unit/{uid}'), 'void in the Product history')
check(f'/unit/{uid}' in page(adm, '/admin/voided') and sales.get('/admin/voided').status_code == 403, 'Voided records page (Admins only)')
adm.post(f'/unvoid/unit/{uid}', data={'reason': 'Not a duplicate after all'}, headers=H)
x = q1('SELECT * FROM units WHERE id=?', uid)
check(x['status'] == 'Active' and x['voided_at'] is None, 'un-void puts the status back')

# ---------------- cores and repair tickets ----------------
core = q1("SELECT * FROM core_items WHERE stage='Needs Repair' ORDER BY id LIMIT 1")
open_cores = lambda: q1("SELECT COUNT(*) FROM core_items WHERE stage NOT IN ('Converted to Stock','Returned to Stock','Archived','Voided')")[0]
n0 = open_cores()
adm.post(f"/void/core/{core['id']}", data={'reason': 'Duplicate core'}, headers=H)
check(q1('SELECT stage FROM core_items WHERE id=?', core['id'])[0] == 'Voided' and open_cores() == n0 - 1, 'core voided, off the open count')
flashes(adm)
check(core['inventory_code'] not in page(adm, '/repairs?type=core&stage=all'), 'core hidden from the All list')
adm.post(f"/unvoid/core/{core['id']}", data={'reason': 'oops'}, headers=H)
check(q1('SELECT stage FROM core_items WHERE id=?', core['id'])[0] == 'Needs Repair', 'core un-voided back to its stage')

t = q1("SELECT * FROM customer_repairs WHERE stage='In Repair' ORDER BY id LIMIT 1")
adm.post(f"/void/repair/{t['id']}", data={'reason': 'Opened by mistake'}, headers=H)
x = q1('SELECT * FROM customer_repairs WHERE id=?', t['id'])
check(x['stage'] == 'Closed' and x['resolution'] == 'Voided' and x['voided_at'], 'ticket voided (closed, resolution Voided)')
flashes(adm)
check(t['inventory_code'] not in page(adm, '/repairs?queue=closed') and t['inventory_code'] not in page(adm, '/repairs'), 'hidden from the queues')
check('Voided. Reason: Opened by mistake' in page(adm, f"/repairs/{t['id']}"), 'in the ticket work log')
adm.post(f"/repairs/{t['id']}/note", data={'text': 'x', 'status': 'Repair Complete'}, headers=H)
check(q1('SELECT stage FROM customer_repairs WHERE id=?', t['id'])[0] == 'Closed', 'ticket update refused while voided')
adm.post(f"/unvoid/repair/{t['id']}", data={'reason': 'Real ticket'}, headers=H)
x = q1('SELECT * FROM customer_repairs WHERE id=?', t['id'])
check(x['stage'] == 'In Repair' and x['resolution'] == t['resolution'] and x['voided_at'] is None, 'ticket un-voided back to In Repair')

# ---------------- customers ----------------
busy = q1("SELECT client_id FROM customer_repairs WHERE stage<>'Closed' AND client_id IS NOT NULL LIMIT 1")[0]
adm.post(f'/void/customer/{busy}', data={'reason': 'x'}, headers=H)
check(q1('SELECT voided_at FROM clients WHERE id=?', busy)[0] is None and any('open repair' in m for m in flashes(adm)), 'customer with open repairs: refused')
free = q1("""SELECT id, client_code, name FROM clients cl WHERE NOT EXISTS (SELECT 1 FROM customer_repairs r WHERE r.client_id=cl.id)
             AND NOT EXISTS (SELECT 1 FROM loaners l WHERE l.client_id=cl.id) AND NOT EXISTS (SELECT 1 FROM owed_cores o WHERE o.client_id=cl.id)
             AND NOT EXISTS (SELECT 1 FROM stock_requests s WHERE s.client_id=cl.id) ORDER BY id LIMIT 1""")
adm.post(f"/void/customer/{free['id']}", data={'reason': 'Duplicate of another customer'}, headers=H)
check(q1('SELECT status FROM clients WHERE id=?', free['id'])[0] == 'Voided', 'customer voided')
api = adm.get('/api/customers?q=' + free['client_code']).get_json()
check(not any(r['code'] == free['client_code'] for r in api['results']), 'not in the customer drop-down')
check(f"/clients/{free['id']}\"" not in page(adm, '/clients'), 'not in the customer list')
r = adm.post('/repairs/new', data={'customer': f"{free['client_code']} · {free['name']}", 'model': 'X', 'rma': ''}, headers=H)
check(r.status_code == 400, 'a voided customer can’t be picked for a new ticket')

# ---------------- delete ----------------
check(adm.post(f"/delete/customer/{free['id']}", data={'confirm_code': free['client_code']}, headers=H).status_code == 403, 'Admin cannot delete')
sa.post(f"/delete/customer/{free['id']}", data={'confirm_code': 'CL-99999'}, headers=H)
check(q1('SELECT id FROM clients WHERE id=?', free['id']) and any('exactly' in m for m in flashes(sa)), 'wrong code refused')
sa.post(f"/delete/customer/{free['id']}", data={'confirm_code': free['client_code'].lower()}, headers=H)
check(q1('SELECT id FROM clients WHERE id=?', free['id']) is None, 'voided customer deleted')
d = q1("SELECT * FROM delete_log WHERE kind='customer' AND record_id=?", free['id'])
check(d and d['code'] == free['client_code'] and free['name'] in d['details'] and d['reason'] == 'Duplicate of another customer', 'delete log keeps a copy')
check(free['client_code'] in page(sa, '/admin/voided'), 'delete log on the Voided records page')
sa.post(f'/delete/unit/{uid}', data={'confirm_code': x['inventory_code'] or f'Legacy #{uid}'}, headers=H)
check(q1('SELECT id FROM units WHERE id=?', uid) and any('Void it first' in m for m in flashes(sa)), 'not voided: delete refused')
# a stock item with a returned loan is still linked to it
linked = q1("SELECT unit_id FROM loaners WHERE status<>'Open' LIMIT 1")[0]
adm.post(f'/void/unit/{linked}', data={'reason': 'test'}, headers=H)
code = q1("SELECT COALESCE(inventory_code, 'Legacy #' || id) FROM units WHERE id=?", linked)[0]
sa.post(f'/delete/unit/{linked}', data={'confirm_code': code}, headers=H)
check(q1('SELECT id FROM units WHERE id=?', linked) and any('still linked' in m for m in flashes(sa)), 'linked record: delete refused')
plain = q1("""SELECT id, COALESCE(inventory_code, 'Legacy #' || id) code FROM units u WHERE status='Active'
              AND NOT EXISTS (SELECT 1 FROM loaners l WHERE l.unit_id=u.id) AND NOT EXISTS (SELECT 1 FROM core_items k WHERE k.source_unit_id=u.id OR k.converted_unit_id=u.id)
              AND id<>? ORDER BY id LIMIT 1""", uid)
adm.post(f"/void/unit/{plain['id']}", data={'reason': 'Test row'}, headers=H)
sa.post(f"/delete/unit/{plain['id']}", data={'confirm_code': plain['code']}, headers=H)
check(q1('SELECT id FROM units WHERE id=?', plain['id']) is None and q1("SELECT COUNT(*) FROM movements WHERE unit_id=?", plain['id'])[0] == 0, 'stock item deleted with its moves')

# pages open, no errors
before = q1('SELECT COUNT(*) FROM error_log')[0]
for cl in (sa, adm, ship):
    for pth in [f'/unit/{uid}', f"/cores/{core['id']}", f"/repairs/{t['id']}", f'/clients/{busy}', '/admin/voided' if cl is not ship else '/']:
        check(cl.get(pth).status_code == 200, f'opens {pth}')
check(q1('SELECT COUNT(*) FROM error_log')[0] == before, 'no errors logged')
print(f'FAILS: {len(fails)}')
