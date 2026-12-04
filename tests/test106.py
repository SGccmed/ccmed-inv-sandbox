"""v1.06 tests: search + Salesforce IDs. Usage: python test106.py <app dir> <db> salesforce_demo_export.txt (a CSV file; .txt because the repo never stores .csv files)"""
import os, sys, re, io
appdir, dbfile, csvfile = sys.argv[1:4]
os.environ.update(CCM_DB_PATH=dbfile, CCM_SECRET='x' * 32, CCM_SECURE_COOKIES='0', CCM_USERS_FILE=os.devnull,
                  CCM_SALESFORCE_URL='https://demo.lightning.force.com')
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

adm, sales, tech = login('sgascoine'), login('sales'), login('repair')
# search box on every sidebar page
for p in ['/', '/unit/1', '/cores', '/cores/1', '/inventory/new', '/repairs', '/repairs/1', '/repairs/new', '/clients', '/clients/1',
          '/clients/new', '/products', '/products/admin', '/search?q=demo&all=1', '/clients/salesforce', '/users']:
    r = adm.get(p); body = r.get_data(as_text=True)
    check(r.status_code == 200, f'GET {p} {r.status_code}')
    if p != '/users':
        check(body.count('class="gsearch"') == 1, f'search box count on {p}: {body.count(chr(34)+"gsearch")}')
        check(body.find('gsearch') < body.find('</aside>'), f'search box inside sidebar {p}')

db = TK.conn()
# exact match on a ticket code jumps
code = db.execute("SELECT id, inventory_code FROM customer_repairs ORDER BY id LIMIT 1").fetchone()
r = adm.get('/search?q=' + code['inventory_code'].lower())
check(r.status_code == 302 and r.headers['Location'].endswith(f"/repairs/{code['id']}"), f'exact ticket jump {r.status_code} {r.headers.get("Location")}')
check(any('exact match' in m or 'only match' in m for m in flashes(adm)), 'jump flash')
# partial unique serial jumps (SN 12345 -> 123456 idea)
sn = db.execute("""SELECT id, serial FROM units u WHERE serial<>'' AND inventory_code LIKE 'CC-%'
  AND (SELECT COUNT(*) FROM units x WHERE x.serial=u.serial)=1 AND serial NOT IN (SELECT serial FROM core_items) ORDER BY id LIMIT 1""").fetchone()
part = sn['serial'][:-1]
r = adm.get('/search?q=' + part)
hits = sum(len(v) for v in __import__('search').run_search(db, part).values()) if False else None
check(r.status_code == 302 and f"/unit/{sn['id']}" in r.headers['Location'], f'partial serial jump {r.status_code} {r.headers.get("Location")}')
flashes(adm)
# many matches -> results page
r = adm.get('/search?q=Demo'); body = r.get_data(as_text=True)
check(r.status_code == 200 and 'Customers' in body and 'Repair tickets' in body, 'results page grouped')
# all=1 never jumps
r = adm.get('/search?all=1&q=' + code['inventory_code'])
check(r.status_code == 200, 'all=1 no jump')
# API
j = adm.get('/api/search?q=hospital').get_json()
check(isinstance(j, list) and 0 < len(j) <= 8 and all({'kind', 'label', 'sub', 'url'} <= set(x) for x in j), f'api {j[:1]}')
j = tech.get('/api/search?q=hospital').get_json()
check(all(x['kind'] != 'Client' for x in j), 'tech sees clients in search')
check(tech.get('/api/search?q=a').get_json() == [], 'short query')
# Salesforce ID search
r = adm.get('/search?q=001DM0000000005AAA')
check(r.status_code == 302 and '/clients/5' in r.headers['Location'], f'sfid search {r.headers.get("Location")}')
flashes(adm)
# client detail shows link
body = adm.get('/clients/5').get_data(as_text=True)
check('Open in Salesforce' in body and 'lightning/r/Account/001DM0000000005AAA' in body, 'sf link')
# validation
r = adm.post('/clients/9/edit', data={'name': 'Sample Biomed Services', 'status': 'Prospect', 'salesforce_id': 'bad id'}, headers=H)
check(any('15 or 18' in m for m in flashes(adm)), 'bad sfid rejected')
r = adm.post('/clients/9/edit', data={'name': 'Sample Biomed Services', 'status': 'Prospect', 'salesforce_id': '001DM0000000005AAA'}, headers=H)
check(any('already on' in m for m in flashes(adm)), 'dup sfid rejected')
check(db.execute('select salesforce_id from clients where id=9').fetchone()[0] in (None, ''), 'sfid not saved on error')
# import permissions
check(sales.get('/clients/salesforce').status_code == 403, 'sales blocked from import')
# import preview
data = {'file': (io.BytesIO(open(csvfile, 'rb').read()), 'export.csv')}
r = adm.post('/clients/salesforce', data=data, content_type='multipart/form-data', headers=H); body = r.get_data(as_text=True)
check(r.status_code == 200, f'preview {r.status_code}')
for txt in ['Ready to link', 'Already linked', 'Would replace', 'No customer with this name', 'letters and digits']:
    check(txt in body, f'preview missing {txt}')
links = re.findall(r'name="link" value="([^"]+)"( style="width:auto")? ?(checked)?', body)
checked = [v for v, _, ch in links if ch]
print('preview links', links)
check(len(checked) == 2, f'checked new rows {checked}')
r = adm.post('/clients/salesforce/apply', data={'link': checked}, headers=H)
check(any('Linked 2' in m for m in flashes(adm)), 'apply')
check(db.execute('select salesforce_id from clients where id=9').fetchone()[0] == '001DM0000000009AAA', 'applied id')
check(db.execute("select count(*) from client_activity where subject='Salesforce ID linked'").fetchone()[0] == 2, 'activity logged')
# tampered apply with taken id is skipped
r = adm.post('/clients/salesforce/apply', data={'link': ['10|001DM0000000005AAA']}, headers=H)
check(any('Skipped 1' in m for m in flashes(adm)), 'taken id skipped')
# cores flash now visible
r = adm.get('/search?q=' + db.execute("select inventory_code from core_items limit 1").fetchone()[0], follow_redirects=True)
check('Search: opened' in r.get_data(as_text=True), 'core page shows flash')
print('FAILS:', len(fails))
