"""v1.22 tests (UI/UX): sidebar top (full-width logo, Inventory Workspace + collapse row, scroll bar on the left), header
text removed under the Favorite button, sticky table headers, copy buttons, save messages as toasts.
These are mostly browser behaviours; this checks the markup and CSS they rely on (the browser check covers the rest).
Usage: python test122.py <app dir> <db>"""
import os, re, sys
appdir, dbfile = sys.argv[1:3]
os.environ.update(CCM_DB_PATH=dbfile, CCM_SECRET='x' * 32, CCM_SECURE_COOKIES='0', CCM_USERS_FILE=os.devnull)
sys.path.insert(0, appdir); os.chdir(appdir)
import app as A, auth
import testkit as TK  # random test accounts and password for this run (testkit.py)
TK.install(A, auth)
c = TK.conn()
for u, r in [('sgascoine', 'SuperAdmin'), ('repair', 'Technician')]:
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
sa, tech = login('sgascoine'), login('repair')
db = TK.conn()
page = lambda cl, p: cl.get(p).get_data(as_text=True)

# ---- Sidebar top ----
html = page(sa, '/inventory')
top = re.search(r'<div class="ccm-top">(.*?)</div>', html, re.S).group(1)
check(top.index('class="ccm-brand"') < top.index('class="ccm-ws"') < top.index('class="ccm-collapse"'), 'logo, then Inventory Workspace + collapse')
check('<small>Inventory Workspace</small></a>' not in html, 'workspace label no longer inside the logo link')
check('direction: rtl' in html and 'scrollbar-width: thin' in html and '::-webkit-scrollbar' in html, 'scroll bar on the left, thin')
check(re.search(r'\.ccm-full img \{\s*width: 100%', html), 'logo spans the menu width')
# ---- Header text under Favorite removed ----
check('Local\n          application' not in html and 'CC Medical · Local' not in html, 'topbar text removed')
# ---- Sticky headers, hover ----
check('.tablewrap thead th' in html and 'position: sticky' in html and 'max-height: calc(100vh - 110px)' in html, 'sticky header CSS')
check('class="tablewrap"' in page(sa, '/clients'), 'customer list uses the table wrapper')
# ---- Copy buttons ----
rid = db.execute("SELECT id FROM customer_repairs WHERE serial<>'' LIMIT 1").fetchone()[0]
t = db.execute('SELECT * FROM customer_repairs WHERE id=?', (rid,)).fetchone()
html = page(sa, f'/repairs/{rid}')
for v in (t['inventory_code'], t['rma'], t['serial']):
    check(f'<span data-copy>{v}</span>' in html, f'copy on ticket {v}')
check('setupCopy' in html and 'navigator.clipboard' in html, 'copy script')
check(f'<span data-copy>{t["serial"]}</span>' in page(sa, '/repairs?queue=open'), 'copy in the queue')
u = db.execute("SELECT * FROM units WHERE serial<>'' AND inventory_code IS NOT NULL LIMIT 1").fetchone()
if u:
    html = page(sa, f'/unit/{u["id"]}')
    check(f'<span data-copy>{u["inventory_code"]}</span>' in html and f'<span data-copy>{u["serial"]}</span>' in html, 'copy on stock item')
core = db.execute("SELECT * FROM core_items WHERE serial<>'' LIMIT 1").fetchone()
check(f'<span data-copy>{core["inventory_code"]}</span>' in page(tech, f'/cores/{core["id"]}'), 'copy on core')
# ---- Toasts ----
sa.post(f'/repairs/{rid}/note', data={'note': 'toast test', 'work_date': '2026-11-20'}, headers=H)
html = page(sa, f'/repairs/{rid}')
check('data-flash>Update posted</div>' in html and 'setupToasts' in html and 'TOAST_DONE' in html, 'flash marked for a toast')
for p in ('/', '/inventory', '/inventory/new', '/cores', '/products', '/clients', '/users'):
    check(page(sa, p).count('<aside') == 1, f'{p} renders')
for tmpl, marker in (('home.html', 'data-flash>'), ('products.html', 'data-flash>'), ('inventory_entry.html', 'data-flash>'), ('cores.html', 'data-flash>'), ('dashboard.html', 'data-flash>')):
    check(marker in open(tmpl, encoding='utf-8').read(), f'{tmpl} flash marked')
check('class="msg" data-flash' in open('auth.py').read() and 'data-flash' in open('clients.py').read() and 'data-flash' in open('product_database.py').read(), 'inline pages flash marked')
print('FAILS:', len(fails))
