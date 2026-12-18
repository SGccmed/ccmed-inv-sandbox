"""v1.34 tests: Customer Repairs and Core Repairs split again in the sidebar; per-person Customize box on both lists
(stage boxes and columns shown / hidden, saved on the account, Show everything, the first column always shows).
Usage: python test134.py <app dir> <db>"""
import os, re, sys
appdir, dbfile = sys.argv[1:3]
os.environ.update(CCM_DB_PATH=dbfile, CCM_SECRET='x' * 32, CCM_SECURE_COOKIES='0', CCM_USERS_FILE=os.devnull)
for k in ('CCM_MAIL_TENANT_ID', 'CCM_MAIL_CLIENT_ID', 'CCM_MAIL_CLIENT_SECRET', 'CCM_MAIL_FROM'):
    os.environ.pop(k, None)
sys.path.insert(0, appdir); os.chdir(appdir)
import app as A, auth
import testkit as TK
TK.install(A, auth)
c = TK.conn()
for u, r in [('admin', 'Admin'), ('sales', 'Sales'), ('repair', 'Technician')]:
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
page = lambda cl, p: cl.get(p).get_data(as_text=True)
adm, sales, tech = login('admin'), login('sales'), login('repair')

# ---- sidebar: two links again ----
html = page(sales, '/repairs')
check('<span>Customer Repairs</span>' in html and '<span>Core Repairs</span>' in html and 'class="kindswitch"' not in html, 'two sidebar links, no switch')
check(re.search(r'ccm-link on" href="/repairs"><span>Customer Repairs', html), 'Customer Repairs highlighted on /repairs')
html = page(sales, '/repairs?type=core')
check(re.search(r'ccm-link on" href="/repairs\?type=core"><span>Core Repairs', html) and not re.search(r'ccm-link on" href="/repairs"><span>Customer', html),
      'Core Repairs highlighted on the core list')
check('<span>Core Repairs</span>' in page(tech, '/'), 'technicians see Core Repairs')

# ---- Customize: customer repairs ----
html = page(sales, '/repairs')
check('<summary>Customize</summary>' in html and 'name="col" value="rep" checked' in html and 'name="stage" value="In Repair" checked' in html,
      'Customize box, everything ticked at first')
check('data-col="rep"' in html and 'table.qtable [data-col="rep"]' not in html, 'all columns showing')
cols = ['rma', 'client', 'equipment', 'serial', 'stage', 'assigned', 'received', 'in_stage', 'total', 'loaner']        # rep and team left out (v1.38: + Loaner)
stages = re.findall(r'name="all_stage" value="([^"]+)"', html)
keep = [s for s in stages if s not in ('Received', 'Waiting on Parts')]
r = sales.post('/prefs/repairs', data={'col': cols, 'stage': keep, 'all_stage': stages, 'back': '/repairs?queue=open'}, headers=H)
check(r.status_code == 302 and r.headers['Location'].endswith('/repairs?queue=open'), 'saved, back to the same queue')
html = page(sales, '/repairs?queue=open')
check('table.qtable [data-col="rep"], table.qtable [data-col="team"] { display: none; }' in html, 'Sales rep and Whose turn columns hidden')
check('href="/repairs?stage=Received"' not in html and 'href="/repairs?stage=Waiting%20on%20Parts"' not in html and 'href="/repairs?stage=In%20Repair"' in html,
      'unticked stage boxes hidden, others shown')
check('name="col" value="rep" >' in html and 'name="col" value="rma" checked' in html, 'Customize shows the saved choice (Sales rep unticked)')
check('table.qtable [data-col="rep"]' not in page(adm, '/repairs'), 'another person is not affected')
check('<style>table.qtable' not in page(sales, '/repairs?type=core'), 'core list keeps its own layout')
sales.post('/prefs/repairs', data={'col': [], 'stage': [], 'all_stage': stages}, headers=H)
html = page(sales, '/repairs')
check('href="/repairs?stage=' not in html.split('<div class="stagecards">')[1].split('</div>')[0], 'all stage boxes can be hidden')
check('<td data-col="ticket"' in html and '[data-col="ticket"]' not in html, 'the ticket column always shows')
sales.post('/prefs/repairs', data={'reset': '1'}, headers=H)
html = page(sales, '/repairs')
check('table.qtable [data-col' not in html and 'href="/repairs?stage=Received"' in html, 'Show everything puts it back')

# ---- Customize: core repairs ----
html = page(adm, '/repairs?type=core')
check('name="col" value="cost"' in html and 'data-col="cost"' in html, 'Admin: cost column offered')
cstages = re.findall(r'name="all_stage" value="([^"]+)"', html)
adm.post('/prefs/cores', data={'col': ['product', 'serial', 'location', 'status'], 'stage': ['Needs Repair'], 'all_stage': cstages}, headers=H)
html = page(adm, '/cores')
check('table.qtable [data-col="in_status"]' in html and '[data-col="cost"]' in html and '[data-col="product"]' not in html, 'core columns hidden')
check('stage=Needs%20Repair' in html and 'stage=In%20Repair"' not in html, 'core stage boxes: only Needs Repair')
check('name="col" value="cost"' not in page(tech, '/repairs?type=core'), 'tech: no cost column to pick')
check(A.app.test_client().post('/prefs/repairs', data={}, headers=H).status_code in (302, 401), 'needs sign-in')
check(sales.post('/prefs/nope', data={}, headers=H).status_code == 404, 'unknown page refused')
print(f'FAILS: {len(fails)}')
