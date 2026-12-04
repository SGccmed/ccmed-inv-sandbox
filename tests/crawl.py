"""Open every page reachable from Home for each role; report server errors. Usage: python crawl.py <app> <db>"""
import os, re, sys, traceback
appdir, db = os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2])
os.environ.update(CCM_DB_PATH=db, CCM_SECRET='x' * 32, CCM_SECURE_COOKIES='0', CCM_USERS_FILE=os.devnull)
sys.path.insert(0, appdir); os.chdir(appdir)
import app as A, auth
import testkit as TK  # random accounts and password for this run
TK.install(A, auth)
A.app.config['PROPAGATE_EXCEPTIONS'] = False
errs = []
@A.app.errorhandler(500)
def boom(e):
    return 'ERR500', 500
import flask
@A.app.teardown_request
def td(exc):
    if exc: errs.append((flask.request.full_path, ''.join(traceback.format_exception(exc))[-900:]))
c = A.conn()
for u, r in [('sgascoine', 'SuperAdmin'), ('admin', 'Admin'), ('sales', 'Sales'), ('shipping', 'Shipping'), ('repair', 'Technician')]:
    try: auth.create_user(c, u, TK.PASSWORD, u.title(), roles=r)
    except ValueError: pass
c.commit(); c.close()
TK.remap()
SKIP = re.compile(r'^/(logout|admin/backup|assets/|api/)|/print\?|report-photo')
total = 0; bad = {}
for u in ['sgascoine', 'admin', 'sales', 'shipping', 'repair']:
    cl = A.app.test_client(); cl.post('/login', data={'username': u, 'password': TK.PASSWORD}, headers={'Origin': 'http://localhost'})
    seen, todo = set(), ['/', '/inventory?view=All', '/repairs?queue=all', '/repairs?queue=closed', '/cores', '/clients', '/products', '/shipping',
                         '/search?q=ISSUE&all=1', '/search?q=DMDUP0001&all=1', '/inventory?view=In+Repair', '/inventory?view=']
    while todo and len(seen) < 900:
        p = todo.pop()
        if p in seen: continue
        seen.add(p)
        r = cl.get(p); total += 1
        if r.status_code >= 500: bad.setdefault(p, (u, r.status_code))
        if r.content_type.startswith('text/html') and r.status_code == 200:
            for h in re.findall(r'href="(/[^"#]*)"', r.get_data(as_text=True)):
                h = h.replace('&amp;', '&')
                if not SKIP.search(h) and 'sort=' not in h and h not in seen: todo.append(h)
print('pages', total, 'errors', len(bad))
for p, v in list(bad.items())[:40]: print(v, p)
for p, tb in errs[:8]: print('----', p, '\n', tb)
