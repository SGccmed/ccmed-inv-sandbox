"""v1.07 tests: core ticket updates, Pacific dates. Usage: python test107.py <app dir> <db>"""
import os, sys, re
appdir, dbfile = sys.argv[1:3]
os.environ.update(CCM_DB_PATH=dbfile, CCM_SECRET='x' * 32, CCM_SECURE_COOKIES='0', CCM_USERS_FILE=os.devnull)
sys.path.insert(0, appdir); os.chdir(appdir)
import app as A, auth
import testkit as TK  # random test accounts and password for this run (testkit.py)
TK.install(A, auth)
c = TK.conn()
for u, r, n in [('sgascoine', 'SuperAdmin', 'Sebastian'), ('sales', 'Sales', 'Sam Sales'), ('shipping', 'Shipping', ''), ('repair', 'Technician', 'Riley Repair')]:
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
adm, sales, tech, ship = login('sgascoine'), login('sales'), login('repair'), login('shipping')
db = TK.conn()
cid = db.execute("SELECT id FROM core_items WHERE stage='Needs Repair' ORDER BY id LIMIT 1").fetchone()[0]
ids = [r[0] for r in db.execute('SELECT id FROM core_items')]
for who, cl in [('adm', adm), ('sales', sales), ('tech', tech), ('ship', ship)]:
    for p in ['/cores', '/cores?stage=all', '/cores?stage=On%20Hold'] + [f'/cores/{i}' for i in ids]:
        r = cl.get(p); check(r.status_code == 200, f'{who} {p} {r.status_code}')
        body = r.get_data(as_text=True)
        check('Traceback' not in body, f'{who} {p} error')
        if who in ('tech', 'ship') and p.startswith('/cores/'):
            check('Cost summary' not in body and not re.search(r'Parts \$\d', body), f'{who} sees costs on {p}')
        if who == 'adm' and p.startswith('/cores/'):
            check(' UTC' not in body, f'UTC shown {p}')
body = tech.get(f'/cores/{cid}').get_data(as_text=True)
check('Ticket update — <span class="signer">Riley Repair</span>' in body and body.count('<span class="signer">Riley Repair</span>') == 2, 'tech signature')
check('Core Workflow' not in body and 'Repair Transaction' not in body, 'old sections gone')
check('<select name="technician"' not in body, 'tech sees technician picker')
check(adm.get(f'/cores/{cid}').get_data(as_text=True).count('<select name="technician"') == 1, 'admin picker')
# tech posts update with list, cost and status change
r = tech.post(f'/cores/{cid}/update', data={'work_date': '2026-10-29', 'work_start': '14:15', 'work_end': '15:45', 'body': '1. Checked lens\n2. Replaced cable\n\n**Done** for today\n- note <script>x</script>',
                                            'parts': '120', 'other': '15.50', 'status': 'In Repair'}, headers=H)
check(r.status_code == 302, f'update {r.status_code}')
check(any('status now In Repair' in m for m in flashes(tech)), 'update flash')
core = db.execute('SELECT * FROM core_items WHERE id=?', (cid,)).fetchone()
check(core['stage'] == 'In Repair', f'stage {core["stage"]}')
u = db.execute('SELECT * FROM core_transactions WHERE core_id=? ORDER BY id DESC LIMIT 1', (cid,)).fetchone()
check(u['actor'] == 'repair' and u['technician'] == 'Riley Repair' and u['parts_cost'] == 120 and u['other_cost'] == 15.5 and u['old_stage'] == 'Needs Repair', f'update row {dict(u)}')
# posting again without status change keeps status (the old bug)
tech.post(f'/cores/{cid}/update', data={'body': 'More testing', 'status': 'In Repair'}, headers=H)
check(db.execute('SELECT stage FROM core_items WHERE id=?', (cid,)).fetchone()[0] == 'In Repair', 'status kept')
body = tech.get(f'/cores/{cid}').get_data(as_text=True)
check('<ol><li>Checked lens</li><li>Replaced cable</li></ol>' in body and '<strong>Done</strong>' in body, 'rich list render')
check('<script>x</script>' not in body and '&lt;script&gt;' in body, 'escaped html')
check('Oct 29, 2026' in body and '2:15 PM–3:45 PM (1.50 hrs)' in body, 'dates shown')
check('Costs recorded' in body, 'tech sees costs recorded')
check(re.search(r'<option selected>In Repair</option>', body) is not None, 'status select defaults to current')
body = adm.get(f'/cores/{cid}').get_data(as_text=True)
check('Parts $120.00' in body and 'Additional $15.50' in body, 'admin sees costs')
# empty update rejected
tech.post(f'/cores/{cid}/update', data={'body': '', 'status': 'In Repair'}, headers=H)
check(any('before submitting' in m for m in flashes(tech)), 'empty rejected')
# sales cannot post
r = sales.post(f'/cores/{cid}/update', data={'body': 'x'}, headers=H)
check(r.status_code == 403, f'sales post {r.status_code}')
# admin posts on behalf of tech
adm.post(f'/cores/{cid}/update', data={'body': 'Logged for Riley', 'technician': 'repair', 'status': 'Ready for Stock'}, headers=H)
u = db.execute('SELECT * FROM core_transactions WHERE core_id=? ORDER BY id DESC LIMIT 1', (cid,)).fetchone()
check(u['actor'] == 'repair' and u['technician'] == 'Riley Repair', f'on behalf {dict(u)}')
check(db.execute('SELECT qc_result FROM core_items WHERE id=?', (cid,)).fetchone()[0] == 'Passed', 'qc set')
# tech can't convert; admin can
check(tech.post(f'/cores/{cid}/convert', headers=H).status_code == 403, 'tech convert blocked')
adm.post(f'/cores/{cid}/convert', headers=H)
f = flashes(adm); check(any('Converted to CC-' in m for m in f), f'convert {f}')
core = db.execute('SELECT * FROM core_items WHERE id=?', (cid,)).fetchone()
unit = db.execute('SELECT * FROM units WHERE id=?', (core['converted_unit_id'],)).fetchone()
check(core['stage'] == 'Converted to Stock' and unit['cost'] == round(core['original_cost'] + 135.5, 2), f'convert cost {unit["cost"]}')
tech.post(f'/cores/{cid}/update', data={'body': 'after'}, headers=H)
check(any("can't be changed" in m for m in flashes(tech)), 'locked after convert')
# dates elsewhere
body = adm.get('/repairs/1').get_data(as_text=True); check(' UTC' not in body and re.search(r'[A-Z][a-z]{2} \d{1,2}, 20\d\d · \d{1,2}:\d\d [AP]M', body), 'repair log dates')
body = adm.get('/clients/1').get_data(as_text=True); check(re.search(r'[A-Z][a-z]{2} \d{1,2}, 20\d\d', body) and 'T0' not in body.split('Full history')[-1][:3000], 'client dates')
body = adm.get('/unit/30').get_data(as_text=True); check(' UTC' not in body, 'unit dates')
body = adm.get('/users').get_data(as_text=True); check(r.status_code, 'users')
print('FAILS:', len(fails))
