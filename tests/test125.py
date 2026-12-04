"""v1.25 tests: the repair report laid out like the office's Probe Repair Quotation (checklist or findings), staff emails
(asked once at first sign-in), "Please sign and email to" from the form, quote fields for Sales/Admin (quote amount,
total cost, terms), and + New repair quote from the sidebar (a ticket and its report from one form).
Usage: python test125.py <app dir> <db>"""
import json, os, re, sys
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
def login(u, expect=None):
    cl = A.app.test_client(); r = cl.post('/login', data={'username': u, 'password': TK.PASSWORD}, headers=H)
    if expect: check(r.headers.get('Location', '').startswith(expect), f'{u} login goes to {r.headers.get("Location")}, want {expect}')
    return cl
def flashes(cl):
    with cl.session_transaction() as s: return [m for _, m in s.pop('_flashes', [])]
db = TK.conn()
page = lambda cl, p: cl.get(p).get_data(as_text=True)

# ---- Staff emails: asked once at first sign-in ----
sales = login('sales', '/account/email')
html = page(sales, '/account/email?first=1&next=/')
check('Add your work email' in html and 'Skip for now' in html and 'repair@' in html, 'first sign-in email page')
check(login('sales', '/').get('/').status_code == 200, 'asked only once (second sign-in goes straight on)')
sales.post('/account/email', data={'email': 'not an email', 'next': '/'}, headers=H)
check(any("doesn't look like an email" in m for m in flashes(sales)), 'bad email refused')
sales.post('/account/email', data={'email': ' Sales@Company.Example ', 'next': '/'}, headers=H)
check(db.execute("SELECT email FROM users WHERE username='sales'").fetchone()[0] == 'sales@company.example', 'email saved (trimmed, lower case)')
check('href="/account/email"' in page(sales, '/'), 'Email link in the account panel')
sa = login('sgascoine')
sa.post('/account/email', data={'email': '', 'next': '/'}, headers=H)          # SuperAdmin skips
uid = db.execute("SELECT id FROM users WHERE username='repair'").fetchone()[0]
sa.post('/users', data={'action': 'roles', 'user_id': uid, 'roles': 'Technician', 'full_name': 'Riley Repair', 'email': 'repair@company.example'}, headers=H)
check(db.execute('SELECT email FROM users WHERE id=?', (uid,)).fetchone()[0] == 'repair@company.example', 'Admin sets an email on the Users page')
sa.post('/users', data={'action': 'create', 'username': 'newtech', 'password': TK.PASSWORD, 'roles': 'Technician', 'email': 'bench@company.example'}, headers=H)
check(db.execute("SELECT email FROM users WHERE username='newtech'").fetchone()[0] == 'bench@company.example', 'email on a new account')
tech, ship, adm = login('repair'), login('shipping'), login('admin2')

# ---- The report form ----
rid = db.execute("SELECT id FROM customer_repairs WHERE stage='Eval Complete' AND serial<>'' AND client_id IS NOT NULL LIMIT 1").fetchone()[0]
t = db.execute('SELECT * FROM customer_repairs WHERE id=?', (rid,)).fetchone()
db.execute("UPDATE clients SET payment_terms='Net 45', shipping_address='1 Demo Way, Demo City, CA' WHERE id=?", (t['client_id'],)); db.commit()
html = page(tech, f'/repairs/{rid}/report')
check('value="checklist" checked' in html and 'name="ck_result_0"' in html and 'Membrane/Lens' in html and 'Airscan' in html, 'new report starts as a checklist with the sheet rows')
check(html.count('name="ck_item_x') == 4 and 'data-add-row' in html, 'up to 4 extra rows')
check('Use my email' in html and 'repair@company.example' in html and 'name="send_to_other"' in html, 'email picker')
check('name="quoted_price"' not in html and 'Sales / Admin only' not in html, 'tech has no quote box')
check(html.index('name="reported_problem"') < html.index('name="ck_result_0"') < html.index('name="recommendation"') < html.index('name="ship_date"'), 'form order follows the sheet')
html = page(sales, f'/repairs/{rid}/report')
check('Sales / Admin only' in html and 'name="quoted_price"' in html and 'name="total_cost"' in html and 'name="include_quote"' in html, 'sales quote box')
check('<option selected>Net 45</option>' in html, 'terms start from the customer')

form = {'report_type': 'checklist', 'technician': 'repair', 'report_date': '2026-11-29', 'po_number': 'PO-125',
        'ck_result_0': 'pass', 'ck_note_0': 'Housing fine', 'ck_result_1': 'fail', 'ck_note_1': 'Lens cracked',
        'ck_result_4': 'fail', 'ck_note_4': '3 dead elements', 'ck_item_x0': 'Element test', 'ck_result_x0': 'pass',
        'reported_problem': 'Dropout on the left side', 'recommendation': 'Option 1: replace lens', 'ship_date': '2026-12-10',
        'send_to_me': '1', 'send_to_other': 'admin@company.example; repair@company.example',
        'quoted_price': '999', 'include_quote': '1', 'total_cost': '1'}
tech.post(f'/repairs/{rid}/report', data=form, headers=H)
rep = db.execute('SELECT * FROM repair_reports WHERE repair_id=?', (rid,)).fetchone()
rows = json.loads(rep['checklist'])
check(rep['report_type'] == 'checklist' and rep['po_number'] == 'PO-125' and rep['ship_date'] == '2026-12-10', 'checklist report saved')
check([(x['item'], x['result']) for x in rows][:2] == [('Physical condition', 'pass'), ('Membrane/Lens', 'fail')] and rows[-1]['item'] == 'Element test', 'rows saved')
check(rep['send_to'] == 'repair@company.example; admin@company.example', f'my email first, duplicates dropped: {rep["send_to"]}')
check(db.execute('SELECT quoted_price FROM customer_repairs WHERE id=?', (rid,)).fetchone()[0] != 999 and not rep['include_quote'] and rep['total_cost'] is None, 'tech cannot set quote fields')
form2 = dict(form, send_to_other='nope', send_to_me='')
tech.post(f'/repairs/{rid}/report', data=form2, headers=H)
check(any("doesn't look like an email" in m for m in flashes(tech)), 'bad email on the report refused')
sales.post(f'/repairs/{rid}/report', data=dict(form, send_to_me='', send_to_other='sales@company.example; repair@company.example',
                                               quoted_price='1,450', total_cost='612.50', terms='Net 30', estimate_number='EST-125'), headers=H)
rep = db.execute('SELECT * FROM repair_reports WHERE repair_id=?', (rid,)).fetchone()
t2 = db.execute('SELECT * FROM customer_repairs WHERE id=?', (rid,)).fetchone()
check(rep['include_quote'] == 1 and rep['total_cost'] == 612.5 and rep['terms'] == 'Net 30' and t2['quoted_price'] == 1450 and t2['estimate_number'] == 'EST-125', 'sales sets the quote')
last = db.execute("SELECT text FROM repair_log WHERE repair_id=? AND text LIKE '%quoted price%' ORDER BY id DESC LIMIT 1", (rid,)).fetchone()
check(last and '1450' not in last[0] and '1,450' not in last[0], 'quote change logged without the amount')

# ---- Printed ----
html = page(sales, f'/repairs/{rid}/report/print')
check(re.search(r'<h1>(Probe |System |Part )?Repair Quotation</h1>', html), 'titled Repair Quotation with the quote')
for want in ('PO-125', '1 Demo Way', 'Net 30', '$1,450.00', 'Dec 10, 2026', 'Element test', 'Please sign and email to: <b>sales@company.example; repair@company.example</b>',
             'Your signature below authorizes CC Medical', '216 Ave. Fabricante'):
    check(want in html, f'print has {want}')
check('612.50' not in html and '612.5' not in html, 'total cost never printed')
check('Riley' not in html.split('class="approve"')[1].split('</section>')[0], 'no staff names in the signature block')
check(html.index('Customer</div>') < html.index('Part information</div>') < html.index('Reported problem</div>') < html.index('Inspection</div>')
      < html.index('Service options</div>') < html.index('Quote</div>'), 'sheet order')
check(html.count('class="ok">✔') == 2 and html.count('class="bad">✘') == 2, 'pass / fail marks')
html = page(tech, f'/repairs/{rid}/report/print')
check('Repair Evaluation</h1>' in html and '$1,450' not in html and 'Quote</div>' not in html, 'tech print: no quote, titled Evaluation')
check('Repair Evaluation</h1>' in page(sales, f'/repairs/{rid}/report/print?quote=0'), 'sales can print without the quote')
tech.post(f'/repairs/{rid}/report', data=dict(form, report_type='findings', findings='<div>Lens cracked; 3 dead elements</div>'), headers=H)
html = page(sales, f'/repairs/{rid}/report/print')
check('Findings</div>' in html and 'Lens cracked; 3 dead elements' in html and 'Inspection</div>' not in html, 'findings version prints the write-up')
check(json.loads(db.execute('SELECT checklist FROM repair_reports WHERE repair_id=?', (rid,)).fetchone()[0])[1]['result'] == 'fail', 'switching type keeps the checklist')
check(db.execute('SELECT include_quote FROM repair_reports WHERE repair_id=?', (rid,)).fetchone()[0] == 1, "tech's save leaves the quote settings alone")

# Sales edits drafts; final reports stay locked for Sales
sales.post(f'/repairs/{rid}/report/status', data={'action': 'final'}, headers=H)
check('id="report-form"' not in page(sales, f'/repairs/{rid}/report'), 'final: locked for Sales')
sales.post(f'/repairs/{rid}/report', data=dict(form, recommendation='changed'), headers=H)
check('changed' not in (db.execute('SELECT recommendation FROM repair_reports WHERE repair_id=?', (rid,)).fetchone()[0] or ''), 'final report not changed by Sales')
check('id="report-form"' not in page(ship, f'/repairs/{rid}/report'), 'Shipping reads only')

# Older reports keep their type (findings) when saved without one
db.execute("UPDATE repair_reports SET status='Draft', report_type='findings' WHERE repair_id=?", (rid,)); db.commit()
tech.post(f'/repairs/{rid}/report', data={'findings': 'x', 'technician': 'repair'}, headers=H)
check(db.execute('SELECT report_type FROM repair_reports WHERE repair_id=?', (rid,)).fetchone()[0] == 'findings', 'type kept when the form has none')

# ---- + New repair quote ----
for who, cl, want in (('sales', sales, True), ('tech', tech, True), ('admin', adm, True), ('shipping', ship, False)):
    check(('href="/repairs/quote/new"' in page(cl, '/')) == want, f'{who} sidebar link {want}')
check(ship.get('/repairs/quote/new').status_code == 403, 'shipping cannot open it')
html = page(sales, '/repairs/quote/new')
check('name="customer"' in html and 'name="model"' in html and 'name="ck_result_0"' in html and 'Sales / Admin only' in html and 'Create ticket and report' in html, 'quick form')
check('Sales / Admin only' not in page(tech, '/repairs/quote/new'), 'no quote box for techs')
cl = db.execute('SELECT client_code, name FROM clients WHERE id=?', (t['client_id'],)).fetchone()
q = {'customer': 'nobody at all', 'manufacturer': 'GE', 'model': 'C1-6-D', 'serial': 'QQ125', 'part_number': '5418546', 'po_number': 'PO-9',
     'report_type': 'checklist', 'ck_result_1': 'fail', 'ck_note_1': 'Crack', 'reported_problem': 'Dropped', 'recommendation': 'Replace lens',
     'include_quote': '1', 'quoted_price': '900', 'total_cost': '300', 'send_to_other': 'sales@company.example'}
r = sales.post('/repairs/quote/new', data=q, headers=H)
body = r.get_data(as_text=True)
check(r.status_code == 400 and 'value="nobody at all"' in body and 'value="QQ125"' in body and 'value="Crack"' in body and 'PO-9' in body, 'problem: form comes back with what was typed')
check(db.execute("SELECT COUNT(*) FROM customer_repairs WHERE serial='QQ125'").fetchone()[0] == 0, 'nothing created on a problem')
r = sales.post('/repairs/quote/new', data=dict(q, customer=cl['client_code']), headers=H)
t3 = db.execute("SELECT * FROM customer_repairs WHERE serial='QQ125'").fetchone()
rep3 = db.execute('SELECT * FROM repair_reports WHERE repair_id=?', (t3['id'],)).fetchone() if t3 else None
check(r.status_code == 302 and r.headers['Location'].endswith(f'/repairs/{t3["id"]}/report'), 'goes to the new report')
check(t3['stage'] == 'Eval Complete' and t3['client_id'] == t['client_id'] and t3['quoted_price'] == 900 and t3['rma'].startswith('RMA-'), 'ticket at Eval Complete with the quote')
check(rep3 and rep3['include_quote'] == 1 and rep3['po_number'] == 'PO-9' and rep3['send_to'] == 'sales@company.example' and rep3['total_cost'] == 300, 'report written with it')
check('Dropped' in (t3['notes'] or ''), 'reported problem becomes the intake notes')
log = [x[0] for x in db.execute('SELECT kind FROM repair_log WHERE repair_id=?', (t3['id'],))]
check('created' in log and 'stage' in log, 'logged: created and moved to Eval Complete')
html = page(sales, f'/repairs/{t3["id"]}/report/print')
check('Repair Quotation</h1>' in html and '$900.00' in html and 'Crack' in html, 'prints straight away')
r = tech.post('/repairs/quote/new', data=dict(q, customer=cl['client_code'], serial='QQ126', rma=t3['rma']), headers=H)
check(r.status_code == 400 and db.execute("SELECT COUNT(*) FROM customer_repairs WHERE serial='QQ126'").fetchone()[0] == 0, 'duplicate RMA refused')
tech.post('/repairs/quote/new', data=dict(q, customer=cl['client_code'], serial='QQ127'), headers=H)
t4 = db.execute("SELECT * FROM customer_repairs WHERE serial='QQ127'").fetchone()
check(t4 and t4['quoted_price'] is None and not db.execute('SELECT include_quote FROM repair_reports WHERE repair_id=?', (t4['id'],)).fetchone()[0], 'tech quick quote: no price')
print('FAILS:', len(fails))
