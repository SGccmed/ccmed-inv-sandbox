"""What staff see when something goes wrong (v1.24).

- A crash (a bug, or data the code didn't expect) never shows a bare "Internal Server Error". The person is sent
  to /error: "Something went wrong", a short reference code (ERR-…) and links back. The full details go to the
  server log (Render → Logs) and to the error_log table, listed for Admins at /admin/errors.
- "Not found", "not allowed" and the short plain-text refusals some routes return ("Repair ticket not found",
  "Sold records cannot be transferred") are shown as a normal page with the sidebar, not bare text.
- If drawing the friendly page fails too (for example the database itself is broken), a plain page is shown, so
  there's never a crash on top of a crash.
"""
import secrets
import sys
import traceback
from datetime import datetime, timezone

from flask import g, redirect, request
from markupsafe import escape
from werkzeug.exceptions import HTTPException

ERROR_SCHEMA = """CREATE TABLE IF NOT EXISTS error_log (
    id INTEGER PRIMARY KEY, ref TEXT NOT NULL, at TEXT NOT NULL, method TEXT, path TEXT, username TEXT,
    error TEXT, details TEXT)"""

# Shown when even the normal page can't be drawn.
PLAIN = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>CC Medical | {title}</title></head>
<body style="font:15px/1.5 system-ui,Segoe UI,Arial;background:#f3f6fa;color:#182b3c;margin:0">
<div style="max-width:560px;margin:10vh auto;padding:0 16px">
<div style="background:#fff;border:1px solid #dfe7ef;border-radius:12px;padding:24px">
<h1 style="font-size:21px;margin:0 0 12px">{title}</h1><p>{text}</p><p><a href="/">Back to home</a></p></div></div></body></html>"""

ERROR_PAGE = """<div class="panel">
  <h1>Something went wrong</h1>
  <p>That page ran into a problem and couldn't finish. If you were saving something, open the record again and
    check whether it saved before trying again.</p>
  {% if ref %}
    <p>Reference: <b data-copy>{{ ref }}</b><br>
      <span class="muted">Send this code along with what you clicked, so the problem can be found.</span></p>
  {% endif %}
  <p class="inline">
    <a href="javascript:history.back()">← Go back</a>
    <span class="muted">·</span>
    <a href="/">Home</a>
    {% if can('errors_view') %}<span class="muted">·</span> <a href="/admin/errors">Error log</a>{% endif %}
  </p>
</div>"""

MESSAGE_PAGE = """<div class="panel">
  <h1>{{ heading }}</h1>
  <p>{{ text }}</p>
  <p class="inline"><a href="javascript:history.back()">← Go back</a> <span class="muted">·</span> <a href="/">Home</a></p>
</div>"""

LOG_PAGE = """<p><a href="/products/admin">Back to admin</a></p>
<div class="panel">
  <h1>Error log</h1>
  <p class="muted">The last 200 crashes, newest first. On the free plan this list is wiped with the database; Render's
    Logs keep the same entries (search for the reference).</p>
  <div style="overflow-x:auto">
    <table>
      <tr><th>Reference</th><th>When</th><th>Who</th><th>Page</th><th>Error</th></tr>
      {% for e in rows %}
        <tr>
          <td><b data-copy>{{ e.ref }}</b></td>
          <td class="muted">{{ e.at|daytime }}</td>
          <td>{{ e.username or '—' }}</td>
          <td>{{ e.method }} {{ e.path }}</td>
          <td><details><summary>{{ e.error }}</summary><pre style="white-space:pre-wrap;font-size:12px">{{ e.details }}</pre></details></td>
        </tr>
      {% else %}
        <tr><td colspan="5" class="muted">No errors recorded.</td></tr>
      {% endfor %}
    </table>
  </div>
</div>"""

FRIENDLY = {400: ("Something in that request isn't right", "The form or link had something the app couldn't use."),
            404: ("Not found", "That page or record doesn't exist. It may have been removed, or the link is wrong."),
            405: ("That doesn't work here", "This page can't be opened that way. Go back and use the page's buttons."),
            413: ("That file is too big", "Files up to 100 MB can be uploaded.")}


def ensure_error_schema(c):
    c.executescript(ERROR_SCHEMA)


def new_ref():
    return datetime.now(timezone.utc).strftime('ERR-%m%d-%H%M-') + secrets.token_hex(2).upper()


def register_error_handlers(app, conn):
    from auth import simple_page

    def page(title, body, status, **ctx):
        """The normal page with the sidebar; a plain one if that fails too."""
        try:
            return simple_page(title, body, width=640, **ctx), status
        except Exception:
            text = ctx.get('text') or ('Reference: ' + ctx['ref'] if ctx.get('ref') else 'Something went wrong.')
            return PLAIN.format(title=escape(title), text=escape(text)), status

    def record(e):
        ref = new_ref()
        details = ''.join(traceback.format_exception(type(e), e, e.__traceback__))
        user = ''
        try:
            user = g.user['username'] if g.get('user') else ''
        except Exception:
            pass
        print(f'[error] {ref} {request.method} {request.full_path} user={user}\n{details}', file=sys.stderr, flush=True)
        try:
            c = conn()
            try:
                ensure_error_schema(c)
                c.execute('INSERT INTO error_log(ref, at, method, path, username, error, details) VALUES (?,?,?,?,?,?,?)',
                          (ref, datetime.now(timezone.utc).isoformat(timespec='seconds'), request.method,
                           request.full_path.rstrip('?')[:500], user, f'{type(e).__name__}: {e}'[:300], details[-8000:]))
                c.execute('DELETE FROM error_log WHERE id NOT IN (SELECT id FROM error_log ORDER BY id DESC LIMIT 500)')
                c.commit()
            finally:
                c.close()
        except Exception:
            pass        # the log is a convenience; the server log above always has it
        return ref

    @app.errorhandler(Exception)
    def crashed(e):
        if isinstance(e, HTTPException):
            if e.code is None or e.code < 400:
                return e                # redirects (e.g. a missing trailing slash) aren't errors
            if e.code in (401, 403):    # auth.py has its own pages for these
                return app.handle_http_exception(e)
            heading, text = FRIENDLY.get(e.code, ('Something went wrong', e.description or ''))
            return page(heading, MESSAGE_PAGE, e.code, heading=heading, text=text)
        if isinstance(e, OverflowError) and 'SQLite INTEGER' in str(e):
            # A record number far too big for the database (a typed or edited link): nothing can have that number.
            heading, text = FRIENDLY[404]
            return page(heading, MESSAGE_PAGE, 404, heading=heading, text=text)
        ref = record(e)
        if request.path == '/error':
            return page('Something went wrong', ERROR_PAGE, 500, ref=ref)
        # Send them to /error, so refreshing the page doesn't repeat what crashed (for example a form post).
        return redirect('/error?ref=' + ref)

    @app.get('/error')
    def error_page():
        ref = request.args.get('ref', '')
        ref = ref if ref.startswith('ERR-') and len(ref) <= 24 and ref.replace('-', '').isalnum() else ''
        return page('Something went wrong', ERROR_PAGE, 200, ref=ref)   # the crash itself was already answered

    @app.get('/admin/errors')
    def error_log_page():
        c = conn()
        try:
            ensure_error_schema(c)
            rows = c.execute('SELECT * FROM error_log ORDER BY id DESC LIMIT 200').fetchall()
        finally:
            c.close()
        return simple_page('Error log', LOG_PAGE, width=1100, rows=rows)

    @app.after_request
    def plain_text_errors(resp):
        # Routes that answer with a short bare message ("Repair ticket not found", 404) get the normal page instead.
        if resp.status_code >= 400 and resp.mimetype == 'text/html' and not resp.direct_passthrough and not request.path.startswith('/api/'):
            body = resp.get_data(as_text=True)
            if len(body) < 300 and '<' not in body:
                heading = FRIENDLY.get(resp.status_code, ('Something went wrong', ''))[0]
                new, status = page(heading, MESSAGE_PAGE, resp.status_code, heading=heading,
                                   text=body.strip() or FRIENDLY.get(resp.status_code, ('', 'Something went wrong.'))[1])
                resp.set_data(new)
        return resp
