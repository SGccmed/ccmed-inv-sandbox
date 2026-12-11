"""v1.33 tests: two-step sign-in for Admins / SuperAdmins (emailed code), password reset by email, Admin reset with a typed
confirmation phrase and a temporary password that must be changed. A fake Microsoft: nothing is ever sent.
Usage: python test133.py <app dir> <db>"""
import json, os, re, sys
appdir, dbfile = sys.argv[1:3]
os.environ.update(CCM_DB_PATH=dbfile, CCM_SECRET='x' * 32, CCM_SECURE_COOKIES='0', CCM_USERS_FILE=os.devnull)
for k in ('CCM_MAIL_TENANT_ID', 'CCM_MAIL_CLIENT_ID', 'CCM_MAIL_CLIENT_SECRET', 'CCM_MAIL_FROM', 'CCM_MAIL_MODE', 'CCM_TWO_STEP'):
    os.environ.pop(k, None)
sys.path.insert(0, appdir); os.chdir(appdir)
import app as A, auth, mail, signin
import testkit as TK
TK.install(A, auth)
c = TK.conn()
for u, r, e in [('sgascoine', 'SuperAdmin', 'owner@ccmed.example'), ('admin', 'Admin', 'ada@ccmed.example'), ('admin2', 'Admin', None),
                ('sales', 'Sales', 'dana@ccmed.example'), ('shipping', 'Shipping', None)]:
    try: auth.create_user(c, u, TK.PASSWORD, u.title(), roles=r)
    except ValueError: pass
    c.execute('UPDATE users SET email=?, email_asked=1 WHERE username=?', (e, u))
c.commit(); c.close()
H = {'Origin': 'http://localhost'}
fails = []
def check(cond, msg):
    if not cond: fails.append(msg); print('FAIL', msg)
def client():
    return A.app.test_client()
def post_login(cl, u, pw=None):
    return cl.post('/login', data={'username': u, 'password': pw or TK.PASSWORD}, headers=H)
def signed_in(cl):
    r = cl.get('/')
    return r.status_code == 200
def flashes(cl):
    with cl.session_transaction() as s: return [m for _, m in s.pop('_flashes', [])]
db = TK.conn()
q1 = lambda sql, *a: db.execute(sql, a).fetchone()
mail.ASYNC = False

# ---- email not set up: two-step off ----
cl = client(); post_login(cl, 'admin')
check(signed_in(cl), 'no email set up: Admin signs in with the password only')
check('Two-step sign-in is off' in cl.get('/users').get_data(as_text=True), 'Users page says it is off')
check('href="/password/forgot"' in client().get('/login').get_data(as_text=True), 'Forgot your password? link on the sign-in page')

# ---- email set up ----
os.environ.update(CCM_MAIL_TENANT_ID='t', CCM_MAIL_CLIENT_ID='c', CCM_MAIL_CLIENT_SECRET='s', CCM_MAIL_FROM='inventory@ccmed.example')
sent = []
mail._http = lambda m, u, d=None, h=None: (200, json.dumps({'access_token': 'x', 'expires_in': 3600})) if 'login.' in u else (sent.append(json.loads(d)) or (202, ''))
def last_mail():
    m = sent[-1]['message']
    return [x['emailAddress']['address'] for x in m['toRecipients']], m['subject'], m['body']['content']
def code_from_mail():
    return re.search(r'\b(\d{6})\b', last_mail()[1]).group(1)

cl = client(); r = post_login(cl, 'admin')
check(r.status_code == 302 and r.headers['Location'].endswith('/login/code'), 'Admin: password then the code page')
check(not signed_in(cl), 'not signed in before the code')
to, subj, body = last_mail()
check(to == ['ada@ccmed.example'] and 'Sign-in code' in subj, 'code emailed to the account email')
check('ad•••@ccmed.example' in cl.get('/login/code').get_data(as_text=True), 'code page shows the masked address')
code = code_from_mail()
wrong = '000000' if code != '000000' else '111111'
cl.post('/login/code', data={'code': wrong}, headers=H)
check(not signed_in(cl) and any('4 tries left' in m for m in flashes(cl)), 'wrong code refused, tries left')
cl.post('/login/code', data={'code': code[:3] + ' ' + code[3:]}, headers=H)
check(signed_in(cl), 'right code (spaces ignored): signed in')
check(q1("SELECT used_at FROM signin_codes WHERE purpose='signin' ORDER BY id DESC LIMIT 1")[0], 'code used up')

# five wrong tries end the code
cl = client(); post_login(cl, 'admin'); code = code_from_mail()
for _ in range(5):
    cl.post('/login/code', data={'code': wrong}, headers=H)
cl.post('/login/code', data={'code': code}, headers=H)
check(not signed_in(cl), 'after 5 wrong tries the code stops working')
cl.post('/login/code', data={'resend': '1'}, headers=H)
check(any('Wait 30 seconds' in m for m in flashes(cl)), 'new code: at most every 30 seconds')
with cl.session_transaction() as s:
    p = s['two_step']; p['sent'] = '2000-01-01T00:00:00+00:00'; s['two_step'] = p
n = len(sent)
cl.post('/login/code', data={'resend': '1'}, headers=H)
cl.post('/login/code', data={'code': code_from_mail()}, headers=H)
check(len(sent) == n + 1 and signed_in(cl), 'new code sent and works')

# expired
cl = client(); post_login(cl, 'sgascoine'); code = code_from_mail()
check(last_mail()[0] == ['owner@ccmed.example'], 'SuperAdmin gets a code too')
db.execute("UPDATE signin_codes SET expires_at='2000-01-01T00:00:00+00:00' WHERE purpose='signin' AND used_at IS NULL"); db.commit()
cl.post('/login/code', data={'code': code}, headers=H)
check(not signed_in(cl) and any('expired' in m for m in flashes(cl)), 'expired code refused')

# trust this browser
cl = client(); post_login(cl, 'admin'); cl.post('/login/code', data={'code': code_from_mail(), 'trust': 'yes'}, headers=H)
check(signed_in(cl), 'signed in with "don\'t ask again"')
cl.post('/logout', headers=H); n = len(sent)
r = post_login(cl, 'admin')
check(r.headers['Location'].endswith('/') and len(sent) == n and signed_in(cl), 'trusted browser: no code next time')
other = client(); post_login(other, 'admin')
check(len(sent) == n + 1 and not signed_in(other), 'another browser still needs a code')

# no email on an Admin account
cl = client(); post_login(cl, 'admin2')
check(not signed_in(cl) and any('no email address' in m for m in flashes(cl)), 'Admin with no email: refused with the reason')
# Sales: password only
cl = client(); n = len(sent); post_login(cl, 'sales')
check(signed_in(cl) and len(sent) == n, 'Sales: no code')
# emergency switch
os.environ['CCM_TWO_STEP'] = 'off'
cl = client(); post_login(cl, 'admin2')
check(signed_in(cl), 'CCM_TWO_STEP=off: password only')
check('turned off with CCM_TWO_STEP' in cl.get('/users').get_data(as_text=True), 'Users page names the switch')
os.environ.pop('CCM_TWO_STEP')
cl = client(); post_login(cl, 'sgascoine'); cl.post('/login/code', data={'code': code_from_mail()}, headers=H)
check('Two-step sign-in is on' in cl.get('/users').get_data(as_text=True), 'Users page says it is on')
sa = cl

# ---- reset by email ----
anon = client(); n = len(sent)
anon.post('/password/forgot', data={'who': 'nobody-here'}, headers=H)
msg_unknown = flashes(anon)
check(len(sent) == n, 'unknown account: nothing sent')
anon.post('/password/forgot', data={'who': TK.USERS['shipping']}, headers=H)
check(len(sent) == n and flashes(anon) == msg_unknown, 'account with no email: nothing sent, same message')
anon.post('/password/forgot', data={'who': 'DANA@ccmed.example'}, headers=H)
to, subj, body = last_mail()
check(len(sent) == n + 1 and to == ['dana@ccmed.example'] and flashes(anon) == msg_unknown, 'by email (any capitals): link sent, same message')
link = re.search(r'href="https?://[^/"]+(/password/reset/[^"]+)"', body).group(1)
check(anon.get(link).status_code == 200, 'reset page opens')
anon.post(link, data={'new': 'short', 'confirm': 'short'}, headers=H)
check(any('at least' in m or 'characters' in m for m in flashes(anon)), 'password rules apply')
NEWPW = 'Brand-new-pass-77'
anon.post(link, data={'new': NEWPW, 'confirm': NEWPW}, headers=H)
cl = client(); post_login(cl, 'sales', NEWPW)
check(signed_in(cl), 'new password works')
r = anon.get(link)
check(r.status_code == 302, 'link works only once')
for _ in range(4):
    anon.post('/password/forgot', data={'who': TK.USERS['sales']}, headers=H)
check(q1("SELECT COUNT(*) FROM signin_codes s JOIN users u ON u.id=s.user_id WHERE u.username=? AND purpose='reset'",
         'sales')[0] == 3, 'at most 3 reset emails an hour')

# ---- Admin reset with a typed phrase ----
adm = client(); post_login(adm, 'admin'); adm.post('/login/code', data={'code': code_from_mail()}, headers=H)
sales_id = q1('SELECT id FROM users WHERE username=?', TK.USERS['sales'])[0]
admin_id = q1('SELECT id FROM users WHERE username=?', TK.USERS['admin'])[0]
admin2_id = q1('SELECT id FROM users WHERE username=?', TK.USERS['admin2'])[0]
check(f'href="/users/{sales_id}/reset"' in adm.get('/users').get_data(as_text=True), 'Reset password button on the Users page')
html = adm.get(f'/users/{sales_id}/reset').get_data(as_text=True)
phrase = re.search(r'To confirm, type: <b[^>]*>([a-z ]+)</b>', html).group(1)
check(len(phrase.split()) == 3, f'three random words to type: {phrase}')
adm.post(f'/users/{sales_id}/reset', data={'phrase': 'wrong words here'}, headers=H)
cl = client(); post_login(cl, 'sales', NEWPW)
check(signed_in(cl) and any('doesn’t match' in m for m in flashes(adm)), 'wrong phrase: nothing changed')
html = adm.get(f'/users/{sales_id}/reset').get_data(as_text=True)
phrase = re.search(r'To confirm, type: <b[^>]*>([a-z ]+)</b>', html).group(1)
html = adm.post(f'/users/{sales_id}/reset', data={'phrase': '  ' + phrase.upper() + ' '}, headers=H).get_data(as_text=True)
temp = re.search(r'<span data-copy>([a-z0-9-]+)</span>', html).group(1)
check(len(temp) >= auth.MIN_PASSWORD_LENGTH and temp.count('-') == 4, f'temporary password of random words shown once: {temp}')
cl = client(); post_login(cl, 'sales', NEWPW)
check(not signed_in(cl), 'old password stops working')
cl = client(); post_login(cl, 'sales', temp)
r = cl.get('/')
check(r.status_code == 302 and '/account/password' in r.headers['Location'], 'temporary password: must choose a new one first')
check(cl.get('/repairs').status_code == 302, '…on every page')
cl.post('/account/password', data={'current': temp, 'new': 'Sales-own-pass-12', 'confirm': 'Sales-own-pass-12'}, headers=H)
check(cl.get('/').status_code == 200 and q1('SELECT must_change_password FROM users WHERE id=?', sales_id)[0] == 0, 'after changing it, back to normal')
adm.get(f'/users/{admin2_id}/reset')
check(any('Only a SuperAdmin' in m for m in flashes(adm)), 'Admin cannot reset another Admin')
adm.get(f'/users/{admin_id}/reset')
check(any('Change password' in m for m in flashes(adm)), 'nobody resets their own here')
html = sa.get(f'/users/{admin2_id}/reset').get_data(as_text=True)
check('To confirm, type' in html, 'SuperAdmin can reset an Admin')
before = q1('SELECT password_hash FROM users WHERE id=?', sales_id)[0]
adm.post('/users', data={'action': 'reset', 'user_id': sales_id, 'password': 'Typed-by-admin-99'}, headers=H)
check(q1('SELECT password_hash FROM users WHERE id=?', sales_id)[0] == before, 'old type-a-password reset is gone')
check(client().get('/users/1/reset').status_code == 302, 'reset page needs sign-in')
cl = client(); post_login(cl, 'shipping')
check(cl.get(f'/users/{sales_id}/reset').status_code == 403, 'Shipping: no reset page')
print(f'FAILS: {len(fails)}')
