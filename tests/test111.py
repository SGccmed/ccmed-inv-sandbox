"""v1.11 tests: "Customer" wording everywhere, supplier field gone, README has no secret-file details.
Usage: python test111.py <app dir> <db>"""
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
db = TK.conn()
adm, sales, ship, tech = (login(u) for u in ('sgascoine', 'sales', 'shipping', 'repair'))

def visible(html):
    """Text a person sees: no scripts/styles, no tags, plus placeholders and titles."""
    html = re.sub(r'<(script|style)\b.*?</\1>', ' ', html, flags=re.S)
    attrs = ' '.join(re.findall(r'(?:placeholder|title|aria-label)="([^"]*)"', html))
    return re.sub(r'<[^>]+>', ' ', html) + ' ' + attrs

uid = db.execute("SELECT id FROM units LIMIT 1").fetchone()[0]
rid = db.execute("SELECT id FROM customer_repairs LIMIT 1").fetchone()[0]
cid = db.execute("SELECT id FROM core_items LIMIT 1").fetchone()[0]
pages = ['/', '/inventory', '/inventory/new', f'/unit/{uid}', '/repairs', '/repairs?queue=open', '/repairs/new', f'/repairs/{rid}',
         '/cores', f'/cores/{cid}', '/clients', '/clients/1', '/clients/new', '/clients/1/edit', '/clients/salesforce',
         '/products', '/products/1', '/products/request', '/products/admin', '/search?q=demo&all=1', '/search?q=zzzz-none&all=1', '/users']
for who, cl in [('admin', adm), ('sales', sales), ('shipping', ship), ('tech', tech)]:
    for p in pages:
        r = cl.get(p, follow_redirects=True)
        if r.status_code != 200: continue
        text = visible(r.get_data(as_text=True))
        hits = re.findall(r'.{0,30}\bclients?\b.{0,30}', text, flags=re.I)
        check(not hits, f'{who} {p} still says client: {hits[:2]}')
body = adm.get('/clients').get_data(as_text=True)
check('<h1>Customers</h1>' in body and '>Customers</span></a>' in body, 'customers list title and nav')
check('/clients/' in body, 'URLs unchanged (bookmarks keep working)')

# Supplier is gone from receiving and the core page
body = adm.get('/inventory/new').get_data(as_text=True)
check('supplier' not in body.lower(), 'no supplier on receiving')
r = ship.post('/inventory/new', data={'type[]': 'CR', 'product[]': 'NO-SUP', 'manufacturer[]': 'GE', 'location[]': 'C1', 'cost[]': '100',
                                      'supplier[]': 'Ignored Co', 'received_date[]': '2026-11-13'}, headers=H)
check(r.status_code == 302, f'receive without supplier {r.status_code}')
core = db.execute("SELECT * FROM core_items WHERE product_raw='NO-SUP'").fetchone()
check(core and core['supplier'] is None, 'supplier not saved')
db.execute("UPDATE core_items SET supplier='Old Supplier Co' WHERE id=?", (cid,)); db.commit()
check('Old Supplier Co' not in adm.get(f'/cores/{cid}').get_data(as_text=True), 'old supplier not shown')

# Salesforce CSV with the old "Client" header still imports
import io
csv = 'Client Name,Account ID\nDemo Valley Imaging,001DM0000000001AAA\n'
r = adm.post('/clients/salesforce', data={'file': (io.BytesIO(csv.encode()), 'x.csv')}, content_type='multipart/form-data', headers=H)
check(r.status_code == 200 and 'Already linked' in r.get_data(as_text=True) or 'Ready to link' in r.get_data(as_text=True), 'old CSV header accepted')

# README: no secret-file setup
readme = open(os.path.join(appdir, 'README.md'), encoding='utf-8').read()
for bad in ['Secret File', 'Secret Files', '/etc/secrets', 'CCM_USER_', 'Staff accounts file', 'CCM_USERS_FILE', 'come back automatically from']:
    check(bad not in readme, f'README still mentions {bad}')
check(not re.search(r'\bclients?\b', re.sub(r'`[^`]*`', '', readme), flags=re.I), 'README still says client')
print('FAILS:', len(fails))
