"""v1.12 tests: one shared sidebar on every page, counts, Inventory view picker, admin-only stock value.
Usage: python test112.py <app dir> <db>"""
import os, re, sys
appdir, dbfile = sys.argv[1:3]
os.environ.update(CCM_DB_PATH=dbfile, CCM_SECRET='x' * 32, CCM_SECURE_COOKIES='0', CCM_USERS_FILE=os.devnull)
sys.path.insert(0, appdir); os.chdir(appdir)
import app as A, auth
import testkit as TK  # random test accounts and password for this run (testkit.py)
TK.install(A, auth)
c = TK.conn()
for u, r in [('sgascoine', 'SuperAdmin'), ('admin2', 'Admin'), ('sales', 'Sales'), ('shipping', 'Shipping'), ('repair', 'Technician')]:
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
roles = {u: login(u) for u in ('sgascoine', 'admin2', 'sales', 'shipping', 'repair')}

def nav(html):
    """(link texts in order, the highlighted one) of the shared sidebar, or None if the page has none."""
    m = re.search(r'<nav class="ccm-nav">(.*?)</nav>', html, re.S)
    if not m:
        return None
    # v1.16: Home is an icon link (class ccm-home); the rest sit in icon groups. Label = the first <span> text.
    links = []
    for on, inner in re.findall(r'<a class="(?:ccm-home|ccm-link) ?(on)? ?" href="[^"]+"[^>]*>(.*?)</a>', m.group(1), re.S):
        label = re.search(r'<span(?: class="ccm-label")?>([^<]+)</span>', inner)
        links.append((on, (label.group(1) if label else re.sub(r'<[^>]+>', '', inner)).strip()))
    return [t for _, t in links], [t for on, t in links if on]

uid = db.execute("SELECT id FROM units WHERE status='Active' LIMIT 1").fetchone()[0]
rid = db.execute("SELECT id FROM customer_repairs LIMIT 1").fetchone()[0]
cid = db.execute("SELECT id FROM core_items LIMIT 1").fetchone()[0]
PAGES = {  # path: the item that should be highlighted (None = nothing)
    '/': 'Home', '/inventory': 'Inventory', '/inventory?view=Sold%20archive': 'Inventory', '/inventory?view=All': 'Inventory',
    f'/unit/{uid}': 'Inventory', '/inventory?view=On%20loan': 'Loaners', '/inventory?view=Rental': 'Rental',
    '/inventory?view=Pending%20review': 'Pending', '/inventory?view=Needs%20review': 'Needs Review', '/inventory/new': '+ New Inventory',
    '/repairs': 'Customer Repairs', f'/repairs/{rid}': 'Customer Repairs', '/repairs/new': '+ New Repair Ticket',   # v1.34: split again
    '/cores': 'Core Repairs', f'/cores/{cid}': 'Core Repairs', '/repairs?type=core': 'Core Repairs', '/clients': 'Customers', '/clients/1': 'Customers',
    '/clients/new': 'Customers', '/products': 'Product Database', '/products/1': 'Product Database', '/products/request': 'Product Database',
    '/products/admin': 'Admin Mode', '/search?q=demo&all=1': None, '/users': 'Users', '/account/password': None,
    '/shipping': 'Shipping queue', '/admin/errors': 'Error log', '/repairs/quote/new': '+ New Report',   # v1.25; renamed v1.30
    '/loaners': 'Loaners', '/admin/import': 'Import data',   # v1.27
    '/admin/email': 'Email',   # v1.29
}
EXPECT = {   # v1.36: Sales under Inventory (Admin and Sales). v1.34: Customer Repairs and Core Repairs split again. v1.31: Owed cores, Vendor returns in the Shipping group (not technicians). v1.30: + New Report, + New Repair Ticket, one Repairs link. v1.25: + New repair quote in Repairs (not Shipping). v1.19: + New Inventory is back at the top of the Inventory group; Shipping group = Shipping queue
    'sgascoine': ['Home', '+ New Inventory', 'Inventory', 'Sales', 'Loaners', 'Rental', 'Pending', 'Needs Review', '+ New Report', '+ New Repair Ticket',
                  'Customer Repairs', 'Core Repairs', 'Customers', 'Product Database', 'Shipping queue', 'Owed cores', 'Vendor returns', 'Users', 'Admin Mode', 'Error log', 'Voided records', 'Email', 'Import data'],   # v1.32: Voided records; v1.24: Error log; v1.29: Email; v1.27: Import data
    'sales': ['Home', 'Inventory', 'Sales', 'Loaners', 'Rental', 'Pending', 'Needs Review', '+ New Report', '+ New Repair Ticket', 'Customer Repairs', 'Core Repairs',
              'Customers', 'Product Database', 'Shipping queue', 'Owed cores', 'Vendor returns'],
    'shipping': ['Home', '+ New Inventory', 'Inventory', 'Loaners', 'Rental', 'Pending', 'Needs Review', '+ New Repair Ticket',
                 'Customer Repairs', 'Core Repairs', 'Customers', 'Product Database', 'Shipping queue', 'Owed cores', 'Vendor returns'],
    'repair': ['Home', 'Inventory', 'Pending', 'Needs Review', '+ New Report', '+ New Repair Ticket', 'Customer Repairs', 'Core Repairs', 'Product Database'],
}
EXPECT['admin2'] = EXPECT['sgascoine']
for who, cl in roles.items():
    seen = 0
    for path, want in PAGES.items():
        r = cl.get(path)
        if r.status_code != 200:
            continue
        seen += 1
        html = r.get_data(as_text=True)
        got = nav(html)
        check(got is not None, f'{who} {path}: no shared sidebar')
        if not got: continue
        items, on = got
        check(items == EXPECT[who], f'{who} {path}: items {items}')
        check(on == ([want] if want else []), f'{who} {path}: highlighted {on}, want {want}')
        check(html.count('<aside') == 1, f'{who} {path}: {html.count("<aside")} sidebars')
    check(seen >= 12, f'{who} only {seen} pages checked')

# Counts: stock lists, open repairs and cores; Pending yellow, Needs Review red
n = {r[0]: r[1] for r in db.execute('SELECT status, COUNT(*) FROM units GROUP BY status')}
open_rp = db.execute("SELECT COUNT(*) FROM customer_repairs WHERE stage<>'Closed'").fetchone()[0]
open_cr = db.execute("SELECT COUNT(*) FROM core_items WHERE stage NOT IN ('Converted to Stock','Returned to Stock')").fetchone()[0]
html = roles['sgascoine'].get('/repairs').get_data(as_text=True)
side = re.search(r'<nav class="ccm-nav">(.*?)</nav>', html, re.S).group(1)
def count_for(label):
    m = re.search(r'<span>' + re.escape(label) + r'</span><span class="ccm-count ?([a-z]*)"[^>]*>(\d+)</span>', side)
    return (m.group(1), int(m.group(2))) if m else None
loans_open = db.execute("SELECT COUNT(*) FROM loaners WHERE status='Open'").fetchone()[0]   # v1.27: open loan records
check(count_for('Loaners') == ('', loans_open), f"loaners count {count_for('Loaners')}")
check(count_for('Rental') == ('', n.get('Rental', 0)), f"rental count {count_for('Rental')}")
check(count_for('Pending') == ('yellow', n['Pending review']) and n['Pending review'] > 0, f"pending {count_for('Pending')}")
need = db.execute('SELECT COUNT(*) FROM units WHERE ' + __import__('review').NEEDS_REVIEW_SQL).fetchone()[0]   # v1.24: status or review rules
check(count_for('Needs Review') == ('red', need) and need >= n['Needs review'] > 0, f"needs review {count_for('Needs Review')} vs {need}")
check(count_for('Customer Repairs') == ('', open_rp) and count_for('Core Repairs') == ('', open_cr), f"repair counts (v1.34: split again) {count_for('Customer Repairs')} {count_for('Core Repairs')}")
check(not re.search(r'>Inventory</span></a>\s*<span class="ccm-count', side) and '>Product Database</span></a>' in side, 'no count on Inventory/Product Database')
db.execute("UPDATE units SET status='Active' WHERE status='Pending review'"); db.commit()
side = re.search(r'<nav class="ccm-nav">(.*?)</nav>', roles['sgascoine'].get('/').get_data(as_text=True), re.S).group(1)
check(count_for('Pending') == ('', 0), f"pending 0 is not yellow {count_for('Pending')}")

# Inventory page: view picker Active / Sold / All, no cost subtotal
html = roles['sales'].get('/inventory').get_data(as_text=True)
opts = re.findall(r'<option value="([^"]+)"[^>]*>([^<]+)</option>', re.search(r'<select name="view".*?</select>', html, re.S).group(0))
check([o for o, _ in opts] == ['Active', 'Sold archive', 'All'], f'picker options {opts}')
check('selected>Active (' in html.replace('\n', ''), 'Active is the default')
check('recorded cost subtotal' not in html, 'no cost subtotal on the list')
html = roles['repair'].get('/inventory').get_data(as_text=True)
opts = re.findall(r'<option value="([^"]+)"', re.search(r'<select name="view".*?</select>', html, re.S).group(0))
check(opts == ['Active', 'All'], f'tech picker {opts}')
html = roles['sales'].get('/inventory?view=Sold%20archive').get_data(as_text=True)
check(re.search(r'<option value="Sold archive" selected>Sold \(\d+\)', html) is not None, 'sold selected')

# Stock value tiles: Admin and SuperAdmin only
for who in ('sgascoine', 'admin2'):
    html = roles[who].get('/').get_data(as_text=True)
    check('Active stock value' in html and 'Loaned / rented out' in html and re.search(r'<strong>\$[\d,]+</strong>', html), f'{who} value tiles')
for who in ('sales', 'shipping', 'repair'):
    check('Active stock value' not in roles[who].get('/').get_data(as_text=True), f'{who} sees value tile')

# Sign-in page has no sidebar
check('ccm-side' not in A.app.test_client().get('/login').get_data(as_text=True), 'login has no sidebar')
print('FAILS:', len(fails))
