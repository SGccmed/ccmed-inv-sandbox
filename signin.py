"""Password reset and two-step sign-in (v1.33).

Two-step sign-in (Admins and SuperAdmins):
    After the right password, an Admin or SuperAdmin account gets a 6-digit code by email (valid 10 minutes, 5 tries,
    "Send a new code" at most every 30 seconds) and is signed in only after typing it. "Don't ask again on this browser
    for 30 days" sets a signed cookie tied to the account and its password (changing the password ends it).
    It's on whenever email is set up (mail.configured()); without email set up, nothing can be sent, so it's skipped
    and the Users page says so. An Admin account with no email can't sign in until a SuperAdmin adds one (Users page,
    or the 5th part of its users.env line). Emergency switch: Render env CCM_TWO_STEP=off turns it off for everyone.

Password reset:
    By email (everyone): "Forgot your password?" on the sign-in page -> username or email -> a link valid 30 minutes,
    single use, at most 3 an hour per account. The page always says the same thing, so it can't be used to find out
    which accounts exist. Needs email set up and an email on the account.
    By an Admin (Users page -> Reset password): the Admin types a randomly generated phrase shown on the page to confirm,
    then the app makes a temporary password of random words, shown once. The person must choose their own password
    at their next sign-in. Same rules as before: Admins reset non-admin accounts, SuperAdmins anyone, nobody themselves.

Codes and reset links are stored only as hashes (signin_codes).
"""
import hashlib
import hmac
import os
import secrets
from datetime import datetime, timedelta, timezone
from html import escape

from flask import flash, g, redirect, request, session, url_for
from itsdangerous import BadSignature, URLSafeTimedSerializer
from werkzeug.security import generate_password_hash

import mail
from auth import ADMIN_ROLES, MIN_PASSWORD_LENGTH, can, roles_of, simple_page, validate_password

SCHEMA = """
CREATE TABLE IF NOT EXISTS signin_codes (
 id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, purpose TEXT NOT NULL, code_hash TEXT NOT NULL,
 created_at TEXT NOT NULL, expires_at TEXT NOT NULL, used_at TEXT, attempts INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS idx_signin_codes ON signin_codes(user_id, purpose);
"""
CODE_MINUTES, CODE_TRIES, RESEND_SECONDS = 10, 5, 30
RESET_MINUTES, RESETS_PER_HOUR = 30, 3
TRUST_DAYS, TRUST_COOKIE = 30, 'ccm_trust'
# Short, common, easy to read out and type. Used for the confirmation phrase and temporary passwords.
WORDS = """amber anchor apple arrow aspen autumn badge bamboo banner barrel basket beacon berry birch blanket bloom bridge
brook bucket butter cabin cactus camera candle canyon canvas carbon carpet castle cedar chalk cherry circle cloud clover
cobalt comet copper coral cotton crane crystal daisy delta desert dolphin dragon drum eagle ember engine falcon feather
fern field flame forest fossil fountain garden garnet ginger glacier granite harbor hazel helmet honey horizon island
ivory jacket jasmine jungle kettle kite ladder lantern lemon lily lotus magnet maple marble meadow meteor mint mirror
monkey morning mountain nectar needle nickel north oasis ocean olive orbit orchid otter paddle palm panda paper pebble
pepper piano pillow pine planet plum pocket pond poppy prairie pumpkin quartz quill rabbit radar rain raven reef ribbon
river rocket saddle salmon sapphire satin shadow shell silver sky slate snow sparrow spice spring spruce star stone
summer sunset tablet thunder tiger timber topaz tower trail tulip tunnel turtle valley velvet violet walnut water
whale willow window winter wolf yarrow zebra""".split()


def now():
    return datetime.now(timezone.utc)


def iso(dt):
    return dt.isoformat(timespec='seconds')


def digest(text):
    return hashlib.sha256(str(text).encode()).hexdigest()


def ensure_signin_schema(c):
    c.executescript(SCHEMA)
    have = {r[1] for r in c.execute('PRAGMA table_info(users)')}
    if 'must_change_password' not in have:
        c.execute('ALTER TABLE users ADD COLUMN must_change_password INTEGER NOT NULL DEFAULT 0')


def words(n):
    return [secrets.choice(WORDS) for _ in range(n)]


def temp_password():
    """e.g. maple-orbit-canyon-velvet-42 (always longer than the minimum)."""
    return '-'.join(words(4)) + '-' + str(secrets.randbelow(90) + 10)


def two_step_on():
    return mail.configured() and os.environ.get('CCM_TWO_STEP', '').strip().lower() not in ('off', '0', 'no', 'false')


def needs_two_step(u):
    return bool(set(roles_of(u)) & ADMIN_ROLES) and two_step_on()


def serializer(app):
    return URLSafeTimedSerializer(app.secret_key, salt='ccm-trust-browser')


def trust_value(app, u):
    return serializer(app).dumps({'u': u['username'], 'h': digest(u['password_hash'])[:20]})


def trusted(app, u):
    raw = request.cookies.get(TRUST_COOKIE)
    if not raw:
        return False
    try:
        data = serializer(app).loads(raw, max_age=TRUST_DAYS * 86400)
    except BadSignature:
        return False
    return data.get('u') == u['username'] and data.get('h') == digest(u['password_hash'])[:20]


def new_code(c, uid, purpose, secret, minutes):
    """Store a code/link (hashed); any earlier unused one for the same purpose stops working."""
    c.execute('UPDATE signin_codes SET used_at=? WHERE user_id=? AND purpose=? AND used_at IS NULL', (iso(now()), uid, purpose))
    c.execute('INSERT INTO signin_codes(user_id, purpose, code_hash, created_at, expires_at) VALUES (?,?,?,?,?)',
              (uid, purpose, digest(secret), iso(now()), iso(now() + timedelta(minutes=minutes))))


def send_code(c, u):
    code = f'{secrets.randbelow(1_000_000):06d}'
    new_code(c, u['id'], 'signin', code, CODE_MINUTES)
    c.commit()
    body = (f'<p>Your sign-in code is</p><p style="font-size:28px;font-weight:700;letter-spacing:4px">{code}</p>'
            f'<p>It works for {CODE_MINUTES} minutes. If you didn\'t just try to sign in, change your password and tell an Admin.</p>')
    ok, msg = mail.send(c, [u['email']], f'Sign-in code: {code}', mail.wrap('Your sign-in code', body), 'sign-in code', u['username'])
    return ok


def mask(email):
    name, _, domain = str(email or '').partition('@')
    return (name[:2] + '•••@' + domain) if domain else '•••'


def register_signin_routes(app, conn):
    @app.before_request
    def must_change_password_first():
        """After an Admin reset, the person chooses their own password before anything else."""
        u = g.get('user')
        if (u is not None and request.endpoint not in ('change_password', 'logout', 'static', 'asset', 'healthz', None)
                and 'must_change_password' in u.keys() and u['must_change_password'] and not g.get('viewing_as')):
            if request.method == 'GET':
                flash('Choose your own password to continue (an Admin gave you a temporary one).')
                return redirect(url_for('change_password'))
            return redirect(url_for('change_password'))
        return None

    # ---------- two-step sign-in
    def start_two_step(c, u, nxt):
        """Called by auth.login after the right password. Returns a response, or None to sign in normally."""
        if not needs_two_step(u) or trusted(app, u):
            return None
        session.clear()
        if not u['email']:
            flash('This account signs in with a code sent by email, but it has no email address. '
                  'Ask a SuperAdmin to add one on the Users page.')
            return redirect(url_for('login'))
        session['two_step'] = {'uid': u['id'], 'next': nxt, 'sent': iso(now())}
        send_code(c, u)
        return redirect(url_for('signin_code'))

    app.config['CCM_START_TWO_STEP'] = start_two_step

    @app.route('/login/code', methods=['GET', 'POST'])
    def signin_code():
        pend = session.get('two_step')
        if not pend:
            return redirect(url_for('login'))
        c = conn()
        try:
            u = c.execute('SELECT * FROM users WHERE id=? AND active=1', (pend['uid'],)).fetchone()
            if u is None:
                session.clear(); return redirect(url_for('login'))
            if request.method == 'POST':
                if request.form.get('resend'):
                    if (now() - datetime.fromisoformat(pend['sent'])).total_seconds() < RESEND_SECONDS:
                        flash(f'Wait {RESEND_SECONDS} seconds before asking for another code.')
                    else:
                        send_code(c, u)
                        pend['sent'] = iso(now()); session['two_step'] = pend
                        flash('A new code is on its way.')
                    return redirect(url_for('signin_code'))
                typed = ''.join(ch for ch in (request.form.get('code') or '') if ch.isdigit())
                row = c.execute("""SELECT * FROM signin_codes WHERE user_id=? AND purpose='signin' AND used_at IS NULL
                                   ORDER BY id DESC LIMIT 1""", (u['id'],)).fetchone()
                if row is None or row['expires_at'] < iso(now()) or row['attempts'] >= CODE_TRIES:
                    flash('That code has expired. Send a new one.')
                    return redirect(url_for('signin_code'))
                c.execute('UPDATE signin_codes SET attempts=attempts+1 WHERE id=?', (row['id'],))
                if not hmac.compare_digest(row['code_hash'], digest(typed)):
                    c.commit()
                    left = CODE_TRIES - row['attempts'] - 1
                    flash('That code isn’t right.' + (f' {left} tries left.' if left else ' Send a new code.'))
                    return redirect(url_for('signin_code'))
                c.execute('UPDATE signin_codes SET used_at=? WHERE id=?', (iso(now()), row['id']))
                c.execute('UPDATE users SET last_login_at=? WHERE id=?', (iso(now()), u['id']))
                c.commit()
                nxt = pend.get('next') or '/'
                session.clear()
                session.permanent = True
                session['user_id'] = u['id']
                resp = redirect(nxt if nxt.startswith('/') and not nxt.startswith('//') else '/')
                if request.form.get('trust') == 'yes':
                    resp.set_cookie(TRUST_COOKIE, trust_value(app, u), max_age=TRUST_DAYS * 86400, httponly=True, samesite='Lax',
                                    secure=app.config.get('SESSION_COOKIE_SECURE', False))
                return resp
        finally:
            c.close()
        return simple_page('Sign in', """
<div class="panel"><h1>Enter your sign-in code</h1>
<p class="muted">We emailed a 6-digit code to {{ to }}. It works for {{ mins }} minutes.</p>
<form method="post"><label for="code">Code</label><input id="code" name="code" inputmode="numeric" autocomplete="one-time-code" maxlength="12" required autofocus>
<label style="display:flex;gap:8px;align-items:center;font-weight:400"><input type="checkbox" name="trust" value="yes" style="width:auto;margin:0"> Don't ask again on this browser for {{ days }} days</label>
<button>Sign in</button></form>
<form method="post" style="margin-top:10px"><input type="hidden" name="resend" value="1"><button class="secondary">Send a new code</button></form></div>
<p class="muted"><a href="/login">Start again</a></p>""", to=mask(u['email']), mins=CODE_MINUTES, days=TRUST_DAYS)

    # ---------- reset by email
    @app.route('/password/forgot', methods=['GET', 'POST'])
    def password_forgot():
        if request.method == 'POST':
            who = ' '.join((request.form.get('who') or '').split())[:120]
            if who:
                c = conn()
                try:
                    u = c.execute("""SELECT * FROM users WHERE active=1 AND COALESCE(email,'')<>''
                                     AND (username=? OR LOWER(email)=LOWER(?)) ORDER BY id LIMIT 1""", (who, who)).fetchone()
                    if u is not None and mail.configured():
                        recent = c.execute("SELECT COUNT(*) FROM signin_codes WHERE user_id=? AND purpose='reset' AND created_at>?",
                                           (u['id'], iso(now() - timedelta(hours=1)))).fetchone()[0]
                        if recent < RESETS_PER_HOUR:
                            token = secrets.token_urlsafe(32)
                            new_code(c, u['id'], 'reset', token, RESET_MINUTES)
                            c.commit()
                            link = request.host_url.rstrip('/') + url_for('password_reset', token=token)
                            body = (f'<p>Someone asked to reset the password for <b>{escape(u["username"])}</b>.</p>'
                                    f'<p>The link works once, for {RESET_MINUTES} minutes. If it wasn\'t you, ignore this email.</p>')
                            mail.send(c, [u['email']], 'Reset your password', mail.wrap('Reset your password', body, link, 'Choose a new password'),
                                      'password reset', u['username'])
                finally:
                    c.close()
            flash('If that account has an email address, a reset link is on its way. It works for 30 minutes.')
            return redirect(url_for('login'))
        return simple_page('Sign in', """
<div class="panel"><h1>Forgot your password?</h1>
<p class="muted">Enter your username or work email. If the account has an email address, we'll send a link to choose a new password.</p>
<form method="post"><label for="who">Username or email</label><input id="who" name="who" required autofocus autocomplete="username">
<button>Send reset link</button></form></div>
<p class="muted">{% if not on %}Email isn't set up on this site yet, so ask an Admin to reset it. {% endif %}<a href="/login">Back to sign in</a></p>""",
                           on=mail.configured())

    @app.route('/password/reset/<token>', methods=['GET', 'POST'])
    def password_reset(token):
        c = conn()
        try:
            row = c.execute("SELECT * FROM signin_codes WHERE purpose='reset' AND code_hash=? AND used_at IS NULL AND expires_at>?",
                            (digest(token), iso(now()))).fetchone()
            u = c.execute('SELECT * FROM users WHERE id=? AND active=1', (row['user_id'],)).fetchone() if row else None
            if u is None:
                flash('That reset link has expired or was already used. Ask for a new one.')
                return redirect(url_for('password_forgot'))
            if request.method == 'POST':
                new, again = request.form.get('new') or '', request.form.get('confirm') or ''
                problem = 'The two passwords don’t match.' if new != again else validate_password(new)
                if problem:
                    flash(problem)
                    return redirect(url_for('password_reset', token=token))
                c.execute('UPDATE users SET password_hash=?, must_change_password=0 WHERE id=?', (generate_password_hash(new), u['id']))
                c.execute('UPDATE signin_codes SET used_at=? WHERE id=?', (iso(now()), row['id']))
                c.execute('DELETE FROM login_attempts WHERE username=?', (u['username'],))
                c.commit()
                session.clear()
                flash('Password changed. Sign in with your new password.')
                return redirect(url_for('login'))
        finally:
            c.close()
        return simple_page('Sign in', """
<div class="panel"><h1>Choose a new password</h1><p class="muted">For {{ name }}.</p>
<form method="post"><label>New password (at least {{ n }} characters)</label><input type="password" name="new" autocomplete="new-password" required minlength="{{ n }}" autofocus>
<label>Confirm new password</label><input type="password" name="confirm" autocomplete="new-password" required minlength="{{ n }}">
<button>Change password</button></form></div>""", name=u['username'], n=MIN_PASSWORD_LENGTH)

    # ---------- reset by an Admin (Users page)
    @app.route('/users/<int:uid>/reset', methods=['GET', 'POST'])
    def admin_reset(uid):
        c = conn()
        try:
            u = c.execute('SELECT * FROM users WHERE id=?', (uid,)).fetchone()
            if u is None:
                flash('User not found.'); return redirect('/users')
            if u['id'] == g.user['id']:
                flash('Use Change password for your own account.'); return redirect('/users')
            if set(roles_of(u)) & ADMIN_ROLES and not can('admins_manage'):
                flash('Only a SuperAdmin can reset an Admin or SuperAdmin password.'); return redirect('/users')
            key = f'reset_phrase_{uid}'
            if request.method == 'POST':
                want = session.get(key, '')
                typed = ' '.join((request.form.get('phrase') or '').lower().split())
                if not want or typed != want:
                    flash('The phrase doesn’t match. Type the words shown, with spaces.')
                    return redirect(url_for('admin_reset', uid=uid))
                session.pop(key, None)
                temp = temp_password()
                c.execute('UPDATE users SET password_hash=?, must_change_password=1 WHERE id=?', (generate_password_hash(temp), uid))
                c.execute('DELETE FROM login_attempts WHERE username=?', (u['username'],))
                c.execute("UPDATE signin_codes SET used_at=? WHERE user_id=? AND used_at IS NULL", (iso(now()), uid))
                c.commit()
                return simple_page('Users', """
<p><a href="/users">← Users</a></p><div class="panel"><h1>Temporary password for {{ name }}</h1>
<p>Give this to {{ name }}. It's shown only this once. They'll choose their own password when they next sign in.</p>
<p style="font-size:22px;font-weight:700;font-family:ui-monospace,monospace;background:#f3f6f8;padding:12px 14px;border-radius:8px"><span data-copy>{{ temp }}</span></p>
<p class="muted">Any sign-in attempts lock-out on the account was cleared.</p></div>""", name=u['username'], temp=temp)
            phrase = ' '.join(words(3))
            session[key] = phrase
        finally:
            c.close()
        return simple_page('Users', """
<p><a href="/users">← Users</a></p><div class="panel"><h1>Reset {{ name }}'s password</h1>
<p>The app will make a temporary password (random words) and show it once; {{ name }} chooses their own at the next sign-in.
Their current password stops working.</p>
<p>To confirm, type: <b style="font-size:18px;user-select:none">{{ phrase }}</b></p>
<form method="post" autocomplete="off"><input name="phrase" required autofocus autocomplete="off" spellcheck="false" placeholder="{{ phrase|length * '·' }}">
<button class="danger">Reset password</button></form></div>""", name=u['username'], phrase=phrase)
