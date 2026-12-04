"""Repair reports on customer repair tickets (v1.23; merged with the office's Probe Repair Quotation in v1.25).

Each repair ticket can have one report, on its own "Eval report" tab (/repairs/<id>/report). v1.25 lays it out like
the office's Excel "Probe Repair Quotation" so it's familiar:
    customer block        company, address, contact, email (customer record), repair number (RMA), P.O. #, date
    part information      part number, description (catalog product), serial, manufacturer (ticket)
    reported problem      starts from the ticket's intake notes; customer-supplied photos (up to 4)
    inspection            report type "checklist": Pass / Fail / findings per line (Physical condition, Membrane/Lens,
                          Cable/Strain Relief, Connector, Airscan, + up to 4 extra rows); or type "findings": one
                          write-up box. Testing photos (up to 4) either way
    service options       one free-text box (was "Recommendation"); estimated ship date
    quote (Sales/Admin)   Include the quote, quote amount (= the ticket's quoted price), total cost (our cost, never
                          printed), terms (from the customer), QuickBooks estimate #
    approval              "Your signature below authorizes CC Medical…", "Please sign and email to:" the emails picked
                          on the form (Use my email = the account's email, plus any typed, separated by ;)
The printable version (/repairs/<id>/report/print) is titled "<Probe|System|Part> Repair Quotation" when the quote is
included, "… Repair Evaluation" otherwise; logo + watermark (drawn over the purple bars), DRAFT while a draft. Since v1.26
the page has no margin, so the browser prints no header/footer (title, date, web address, page x of y); a repeating
frame gives each page its top and bottom space. The report form follows the same order as the print.
Draft / Final / Sent as in v1.23 (Sales/Admin finalize and send; final reports are locked except for Admins).

Who writes it: Technicians and Admins (repair_eval), and since v1.25 Sales too while it's a Draft (a quick quote is
often written by the rep). Quote fields: repair_price (Sales, Admin). + New repair quote (sidebar, v1.25) creates the
ticket and its report from one form (permission quick_quote).
"""
import sqlite3
from datetime import date
from pathlib import Path

import json
import os

from flask import abort, flash, g, redirect, render_template_string, request, url_for, Response

from auth import add_user_block, can, clean_email
from formatting import clean_note, has_text, today_pacific
import repairs as R
import choices

# v1.25: the inspection checklist from the office's repair quote sheet; up to 4 extra rows can be added.
CHECKLIST_ITEMS = ['Physical condition', 'Membrane/Lens', 'Cable/Strain Relief', 'Connector', 'Airscan']
MAX_EXTRA_ROWS = 4
REPORT_TYPES = {'checklist': 'Inspection checklist', 'findings': 'Findings write-up'}
MAX_EMAILS = 6
CATEGORY_TITLES = {'PRB': 'Probe', 'SYS': 'System', 'PTS': 'Part', 'OTH': 'Equipment'}
# Printed at the bottom of the quote; set CCM_COMPANY_LINE in Render to change it.
COMPANY_LINE = os.environ.get('CCM_COMPANY_LINE') or 'CC Medical · 216 Ave. Fabricante, Ste 108, San Clemente, CA 92673 · (951) 264-8577'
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
    have = {r[1] for r in c.execute('PRAGMA table_info(repair_reports)')}
    for name, typ in (('report_type', "TEXT NOT NULL DEFAULT 'findings'"), ('checklist', 'TEXT'), ('po_number', 'TEXT'),
                      ('ship_date', 'TEXT'), ('send_to', 'TEXT'), ('terms', 'TEXT'), ('include_quote', 'INTEGER NOT NULL DEFAULT 0'),
                      ('total_cost', 'REAL')):      # v1.25 (older reports stay "findings" reports)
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


def can_write(rep):
    """Technicians and Admins write reports; Sales too (v1.25), which in practice means drafts, since final ones are locked."""
    return (can('repair_eval') or can('repair_price')) and not locked(rep)


def checklist_rows(rep):
    """The saved checklist, or the standard rows (blank) for a new one. Each row: item, result ('pass'/'fail'/''), note."""
    rows = []
    try:
        rows = json.loads(rep['checklist']) if rep and rep['checklist'] else []
    except (ValueError, TypeError):
        rows = []
    rows = [r for r in rows if isinstance(r, dict)]
    by_item = {r.get('item'): r for r in rows}
    std = [dict(item=i, result=(by_item.get(i) or {}).get('result', ''), note=(by_item.get(i) or {}).get('note', ''), extra=False)
           for i in CHECKLIST_ITEMS]
    extra = [dict(item=r.get('item', ''), result=r.get('result', ''), note=r.get('note', ''), extra=True)
             for r in rows if r.get('item') not in CHECKLIST_ITEMS][:MAX_EXTRA_ROWS]
    return std + extra


def split_emails(text):
    """'a@x.com; b@y.com' -> ['a@x.com', 'b@y.com'] (commas or spaces work too). Raises ValueError on a bad one."""
    out = []
    for part in str(text or '').replace(',', ';').replace(' ', ';').split(';'):
        e = clean_email(part)
        if e and e not in out:
            out.append(e)
    if len(out) > MAX_EMAILS:
        raise ValueError(f'Up to {MAX_EMAILS} email addresses.')
    return out


def ticket_costs(c, rid):
    """Our cost so far: parts + additional costs on the ticket's updates (labor hours have no rate yet)."""
    row = c.execute('SELECT COALESCE(SUM(parts_cost),0)+COALESCE(SUM(other_cost),0) FROM repair_log WHERE repair_id=?', (rid,)).fetchone()
    return round(row[0] or 0, 2)


def read_form(f, rep, quote_rights):
    """The report fields from a posted form (the Eval report tab or + New repair quote). Returns (values, problem)."""
    v = {}
    v['report_type'] = f.get('report_type') if f.get('report_type') in REPORT_TYPES else \
        ((rep['report_type'] if rep and rep['report_type'] in REPORT_TYPES else None) or 'checklist')
    v['report_date'] = f.get('report_date', '').strip() or today_pacific().isoformat()
    v['ship_date'] = f.get('ship_date', '').strip() or None
    for key, label in (('report_date', 'report date'), ('ship_date', 'estimated ship date')):
        if v[key]:
            try:
                date.fromisoformat(v[key])
            except ValueError:
                return v, f'Enter a valid {label}.'
    v['po_number'] = f.get('po_number', '').strip()[:60] or None
    v['findings'] = clean_note(f.get('findings'))
    v['recommendation'] = clean_note(f.get('recommendation'))        # printed as "Service options"
    v['reported_problem'] = clean_note(f.get('reported_problem'))
    rows = []
    for i, item in enumerate(CHECKLIST_ITEMS):
        res = f.get(f'ck_result_{i}', '')
        rows.append({'item': item, 'result': res if res in ('pass', 'fail') else '', 'note': f.get(f'ck_note_{i}', '').strip()[:300]})
    for j in range(MAX_EXTRA_ROWS):
        item = f.get(f'ck_item_x{j}', '').strip()[:80]
        res = f.get(f'ck_result_x{j}', '')
        note = f.get(f'ck_note_x{j}', '').strip()[:300]
        if item or note or res in ('pass', 'fail'):
            rows.append({'item': item or 'Other', 'result': res if res in ('pass', 'fail') else '', 'note': note})
    v['checklist'] = json.dumps(rows)
    try:
        emails = split_emails(f.get('send_to_other', ''))
        mine = (g.user['email'] or '') if 'email' in g.user.keys() else ''
        if f.get('send_to_me') and mine:
            emails = [mine] + [e for e in emails if e != mine]
    except ValueError as e:
        return v, str(e)
    v['send_to'] = '; '.join(emails) or None
    if quote_rights:
        v['include_quote'] = 1 if f.get('include_quote') else 0
        v['terms'] = f.get('terms', '').strip()[:60] or None
        try:
            v['quoted_price'] = R.amount(f.get('quoted_price'), 'Quote amount')
            v['total_cost'] = R.amount(f.get('total_cost'), 'Total cost')
        except ValueError as e:
            return v, str(e)
        v['estimate_number'] = f.get('estimate_number', '').strip()[:60]
    return v, None


REPORT_COLUMNS = ('report_type', 'report_date', 'ship_date', 'po_number', 'findings', 'recommendation', 'reported_problem',
                  'checklist', 'send_to')
QUOTE_COLUMNS = ('include_quote', 'terms', 'total_cost')


def write_report(c, rid, rep, r, v, tech, quote_rights):
    """Insert or update the report row (and the ticket's quoted price / estimate # for Sales and Admins). Returns its id."""
    now, me = R.now_iso(), g.user['username']
    cols = list(REPORT_COLUMNS) + (list(QUOTE_COLUMNS) if quote_rights else [])
    vals = [v[k] for k in cols]
    if rep:
        c.execute('UPDATE repair_reports SET ' + ', '.join(f'{k}=?' for k in cols) + ', technician=?, updated_at=?, updated_by=? WHERE id=?',
                  [*vals, tech or None, now, me, rep['id']])
        report_id = rep['id']
    else:
        report_id = c.execute('INSERT INTO repair_reports(repair_id, ' + ', '.join(cols) + ', technician, created_at, created_by, updated_at, updated_by) '
                              'VALUES (' + ','.join('?' * (len(cols) + 6)) + ')', [rid, *vals, tech or None, now, me, now, me]).lastrowid
    if quote_rights:
        changed = {}
        if v['quoted_price'] != r['quoted_price']:
            changed['quoted_price'] = v['quoted_price']
        if (v['estimate_number'] or None) != (r['estimate_number'] or None):
            changed['estimate_number'] = v['estimate_number']
        if changed:
            c.execute('UPDATE customer_repairs SET ' + ', '.join(f'{k}=?' for k in changed) + ', updated_at=? WHERE id=?',
                      [*changed.values(), now, rid])
            R.log(c, rid, 'edit', R.describe_changes(r, changed) + ' (on the report)')
    return report_id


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
        """The customer's record and primary contact, the catalog product, and earlier repair tickets on the same serial."""
        client = c.execute('SELECT * FROM clients WHERE id=?', (r['client_id'],)).fetchone() if r['client_id'] else None
        contact = c.execute('SELECT name, title, email, phone FROM client_contacts WHERE client_id=? AND active=1 ORDER BY is_primary DESC, id LIMIT 1',
                            (r['client_id'],)).fetchone() if r['client_id'] else None
        import product_database as P
        pid = P.product_matcher(c)(r['manufacturer'], r['model']) if (r['model'] or '').strip() else None
        product = c.execute('SELECT display_name, category FROM products WHERE id=?', (pid,)).fetchone() if pid else None
        key = ''.join((r['serial'] or '').split()).upper()
        prior = c.execute("""SELECT id, inventory_code, rma, stage, resolution, completed_at, received_date FROM customer_repairs
                             WHERE id<>? AND ?<>'' AND REPLACE(UPPER(TRIM(COALESCE(serial,''))),' ','')=?
                             ORDER BY received_date DESC LIMIT 5""", (r['id'], key, key)).fetchall()
        return client, contact, product, prior

    def page(mode, rid):
        c = conn()
        try:
            r, rep, photos, names = load(c, rid)
            techs = R.tech_list(c)
            client, contact, product, prior = extras(c, r)
            costs_so_far = ticket_costs(c, rid)
        finally:
            c.close()
        t = R.ticket_view(r, names)
        # A new report starts from the ticket: its assigned tech and the short eval summary as the findings.
        tech = (rep['technician'] if rep else None) or r['assigned_to'] or (g.user['username'] if 'Technician' in (g.user['roles'] or '') else '')
        findings = rep['findings'] if rep else (r['eval_findings'] or '')
        problem = (rep['reported_problem'] if rep and rep['reported_problem'] is not None else None) or r['notes'] or ''
        groups = {k: [p for p in photos if p['kind'] == k] for k in PHOTO_KINDS}
        tech_name = names.get(tech, tech or '')
        include_quote = can('view_cost') and ((rep and rep['include_quote']) or request.args.get('quote') == '1')
        if mode == 'print' and request.args.get('quote') == '0':
            include_quote = False
        kind = CATEGORY_TITLES.get(product['category'], '') if product else ''
        title = (kind + ' ' if kind else '') + ('Repair Quotation' if include_quote else 'Repair Evaluation')
        # The printed footer is a CSS string (@page margin box), so quotes, backslashes and angle brackets are dropped.
        footer = f"CC Medical · {title} {r['inventory_code'] or r['rma']} · Technician: {tech_name or '—'}"
        footer_css = ''.join(ch for ch in footer if ch not in '"\\<>')
        rtype = (rep['report_type'] if rep and rep['report_type'] in REPORT_TYPES else None) or ('findings' if rep else 'checklist')
        terms = (rep['terms'] if rep and rep['terms'] else None) or (client['payment_terms'] if client else None) or ''
        mine = g.user['email'] or ''
        sent = [e.strip() for e in ((rep['send_to'] if rep else '') or '').split(';') if e.strip()]
        return render_template_string(edit_template, mode=mode, r=t, rep=rep, photos=photos, groups=groups, kinds=PHOTO_KINDS,
                                      problem=problem, names=names, techs=techs, contact=contact, prior=prior, client=client,
                                      product=product, title=title, company_line=COMPANY_LINE,
                                      status=(rep['status'] if rep else None) or 'Draft', locked=locked(rep),
                                      can_edit=can_write(rep), can_release=can('repair_price'), quote_rights=can('repair_price'),
                                      include_quote=include_quote, report_types=REPORT_TYPES, rtype=rtype,
                                      checklist=checklist_rows(rep), max_extra=MAX_EXTRA_ROWS, terms=terms,
                                      payment_terms=__import__('clients').PAYMENT_TERMS, my_email=mine,
                                      send_me=bool(mine) and (mine in sent or not rep), send_other='; '.join(e for e in sent if e != mine),
                                      send_to=sent, costs_so_far=costs_so_far,
                                      tech=tech, tech_name=tech_name, footer_css=footer_css, findings=findings,
                                      report_date=(rep['report_date'] if rep else None) or today_pacific().isoformat(),
                                      max_photos=MAX_PHOTOS, today=today_pacific().isoformat(), fv={})

    @app.get('/repairs/<int:rid>/report')
    def repair_report(rid):
        return page('edit', rid)

    @app.get('/repairs/<int:rid>/report/print')
    def repair_report_print(rid):
        return page('print', rid)

    @app.post('/repairs/<int:rid>/report')
    def repair_report_save(rid):
        back = redirect(url_for('repair_report', rid=rid))
        if not (can('repair_eval') or can('repair_price')):
            flash('Technicians, Sales and Admins write repair reports.'); return back
        f = request.form
        c0 = conn()
        try:
            rep0 = c0.execute('SELECT * FROM repair_reports WHERE repair_id=?', (rid,)).fetchone()
            if locked(rep0):
                flash('This report is final and locked. An Admin can reopen it.'); return back
        finally:
            c0.close()
        quote_rights = can('repair_price') and 'quoted_price' in f      # only when the Quote box was on the form
        v, problem_msg = read_form(f, rep0, quote_rights)
        if problem_msg:
            flash(problem_msg); return back
        findings = v['findings']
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
            report_id = write_report(c, rid, rep, r, v, tech, quote_rights)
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
            bits = ['Repair report ' + ('updated' if rep else 'written')]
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
        flash('Report saved. Use Preview & print to make the PDF.')
        return back

    # ----- v1.25: + New repair quote (sidebar): a ticket and its report from one form -----
    def quick_page(fv, status=200):
        c = conn()
        try:
            techs = R.tech_list(c)
        finally:
            c.close()
        mine = g.user['email'] or ''
        blank = dict(id=0, inventory_code='', rma='', customer=fv.get('customer', ''), manufacturer=fv.get('manufacturer', ''),
                     model=fv.get('model', ''), serial=fv.get('serial', ''), part_number=fv.get('part_number', ''),
                     received_date=fv.get('received_date') or today_pacific().isoformat(), warranty=0, quoted_price=None,
                     estimate_number=fv.get('estimate_number', ''), stage='')
        rows = checklist_rows({'checklist': fv.get('_checklist')} if fv.get('_checklist') else None)
        return render_template_string(edit_template, mode='quick', r=blank, rep=None, fv=fv, techs=techs, kinds=PHOTO_KINDS,
                                      report_types=REPORT_TYPES, rtype=fv.get('report_type') or 'checklist', checklist=rows,
                                      max_extra=MAX_EXTRA_ROWS, quote_rights=can('repair_price'),
                                      payment_terms=__import__('clients').PAYMENT_TERMS, my_email=mine,
                                      send_me=bool(mine) and (fv.get('send_to_me') or not fv), send_other=fv.get('send_to_other', ''),
                                      tech=fv.get('technician') or (g.user['username'] if 'Technician' in (g.user['roles'] or '') else ''),
                                      problem=fv.get('reported_problem', ''), findings=fv.get('findings', ''),
                                      report_date=fv.get('report_date') or today_pacific().isoformat(), terms=fv.get('terms', ''),
                                      today=today_pacific().isoformat(), groups={}, photos=[], max_photos=MAX_PHOTOS, costs_so_far=0,
                                      names={}, status_code=status), status

    @app.route('/repairs/quote/new', methods=['GET', 'POST'])
    def repair_quote_new():
        if request.method == 'GET':
            return quick_page({})
        f = request.form
        fv = f.to_dict()
        quote_rights = can('repair_price')
        v, msg = read_form(f, None, quote_rights)
        fv['_checklist'] = v.get('checklist')
        if msg:
            flash(msg); return quick_page(fv, 400)
        c = conn()
        try:
            from clients import resolve_client
            client = resolve_client(c, f.get('customer', ''))
            if client is None:
                flash('Pick the customer from the list, or add them under Customers first.'); return quick_page(fv, 400)
            mfr, problem = choices.check_manufacturer(f.get('manufacturer', ''))
            if problem:
                flash(problem); return quick_page(fv, 400)
            if not f.get('model', '').strip():
                flash('Enter the model.'); return quick_page(fv, 400)
            received = f.get('received_date', '').strip() or today_pacific().isoformat()
            try:
                date.fromisoformat(received)
            except ValueError:
                flash('Enter a valid received date.'); return quick_page(fv, 400)
            names = {u['username'] for u in c.execute('SELECT username FROM users')}
            tech = f.get('technician', '').strip()
            if tech and tech not in names:
                flash('Pick the technician from the list.'); return quick_page(fv, 400)
            fields = {'manufacturer': mfr, 'model': f.get('model', '').strip()[:120], 'serial': f.get('serial', '').strip()[:80],
                      'part_number': f.get('part_number', '').strip()[:80], 'location': '',
                      'notes': v['reported_problem']}
            c.execute('BEGIN IMMEDIATE')
            rid = R.create_ticket(c, client=client, rma=f.get('rma', ''), received=received, fields=fields,
                                  assigned_to=tech or None, note='Created with + New repair quote')
            r = c.execute('SELECT * FROM customer_repairs WHERE id=?', (rid,)).fetchone()
            R.move_ticket(c, r, 'Eval Complete', 'Evaluated on the quick repair quote')
            r = c.execute('SELECT * FROM customer_repairs WHERE id=?', (rid,)).fetchone()
            write_report(c, rid, None, r, v, tech, quote_rights)
            R.log(c, rid, 'edit', 'Repair report written')
            c.commit()
            code = r['inventory_code']
        except sqlite3.IntegrityError:
            c.rollback(); flash('That RMA number is already used. Leave it blank for the next one.'); return quick_page(fv, 400)
        finally:
            c.close()
        flash(f'Created {code} at Eval Complete with its report. Add photos here if you have them, then Preview & print.')
        return redirect(url_for('repair_report', rid=rid))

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
