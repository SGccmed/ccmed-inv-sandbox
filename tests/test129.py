"""v1.29 tests: email through Microsoft 365 (mail.py), Admin → Email, stock request emails, the staff accounts file.

Microsoft is never contacted: mail._http is replaced by a fake that answers like Microsoft's sign-in service and Graph
(and can be told to fail). Checks: who can open Admin → Email; the settings check (missing / set, the secret never
shown); the test email (not set up, sent, Microsoft's errors explained); the staging guard ([STAGING] subjects, only
staff addresses) and live mode; Request this item emailing Sales and Admins, and the requester when it's closed; the
sending log; the secret-expiry warning on Home; the staff accounts file's email part and its report on the Users page.
Usage: python test129.py <app dir> <db>"""
import json, os, sys, tempfile, urllib.parse
from datetime import date, timedelta
from pathlib import Path
appdir, dbfile = sys.argv[1:3]
os.environ.update(CCM_DB_PATH=dbfile, CCM_SECRET='x' * 32, CCM_SECURE_COOKIES='0', CCM_USERS_FILE=os.devnull)
for k in ('CCM_MAIL_TENANT_ID', 'CCM_MAIL_CLIENT_ID', 'CCM_MAIL_CLIENT_SECRET', 'CCM_MAIL_FROM', 'CCM_MAIL_MODE', 'CCM_MAIL_SECRET_EXPIRES'):
    os.environ.pop(k, None)
sys.path.insert(0, appdir); os.chdir(appdir)
import app as A, auth, mail
import testkit as TK  # random test accounts and password for this run (testkit.py)
TK.install(A, auth)
c = TK.conn()
for u, r, name in [('sgascoine', 'SuperAdmin', 'Owner'), ('admin', 'Admin', 'Ada Admin'), ('sales', 'Sales', 'Dana Sales'),
                   ('shipping', 'Shipping', 'Sam Ship'), ('repair', 'Technician', 'Riley Repair')]:
    try: auth.create_user(c, u, TK.PASSWORD, name, roles=r)
    except ValueError: pass
for u, e in [('admin', 'ada@ccmed.example'), ('sales', 'dana@ccmed.example'), ('repair', 'riley@ccmed.example'), ('shipping', 'sam@ccmed.example')]:
    c.execute('UPDATE users SET email=?, email_asked=1 WHERE username=?', (e, u))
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
db = TK.conn()
q1 = lambda sql, *a: db.execute(sql, a).fetchone()
page = lambda cl, p: cl.get(p).get_data(as_text=True)
adm, sa, sales, ship, tech = login('admin'), login('sgascoine'), login('sales'), login('shipping'), login('repair')
mail.ASYNC = False

# ---- A fake Microsoft ----
calls = []
answer = {'token': (200, json.dumps({'access_token': 'tok-1', 'expires_in': 3600})), 'send': (202, '')}
def fake_http(method, url, data=None, headers=None):
    calls.append({'url': url, 'data': data, 'headers': headers or {}})
    return answer['token'] if 'login.microsoftonline.com' in url else answer['send']
mail._http = fake_http
def reset():
    calls.clear(); mail._token.update(value=None, until=0, key=None)
def sends():
    return [json.loads(x['data']) for x in calls if 'graph.microsoft.com' in x['url']]
def last_log():
    return q1('SELECT * FROM mail_log ORDER BY id DESC LIMIT 1')
SECRET = 'S3cr3t-VALUE~not-to-show'

# ---- Who can open it ----
for who, cl, want in (('admin', adm, 200), ('superadmin', sa, 200), ('sales', sales, 403), ('shipping', ship, 403), ('tech', tech, 403)):
    check(cl.get('/admin/email').status_code == want, f'{who} /admin/email -> {want}')
check(sales.post('/admin/email/test', data={'to': 'dana@ccmed.example'}, headers=H).status_code == 403, 'sales cannot send a test')
check('href="/admin/email"' in page(adm, '/') and 'href="/admin/email"' not in page(sales, '/'), 'Email link in the Admin sidebar group only')

# ---- Not set up yet ----
html = page(adm, '/admin/email')
check(html.count('>missing</b>') == 4 and 'disabled' in html, 'settings check: four values missing, test button disabled')
adm.post('/admin/email/test', data={'to': 'ada@ccmed.example'}, headers=H)
check(any("isn't set up" in m for m in flashes(adm)) and last_log()['status'] == 'skipped' and not calls, 'not set up: skipped, logged, nothing sent')

# ---- Set up (staging is the default) ----
os.environ.update(CCM_MAIL_TENANT_ID='11111111-aaaa-bbbb-cccc-222222222222', CCM_MAIL_CLIENT_ID='33333333-dddd-eeee-ffff-444444444444',
                  CCM_MAIL_CLIENT_SECRET=SECRET, CCM_MAIL_FROM='inventory@ccmed.example')
html = page(adm, '/admin/email')
check('>missing</b>' not in html and 'inventory@ccmed.example' in html and SECRET not in html and SECRET[:8] not in html, 'settings set; the secret is never shown')
check('<b>Staging</b>' in html, 'staging mode by default')
reset()
adm.post('/admin/email/test', data={'to': 'ada@ccmed.example'}, headers=H)
fl = flashes(adm)
check(any('Test email sent' in m for m in fl), f'test email sent {fl}')
tok = next((x for x in calls if 'login.microsoftonline.com' in x['url']), None)
form = urllib.parse.parse_qs(tok['data'].decode()) if tok else {}
check(tok and '/11111111-aaaa-bbbb-cccc-222222222222/oauth2/v2.0/token' in tok['url'] and form.get('grant_type') == ['client_credentials']
      and form.get('scope') == ['https://graph.microsoft.com/.default'] and form.get('client_secret') == [SECRET], 'token request: client credentials for Graph')
s = sends()
check(len(s) == 1 and s[0]['message']['subject'].startswith('[STAGING] ') and s[0]['message']['toRecipients'] == [{'emailAddress': {'address': 'ada@ccmed.example'}}]
      and s[0]['saveToSentItems'] is True, 'sendMail: [STAGING] subject, one recipient, saved to Sent Items')
gs = next(x for x in calls if 'graph.microsoft.com' in x['url'])
check(gs['url'].endswith('/v1.0/users/inventory%40ccmed.example/sendMail') and gs['headers'].get('Authorization') == 'Bearer tok-1', 'sends as the shared mailbox with the token')
check(last_log()['status'] == 'sent' and last_log()['kind'] == 'test', 'sent test logged')
reset()
adm.post('/admin/email/test', data={'to': 'ada@ccmed.example'}, headers=H); flashes(adm)
adm.post('/admin/email/test', data={'to': 'ada@ccmed.example'}, headers=H); flashes(adm)
check(sum('login.microsoftonline.com' in x['url'] for x in calls) == 1 and len(sends()) == 2, 'token reused between sends')

# ---- Staging guard ----
reset()
adm.post('/admin/email/test', data={'to': 'someone@customer.example'}, headers=H)
fl = flashes(adm)
check(any('staff accounts' in m for m in fl) and not sends() and last_log()['status'] == 'blocked', f'staging: outside address blocked {fl}')
adm.post('/admin/email/test', data={'to': 'not an email'}, headers=H)
check(any("doesn't look like" in m for m in flashes(adm)), 'bad address refused')

# ---- Microsoft's errors explained ----
reset()
answer['token'] = (401, json.dumps({'error': 'invalid_client', 'error_description': 'AADSTS7000215: Invalid client secret provided.'}))
adm.post('/admin/email/test', data={'to': 'ada@ccmed.example'}, headers=H)
fl = flashes(adm)
check(any('client secret is wrong' in m and 'AADSTS7000215' in m for m in fl) and last_log()['status'] == 'failed', f'bad secret explained {fl}')
reset()
answer['token'] = (200, json.dumps({'access_token': 'tok-2', 'expires_in': 3600}))
answer['send'] = (403, json.dumps({'error': {'code': 'ErrorAccessDenied', 'message': 'Access is denied. Check credentials and try again.'}}))
adm.post('/admin/email/test', data={'to': 'ada@ccmed.example'}, headers=H)
fl = flashes(adm)
check(any('no send permission' in m for m in fl), f'access denied explained {fl}')
answer['send'] = (202, '')
html = page(adm, '/admin/email')
check('Failed' in html and 'Test email from CC Medical Inventory' in html, 'sending log lists sends and failures')

# ---- Request this item ----
pid = q1("SELECT id FROM products ORDER BY id LIMIT 1")[0]
pname = q1('SELECT display_name FROM products WHERE id=?', pid)[0]
reset()
r = tech.post(f'/products/{pid}/request-item', data={'quantity': '2', 'note': 'For the <b>demo</b> bench'}, headers=H)
check(r.status_code == 302, 'request made')
s = sends()
to = sorted(x['emailAddress']['address'] for x in s[0]['message']['toRecipients']) if s else []
check(to == ['ada@ccmed.example', 'dana@ccmed.example'], f'request emailed to Sales + Admins with an email, not the tech/shipping: {to}')
check(s and f'2 × {pname}' in s[0]['message']['subject'] and s[0]['message']['subject'].startswith('[STAGING] '), 'request subject: quantity and product')
body = s[0]['message']['body']['content'] if s else ''
check(f'/products/{pid}' in body and '&lt;b&gt;demo&lt;/b&gt;' in body and 'Riley Repair' in body, 'request body: link, note escaped, who asked')
check(last_log()['kind'] == 'stock request' and last_log()['status'] == 'sent', 'request email logged')
rid = q1('SELECT id FROM stock_requests ORDER BY id DESC LIMIT 1')[0]
reset()
adm.post(f'/products/requests/{rid}/close', headers=H)
s = sends()
check(len(s) == 1 and s[0]['message']['toRecipients'] == [{'emailAddress': {'address': 'riley@ccmed.example'}}]
      and 'Ada Admin' in s[0]['message']['body']['content'], 'closing tells the requester who closed it')
reset()
sales.post(f'/products/{pid}/request-item', data={'quantity': '1'}, headers=H)
rid2 = q1('SELECT id FROM stock_requests ORDER BY id DESC LIMIT 1')[0]
reset()
sales.post(f'/products/requests/{rid2}/close', headers=H)
check(not sends(), 'closing your own request sends nothing')
# a failed send never breaks the request
answer['send'] = (500, 'oops')
r = sales.post(f'/products/{pid}/request-item', data={'quantity': '1'}, headers=H)
check(r.status_code == 302 and any('Request sent' in m for m in flashes(sales)) and last_log()['status'] == 'failed', 'request saved even when the email fails')
answer['send'] = (202, '')

# ---- Live mode ----
os.environ['CCM_MAIL_MODE'] = 'live'
reset()
adm.post('/admin/email/test', data={'to': 'buyer@customer.example'}, headers=H); flashes(adm)
s = sends()
check(s and not s[0]['message']['subject'].startswith('[STAGING]') and '<b>Live</b>' in page(adm, '/admin/email'), 'live mode: any address, no [STAGING]')
os.environ.pop('CCM_MAIL_MODE')

# ---- Secret expiry warning ----
os.environ['CCM_MAIL_SECRET_EXPIRES'] = (date.today() + timedelta(days=10)).isoformat()
check('Email secret expires' in page(adm, '/') and 'Email secret expires' not in page(sales, '/'), 'Home tile for Admins 30 days ahead')
check('in 10 days: make a new secret now' in page(adm, '/admin/email'), 'Email page warns with the days left')
os.environ['CCM_MAIL_SECRET_EXPIRES'] = (date.today() + timedelta(days=200)).isoformat()
check('Email secret expires' not in page(adm, '/'), 'no tile when it is months away')
os.environ.pop('CCM_MAIL_SECRET_EXPIRES')

# ---- Who gets emails table ----
html = page(adm, '/admin/email')
check('Who gets notification emails' in html and 'dana@ccmed.example' in html, 'recipients table')

# ---- Staff accounts file: email part and the report ----
envf = Path(tempfile.mkdtemp()) / 'users.env'
envf.write_text('\n'.join([
    'CCM_USER_KAREN=envkaren | Sales | ' + TK.PASSWORD + ' | Karen Demo | karen@ccmed.example',
    'CCM_USER_ERIC=enveric | Admin | ' + TK.PASSWORD + ' | Eric Demo',
    'CCM_USER_BAD=envbad | Sales | short | Bad Demo',
    'CCM_USER_TODO=envtodo | Sales | CHANGE_ME | Not yet',
    'CCM_USER_MAILBAD=envmailbad | Sales | ' + TK.PASSWORD + ' | Mail Bad | not-an-email',
    'CCM_USER_FILL=enveric | Admin | ' + TK.PASSWORD + ' | Eric Demo | eric@ccmed.example',
]) + '\n', encoding='utf-8')
os.environ['CCM_USERS_FILE'] = str(envf)
c = TK.conn(); auth.seed_users_from_env(c); c.commit(); c.close()
u = lambda n: q1('SELECT * FROM users WHERE username=?', n)
check(u('envkaren') and u('envkaren')['email'] == 'karen@ccmed.example' and u('envkaren')['email_asked'] == 1, 'file line with email: account created with it')
check(u('enveric') and u('enveric')['email'] == 'eric@ccmed.example', 'a second line for the same account fills a missing email')
check(u('envbad') is None and u('envtodo') is None and u('envmailbad') and not u('envmailbad')['email'], 'short password / CHANGE_ME skipped; bad email ignored')
c = TK.conn(); c.execute("UPDATE users SET email='own@ccmed.example' WHERE username='envkaren'"); c.commit()
auth.seed_users_from_env(c); c.commit(); c.close()
check(u('envkaren')['email'] == 'own@ccmed.example', 'an email set in the app is never overwritten')
html = page(sa, '/users')
report = html.split('Staff accounts file')[1].split('</table>')[0] if 'Staff accounts file' in html else ''
check('envkaren' in report and 'skipped: Password must be at least' in report and 'password still CHANGE_ME' in report
      and 'email ignored' in report, 'Users page: staff accounts file report')
check('| short' not in report and 'CHANGE_ME |' not in report, 'report shows outcomes, not the file lines')
check(TK.PASSWORD not in html, 'no password on the Users page')
os.environ['CCM_USERS_FILE'] = os.devnull
print('FAILS:', len(fails))
