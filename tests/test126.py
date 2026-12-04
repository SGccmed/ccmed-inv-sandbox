"""v1.26 tests: the printed repair quotation has no browser header/footer room (page margin 0, spacing from a repeating
frame), no page footer text, the watermark sits above the purple bars, and the report form is in the print's order.
Usage: python test126.py <app dir> <db>"""
import os, re, sys
appdir, dbfile = sys.argv[1:3]
os.environ.update(CCM_DB_PATH=dbfile, CCM_SECRET='x' * 32, CCM_SECURE_COOKIES='0', CCM_USERS_FILE=os.devnull)
sys.path.insert(0, appdir); os.chdir(appdir)
import app as A, auth
import testkit as TK  # random test accounts and password for this run (testkit.py)
TK.install(A, auth)
c = TK.conn()
for u, r in [('sgascoine', 'SuperAdmin'), ('sales', 'Sales'), ('repair', 'Technician')]:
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
sales, tech = login('sales'), login('repair')
page = lambda cl, p: cl.get(p).get_data(as_text=True)
rid = db.execute("SELECT id FROM customer_repairs WHERE stage='Eval Complete' LIMIT 1").fetchone()[0]
sales.post(f'/repairs/{rid}/report', data={'report_type': 'checklist', 'ck_result_0': 'pass', 'recommendation': 'Replace lens',
                                         'include_quote': '1', 'quoted_price': '500', 'send_to_other': 'repair@company.example'}, headers=H)

# ---- Print: no page margin (so no browser header/footer), no footer text, frame for the spacing ----
html = page(sales, f'/repairs/{rid}/report/print')
pg = re.search(r'@page \{(.*?)\}', html, re.S).group(1)
check('margin: 0' in pg and '@bottom' not in html and '@top' not in html, 'page margin 0, no margin boxes')
check('counter(page' not in html and 'Page 1' not in html and 'pagefoot' not in html, 'no page numbers or footer text')
check('<table class="frame">' in html and '<thead><tr><td><div class="frame-space">' in html and '<tfoot><tr><td><div class="frame-space">' in html, 'repeating frame rows give each page its margins')
check(re.search(r'\.frame-space \{\s*height: 0\.4in', html), '0.4in top and bottom on paper')
wm = re.search(r'\.watermark \{(.*?)\}', html, re.S).group(1)
check('z-index: 2' in wm and 'mix-blend-mode: multiply' in wm, 'watermark drawn over the bars and header cells')
check(html.index('<img class="watermark"') < html.index('<table class="frame">'), 'watermark outside the frame (fixed on every page)')
check('Repair Quotation</h1>' in html and 'Please sign and email to' in html, 'quotation still prints')

# ---- Form follows the print: problem, inspection/findings, service options, quote, approval, photos ----
for who, cl, quote in (('sales', sales, True), ('tech', tech, False)):
    html = page(cl, f'/repairs/{rid}/report')
    order = ['name="reported_problem"', 'name="ck_result_0"', 'name="findings"', 'name="recommendation"', 'name="ship_date"']
    if quote:
        order += ['name="quoted_price"']
    order += ['name="send_to_other"', 'name="photos_customer"', 'name="photos_testing"', 'Save report']
    pos = [html.find(x) for x in order]
    check(all(p > 0 for p in pos) and pos == sorted(pos), f'{who}: form in print order {list(zip(order, pos))}')
html = page(sales, '/repairs/quote/new')
pos = [html.find(x) for x in ('name="customer"', 'name="reported_problem"', 'name="ck_result_0"', 'name="recommendation"', 'name="quoted_price"', 'name="send_to_other"', 'Create ticket and report')]
check(all(p > 0 for p in pos) and pos == sorted(pos), f'quick quote in print order {pos}')
print('FAILS:', len(fails))
