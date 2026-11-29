"""Eval reports on customer repair tickets (v1.23).

Each repair ticket can have one evaluation report, on its own "Eval report" tab (/repairs/<id>/report):
    auto-filled from the ticket   customer, received date, manufacturer, model, serial, part number (and the
                                  ticket number, RMA, warranty)
    written by the tech           technician, report date, Recommendation, Reported problem (starts from the
                                  ticket's intake notes), Findings (rich text)
    photos                        two groups: customer-supplied images (shown with the reported problem) and
                                  testing photos (after the findings); up to 4 each, shrunk in the browser before
                                  upload, each with an optional caption
The printable version (/repairs/<id>/report/print) has the company logo at the top and as a faint watermark
behind everything, the technician in the header, and on every printed page a footer with the ticket and
technician (bottom left) and "Page n of N" (bottom right). Staff print it or pick "Save as PDF".
    under the six facts           "Attention:" the customer's primary contact, and earlier repair tickets on the same
                                  serial (warranty returns are obvious)
    quote (optional)              Sales/Admin can print it with an Estimate box (quoted price, QuickBooks estimate #)
                                  by ticking "Include quote"; techs never see prices
    Draft / Final / Sent          a report is a Draft (DRAFT shows on the print) until Sales or an Admin marks it
                                  Final; then "Sent to customer" records who sent it and when. Final reports are
                                  locked except for Admins, who can reopen them. Each step goes in the work log.

Who: Technicians and Admins write it (permission repair_eval); everyone who can open the ticket can read and
print it. Photos are stored in the database (so the free plan wipes them with everything else, and backups
include them).
"""
import sqlite3
from datetime import date
from pathlib import Path

from flask import abort, flash, g, redirect, render_template_string, request, url_for, Response

from auth import add_user_block, can
from formatting import clean_note, has_text, today_pacific
import repairs as R

MAX_PHOTOS = 4                           # per group
PHOTO_KINDS = {'customer': 'Customer-supplied images', 'testing': 'Photos of testing'}
MAX_PHOTO_BYTES = 3 * 1024 * 1024        # after the browser shrinks it, a photo is usually 200-600 KB
IMAGE_TYPES = {b'\xff\xd8\xff': 'image/jpeg', b'\x89PNG': 'image/png', b'RIFF': 'image/webp'}

REPORT_SCHEMA = """
CREATE TABLE IF NOT EXISTS repair_reports (
    id INTEGER PRIMARY KEY,
    repair_id INTEGER NOT NULL UNIQUE REFERENCES customer_repairs(id),
    technician TEXT,                -- username of the tech who did the evaluation
    report_date TEXT,               -- plain date (YYYY-MM-DD)
    findings TEXT,                  -- rich text
    recommendation TEXT,            -- rich text
    reported_problem TEXT,          -- rich text; starts from the ticket's intake notes
    status TEXT NOT NULL DEFAULT 'Draft',   -- Draft / Final / Sent
    final_by TEXT, final_at TEXT, sent_by TEXT, sent_at TEXT,
    created_at TEXT NOT NULL, created_by TEXT,
    updated_at TEXT NOT NULL, updated_by TEXT
);
CREATE TABLE IF NOT EXISTS repair_report_photos (
    id INTEGER PRIMARY KEY,
    report_id INTEGER NOT NULL REFERENCES repair_reports(id),
    kind TEXT NOT NULL DEFAULT 'testing',   -- 'customer' (customer-supplied) or 'testing'
    mime TEXT NOT NULL,
    data BLOB NOT NULL,
    caption TEXT,
    created_at TEXT NOT NULL, created_by TEXT
);
CREATE INDEX IF NOT EXISTS idx_report_photos ON repair_report_photos(report_id);
"""


def ensure_report_schema(c):
    c.executescript(REPORT_SCHEMA)
    have = {r[1] for r in c.execute('PRAGMA table_info(repair_reports)')}
    for name, typ in (('reported_problem', 'TEXT'), ('status', "TEXT NOT NULL DEFAULT 'Draft'"), ('final_by', 'TEXT'),
                      ('final_at', 'TEXT'), ('sent_by', 'TEXT'), ('sent_at', 'TEXT')):
        if name not in have:
            c.execute(f'ALTER TABLE repair_reports ADD COLUMN {name} {typ}')
    if 'kind' not in {r[1] for r in c.execute('PRAGMA table_info(repair_report_photos)')}:
        c.execute("ALTER TABLE repair_report_photos ADD COLUMN kind TEXT NOT NULL DEFAULT 'testing'")


def image_type(data):
    for magic, mime in IMAGE_TYPES.items():
        if data.startswith(magic) and (mime != 'image/webp' or data[8:12] == b'WEBP'):
            return mime
    return None


def report_summary(c, rid):
    """What the ticket page shows about the report: a short label for the tab and a hint."""
    rep = c.execute('SELECT * FROM repair_reports WHERE repair_id=?', (rid,)).fetchone()
    if not rep:
        return {'exists': False, 'label': 'not started', 'hint': 'No eval report yet.'}
    n = c.execute('SELECT COUNT(*) FROM repair_report_photos WHERE report_id=?', (rep['id'],)).fetchone()[0]
    status = rep['status'] or 'Draft'
    return {'exists': True, 'status': status, 'label': status.lower() + (f' · {n} photo{"" if n == 1 else "s"}' if n else ''),
            'hint': f"{status} · saved {rep['updated_at'][:10]}" + (f', {n} photo' + ('' if n == 1 else 's') if n else '') + '.'}


# Tickets whose eval report still needs writing: being evaluated (or just evaluated) and no report beyond a Draft.
NEEDS_REPORT_SQL = """r.stage IN ('In Evaluation', 'Eval Complete') AND NOT EXISTS
    (SELECT 1 FROM repair_reports rr WHERE rr.repair_id=r.id AND rr.status IN ('Final', 'Sent'))"""


def locked(rep):
    """A Final or Sent report can only be changed by an Admin (who can also reopen it)."""
    from auth import ADMIN_ROLES, roles_of
    return bool(rep) and (rep['status'] or 'Draft') != 'Draft' and not (roles_of(g.user) & ADMIN_ROLES)


def register_report_routes(app, conn, base_dir):
    edit_template = add_user_block((Path(base_dir) / 'report.html').read_text(encoding='utf-8'))

    def load(c, rid):
        r = c.execute('SELECT r.*, cl.client_code, cl.account_owner FROM customer_repairs r '
                      'LEFT JOIN clients cl ON cl.id=r.client_id WHERE r.id=?', (rid,)).fetchone()
        if r is None:
            abort(404)
        rep = c.execute('SELECT * FROM repair_reports WHERE repair_id=?', (rid,)).fetchone()
        photos = c.execute('SELECT id, kind, caption, mime FROM repair_report_photos WHERE report_id=? ORDER BY id',
                           (rep['id'],)).fetchall() if rep else []
        names = {u['username']: (u['full_name'] or u['username']) for u in c.execute('SELECT username, full_name FROM users')}
        return r, rep, photos, names

    def extras(c, r):
        """The customer's primary contact and earlier repair tickets on the same serial (for the report's top)."""
        contact = c.execute('SELECT name, title FROM client_contacts WHERE client_id=? AND active=1 ORDER BY is_primary DESC, id LIMIT 1',
                            (r['client_id'],)).fetchone() if r['client_id'] else None
        key = ''.join((r['serial'] or '').split()).upper()
        prior = c.execute("""SELECT id, inventory_code, rma, stage, resolution, completed_at, received_date FROM customer_repairs
                             WHERE id<>? AND ?<>'' AND REPLACE(UPPER(TRIM(COALESCE(serial,''))),' ','')=?
                             ORDER BY received_date DESC LIMIT 5""", (r['id'], key, key)).fetchall()
        return contact, prior

    def page(mode, rid):
        c = conn()
        try:
            r, rep, photos, names = load(c, rid)
            techs = R.tech_list(c)
            contact, prior = extras(c, r)
        finally:
            c.close()
        t = R.ticket_view(r, names)
        # A new report starts from the ticket: its assigned tech and the short eval summary as the findings.
        tech = (rep['technician'] if rep else None) or r['assigned_to'] or (g.user['username'] if 'Technician' in (g.user['roles'] or '') else '')
        findings = rep['findings'] if rep else (r['eval_findings'] or '')
        problem = (rep['reported_problem'] if rep and rep['reported_problem'] is not None else None) or r['notes'] or ''
        groups = {k: [p for p in photos if p['kind'] == k] for k in PHOTO_KINDS}
        tech_name = names.get(tech, tech or '')
        # The printed footer is a CSS string (@page margin box), so quotes, backslashes and angle brackets are dropped.
        footer = f"CC Medical · Evaluation report {r['inventory_code'] or r['rma']} · Technician: {tech_name or '—'}"
        footer_css = ''.join(ch for ch in footer if ch not in '"\\<>')
        return render_template_string(edit_template, mode=mode, r=t, rep=rep, photos=photos, groups=groups, kinds=PHOTO_KINDS,
                                      problem=problem, names=names, techs=techs, contact=contact, prior=prior,
                                      status=(rep['status'] if rep else None) or 'Draft', locked=locked(rep),
                                      can_edit=can('repair_eval') and not locked(rep), can_release=can('repair_price'),
                                      include_quote=mode == 'print' and request.args.get('quote') == '1' and can('view_cost'),
                                      tech=tech, tech_name=tech_name, footer_css=footer_css, findings=findings,
                                      report_date=(rep['report_date'] if rep else None) or today_pacific().isoformat(),
                                      max_photos=MAX_PHOTOS, today=today_pacific().isoformat())

    @app.get('/repairs/<int:rid>/report')
    def repair_report(rid):
        return page('edit', rid)

    @app.get('/repairs/<int:rid>/report/print')
    def repair_report_print(rid):
        return page('print', rid)

    @app.post('/repairs/<int:rid>/report')
    def repair_report_save(rid):
        back = redirect(url_for('repair_report', rid=rid))
        if not can('repair_eval'):
            flash('Technicians and Admins write eval reports.'); return back
        f = request.form
        c0 = conn()
        try:
            if locked(c0.execute('SELECT * FROM repair_reports WHERE repair_id=?', (rid,)).fetchone()):
                flash('This report is final and locked. An Admin can reopen it.'); return back
        finally:
            c0.close()
        report_date = f.get('report_date', '').strip() or today_pacific().isoformat()
        try:
            date.fromisoformat(report_date)
        except ValueError:
            flash('Enter a valid report date.'); return back
        findings, recommendation = clean_note(f.get('findings')), clean_note(f.get('recommendation'))
        problem = clean_note(f.get('reported_problem'))
        c = conn()
        try:
            r, rep, photos, names = load(c, rid)
            tech = f.get('technician', '').strip()
            if tech and tech not in names:
                flash('Pick the technician from the list.'); return back
            remove = {int(x) for x in f.getlist('remove_photo') if x.isdigit()}
            keep = [p for p in photos if p['id'] not in remove]
            new_photos = []                     # (kind, mime, data, caption)
            for kind, label in PHOTO_KINDS.items():
                uploads = [u for u in request.files.getlist('photos_' + kind) if u and u.filename]
                if len([p for p in keep if p['kind'] == kind]) + len(uploads) > MAX_PHOTOS:
                    flash(f'{label}: up to {MAX_PHOTOS} photos. Remove one first, or add fewer.'); return back
                captions = f.getlist('new_caption_' + kind)
                for i, u in enumerate(uploads):
                    data = u.read(MAX_PHOTO_BYTES + 1)
                    if len(data) > MAX_PHOTO_BYTES:
                        flash(f'{u.filename} is too large (3 MB at most).'); return back
                    mime = image_type(data)
                    if not mime:
                        flash(f'{u.filename} is not a JPEG, PNG or WebP photo.'); return back
                    new_photos.append((kind, mime, data, (captions[i].strip()[:200] if i < len(captions) else '') or None))
            now = R.now_iso(); me = g.user['username']
            c.execute('BEGIN IMMEDIATE')
            if rep:
                c.execute("""UPDATE repair_reports SET technician=?, report_date=?, findings=?, recommendation=?,
                             reported_problem=?, updated_at=?, updated_by=? WHERE id=?""",
                          (tech or None, report_date, findings, recommendation, problem, now, me, rep['id']))
                report_id = rep['id']
            else:
                report_id = c.execute("""INSERT INTO repair_reports(repair_id, technician, report_date, findings, recommendation,
                                         reported_problem, created_at, created_by, updated_at, updated_by)
                                         VALUES (?,?,?,?,?,?,?,?,?,?)""",
                                      (rid, tech or None, report_date, findings, recommendation, problem, now, me, now, me)).lastrowid
            for p in keep:
                cap = f.get(f'caption_{p["id"]}')
                if cap is not None:
                    c.execute('UPDATE repair_report_photos SET caption=? WHERE id=?', (cap.strip()[:200] or None, p['id']))
            if remove:
                c.execute('DELETE FROM repair_report_photos WHERE report_id=? AND id IN (%s)' % ','.join('?' * len(remove)),
                          [report_id, *remove])
            for kind, mime, data, cap in new_photos:
                c.execute('INSERT INTO repair_report_photos(report_id, kind, mime, data, caption, created_at, created_by) VALUES (?,?,?,?,?,?,?)',
                          (report_id, kind, mime, sqlite3.Binary(data), cap, now, me))
            bits = ['Eval report ' + ('updated' if rep else 'written')]
            if new_photos:
                bits.append(f'{len(new_photos)} photo{"s" if len(new_photos) != 1 else ""} added')
            if remove:
                bits.append(f'{len(remove)} removed')
            R.log(c, rid, 'edit', ', '.join(bits))
            c.commit()
        except sqlite3.Error as e:
            c.rollback(); flash('Report not saved: ' + str(e)); return back
        finally:
            c.close()
        flash('Eval report saved.' + (' Use Preview & print to make the PDF.' if has_text(findings) else ''))
        return back

    @app.post('/repairs/<int:rid>/report/status')
    def repair_report_status(rid):
        """Final (Sales/Admin), Sent to customer (Sales/Admin), Reopen as Draft (Admin)."""
        back = redirect(url_for('repair_report', rid=rid))
        action = request.form.get('action', '')
        from auth import ADMIN_ROLES, roles_of
        c = conn()
        try:
            rep = c.execute('SELECT * FROM repair_reports WHERE repair_id=?', (rid,)).fetchone()
            if not rep:
                flash('Write and save the report first.'); return back
            status, now, me = rep['status'] or 'Draft', R.now_iso(), g.user['username']
            if action == 'final' and can('repair_price') and status == 'Draft':
                c.execute("UPDATE repair_reports SET status='Final', final_by=?, final_at=? WHERE id=?", (me, now, rep['id']))
                R.log(c, rid, 'edit', 'Eval report marked final'); msg = 'Report marked final. It is locked now; an Admin can reopen it.'
            elif action == 'sent' and can('repair_price') and status in ('Draft', 'Final'):
                c.execute("UPDATE repair_reports SET status='Sent', final_by=COALESCE(final_by, ?), final_at=COALESCE(final_at, ?), sent_by=?, sent_at=? WHERE id=?",
                          (me, now, me, now, rep['id']))
                R.log(c, rid, 'edit', 'Eval report sent to the customer'); msg = 'Recorded as sent to the customer.'
            elif action == 'reopen' and roles_of(g.user) & ADMIN_ROLES and status != 'Draft':
                c.execute("UPDATE repair_reports SET status='Draft' WHERE id=?", (rep['id'],))
                R.log(c, rid, 'edit', 'Eval report reopened as a draft'); msg = 'Report reopened as a draft.'
            else:
                flash("Your role can't do that, or the report is already past that step."); return back
            c.commit()
        finally:
            c.close()
        flash(msg)
        return back

    @app.get('/repairs/report-photo/<int:pid>')
    def repair_report_photo(pid):
        c = conn()
        try:
            p = c.execute('SELECT mime, data FROM repair_report_photos WHERE id=?', (pid,)).fetchone()
        finally:
            c.close()
        if not p:
            abort(404)
        resp = Response(bytes(p['data']), mimetype=p['mime'])
        resp.headers['Cache-Control'] = 'private, max-age=3600'
        return resp
