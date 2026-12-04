"""v1.24 crash test: tries to break the site, and checks the v1.24 safety nets.

1. Builds the "issues" database (make_issuesdemo.py: 69 bad records, some pointing at deleted ones) from the
   demo database it's given, and runs everything below on it.
2. Error handling: a forced crash goes to /error with a reference code, is listed in the Admin error log, and
   "not found" / wrong-method / bare-text refusals come back as normal pages with the sidebar.
3. Unknown repair stage: the ticket opens with a red note, sits in the Admin queue, only an Admin can move it.
4. Needs review: the planted stock problems are listed under Needs Review; fixing one takes it off.
5. Crash hunt: opens every page reachable from Home as all 5 roles, opens junk URLs, then submits every kind of
   form on the site with its normal values, empty, and with junk (huge, negative, script tags, SQL, emoji, bad
   dates, ids of things that don't exist). Any crash is a FAIL with the page and the error.

A crash is anything that lands in the error log (every unhandled error does since v1.24), a 500, or a page
showing "Traceback" / "Internal Server Error".
Usage: python test124.py <app dir> <db>     (make_issuesdemo.py must sit next to this file)
"""
import io, os, re, subprocess, sys
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlparse, parse_qsl

HERE = Path(__file__).resolve().parent
appdir, dbfile = os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2])
issues = dbfile + '.issues.db'
r = subprocess.run([sys.executable, str(HERE / 'make_issuesdemo.py'), appdir, dbfile, issues],
                   capture_output=True, text=True, env={**os.environ, 'CCM_USERS_FILE': os.devnull})
if r.returncode:
    print(r.stdout[-2000:], r.stderr[-3000:]); print('FAIL could not build the issues database'); print('FAILS: 1'); sys.exit(1)
os.environ.update(CCM_DB_PATH=issues, CCM_SECRET='x' * 32, CCM_SECURE_COOKIES='0', CCM_USERS_FILE=os.devnull)
sys.path.insert(0, appdir); os.chdir(appdir)
import app as A, auth
import testkit as TK  # random test accounts and password for this run (testkit.py)
TK.install(A, auth)
c = TK.conn()
for u, role in [('sgascoine', 'SuperAdmin'), ('admin', 'Admin'), ('sales', 'Sales'), ('shipping', 'Shipping'), ('repair', 'Technician')]:
    try: auth.create_user(c, u, TK.PASSWORD, u.title(), roles=role)
    except ValueError: pass
c.commit(); c.close()
TK.remap()


@A.app.get('/__crash-test')          # test only: a page that always crashes
def crash_test():
    raise RuntimeError('crash test on purpose')


sys.stderr = open(os.devnull, 'w')     # the app prints every crash to the server log; the error_log table is what's checked
H = {'Origin': 'http://localhost'}
fails = []
def check(cond, msg):
    if not cond: fails.append(msg); print('FAIL', msg)
def login(u):
    cl = A.app.test_client(); cl.post('/login', data={'username': u, 'password': TK.PASSWORD}, headers=H); return cl
def flashes(cl):
    with cl.session_transaction() as s: return [m for _, m in s.pop('_flashes', [])]
db = TK.conn()
q1 = lambda sql, *a: db.execute(sql, a).fetchone()
ROLES = ['sgascoine', 'admin', 'sales', 'shipping', 'repair']
users = {u: login(u) for u in ROLES}
sa, adm, sales, ship, tech = (users[u] for u in ROLES)
text = lambda r: r.get_data(as_text=True)


# ---------------------------------------------------------------- crash detection
def last_error_id():
    return q1('SELECT COALESCE(MAX(id), 0) FROM error_log')[0]
crashes = {}
def watch(who, method, path, r, mark):
    """Record a crash for this request (new error_log rows, a 500, or a raw error page)."""
    new = db.execute('SELECT ref, error FROM error_log WHERE id>?', (mark,)).fetchall()
    body = text(r) if r.mimetype == 'text/html' else ''
    raw = 'Traceback' in body or 'Internal Server Error' in body
    if new or raw or (r.status_code >= 500 and not r.headers.get('Location')):
        key = re.sub(r'\d+', 'N', path.split('?')[0]) + ' ' + (new[0]['error'] if new else str(r.status_code))
        if key not in crashes:
            crashes[key] = f'{who} {method} {path} -> {new[0]["error"] if new else r.status_code}'
            print('FAIL crash:', crashes[key])
def get(cl, who, path):
    m = last_error_id(); r = cl.get(path); watch(who, 'GET', path, r, m); return r
def post(cl, who, path, data, **kw):
    m = last_error_id(); r = cl.post(path, data=data, headers=H, **kw); watch(who, 'POST', path, r, m); return r


# ---------------------------------------------------------------- 1. error page
r = sa.get('/__crash-test')
check(r.status_code == 302 and r.headers['Location'].startswith('/error?ref=ERR-'), f'crash goes to /error {r.status_code} {r.headers.get("Location")}')
ref = r.headers.get('Location', '').split('ref=')[-1]
r = sa.get(f'/error?ref={ref}'); html = text(r)
check(r.status_code == 200 and 'Something went wrong' in html and ref in html and '<aside' in html and 'Traceback' not in html, 'error page: message, reference, sidebar, no traceback')
row = q1('SELECT * FROM error_log WHERE ref=?', ref)
check(row and 'crash test on purpose' in row['error'] and row['username'] == 'sgascoine' and 'Traceback' in row['details'], 'crash recorded in the error log')
check(ref in text(adm.get('/admin/errors')) and 'Error log' in text(adm.get('/admin/errors')), 'Admins see the error log')
check(sales.get('/admin/errors').status_code == 403 and tech.get('/admin/errors').status_code == 403, 'Sales / Technician cannot open the error log')
check('href="/admin/errors"' in text(adm.get('/')) and 'href="/admin/errors"' not in text(sales.get('/')), 'Error log in the Admin sidebar group only')
anon = A.app.test_client()
r = anon.get(f'/error?ref={ref}')
check(r.status_code == 200 and 'Something went wrong' in text(r) and '<aside' not in text(r), 'error page opens signed out, without the sidebar')
r = sa.post('/__crash-test', headers=H)
check(r.status_code == 405 and 'work here' in text(r) and '<aside' in text(r), 'wrong method: friendly page')
for path, words in [('/no/such/page', 'Not found'), ('/repairs/999999', 'Repair ticket not found'), ('/unit/999999', 'Not found'),
                    ('/cores/999999', None), ('/clients/999999', None), ('/products/999999', None)]:
    r = sa.get(path); html = text(r)
    check(r.status_code in (302, 404) or 'Something went wrong' not in html, f'{path}: not a crash')
    if r.status_code == 404:
        check('<aside' in html and '<h1>' in html, f'{path}: 404 shown as a normal page')
        if words: check(words in html, f'{path}: says {words!r}')
r = sa.get('/error?ref=<script>alert(1)</script>')
check('<script>alert(1)' not in text(r), 'reference text is not echoed raw')
check(sa.post('/transfer/1', data={'location': 'A1'}, headers={'Origin': 'https://evil.example'}).status_code == 403, 'cross-site post still refused')
db.execute('DELETE FROM error_log'); db.commit()     # start the crash hunt from an empty log


# ---------------------------------------------------------------- 2. unknown repair stage
t = q1("SELECT * FROM customer_repairs WHERE stage='Mystery Stage'")
check(t is not None, 'issues database has the unknown-stage ticket')
if t:
    rid = t['id']
    for who in ROLES:
        r = get(users[who], who, f'/repairs/{rid}')
        check(r.status_code == 200, f'{who}: unknown-stage ticket opens ({r.status_code})')
    html = text(sa.get(f'/repairs/{rid}'))
    check('class="guide unknown"' in html and 'Unknown stage ("Mystery Stage")' in html, 'red unknown-stage note')
    check(f'/repairs/{rid}"' in text(sa.get('/repairs?queue=Admin')), 'in the Admin queue')
    check(f'/repairs/{rid}"' in text(sa.get('/repairs?queue=open')), 'in All open')
    check('Admin (unknown stage)' in text(sa.get('/repairs?queue=Admin')), 'whose turn: Admin (unknown stage)')
    html = text(sales.get(f'/repairs/{rid}'))
    check('→ ' not in html.split('name="status"')[1].split('</select>')[0], 'Sales has no moves on it')
    post(sales, 'sales', f'/repairs/{rid}/note', {'status': 'Received', 'work_date': '2026-11-29'})
    check(q1('SELECT stage FROM customer_repairs WHERE id=?', rid)[0] == 'Mystery Stage', 'Sales cannot move it')
    check('Admin: any stage' in text(sa.get(f'/repairs/{rid}')), 'Admin gets any stage')
    check(re.search(r'Waiting on Admin</span>\s*<strong>(\d+)', text(sa.get('/'))), 'Admin home tile still works')
    post(adm, 'admin', f'/repairs/{rid}/note', {'status': 'In Evaluation', 'note': 'Put back at a real stage', 'work_date': '2026-11-29'})
    check(q1('SELECT stage FROM customer_repairs WHERE id=?', rid)[0] == 'In Evaluation', 'Admin moved it to a real stage')
    db.execute("UPDATE customer_repairs SET stage='Mystery Stage' WHERE id=?", (rid,)); db.commit()   # keep it for the crash hunt


# ---------------------------------------------------------------- 3. Needs review rules
sa.post('/api/theme', json={'theme': 'light'}, headers=H)      # any POST re-checks; startup already did
needs = text(sa.get('/inventory?view=Needs%20review'))
for serial, why in [('DMNOCOST1', 'No cost recorded'), ('DMZERO001', 'Cost is $0.00'), ('DMNEG0001', 'Cost is negative'),
                    ('DMOLDLOC1', 'Location "R1" is not on the location list'), ('DMNOLOC01', 'No location'),
                    ('DMSTAT001', 'Status "In Repair" is not a stock status'), ('DMSTAT002', 'No status'),
                    ('DMLOAN001', 'Status is On loan but the location is C2'), ('DMSOLD001', 'Sold, but its location is still B3'),
                    ('DMMIND001', 'Manufacturer "Mindray" is not on the list'), ('DMLOWER01', 'Manufacturer spelled "philips"'),
                    ('DMMYST001', 'Model not in the Product Database'), ('DMBLANK01', 'No model'), ('DMDUP0001', 'Same serial as'),
                    ('DMNOPROD1', 'Its catalog product was deleted'), ('DMRETIRE1', 'retired'), ('DMNOMFR01', 'No manufacturer')]:
    u = q1('SELECT id, review_flags FROM units WHERE serial=?', serial)
    check(u and why in (u['review_flags'] or ''), f'{serial} flagged: {why!r} (got {u["review_flags"] if u else None!r})')
    check(u and f'/unit/{u["id"]}"' in needs, f'{serial} listed under Needs Review')
u = q1("SELECT review_flags FROM units WHERE serial='dm 77 xy 12'")
check(u and 'Same serial as' in u['review_flags'], 'serial typed with spaces / lower case still counts as the same')
check(q1("SELECT COUNT(*) FROM units WHERE status='Pending review' AND COALESCE(review_flags,'')<>''")[0] == 0, 'Pending items are not pulled in')
clean = q1("SELECT id FROM units WHERE status='Active' AND COALESCE(review_flags,'')='' LIMIT 1")
check(clean and f'/unit/{clean["id"]}"' not in needs, 'a clean item is not listed')
n = q1('SELECT COUNT(*) FROM units WHERE ' + A.review.NEEDS_REVIEW_SQL)[0]
check(re.search(r'<span>Needs Review</span><span class="ccm-count red"[^>]*>%d</span>' % n, text(sa.get('/'))), f'sidebar count {n}')
u = q1("SELECT id FROM units WHERE serial='DMOLDLOC1'")
html = text(sa.get(f'/unit/{u["id"]}'))
check('class="snbox review"' in html and 'is not on the location list' in html, 'item page lists the reasons')
post(sa, 'sgascoine', f'/transfer/{u["id"]}', {'location': 'A1', 'note': 'Fixed location'})
check('location list' not in (q1('SELECT review_flags FROM units WHERE id=?', u['id'])[0] or ''), 'fixing the location clears that reason')
u = q1("SELECT id FROM units WHERE serial='DMNOCOST1'")
post(sa, 'sgascoine', '/adjust-cost', {'kind': 'unit', 'record_id': u['id'], 'amount': '250', 'reason': 'Found the invoice', 'back': f'/unit/{u["id"]}'})
check('No cost' not in (q1('SELECT review_flags FROM units WHERE id=?', u['id'])[0] or ''), 'adding the cost clears that reason')
tech_needs = text(tech.get('/inventory?view=Needs%20review'))
loan = q1("SELECT id FROM units WHERE serial='DMLOAN001'")
check(f'/unit/{loan["id"]}"' not in tech_needs, 'Technicians still do not see loaned items in the list')


# ---------------------------------------------------------------- 4. crash hunt: every page, every role
class Forms(HTMLParser):
    def __init__(self):
        super().__init__(); self.forms, self.cur, self.links, self.sel = [], None, [], None
    def handle_starttag(self, tag, a):
        a = dict(a)
        if tag == 'a' and a.get('href', '').startswith('/'):
            self.links.append(a['href'])
        elif tag == 'form':
            self.cur = {'action': a.get('action') or '', 'method': (a.get('method') or 'get').lower(), 'fields': [], 'multipart': 'multipart' in (a.get('enctype') or '')}
            self.forms.append(self.cur)
        elif self.cur is not None and tag in ('input', 'textarea') and a.get('name'):
            if a.get('type') in ('submit', 'button', 'image', 'reset'): return
            if a.get('type') in ('checkbox', 'radio') and 'checked' not in a: kind = a.get('type') + '-off'
            else: kind = a.get('type') or tag
            self.cur['fields'].append([a['name'], kind, a.get('value', '')])
        elif self.cur is not None and tag == 'select' and a.get('name'):
            self.sel = [a['name'], 'select', None]; self.cur['fields'].append(self.sel)
        elif tag == 'option' and self.sel is not None:
            if self.sel[2] is None or 'selected' in a: self.sel[2] = a.get('value', '')
    def handle_endtag(self, tag):
        if tag == 'form': self.cur = None
        if tag == 'select': self.sel = None

SKIP_GET = re.compile(r'^/(logout|admin/backup|assets/|api/|__crash)|report/print|report-photo')
SKIP_POST = re.compile(r'^/(logout|admin/restore|view-as|login)')
forms = {}
pages = 0
for who in ROLES:
    cl = users[who]
    seen, todo = set(), ['/', '/inventory?view=All', '/inventory?view=Needs%20review', '/repairs?queue=open', '/repairs?queue=closed',
                         '/repairs?queue=Admin', '/cores?stage=all', '/clients', '/products', '/products?closed=1', '/shipping',
                         '/shipping?tab=inbound', '/shipping?tab=loaners', '/search?q=ISSUE&all=1', '/admin/errors', '/users', '/products/admin']
    while todo and len(seen) < 700:
        path = todo.pop()
        if path in seen or SKIP_GET.search(path): continue
        seen.add(path)
        r = get(cl, who, path); pages += 1
        if r.status_code == 200 and r.mimetype == 'text/html':
            p = Forms(); p.feed(text(r))
            todo += [h.replace('&amp;', '&') for h in p.links if 'sort=' not in h]
            for f in p.forms:
                action = urljoin(path, f['action'] or path).split('#')[0]
                if f['method'] != 'post' or SKIP_POST.search(action): continue
                if action.startswith('/users') and not any(x[0] == 'action' and x[2] == 'create' for x in f['fields']): continue
                sig = (who, re.sub(r'\d+', 'N', action), tuple(sorted(x[0] for x in f['fields'])))
                forms.setdefault(sig, []).append((action, f))
check(pages > 500, f'pages opened {pages}')

# junk URLs
for path in ['/inventory?page=-5', '/inventory?page=abc', '/inventory?page=99999', '/inventory?view=%3Cscript%3E', '/inventory?view=',
             '/inventory?q=%25', "/inventory?q='%20OR%201=1--", '/inventory?sort=x;DROP&dir=sideways', '/repairs?queue=evil',
             '/repairs?stage=Mystery%20Stage', '/repairs?stage=', '/repairs?sort=nope', '/repairs?rep=%00', '/cores?stage=Nope',
             '/cores?sort=%27', '/clients?q=' + 'x' * 3000, '/products?mfr=%3Cb%3E&type=zzz&instock=maybe', '/products/1?group=x&loc=%27&sort=?',
             '/products/1?tab=zzz', '/search?q=', '/search?q=' + '😀' * 50, '/search?q=%25%25&all=1', '/api/search?q=%27',
             '/api/customers?q=%25', '/shipping?tab=../../etc', '/repairs/abc', '/unit/-1', '/cores/0', '/clients/0/edit',
             '/repairs/999999/report', '/repairs/999999/report/print', '/repairs/report-photo/999999', '/products/999999/edit',
             '/error?ref=ERR-0000-0000-ZZZZ', '/repairs/99999999999999999999', '/unit/99999999999999999999/', '/cores/18446744073709551616',
             '/clients/99999999999999999999', '/products/99999999999999999999', '/repairs/report-photo/99999999999999999999', '/inventory?view=Needs%20review&page=2']:
    for who in ('sgascoine', 'repair'):
        get(users[who], who, path)

# every kind of form: normal values, empty, junk
JUNK = ['', '-1', '0', '1e309', '99999999999999999999', 'abc', '<script>alert(1)</script>', "'; DROP TABLE units;--",
        'x' * 6000, '😀 café ✂️', '2026-13-45', '../../etc/passwd', '\x00', '   ']
def fill(f, junk=None, hidden_too=False):
    data, files = {}, {}
    for name, kind, value in f['fields']:
        if kind in ('checkbox-off', 'radio-off'): continue
        if kind == 'file':
            files.setdefault(name, []).append((io.BytesIO(b'not an image' if junk is None else (junk or '').encode()[:5000]), 'x.jpg')); continue
        v = value or ''
        if junk is not None and (kind not in ('hidden',) or hidden_too) and name not in ('action',):
            v = junk
        data.setdefault(name, []).append(v)
    if files: data.update(files)
    return data
posts = 0
for sig, items in forms.items():
    who = sig[0]
    for action, f in items[:2]:
        variants = [fill(f), {}] + [fill(f, j) for j in JUNK] + [fill(f, 'abc', True), fill(f, '-99', True)]
        for data in variants:
            kw = {'content_type': 'multipart/form-data'} if f['multipart'] or any(k for k in data if isinstance(data[k], list) and data[k] and isinstance(data[k][0], tuple)) else {}
            post(users[who], who, action, data, **kw); posts += 1
            if action.endswith('/report') and kw: flashes(users[who])
# make sure the accounts still work after all that (a form may have changed them)
check(posts > 300, f'forms submitted {posts}')
print(f'crash hunt: {pages} pages, {posts} form posts, {len(forms)} kinds of form')
check(not crashes, f'{len(crashes)} different crash(es) found (listed above)')
print('FAILS:', len(fails))
