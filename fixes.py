"""Fixing mistakes (v1.32): edit a stock item after receiving, void / un-void records, permanent delete.

    Edit a stock item     /unit/<id>/edit (POST). A reason is always required; each changed field is logged in
                          record_changes and shows in the item's Product history (history.py).
                          Typed fields (serial, DOM, condition, notes): Admins, SuperAdmins and Shipping (stock_edit).
                          List fields (manufacturer from the locked list, model / catalog product): Admins and
                          SuperAdmins only (stock_edit_lists); Shipping sees them read-only.
    Void                  /void/<kind>/<id> (POST, record_void: Admin, SuperAdmin), kind = unit | core | repair | customer.
                          Reason required. The record keeps its data and still opens by link, with a red Voided
                          banner, but it drops out of lists, counts and search, and every change to it is refused
                          (a before_request check) until it's un-voided.
                              stock item -> status 'Voided'        core -> stage 'Voided' (a closed stage)
                              repair     -> stage 'Closed', resolution 'Voided'    customer -> status 'Voided'
                          What it was before is kept in void_prev and put back by Un-void (/unvoid/<kind>/<id>, reason).
                          Refused while it's in use: a customer with open repairs, open loans, open owed cores or
                          open stock requests; a stock item on an open loan or in repair; a core with work still open
                          on a stock item... (see in_use()).
    Delete                /delete/<kind>/<id> (POST, record_delete: SuperAdmin only). Only a voided record, after typing
                          its code; refused while other records point at it (references()). Its own rows (moves, log
                          lines, contacts...) go with it. A copy of the record is kept in delete_log.
    Voided records page   /admin/voided (record_void): everything voided (with Un-void) and the delete log.
"""
import json
from datetime import datetime, timezone

from flask import abort, flash, g, redirect, request, url_for
from markupsafe import Markup
from pathlib import Path

from auth import can, simple_page
import choices

KINDS = {
    'unit': {'table': 'units', 'label': 'stock item', 'url': '/unit/{id}', 'code': "COALESCE(inventory_code, 'Legacy #' || id)"},
    'core': {'table': 'core_items', 'label': 'core', 'url': '/cores/{id}', 'code': 'inventory_code'},
    'repair': {'table': 'customer_repairs', 'label': 'repair ticket', 'url': '/repairs/{id}', 'code': 'COALESCE(inventory_code, rma)'},
    'customer': {'table': 'clients', 'label': 'customer', 'url': '/clients/{id}', 'code': 'client_code'},
}
VOID_COLUMNS = [('voided_at', 'TEXT'), ('voided_by', 'TEXT'), ('void_reason', 'TEXT'), ('void_prev', 'TEXT')]
SCHEMA = """
CREATE TABLE IF NOT EXISTS record_changes (
 id INTEGER PRIMARY KEY, kind TEXT NOT NULL, record_id INTEGER NOT NULL, at TEXT NOT NULL, actor TEXT, action TEXT NOT NULL,
 field TEXT, old_value TEXT, new_value TEXT, reason TEXT);
CREATE INDEX IF NOT EXISTS idx_record_changes ON record_changes(kind, record_id);
CREATE TABLE IF NOT EXISTS delete_log (
 id INTEGER PRIMARY KEY, kind TEXT NOT NULL, record_id INTEGER, code TEXT, at TEXT NOT NULL, actor TEXT, reason TEXT, details TEXT);
"""
# Stock item fields: (column, label, needs stock_edit_lists)
UNIT_FIELDS = [('serial', 'Serial', False), ('dom', 'DOM', False), ('condition', 'Condition', False), ('notes', 'Notes', False),
               ('manufacturer', 'Manufacturer', True), ('product_raw', 'Model / product', True)]
# URL prefix of record pages -> kind, for the "voided records can't be changed" check
PREFIXES = [('/unit/', 'unit'), ('/transfer/', 'unit'), ('/cores/', 'core'), ('/repairs/', 'repair'), ('/clients/', 'customer')]
ALLOWED_ON_VOIDED = {'unvoid', 'delete_record'}


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def clean(x, n=500):
    return ' '.join(str(x or '').split())[:n]


def ensure_fix_schema(c):
    c.executescript(SCHEMA)
    for k in KINDS.values():
        have = {r[1] for r in c.execute(f"PRAGMA table_info({k['table']})")}
        for col, typ in VOID_COLUMNS:
            if col not in have:
                c.execute(f"ALTER TABLE {k['table']} ADD COLUMN {col} {typ}")


def log_change(c, kind, rid, action, field=None, old=None, new=None, reason=None, actor=None, when=None):
    c.execute('INSERT INTO record_changes(kind, record_id, at, actor, action, field, old_value, new_value, reason) VALUES (?,?,?,?,?,?,?,?,?)',
              (kind, rid, when or now_iso(), actor or (g.user['username'] if g.get('user') else 'system'), action, field,
               None if old is None else str(old), None if new is None else str(new), reason))


def record(c, kind, rid):
    return c.execute(f"SELECT *, {KINDS[kind]['code']} AS _code FROM {KINDS[kind]['table']} WHERE id=?", (rid,)).fetchone()


def is_voided(row):
    return bool(row is not None and 'voided_at' in row.keys() and row['voided_at'])


def in_use(c, kind, row):
    """Why this record can't be voided right now (empty = it can)."""
    rid, out = row['id'], []
    if kind == 'customer':
        for sql, what in [("SELECT COUNT(*) FROM customer_repairs WHERE client_id=? AND stage<>'Closed'", 'open repair tickets'),
                          ("SELECT COUNT(*) FROM loaners WHERE client_id=? AND status='Open'", 'open loans'),
                          ("SELECT COUNT(*) FROM owed_cores WHERE client_id=? AND status='Open'", 'open owed cores'),
                          ("SELECT COUNT(*) FROM stock_requests WHERE client_id=? AND status='Open'", 'open stock requests')]:
            n = c.execute(sql, (rid,)).fetchone()[0]
            if n:
                out.append(f'{n} {what}')
    elif kind == 'unit':
        if c.execute("SELECT COUNT(*) FROM loaners WHERE unit_id=? AND status='Open'", (rid,)).fetchone()[0]:
            out.append('an open loan')
        core = c.execute(f"SELECT inventory_code FROM core_items WHERE source_unit_id=? AND stage NOT IN ({closed_marks()})",
                         (rid,)).fetchone()
        if core:
            out.append(f"an open repair ({core[0]})")
    return out


def closed_marks():
    from cores import CLOSED_STAGES
    return ','.join(f"'{s}'" for s in CLOSED_STAGES)


def references(c, kind, row):
    """Other records that point at this one (a permanent delete is refused while there are any)."""
    rid, out = row['id'], []
    checks = {
        'unit': [("SELECT inventory_code FROM core_items WHERE source_unit_id=? OR converted_unit_id=?", 2, 'core'),
                 ("SELECT code FROM loaners WHERE unit_id=?", 1, 'loan')],
        'core': [("SELECT COALESCE(inventory_code, 'Legacy #' || id) FROM units WHERE id=(SELECT converted_unit_id FROM core_items WHERE id=?)", 1, 'stock item'),
                 ("SELECT code FROM owed_cores WHERE core_id=?", 1, 'owed core')],
        'repair': [("SELECT code FROM owed_cores WHERE repair_id=?", 1, 'owed core'),
                   ("SELECT 'report' FROM repair_reports WHERE repair_id=?", 1, 'eval report')],
        'customer': [("SELECT COALESCE(inventory_code, rma) FROM customer_repairs WHERE client_id=?", 1, 'repair ticket'),
                     ("SELECT code FROM loaners WHERE client_id=?", 1, 'loan'),
                     ("SELECT code FROM owed_cores WHERE client_id=?", 1, 'owed core'),
                     ("SELECT 'request #' || id FROM stock_requests WHERE client_id=?", 1, 'stock request')],
    }[kind]
    for sql, nargs, what in checks:
        try:
            for r in c.execute(sql, (rid,) * nargs).fetchall():
                if r[0]:
                    out.append(f'{what} {r[0]}')
        except Exception:      # a table an old database doesn't have yet
            pass
    return out


# Rows that belong only to the record and go with it on delete: (sql, args from the record)
OWN_ROWS = {
    'unit': ["DELETE FROM movements WHERE unit_id=?", "DELETE FROM repair_orders WHERE unit_id=?",
             "DELETE FROM cost_adjustments WHERE page='/unit/' || ?", "DELETE FROM user_pages WHERE url='/unit/' || ?"],
    'core': ["DELETE FROM core_transactions WHERE core_id=?", "DELETE FROM cost_adjustments WHERE page='/cores/' || ?",
             "DELETE FROM user_pages WHERE url='/cores/' || ?"],
    'repair': ["DELETE FROM repair_log WHERE repair_id=?", "DELETE FROM cost_adjustments WHERE page='/repairs/' || ?",
               "DELETE FROM user_pages WHERE url='/repairs/' || ?"],
    'customer': ["DELETE FROM client_contacts WHERE client_id=?", "DELETE FROM client_activity WHERE client_id=?",
                 "DELETE FROM user_pages WHERE url='/clients/' || ?"],
}


def changes_for(c, kind, rid):
    return c.execute('SELECT * FROM record_changes WHERE kind=? AND record_id=? ORDER BY at DESC, id DESC', (kind, rid)).fetchall()


def register_fix_routes(app, conn, base_dir):
    box_template = (Path(base_dir) / 'fixes.html').read_text(encoding='utf-8')

    def fix_box(kind, row):
        """The Voided banner / Fix a mistake box on a record page (dashboard.html, cores.html, repairs.html, clients.py)."""
        from flask import render_template_string
        if row is None or not (can('record_void') or (kind == 'unit' and can('stock_edit'))):
            return Markup(render_template_string(box_template, mode='banner', kind=kind, r=row, k=KINDS[kind])) if is_voided(row) else ''
        c = conn()
        try:
            rid = row['id']
            fresh = record(c, kind, rid)
            if fresh is None:
                return ''
            ctx = {'mode': 'box', 'kind': kind, 'r': fresh, 'k': KINDS[kind], 'voided': is_voided(fresh),
                   'changes': changes_for(c, kind, rid), 'busy': in_use(c, kind, fresh) if not is_voided(fresh) else [],
                   'refs': references(c, kind, fresh) if is_voided(fresh) else [], 'fields': UNIT_FIELDS,
                   'can_lists': can('stock_edit_lists')}
        finally:
            c.close()
        return Markup(render_template_string(box_template, **ctx))

    app.jinja_env.globals['fix_box'] = fix_box

    @app.before_request
    def voided_records_are_locked():
        """Any change (POST) to a voided record is refused, except un-void and delete."""
        if request.method != 'POST' or not request.view_args or request.endpoint in ALLOWED_ON_VOIDED:
            return None
        ids = [v for v in request.view_args.values() if isinstance(v, int)]
        if not ids:
            return None
        for prefix, kind in PREFIXES:
            if request.path.startswith(prefix):
                c = conn()
                try:
                    row = c.execute(f"SELECT voided_at FROM {KINDS[kind]['table']} WHERE id=?", (ids[0],)).fetchone()
                except Exception:
                    row = None
                finally:
                    c.close()
                if row is not None and row[0]:
                    flash(f"This {KINDS[kind]['label']} is voided, so it can't be changed. An Admin can un-void it first.")
                    return redirect(KINDS[kind]['url'].format(id=ids[0]))
        return None

    # ---------- edit a stock item
    @app.post('/unit/<int:uid>/edit')
    def unit_edit(uid):
        from product_database import link_units
        import review
        c = conn()
        u = c.execute('SELECT * FROM units WHERE id=?', (uid,)).fetchone()
        if u is None:
            c.close(); abort(404)
        back = redirect(url_for('unit', uid=uid) + '#fix')
        f = request.form
        reason = clean(f.get('reason'))
        lists = can('stock_edit_lists')
        new = {}
        for col, label, needs_lists in UNIT_FIELDS:
            if col not in f or (needs_lists and not lists):
                continue          # Shipping can't change list fields: whatever the form sent is ignored
            new[col] = clean(f.get(col), 2000 if col == 'notes' else 200)
        product_id = u['product_id'] if 'product_id' in u.keys() else None
        if lists and 'manufacturer' in new:
            if new['manufacturer'] != (u['manufacturer'] or ''):
                maker, problem = choices.check_manufacturer(new['manufacturer'], u['manufacturer'])
                if problem:
                    c.close(); flash(problem); return back
                new['manufacturer'] = maker or ''
        if lists and 'product_raw' in new:
            if not new['product_raw']:
                c.close(); flash('The model can’t be empty.'); return back
            if new['product_raw'] != (u['product_raw'] or ''):
                pid = f.get('product_id', type=int)
                p = c.execute('SELECT * FROM products WHERE id=? AND active=1', (pid,)).fetchone() if pid else None
                if p and new['product_raw'].lower() in {str(p['model'] or '').lower(), str(p['display_name'] or '').lower()}:
                    product_id = p['id']
                    if not new.get('manufacturer') and p['manufacturer']:
                        new['manufacturer'] = p['manufacturer']
                else:
                    product_id = None        # re-linked below if the text matches a catalog product
        changed = [(col, label, u[col], new[col]) for col, label, _ in UNIT_FIELDS if col in new and (u[col] or '') != (new[col] or '')]
        if not changed:
            c.close(); flash('No changes'); return back
        if not reason:
            c.close(); flash('Say why it’s being changed (the reason goes in the Product history).'); return back
        when = now_iso()
        c.execute('UPDATE units SET ' + ', '.join(f'{col}=?' for col, *_ in changed) + ', product_id=? WHERE id=?',
                  [new_v or None for *_, new_v in changed] + [product_id, uid])
        for col, label, old_v, new_v in changed:
            log_change(c, 'unit', uid, 'edit', label, old_v or '', new_v or '', reason, when=when)
        c.commit()
        if any(col in ('manufacturer', 'product_raw') for col, *_ in changed):
            link_units(c); c.commit()
        review.refresh(c); c.commit(); c.close()
        flash('Stock item updated: ' + ', '.join(label for _, label, *_ in changed))
        return back

    # ---------- void / un-void / delete
    def load(kind, rid):
        if kind not in KINDS:
            abort(404)
        c = conn()
        row = record(c, kind, rid)
        if row is None:
            c.close(); abort(404)
        return c, row

    @app.post('/void/<kind>/<int:rid>')
    def void_record(kind, rid):
        c, row = load(kind, rid)
        url = KINDS[kind]['url'].format(id=rid)
        reason = clean(request.form.get('reason'))
        if is_voided(row):
            c.close(); flash('It’s already voided.'); return redirect(url)
        if not reason:
            c.close(); flash('Say why it’s being voided.'); return redirect(url + '#fix')
        busy = in_use(c, kind, row)
        if busy:
            c.close(); flash(f"Can't void this {KINDS[kind]['label']} while it has " + ', '.join(busy) + '. Close or move those first.')
            return redirect(url + '#fix')
        when, actor = now_iso(), g.user['username']
        if kind == 'unit':
            prev = {'status': row['status']}
            c.execute("UPDATE units SET status='Voided' WHERE id=?", (rid,))
        elif kind == 'core':
            prev = {'stage': row['stage'], 'stage_started_at': row['stage_started_at'] if 'stage_started_at' in row.keys() else None}
            c.execute("UPDATE core_items SET stage='Voided' WHERE id=?", (rid,))
        elif kind == 'repair':
            prev = {'stage': row['stage'], 'resolution': row['resolution'], 'completed_at': row['completed_at']}
            c.execute("UPDATE customer_repairs SET stage='Closed', resolution='Voided', completed_at=COALESCE(completed_at, ?) WHERE id=?", (when, rid))
        else:
            prev = {'status': row['status']}
            c.execute("UPDATE clients SET status='Voided' WHERE id=?", (rid,))
        c.execute(f"UPDATE {KINDS[kind]['table']} SET voided_at=?, voided_by=?, void_reason=?, void_prev=? WHERE id=?",
                  (when, actor, reason, json.dumps(prev), rid))
        log_change(c, kind, rid, 'void', reason=reason, when=when)
        if kind == 'repair':
            c.execute("INSERT INTO repair_log(repair_id, at, actor, kind, old_stage, new_stage, text) VALUES (?,?,?,?,?,?,?)",
                      (rid, when, actor, 'edit', row['stage'], 'Closed', f'Voided. Reason: {reason}'))
        c.commit(); c.close()
        flash(f"{row['_code']} voided")
        return redirect(url)

    @app.post('/unvoid/<kind>/<int:rid>')
    def unvoid(kind, rid):
        c, row = load(kind, rid)
        url = KINDS[kind]['url'].format(id=rid)
        reason = clean(request.form.get('reason'))
        if not is_voided(row):
            c.close(); flash('It isn’t voided.'); return redirect(url)
        if not reason:
            c.close(); flash('Say why it’s being un-voided.'); return redirect(url + '#fix')
        prev = json.loads(row['void_prev'] or '{}')
        sets = {k: v for k, v in prev.items() if k in row.keys()}
        if not sets:
            sets = {'unit': {'status': 'Needs review'}, 'core': {'stage': 'On Hold'}, 'repair': {'stage': 'Received'}, 'customer': {'status': 'Active'}}[kind]
        c.execute(f"UPDATE {KINDS[kind]['table']} SET " + ', '.join(f'{k}=?' for k in sets) +
                  ", voided_at=NULL, voided_by=NULL, void_reason=NULL, void_prev=NULL WHERE id=?", [*sets.values(), rid])
        log_change(c, kind, rid, 'unvoid', reason=reason)
        if kind == 'repair':
            c.execute("INSERT INTO repair_log(repair_id, at, actor, kind, old_stage, new_stage, text) VALUES (?,?,?,?,?,?,?)",
                      (rid, now_iso(), g.user['username'], 'edit', 'Closed', sets.get('stage'), f'Un-voided. Reason: {reason}'))
        c.commit()
        if kind == 'unit':
            import review
            review.refresh(c); c.commit()
        c.close()
        flash(f"{row['_code']} un-voided")
        return redirect(url)

    @app.post('/delete/<kind>/<int:rid>')
    def delete_record(kind, rid):
        c, row = load(kind, rid)
        url = KINDS[kind]['url'].format(id=rid)
        typed = clean(request.form.get('confirm_code'), 80)
        if not is_voided(row):
            c.close(); flash('Only a voided record can be deleted. Void it first.'); return redirect(url + '#fix')
        if typed.replace(' ', '').upper() != str(row['_code'] or '').replace(' ', '').upper():
            c.close(); flash(f"Type the code {row['_code']} exactly to delete it."); return redirect(url + '#fix')
        refs = references(c, kind, row)
        if refs:
            c.close(); flash('Can’t delete: still linked to ' + ', '.join(refs[:6]) + ('…' if len(refs) > 6 else '') + '.')
            return redirect(url + '#fix')
        details = {k: row[k] for k in row.keys() if k != '_code' and not isinstance(row[k], (bytes, memoryview))}
        c.execute('INSERT INTO delete_log(kind, record_id, code, at, actor, reason, details) VALUES (?,?,?,?,?,?,?)',
                  (kind, rid, row['_code'], now_iso(), g.user['username'], row['void_reason'], json.dumps(details, default=str)))
        for sql in OWN_ROWS[kind]:
            try:
                c.execute(sql, (rid,))
            except Exception:
                pass
        c.execute('DELETE FROM record_changes WHERE kind=? AND record_id=?', (kind, rid))
        c.execute(f"DELETE FROM {KINDS[kind]['table']} WHERE id=?", (rid,))
        c.commit(); c.close()
        flash(f"{row['_code']} permanently deleted (a copy is in the delete log)")
        return redirect('/admin/voided')

    @app.get('/admin/voided')
    def voided_page():
        c = conn()
        groups = []
        for kind, k in KINDS.items():
            rows = c.execute(f"SELECT id, {k['code']} AS code, voided_at, voided_by, void_reason FROM {k['table']} "
                             "WHERE voided_at IS NOT NULL ORDER BY voided_at DESC").fetchall()
            groups.append((kind, k, rows))
        deleted = c.execute('SELECT * FROM delete_log ORDER BY at DESC LIMIT 200').fetchall()
        c.close()
        return simple_page('Voided records', box_template, width=1100, mode='admin', groups=groups, deleted=deleted)

