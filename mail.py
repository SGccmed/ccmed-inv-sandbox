"""Email through Microsoft 365 (v1.29).

The app sends from one shared mailbox with Microsoft Graph (sendMail over HTTPS). Graph is used instead of
SMTP because Microsoft is retiring password SMTP for 365 and Render's free plan blocks outgoing SMTP.
Microsoft's side is set up once (see the "Email setup" guide): a shared mailbox, an Entra app registration with
no API permissions, and Exchange "RBAC for Applications" giving the app Application Mail.Send on that mailbox
only. The app's own settings are Render environment variables, never GitHub or the project:

  CCM_MAIL_TENANT_ID       Directory (tenant) ID
  CCM_MAIL_CLIENT_ID       Application (client) ID
  CCM_MAIL_CLIENT_SECRET   the client secret's Value (never shown anywhere in the app)
  CCM_MAIL_FROM            the shared mailbox address
  CCM_MAIL_SECRET_EXPIRES  optional, YYYY-MM-DD: the secret's expiry, so Admins are warned 30 days ahead
  CCM_MAIL_MODE            "staging" (default) or "live"

Staging (the default, used on the sandbox): every subject starts with [STAGING] and mail goes only to addresses
that belong to active staff accounts, so no demo customer can ever be emailed. The real site sets
CCM_MAIL_MODE=live.

Every send, failure and skip is written to mail_log and listed on Admin → Email (/admin/email), which also has
the settings check and "Send me a test email". Notification emails are sent in the background so a slow or
failed send never holds up or breaks the page that triggered it.
"""
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timezone

from flask import flash, g, redirect, request
from markupsafe import escape

MAIL_SCHEMA = """CREATE TABLE IF NOT EXISTS mail_log (
    id INTEGER PRIMARY KEY, at TEXT NOT NULL, kind TEXT, subject TEXT, recipients TEXT,
    status TEXT NOT NULL, detail TEXT, actor TEXT)"""

SETTINGS = (("CCM_MAIL_TENANT_ID", "Directory (tenant) ID"),
            ("CCM_MAIL_CLIENT_ID", "Application (client) ID"),
            ("CCM_MAIL_CLIENT_SECRET", "Client secret"),
            ("CCM_MAIL_FROM", "Send from (shared mailbox)"))

ASYNC = True            # tests switch this off so a send finishes before the page answers
_token = {"value": None, "until": 0.0, "key": None}
_lock = threading.Lock()


def ensure_mail_schema(c):
    c.executescript(MAIL_SCHEMA)


def setting(name):
    return (os.environ.get(name) or "").strip()


def configured():
    return all(setting(k) for k, _ in SETTINGS)


def mode():
    return "live" if setting("CCM_MAIL_MODE").lower() == "live" else "staging"


def secret_expiry():
    """(date, days left) from CCM_MAIL_SECRET_EXPIRES, or (None, None) when unset or unreadable."""
    raw = setting("CCM_MAIL_SECRET_EXPIRES")
    try:
        d = date.fromisoformat(raw)
    except ValueError:
        return None, None
    return d, (d - date.today()).days


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def log(c, kind, subject, recipients, status, detail="", actor=""):
    c.execute("INSERT INTO mail_log(at, kind, subject, recipients, status, detail, actor) VALUES (?,?,?,?,?,?,?)",
              (_now(), kind, (subject or "")[:200], ", ".join(recipients)[:1000], status, (detail or "")[:1000], actor or ""))
    c.execute("DELETE FROM mail_log WHERE id NOT IN (SELECT id FROM mail_log ORDER BY id DESC LIMIT 1000)")
    c.commit()


def staff_addresses(c):
    return {r[0].lower() for r in c.execute("SELECT email FROM users WHERE active=1 AND COALESCE(email,'')<>''")}


def staff_with_roles(c, roles):
    """Emails of active staff holding any of these roles (deduplicated, sorted)."""
    out = set()
    for r in c.execute("SELECT roles, email FROM users WHERE active=1 AND COALESCE(email,'')<>''"):
        if set((r[0] or "").split(",")) & set(roles):
            out.add(r[1].lower())
    return sorted(out)


# ---- Talking to Microsoft ----------------------------------------------------------------------------------

def _http(method, url, data=None, headers=None):
    """(status, body text). Replaced in tests, so nothing there ever reaches Microsoft."""
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


HINTS = (
    ("AADSTS7000215", "The client secret is wrong. Copy the secret's Value (not its Secret ID) into CCM_MAIL_CLIENT_SECRET."),
    ("AADSTS7000222", "The client secret has expired. Make a new one in Entra (Certificates & secrets) and update Render."),
    ("AADSTS700016", "The client ID isn't found in this tenant. Check CCM_MAIL_CLIENT_ID and CCM_MAIL_TENANT_ID."),
    ("AADSTS90002", "The tenant ID isn't right. Check CCM_MAIL_TENANT_ID (Directory (tenant) ID)."),
    ("ErrorAccessDenied", "Microsoft refused: the app has no send permission on this mailbox yet. The Exchange role "
                          "assignment can take 30–60 minutes; check it with Test-ServicePrincipalAuthorization."),
    ("Access is denied", "Microsoft refused: the app has no send permission on this mailbox yet. The Exchange role "
                         "assignment can take 30–60 minutes; check it with Test-ServicePrincipalAuthorization."),
    ("ResourceNotFound", "The send-from mailbox wasn't found. Check CCM_MAIL_FROM is the shared mailbox's address."),
    ("MailboxNotEnabledForRESTAPI", "The send-from address isn't a mailbox Graph can use. Check CCM_MAIL_FROM."),
    ("ErrorInvalidRecipients", "A recipient address was refused. Check the staff email addresses."),
)


def explain(text):
    """Microsoft's error, shortened, with a plain-language hint when it's a known one."""
    try:
        body = json.loads(text)
        err = body.get("error")
        if isinstance(err, dict):
            text = f"{err.get('code', '')}: {err.get('message', '')}"
        elif err:
            text = f"{err}: {body.get('error_description', '')}"
    except (ValueError, AttributeError):
        pass
    text = " ".join(str(text).split())[:400]
    for needle, hint in HINTS:
        if needle in text:
            return f"{hint} (Microsoft said: {text})"
    return text or "No answer from Microsoft."


def get_token():
    """An access token for Graph (cached until a minute before it expires). Raises RuntimeError with the reason."""
    key = (setting("CCM_MAIL_TENANT_ID"), setting("CCM_MAIL_CLIENT_ID"), setting("CCM_MAIL_CLIENT_SECRET"))
    with _lock:
        if _token["value"] and _token["key"] == key and time.time() < _token["until"]:
            return _token["value"]
    url = f"https://login.microsoftonline.com/{urllib.parse.quote(key[0])}/oauth2/v2.0/token"
    data = urllib.parse.urlencode({"grant_type": "client_credentials", "client_id": key[1], "client_secret": key[2],
                                   "scope": "https://graph.microsoft.com/.default"}).encode()
    try:
        status, text = _http("POST", url, data, {"Content-Type": "application/x-www-form-urlencoded"})
    except OSError as e:
        raise RuntimeError(f"Couldn't reach Microsoft's sign-in service: {e}")
    if status != 200:
        raise RuntimeError("Sign-in to Microsoft failed. " + explain(text))
    body = json.loads(text)
    with _lock:
        _token.update(value=body["access_token"], until=time.time() + int(body.get("expires_in", 3600)) - 60, key=key)
    return body["access_token"]


def _graph_send(to, subject, html):
    token = get_token()
    sender = setting("CCM_MAIL_FROM")
    payload = {"message": {"subject": subject, "body": {"contentType": "HTML", "content": html},
                           "toRecipients": [{"emailAddress": {"address": a}} for a in to]},
               "saveToSentItems": True}
    url = f"https://graph.microsoft.com/v1.0/users/{urllib.parse.quote(sender)}/sendMail"
    try:
        status, text = _http("POST", url, json.dumps(payload).encode(),
                             {"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    except OSError as e:
        raise RuntimeError(f"Couldn't reach Microsoft Graph: {e}")
    if status != 202:
        raise RuntimeError("Microsoft didn't accept the email. " + explain(text))


# ---- Sending -----------------------------------------------------------------------------------------------

def wrap(title, body_html, link=None, link_text="Open it in the app"):
    """The email layout: plain, light, works in Outlook."""
    button = (f'<p><a href="{escape(link)}" style="display:inline-block;background:#0b5394;color:#fff;'
              f'padding:9px 16px;border-radius:6px;text-decoration:none">{escape(link_text)}</a></p>') if link else ""
    staging = ('<p style="color:#8a5a00;font-size:12px">Sent from the staging (sandbox) site: demo data only.</p>'
               if mode() == "staging" else "")
    return (f'<div style="font:14px/1.5 Segoe UI,Arial,sans-serif;color:#182b3c;max-width:560px">'
            f'<h2 style="font-size:17px;margin:0 0 10px">{escape(title)}</h2>{body_html}{button}'
            f'<p style="color:#6b7c8c;font-size:12px;margin-top:22px">CC Medical Inventory · automatic email, '
            f'replies go to the inventory mailbox.</p>{staging}</div>')


def send(c, to, subject, html, kind="", actor=""):
    """Send one email now. Returns (ok, message). Never raises; every outcome goes in mail_log."""
    to = sorted({(a or "").strip().lower() for a in to if a and "@" in a})
    if not to:
        log(c, kind, subject, [], "skipped", "No one to send to (no matching staff with an email).", actor)
        return False, "No one to send to."
    if not configured():
        log(c, kind, subject, to, "skipped", "Email isn't set up (Render environment variables missing).", actor)
        return False, "Email isn't set up yet."
    if mode() == "staging":
        allowed = staff_addresses(c)
        dropped = [a for a in to if a not in allowed]
        to = [a for a in to if a in allowed]
        subject = "[STAGING] " + subject
        if not to:
            log(c, kind, subject, dropped, "blocked", "Staging: only staff accounts' addresses get email.", actor)
            return False, "Not sent: on the staging site email only goes to staff accounts' addresses."
    else:
        dropped = []
    try:
        _graph_send(to, subject, html)
    except Exception as e:     # any failure is logged; the caller's page carries on
        log(c, kind, subject, to, "failed", str(e), actor)
        return False, str(e)
    note = ("Staging: left out " + ", ".join(dropped)) if dropped else ""
    log(c, kind, subject, to, "sent", note, actor)
    return True, "Sent to " + ", ".join(to) + "."


def send_later(conn, to, subject, html, kind="", actor=""):
    """Send in the background (own database connection), so the page answers straight away."""
    def run():
        c = conn()
        try:
            send(c, to, subject, html, kind, actor)
        except Exception as e:
            print(f"[mail] {kind}: {e}", flush=True)
        finally:
            c.close()
    if ASYNC:
        threading.Thread(target=run, daemon=True).start()
    else:
        run()


# ---- Notifications -----------------------------------------------------------------------------------------

REQUEST_ROLES = ("Sales", "Admin", "SuperAdmin")


def stock_request_new(conn, rid, base_url, actor):
    """Request this item: email Sales and Admins (v1.29)."""
    c = conn()
    try:
        r = c.execute("""SELECT sr.*, p.display_name, p.manufacturer, u.full_name AS who
                         FROM stock_requests sr JOIN products p ON p.id=sr.product_id
                         LEFT JOIN users u ON u.username=sr.requested_by WHERE sr.id=?""", (rid,)).fetchone()
        if not r:
            return
        avail = c.execute("SELECT COUNT(*) FROM units WHERE product_id=? AND status='Active'", (r["product_id"],)).fetchone()[0]
        to = staff_with_roles(c, REQUEST_ROLES)
    finally:
        c.close()
    rows = [("Product", r["display_name"]), ("Quantity", str(r["quantity"])),
            ("Customer", r["customer_name"] or "—"), ("Requested by", r["who"] or r["requested_by"]),
            ("Available now", str(avail))]
    table = "".join(f'<tr><td style="color:#6b7c8c;padding:3px 14px 3px 0">{escape(k)}</td><td><b>{escape(v)}</b></td></tr>'
                    for k, v in rows)
    note = f'<p style="margin-top:10px"><b>Note:</b> {escape(r["note"])}</p>' if r["note"] else ""
    html = wrap("New stock request", f"<table>{table}</table>{note}",
                base_url.rstrip("/") + f"/products/{r['product_id']}", "Open the product")
    subject = f"Stock request: {r['quantity']} × {r['display_name']}" + (f" for {r['customer_name']}" if r["customer_name"] else "")
    send_later(conn, to, subject, html, "stock request", actor)


def stock_request_closed(conn, rid, base_url, actor):
    """A stock request was ticked off: tell the person who asked (unless they closed it themselves)."""
    c = conn()
    try:
        r = c.execute("""SELECT sr.*, p.display_name, u.email, u.active, cu.full_name AS closer
                         FROM stock_requests sr JOIN products p ON p.id=sr.product_id
                         LEFT JOIN users u ON u.username=sr.requested_by
                         LEFT JOIN users cu ON cu.username=sr.closed_by WHERE sr.id=?""", (rid,)).fetchone()
    finally:
        c.close()
    if not r or not r["email"] or not r["active"] or r["closed_by"] == r["requested_by"]:
        return
    body = (f"<p>Your request for <b>{escape(str(r['quantity']))} × {escape(r['display_name'])}</b>"
            + (f" for {escape(r['customer_name'])}" if r["customer_name"] else "")
            + f" was ticked off by <b>{escape(r['closer'] or r['closed_by'])}</b>.</p>")
    send_later(conn, [r["email"]], f"Stock request closed: {r['display_name']}",
               wrap("Stock request closed", body, base_url.rstrip("/") + f"/products/{r['product_id']}", "Open the product"),
               "stock request closed", actor)


# ---- Admin → Email ----------------------------------------------------------------------------------------

PAGE = """<p><a href="/products/admin">Back to admin</a></p>
<div class="panel">
  <h1>Email</h1>
  <p class="muted">The app sends from one Microsoft 365 shared mailbox. Settings are Render environment variables;
    the client secret is never shown here.</p>
  <div style="overflow-x:auto"><table>
    {% for name, label, is_set, shown in settings %}
      <tr><td>{{ label }}</td><td><code>{{ name }}</code></td>
        <td>{% if is_set %}<span style="color:#1e7b34">✓ set</span> <span class="muted">{{ shown }}</span>{% else %}<b style="color:#b3261e">missing</b>{% endif %}</td></tr>
    {% endfor %}
    <tr><td>Mode</td><td><code>CCM_MAIL_MODE</code></td><td>{% if mode == 'live' %}<b>Live</b>: email goes to any address{% else %}<b>Staging</b>: subjects start with [STAGING]; only staff accounts' addresses get email{% endif %}</td></tr>
    <tr><td>Secret expires</td><td><code>CCM_MAIL_SECRET_EXPIRES</code></td>
      <td>{% if expires %}{{ expires_text }}
        {% if days < 0 %}<b style="color:#b3261e">expired {{ -days }} days ago: email has stopped</b>
        {% elif days <= 30 %}<b style="color:#b3261e">in {{ days }} days: make a new secret now</b>
        {% else %}<span class="muted">in {{ days }} days</span>{% endif %}
      {% else %}<span class="muted">not set (add the date as YYYY-MM-DD to get a warning here 30 days ahead)</span>{% endif %}</td></tr>
  </table></div>
</div>

<div class="panel">
  <h1>Send a test email</h1>
  <p>Signs in to Microsoft and sends a short test from the shared mailbox. If it fails, Microsoft's own reason is shown.</p>
  <form method="post" action="/admin/email/test" class="inline">
    <input type="email" name="to" value="{{ g.user.email or '' }}" placeholder="your work email" maxlength="120" required style="max-width:320px;min-width:0">
    <button {% if not ready %}disabled title="Set the four values in Render first"{% endif %}>Send test email</button>
  </form>
  {% if not g.user.email %}<p class="muted">Tip: add your email under <a href="/account/email">Email</a> so it's filled in here and you get notifications.</p>{% endif %}
  {% if mode != 'live' %}<p class="muted">Staging: the address must belong to an active staff account.</p>{% endif %}
</div>

<div class="panel">
  <h1>Who gets notification emails</h1>
  <p><b>Request this item</b> (Product Database) emails active Sales, Admin and SuperAdmin accounts that have an email.
    When a request is ticked off, the person who asked gets an email (unless they closed it themselves).</p>
  <div style="overflow-x:auto"><table>
    <tr><th>Account</th><th>Roles</th><th>Email</th><th>Stock requests</th></tr>
    {% for u in staff %}
      <tr><td>{{ u.full_name or u.username }}</td><td class="muted">{{ (u.roles or '').replace(',', ', ') }}</td>
        <td>{{ u.email or '—' }}</td>
        <td>{% if u.email and u.gets %}✓{% elif u.gets %}<span style="color:#b3261e">no email</span>{% else %}<span class="muted">—</span>{% endif %}</td></tr>
    {% endfor %}
  </table></div>
  <p class="muted">Emails are set on the <a href="/users">Users</a> page, under Email in the account menu, or in the
    staff accounts file (5th part of each line), which also brings them back after the free plan's wipe.</p>
</div>

<div class="panel">
  <h1>Sending log</h1>
  <p class="muted">The last 100 emails, newest first. On the free plan this list is wiped with the database.</p>
  <div style="overflow-x:auto"><table>
    <tr><th>When</th><th>What</th><th>To</th><th>Result</th></tr>
    {% for m in log %}
      <tr><td class="muted">{{ m.at|daytime }}</td><td>{{ m.subject }}<br><span class="muted">{{ m.kind }}{% if m.actor %} · {{ m.actor }}{% endif %}</span></td>
        <td>{{ m.recipients or '—' }}</td>
        <td>{% if m.status == 'sent' %}<span style="color:#1e7b34">✓ Sent</span>{% elif m.status == 'failed' %}<b style="color:#b3261e">Failed</b>{% else %}<span style="color:#8a5a00">{{ m.status|capitalize }}</span>{% endif %}
          {% if m.detail %}<br><span class="muted" style="font-size:12px">{{ m.detail }}</span>{% endif %}</td></tr>
    {% else %}
      <tr><td colspan="4" class="muted">Nothing sent yet.</td></tr>
    {% endfor %}
  </table></div>
</div>"""


def _shown(name):
    v = setting(name)
    if not v or name == "CCM_MAIL_CLIENT_SECRET":
        return ""
    if name == "CCM_MAIL_FROM":
        return v
    return v[:8] + "…" if len(v) > 8 else v


def register_mail_routes(app, conn):
    from auth import clean_email, simple_page

    @app.get("/admin/email")
    def mail_admin():
        c = conn()
        try:
            ensure_mail_schema(c)
            rows = c.execute("SELECT * FROM mail_log ORDER BY id DESC LIMIT 100").fetchall()
            staff = [dict(u) | {"gets": bool(set((u["roles"] or "").split(",")) & set(REQUEST_ROLES))}
                     for u in c.execute("SELECT username, full_name, roles, email FROM users WHERE active=1 ORDER BY full_name, username")]
        finally:
            c.close()
        expires, days = secret_expiry()
        settings = [(k, label, bool(setting(k)), _shown(k)) for k, label in SETTINGS]
        expires_text = f"{expires:%b} {expires.day}, {expires.year}" if expires else ""
        return simple_page("Email", PAGE, width=1000, settings=settings, mode=mode(), expires=expires, days=days,
                           expires_text=expires_text,
                           ready=configured(), log=rows, staff=staff)

    @app.post("/admin/email/test")
    def mail_test():
        try:
            to = clean_email(request.form.get("to"))
        except ValueError as e:
            flash(str(e))
            return redirect("/admin/email")
        if not to:
            flash("Enter the address to send the test to.")
            return redirect("/admin/email")
        c = conn()
        try:
            ensure_mail_schema(c)
            html = wrap("Test email", f"<p>This test was sent by <b>{escape(g.user['full_name'] or g.user['username'])}</b> "
                        f"from Admin → Email. If you can read this, the app can send email.</p>",
                        request.host_url.rstrip("/") + "/admin/email", "Open Admin → Email")
            ok, message = send(c, [to], "Test email from CC Medical Inventory", html, "test", g.user["username"])
        finally:
            c.close()
        flash(("✓ Test email sent. " if ok else "⚠ Test email not sent. ") + message)
        return redirect("/admin/email")
