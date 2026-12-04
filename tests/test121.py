"""v1.21 tests: Shipped shown as Admin / Shipping (and in both queues), company logo in the sidebar.
Usage: python test121.py <app dir> <db>"""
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

# ---- Shipped: whose turn is Admin / Shipping; in both queues ----
sid = db.execute("SELECT id FROM customer_repairs WHERE stage='Shipped' LIMIT 1").fetchone()[0]
check('Whose turn: Admin / Shipping' in page(ship, f'/repairs/{sid}'), 'ticket card says Admin / Shipping')
check(f'/repairs/{sid}"' in page(ship, '/repairs?queue=Shipping') and f'/repairs/{sid}"' in page(sa, '/repairs?queue=Admin'), 'in both queues')
check('<small>Admin / Shipping</small>' in page(ship, '/repairs'), 'stage card label')
check('Waiting on Admin' in page(sa, '/'), 'admin tile still there')

# ---- Logo assets and sidebar ----
for name in ('ccmed-logo.svg', 'ccmed-mark.svg'):
    r = sales.get(f'/assets/{name}')
    check(r.status_code == 200 and r.mimetype == 'image/svg+xml' and b'#6a4694' in r.data, f'{name} served')
html = page(sales, '/inventory')
check('src="/assets/ccmed-logo.svg" alt="CC Medical"' in html and 'src="/assets/ccmed-mark.svg"' in html and 'class="ccm-brand"' in html, 'sidebar logo')
print('FAILS:', len(fails))
