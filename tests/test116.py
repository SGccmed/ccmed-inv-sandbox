"""v1.16 tests: icon sidebar (groups, collapse, Shipping group), Shipping queue placeholder, Light / Dark / OLED themes.
Usage: python test116.py <app dir> <db>"""
import os, re, sys
appdir, dbfile = sys.argv[1:3]
os.environ.update(CCM_DB_PATH=dbfile, CCM_SECRET='x' * 32, CCM_SECURE_COOKIES='0', CCM_USERS_FILE=os.devnull)
sys.path.insert(0, appdir); os.chdir(appdir)
import app as A, auth, theme as T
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
sa, sales, ship, tech = (login(u) for u in ('sgascoine', 'sales', 'shipping', 'repair'))
db = TK.conn()
page = lambda cl, p: cl.get(p).get_data(as_text=True)

# ---- Sidebar: icon groups, collapse button, Shipping group ----
html = page(sa, '/inventory')
for sec in ('inventory', 'repairs', 'reference', 'shipping', 'admin', 'account'):
    check(f'data-sec="{sec}"' in html, f'group {sec}')
check(html.count('<svg viewBox="0 0 24 24">') >= 9, 'icons drawn inline')
check('class="ccm-collapse"' in html and "localStorage.getItem('ccm-side')" in html, 'collapse button remembered per browser')
check('ccm-sec here" data-sec="inventory"' in html or re.search(r'ccm-sec here" data-sec="inventory"', html), 'current group marked')
side = re.search(r'data-sec="shipping".*?</div>\s*</div>', html, re.S).group(0)
check('/inventory/new' not in side and '/shipping' in side, 'Shipping group has the Shipping queue (+ New Inventory moved to Inventory in v1.19)')
check('Signed in as' in re.search(r'data-sec="account".*?</aside>', html, re.S).group(0), 'account group holds the signed-in panel')
check('data-sec="shipping"' not in page(tech, '/inventory'), 'technician: no Shipping group')
s = page(sales, '/inventory')
check('data-sec="shipping"' in s and '/inventory/new' not in re.search(r'data-sec="shipping".*?</div>\s*</div>', s, re.S).group(0), 'sales: queue only')
db.execute("UPDATE units SET status='Active' WHERE status IN ('Needs review','Pending review')"); db.execute("UPDATE units SET review_flags=''"); db.commit()   # v1.24: review rules too
check('<span class="ccm-dot' not in page(sa, '/inventory'), 'no alert dot when nothing to review')
db.execute("UPDATE units SET status='Needs review' WHERE id=(SELECT MIN(id) FROM units)"); db.commit()
check('<span class="ccm-dot"></span>' in page(sa, '/inventory'), 'red dot on the Inventory icon')

# ---- Shipping queue placeholder ----
check(tech.get('/shipping').status_code == 403, 'technician cannot open the shipping queue')
for cl in (sa, sales, ship):
    check(cl.get('/shipping').status_code == 200, 'shipping queue opens')
rts = db.execute("SELECT * FROM customer_repairs WHERE stage='Ready to Ship'").fetchall()
n_out = len(rts) + db.execute("SELECT COUNT(*) FROM sales WHERE status='To ship'").fetchone()[0]   # v1.36: stock orders count too
html = page(ship, '/shipping')
check('Shipping queue' in html and all(f"/repairs/{r['id']}" in html for r in rts) and f'Outbound ({n_out})' in html, 'outbound lists Ready to Ship')
check('Stock orders' in html, 'stock orders placeholder')
loans = db.execute("SELECT id FROM units WHERE status IN ('On loan','Rental')").fetchall()
html = page(ship, '/shipping?tab=loaners')
check(all(f"/unit/{u['id']}" in html for u in loans) and f'Loaners ({len(loans)})' in html, 'loaners tab lists items out')
check('Expected arrivals' in page(ship, '/shipping?tab=inbound'), 'inbound placeholder')
check(re.search(r'Shipping queue</span><span class="ccm-count"[^>]*>' + str(n_out), page(ship, '/')), 'ready-to-ship count in the sidebar')

# ---- Themes ----
check(db.execute("SELECT theme FROM users WHERE username='sales'").fetchone()[0] == 'light', 'default theme light')
html = page(sales, '/')
check('data-theme-pick="dark"' in html and 'data-theme-pick="oled"' in html and re.search(r'class="on"[^>]*>Light<', html), 'theme switch on Home, Light on')
check(sales.post('/api/theme', json={'theme': 'purple'}, headers=H).status_code == 400, 'unknown theme refused')
check(A.app.test_client().post('/api/theme', json={'theme': 'dark'}, headers=H).status_code in (302, 401), 'login required')
r = sales.post('/api/theme', json={'theme': 'dark'}, headers=H)
check(r.status_code == 200 and db.execute("SELECT theme FROM users WHERE username='sales'").fetchone()[0] == 'dark', 'theme saved to the account')
other = login('sales')                                      # another browser: same theme
for p in ('/', '/inventory', '/repairs', '/clients', '/products', '/shipping', '/account/password'):
    html = page(other, p)
    check('data-theme="dark"' in html and 'color-scheme' in html, f'{p} dark')
    styles = ' '.join(re.findall(r'<style[^>]*>(.*?)</style>', html, re.S))
    check('#f3f6fa' not in styles.lower() and 'background: #ffffff' not in styles.lower() and 'background:#fff;' not in styles.lower(), f'{p}: no light backgrounds left')
html = page(other, '/')
check(re.search(r'class="on"[^>]*>Dark<', html), 'Dark marked on')
check('#f3f6fa' in page(sa, '/inventory'), 'other people keep their own theme')
sales.post('/api/theme', json={'theme': 'oled'}, headers=H)
html = page(sales, '/inventory')
check('data-theme="oled"' in html and '#000000' in html, 'oled black')
# the colour swap: backgrounds go dark, text goes light, white text on buttons stays white, counts keep their colours
css = T.theme_css('.a{background:#ffffff;color:#182b3c;border:1px solid #dfe7ef}.b{background:#245d86;color:#fff}.c{background:#f5c451;color:#3a2a00}', 'dark')
check('.a{background:#162231;color:#e3ebf4;border:1px solid #2a3c52}' in css, f'role-based swap {css}')
check('.b{background:#2f6ea8;color:#ffffff}' in css and '.c{background:#f5c451;color:#3a2a00}' in css, 'buttons and badges')
check(T.theme_css('color:#8696a5', 'light') == 'color:#5f7486', 'light: grey text darkened slightly for contrast')
check(T.shade('#fef3e2', 'bg', 'dark') != '#fef3e2' and T.shade('#334455', 'text', 'oled') != '#334455', 'unlisted colours still adapt')
check('data-theme' not in A.app.test_client().get('/login').get_data(as_text=True) or 'data-theme="light"' in A.app.test_client().get('/login').get_data(as_text=True), 'sign-in page light')
print('FAILS:', len(fails))
