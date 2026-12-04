"""v1.18 tests: Restore database keeps the safety copy on by default; skipping it needs the second confirmation.
Nov 25, 2026 (no version change): Admins can restore too, but never accounts (the file's accounts are ignored).
v1.28: the restore page is the Import data start page ("Database file"); /admin/restore only takes the upload and its
GET redirects there. Checks changed on purpose: the page is read from /admin/import?source=db.
Usage: python test118.py <app dir> <db>"""
import io, os, shutil, sqlite3, sys, tempfile
appdir, dbfile = sys.argv[1:3]
os.environ.update(CCM_DB_PATH=dbfile, CCM_SECRET='x' * 32, CCM_SECURE_COOKIES='0', CCM_USERS_FILE=os.devnull)
sys.path.insert(0, appdir); os.chdir(appdir)
import app as A, auth
import testkit as TK  # random test accounts and password for this run (testkit.py)
TK.install(A, auth)
c = TK.conn()
for u, r in [('sgascoine', 'SuperAdmin'), ('admin2', 'Admin'), ('sales', 'Sales')]:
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
sa = login('sgascoine')
units = lambda: TK.conn().execute('SELECT COUNT(*) FROM units').fetchone()[0]

# A demo file with no accounts and two fewer stock items
work = tempfile.mkdtemp()
demo = os.path.join(work, 'walkthrough_inventory.db')
shutil.copy(dbfile, demo)
d = sqlite3.connect(demo); d.execute('DELETE FROM users'); d.execute('DELETE FROM units WHERE id IN (SELECT id FROM units LIMIT 2)'); d.commit()
want = d.execute('SELECT COUNT(*) FROM units').fetchone()[0]; d.close()
def upload(cl=sa, path=demo, **form):
    data = {'file': (io.BytesIO(open(path, 'rb').read()), 'walkthrough_inventory.db'), 'confirm': 'yes', **form}
    return cl.post('/admin/restore', data=data, headers=H, content_type='multipart/form-data')

# ---- The page ----
r = sa.get('/admin/restore')
check(r.status_code == 302 and r.headers['Location'].endswith('/admin/import?source=db'), 'v1.28: /admin/restore opens Import data (Database file)')
html = sa.get('/admin/import?source=db').get_data(as_text=True)
check('name="safety" value="yes" checked' in html, 'safety copy ticked by default')
check('Yes, skip it (5)' in html and 'id="skipyes" disabled' in html and 'setInterval' in html, 'second confirmation unlocks after 5 seconds')
adm = login('admin2')
check(adm.get('/admin/import?source=db').status_code == 200 and 'accounts on this site are always kept' in adm.get('/admin/import?source=db').get_data(as_text=True), 'Admins can open it (with the accounts note)')
check(login('sales').get('/admin/restore').status_code == 403 and login('sales').get('/admin/import?source=db').status_code == 403, 'Sales cannot')
check(adm.get('/admin/backup').status_code == 403, 'backup download stays SuperAdmin-only')

# ---- Unticked without the second confirmation: refused, nothing changes ----
before = units()
r = upload()
check(r.status_code == 302 and units() == before, 'no safety + no confirmation refused')
check(any('Confirm skipping the safety snapshot' in m for m in flashes(sa)), 'message explains')

# ---- Default: safety copy downloaded ----
r = upload(safety='yes')
check(r.status_code == 200 and 'before-restore-' in r.headers.get('Content-Disposition', '') and r.data[:16] == b'SQLite format 3\x00', 'safety copy downloaded')
check(units() == want, f'restored with the safety copy {units()} vs {want}')

# ---- Skipped with the second confirmation: no download, back to Home with a summary ----
TK.conn().execute('DELETE FROM units WHERE id=(SELECT MAX(id) FROM units)').connection.commit()
r = upload(skip_confirm='yes')
check(r.status_code == 302 and r.headers['Location'].endswith('/') and 'Content-Disposition' not in r.headers, 'no download when skipped')
check(units() == want, 'restored without the safety copy')
msgs = flashes(sa)
check(any(f'Restored walkthrough_inventory.db: {want} stock items' in m and 'No safety copy' in m for m in msgs), f'summary message {msgs}')
check(sa.get('/').status_code == 200, 'still signed in (the file had no accounts)')

# ---- An Admin restores a file that carries accounts: data restored, accounts ignored ----
accts = lambda: sorted((r[0], r[1]) for r in TK.conn().execute('SELECT username, roles FROM users'))
keep = accts()
evil = os.path.join(work, 'with_accounts.db')
shutil.copy(dbfile, evil)
e = sqlite3.connect(evil)
e.execute("UPDATE users SET roles='SuperAdmin' WHERE username=?", (TK.USERS['admin2'],))
e.execute("INSERT INTO users(username, full_name, password_hash, is_admin, active, created_at, roles) VALUES ('intruder','x','x',1,1,'2026-01-01','SuperAdmin')")
e.execute('DELETE FROM units WHERE id=(SELECT MIN(id) FROM units)'); e.commit()
evil_units = e.execute('SELECT COUNT(*) FROM units').fetchone()[0]; e.close()
r = upload(cl=adm, path=evil, skip_confirm='yes')
check(r.status_code == 302 and units() == evil_units, 'Admin restored the data')
check(accts() == keep, f'accounts unchanged {accts()}')
check(adm.get('/').status_code == 200 and adm.get('/users').status_code == 200, 'Admin still signed in, still an Admin')
check(sa.get('/').status_code == 200, 'SuperAdmin still signed in')
print('FAILS:', len(fails))
