"""Loaners (v1.27): stock items lent to customers, with who, when and when they came back.

A loan record (LN-00001) ties a stock item (by serial) to a customer and a sales rep, with the estimate number the
loan goes with, the day it went out, an optional due date, the day it came back and notes. The old "Loaners to
Customers" sheet comes in through the import (importer.py); new loans are made here.

    /loaners                 the list: Open first (days out, overdue in red), Returned, Archived, All; search
    /loaners/<id>            one loan: details, its log, edit, Return
    POST /unit/<id>/loan-out a stock item's "Loan out" box (the item moves to the Loan location, status On loan)
    POST /loaners/<id>/return back from the customer (the item goes to the shelf picked, status Active)

Who: viewing needs restricted_stock (the same people who see the Loaners list: not Technicians); making,
editing and returning loans needs loaner_manage (SuperAdmin, Admin, Sales, Shipping).
Status: Open, Returned, or Archived (an open loan older than 6 months on the old sheet, closed by the import).
"""
from datetime import date, datetime, timezone
from pathlib import Path

from flask import abort, flash, g, redirect, request, url_for

from auth import can, simple_page
from clients import resolve_client, serial_key
import choices

SCHEMA = """
CREATE TABLE IF NOT EXISTS loaners (
 id INTEGER PRIMARY KEY, code TEXT UNIQUE, unit_id INTEGER, client_id INTEGER, customer TEXT, rep TEXT,
 estimate TEXT, model TEXT, serial TEXT, out_date TEXT, due_date TEXT, returned_date TEXT,
 status TEXT NOT NULL DEFAULT 'Open', notes TEXT, created_by TEXT, created_at TEXT NOT NULL, updated_at TEXT,
 import_key TEXT);
CREATE TABLE IF NOT EXISTS loaner_log (
 id INTEGER PRIMARY KEY, loaner_id INTEGER NOT NULL, at TEXT NOT NULL, actor TEXT, text TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_loaners_unit ON loaners(unit_id);
CREATE INDEX IF NOT EXISTS idx_loaners_client ON loaners(client_id);
CREATE INDEX IF NOT EXISTS idx_loaner_log ON loaner_log(loaner_id);
"""
STATUSES = ['Open', 'Returned', 'Archived']
SHOW = [('open', 'Open'), ('returned', 'Returned'), ('archived', 'Archived'), ('all', 'All')]


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def ensure_loaner_schema(c):
    c.executescript(SCHEMA)
    ensure_ticket_columns(c)   # v1.38


def clean(x, n=200):
    return ' '.join(str(x or '').split())[:n]


def plain_date(text):
    """A typed day (YYYY-MM-DD) or '' ; raises ValueError for anything else."""
    text = clean(text, 20)
    if not text:
        return ''
    return date.fromisoformat(text).isoformat()


def log(c, lid, text, actor=None, when=None):
    c.execute('INSERT INTO loaner_log(loaner_id, at, actor, text) VALUES (?,?,?,?)',
              (lid, when or now_iso(), actor if actor is not None else (g.user['username'] if g.get('user') else 'system'), text))


def create_loan(c, *, unit=None, client=None, customer='', rep='', estimate='', model='', serial='', out_date='',
                due_date='', returned_date='', status='Open', notes='', actor='system', import_key=None, when=None):
    """Insert a loan and give it the next LN-##### code. Returns its id."""
    when = when or now_iso()
    lid = c.execute("""INSERT INTO loaners(unit_id, client_id, customer, rep, estimate, model, serial, out_date, due_date,
                       returned_date, status, notes, created_by, created_at, updated_at, import_key)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (unit['id'] if unit else None, client['id'] if client else None,
                     client['name'] if client else (customer or None), rep or None, estimate or None,
                     model or (unit['product_raw'] if unit else None), serial or (unit['serial'] if unit else None),
                     out_date or None, due_date or None, returned_date or None, status, notes or None, actor, when, when,
                     import_key)).lastrowid
    c.execute('UPDATE loaners SET code=? WHERE id=?', (f'LN-{lid:05d}', lid))
    return lid


def days_out(loan):
    try:
        start = date.fromisoformat(str(loan['out_date'])[:10])
    except ValueError:
        return None
    end = date.today()
    if loan['returned_date']:
        try:
            end = date.fromisoformat(str(loan['returned_date'])[:10])
        except ValueError:
            pass
    return max(0, (end - start).days)


def overdue(loan):
    if loan['status'] != 'Open' or not loan['due_date']:
        return False
    try:
        return date.fromisoformat(str(loan['due_date'])[:10]) < date.today()
    except ValueError:
        return False


def view(loan):
    d = dict(loan)
    d['days'] = days_out(loan)
    d['overdue'] = overdue(loan)
    return d


def open_loan_for_unit(c, uid):
    return c.execute("SELECT * FROM loaners WHERE unit_id=? AND status='Open' ORDER BY id DESC LIMIT 1", (uid,)).fetchone()


def loans_for_unit(c, uid):
    return [view(r) for r in c.execute('SELECT * FROM loaners WHERE unit_id=? ORDER BY COALESCE(out_date, created_at) DESC, id DESC', (uid,))]


def loans_for_client(c, cid):
    return [view(r) for r in c.execute("""SELECT * FROM loaners WHERE client_id=?
                                          ORDER BY CASE status WHEN 'Open' THEN 0 ELSE 1 END, COALESCE(out_date, created_at) DESC""", (cid,))]


def staff_reps(c):
    """People a loan can belong to: active accounts with the Sales or Admin role."""
    rows = c.execute('SELECT username, full_name, roles FROM users WHERE active=1 ORDER BY COALESCE(full_name, username)').fetchall()
    return [{'username': r['username'], 'name': r['full_name'] or r['username']} for r in rows
            if {'Sales', 'Admin', 'SuperAdmin'} & set((r['roles'] or '').split(','))]


def rep_name(c, username):
    if not username:
        return ''
    r = c.execute('SELECT full_name FROM users WHERE username=?', (username,)).fetchone()
    return (r['full_name'] if r and r['full_name'] else username)


def register_loaner_routes(app, conn, base_dir):
    body = (Path(base_dir) / 'loaners.html').read_text(encoding='utf-8')

    def render(**ctx):
        return simple_page('Loaners', body, width=1200, **ctx)

    @app.get('/loaners')
    def loaners_list():
        show = request.args.get('show', 'open')
        if show not in dict(SHOW):
            show = 'open'
        q = clean(request.args.get('q'), 80)
        where, args = [], []
        if show != 'all':
            where.append('l.status=?'); args.append(dict(SHOW)[show])
        if q:
            like = f'%{q}%'
            where.append('(l.code LIKE ? OR l.customer LIKE ? OR l.serial LIKE ? OR l.model LIKE ? OR l.estimate LIKE ? OR l.rep LIKE ?)')
            args += [like] * 6
        c = conn()
        rows = c.execute(f"""SELECT l.*, u.full_name rep_full, x.inventory_code unit_code FROM loaners l
                             LEFT JOIN users u ON u.username=l.rep LEFT JOIN units x ON x.id=l.unit_id
                             {'WHERE ' + ' AND '.join(where) if where else ''}
                             ORDER BY CASE l.status WHEN 'Open' THEN 0 ELSE 1 END, COALESCE(l.out_date, l.created_at) ASC, l.id""",
                          args).fetchall()
        counts = {r[0]: r[1] for r in c.execute('SELECT status, COUNT(*) FROM loaners GROUP BY status')}
        c.close()
        loans = [view(r) for r in rows]
        return render(mode='list', loans=loans, show=show, shows=SHOW, q=q, counts=counts,
                      overdue_n=sum(1 for x in loans if x['overdue']))

    @app.get('/loaners/<int:lid>')
    def loaner_detail(lid):
        c = conn()
        loan = c.execute('SELECT * FROM loaners WHERE id=?', (lid,)).fetchone()
        if loan is None:
            c.close(); abort(404)
        unit = c.execute('SELECT * FROM units WHERE id=?', (loan['unit_id'],)).fetchone() if loan['unit_id'] else None
        client = c.execute('SELECT id, client_code, name FROM clients WHERE id=?', (loan['client_id'],)).fetchone() if loan['client_id'] else None
        entries = c.execute('SELECT * FROM loaner_log WHERE loaner_id=? ORDER BY at DESC, id DESC', (lid,)).fetchall()
        reps = staff_reps(c)
        rep_label = rep_name(c, loan['rep'])
        c.close()
        return render(mode='detail', loan=view(loan), unit=unit, client=client, entries=entries, reps=reps, rep_label=rep_label,
                      places=choices.PLACES, today=date.today().isoformat())

    @app.post('/loaners/<int:lid>/edit')
    def loaner_edit(lid):
        c = conn()
        loan = c.execute('SELECT * FROM loaners WHERE id=?', (lid,)).fetchone()
        if loan is None:
            c.close(); abort(404)
        back = redirect(url_for('loaner_detail', lid=lid))
        f = request.form
        try:
            new = {'rep': clean(f.get('rep'), 60), 'estimate': clean(f.get('estimate'), 60), 'due_date': plain_date(f.get('due_date')),
                   'out_date': plain_date(f.get('out_date')) or (loan['out_date'] or ''), 'notes': clean(f.get('notes'), 2000)}
        except ValueError:
            c.close(); flash('Enter dates as a day (YYYY-MM-DD).'); return back
        if new['rep'] and new['rep'] != (loan['rep'] or '') and not c.execute('SELECT 1 FROM users WHERE username=?', (new['rep'],)).fetchone():
            c.close(); flash('Pick the rep from the list.'); return back
        if 'customer' in f and clean(f.get('customer')):
            client = resolve_client(c, f.get('customer'))
            if client is None:
                c.close(); flash('Pick the customer from the list.'); return back
            new['client_id'], new['customer'] = client['id'], client['name']
        labels = {'rep': 'rep', 'estimate': 'estimate #', 'due_date': 'due date', 'out_date': 'out date', 'notes': 'notes', 'customer': 'customer'}
        changed = {k: v for k, v in new.items() if (loan[k] or '') != (v or '') and k != 'client_id'}
        if 'client_id' in new and new['client_id'] != loan['client_id']:
            changed['client_id'] = new['client_id']; changed['customer'] = new['customer']
        if changed:
            c.execute('UPDATE loaners SET ' + ', '.join(f'{k}=?' for k in changed) + ', updated_at=? WHERE id=?',
                      [v or None for v in changed.values()] + [now_iso(), lid])
            log(c, lid, 'Updated ' + '; '.join(f"{labels[k]}: {loan[k] or '—'} → {v or '—'}" if k != 'notes' else 'notes updated'
                                              for k, v in changed.items() if k != 'client_id'))
            c.commit()
        c.close()
        flash('Loan saved' if changed else 'No changes')
        return back

    @app.post('/loaners/<int:lid>/return')
    def loaner_return(lid):
        c = conn()
        loan = c.execute('SELECT * FROM loaners WHERE id=?', (lid,)).fetchone()
        if loan is None:
            c.close(); abort(404)
        back = redirect(url_for('loaner_detail', lid=lid))
        if loan['status'] != 'Open':
            c.close(); flash('This loan is already closed.'); return back
        try:
            returned = plain_date(request.form.get('returned_date')) or date.today().isoformat()
        except ValueError:
            c.close(); flash('Enter the return day as YYYY-MM-DD.'); return back
        shelf = choices.location(request.form.get('location'))
        unit = c.execute('SELECT * FROM units WHERE id=?', (loan['unit_id'],)).fetchone() if loan['unit_id'] else None
        if unit is not None and unit['status'] == 'On loan':
            if not shelf or shelf in choices.STATUS_LOCATIONS:
                c.close(); flash('Pick the shelf the item goes back to.'); return back
            c.execute('INSERT INTO movements(unit_id,old_location,new_location,note,actor) VALUES (?,?,?,?,?)',
                      (unit['id'], unit['physical_location'], shelf, f"Back from loan {loan['code']}", g.user['username']))
            c.execute("UPDATE units SET physical_location=?, status='Active' WHERE id=?", (shelf, unit['id']))
        note = clean(request.form.get('note'), 500)
        c.execute("UPDATE loaners SET status='Returned', returned_date=?, updated_at=? WHERE id=?", (returned, now_iso(), lid))
        log(c, lid, f'Returned {returned}' + (f', back on {shelf}' if unit is not None and shelf else '') + (f'. {note}' if note else ''))
        c.commit(); c.close()
        flash('Loan returned' + (f' · item back on {shelf}' if unit is not None and shelf else ''))
        return back

    @app.post('/unit/<int:uid>/loan-out')
    def unit_loan_out(uid):
        c = conn()
        unit = c.execute('SELECT * FROM units WHERE id=?', (uid,)).fetchone()
        if unit is None:
            c.close(); abort(404)
        back = redirect(url_for('unit', uid=uid))
        if unit['status'] != 'Active':
            c.close(); flash('Only an item in stock (Active) can be loaned out.'); return back
        if open_loan_for_unit(c, uid):
            c.close(); flash('This item is already out on loan.'); return back
        hold = c.execute("SELECT customer FROM stock_marks WHERE unit_id=? AND kind='reserved'", (uid,)).fetchone()  # v1.36
        if hold:
            c.close(); flash(f"This item is reserved for {hold['customer']}. Clear the hold first to loan it out."); return back
        f = request.form
        client = resolve_client(c, f.get('customer'))
        if client is None:
            c.close(); flash('Pick the customer from the list.'); return back
        rep = clean(f.get('rep'), 60)
        if rep and not c.execute('SELECT 1 FROM users WHERE username=?', (rep,)).fetchone():
            c.close(); flash('Pick the rep from the list.'); return back
        try:
            out_date = plain_date(f.get('out_date')) or date.today().isoformat()
            due = plain_date(f.get('due_date'))
        except ValueError:
            c.close(); flash('Enter dates as a day (YYYY-MM-DD).'); return back
        lid = create_loan(c, unit=unit, client=client, rep=rep, estimate=clean(f.get('estimate'), 60), out_date=out_date, due_date=due,
                          notes=clean(f.get('notes'), 2000), actor=g.user['username'])
        code = c.execute('SELECT code FROM loaners WHERE id=?', (lid,)).fetchone()[0]
        c.execute('INSERT INTO movements(unit_id,old_location,new_location,note,actor) VALUES (?,?,?,?,?)',
                  (uid, unit['physical_location'], 'Loan', f"Loaned to {client['name']} ({code})", g.user['username']))
        c.execute("UPDATE units SET physical_location='Loan', status='On loan' WHERE id=?", (uid,))
        log(c, lid, f"Loaned out to {client['name']}" + (f', due {due}' if due else ''))
        c.commit(); c.close()
        flash(f'Loaned out as {code}')
        return redirect(url_for('loaner_detail', lid=lid))


# ---- v1.38: loaners on customer repair tickets ------------------------------------------------------------
TICKET_COLUMNS = [('repair_id', 'INTEGER'), ('ship_status', 'TEXT'), ('carrier', 'TEXT'), ('tracking', 'TEXT'),
                  ('shipped_at', 'TEXT'), ('shipped_by', 'TEXT')]
LOANABLE_SQL = """SELECT u.* FROM units u LEFT JOIN stock_marks m ON m.unit_id=u.id
    WHERE u.status='Active' AND u.voided_at IS NULL AND COALESCE(m.kind,'')<>'reserved'
    AND NOT EXISTS (SELECT 1 FROM core_items k WHERE k.source_unit_id=u.id
                    AND k.stage NOT IN ('Converted to Stock','Returned to Stock','Archived','Voided'))
    ORDER BY CASE WHEN m.kind='nfs' THEN 0 ELSE 1 END, u.inventory_code, u.id"""


def ensure_ticket_columns(c):
    have = {r[1] for r in c.execute('PRAGMA table_info(loaners)')}
    for name, typ in TICKET_COLUMNS:
        if name not in have:
            c.execute(f'ALTER TABLE loaners ADD COLUMN {name} {typ}')
    c.execute('CREATE INDEX IF NOT EXISTS idx_loaners_repair ON loaners(repair_id)')


def unit_label(u):
    return ' · '.join(x for x in [u['inventory_code'] or f"#{u['id']}", u['product_raw'] or '', f"S/N {u['serial']}" if u['serial'] else ''] if x)


def ticket_loans(c):
    """Open loans that belong to a repair ticket, by ticket id: {repair_id: row} (the newest one if several)."""
    out = {}
    for r in c.execute("SELECT * FROM loaners WHERE repair_id IS NOT NULL AND status='Open' ORDER BY id"):
        out[r['repair_id']] = r
    return out


def to_ship(c):
    """Loaners waiting in Shipping → Outbound, with the item's shelf and the ticket they go with."""
    return c.execute("""SELECT l.*, u.inventory_code, u.product_raw, u.manufacturer unit_mfr, u.serial unit_serial, u.condition,
                               COALESCE(u.physical_location, u.location_raw) shelf, r.inventory_code ticket_code, r.rma
                        FROM loaners l LEFT JOIN units u ON u.id=l.unit_id LEFT JOIN customer_repairs r ON r.id=l.repair_id
                        WHERE l.status='Open' AND l.ship_status='To ship' ORDER BY l.id""").fetchall()


def recently_shipped(c, days=14):
    return c.execute("""SELECT l.*, u.inventory_code, u.manufacturer unit_mfr, u.product_raw, u.serial unit_serial FROM loaners l
                        LEFT JOIN units u ON u.id=l.unit_id WHERE l.ship_status='Shipped' AND l.shipped_at >= datetime('now', ?) ORDER BY l.shipped_at DESC""",
                     (f'-{int(days)} days',)).fetchall()


def to_ship_count(c):
    return c.execute("SELECT COUNT(*) FROM loaners WHERE status='Open' AND ship_status='To ship'").fetchone()[0]


TICKET_BOX = """
<div class="card" id="loaner" style="margin:12px 0;{% if late %}border-left:4px solid #a23b3b{% elif r.loaner_requested and not loan %}border-left:4px solid #d9a400{% endif %}">
  <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap">
    <strong>Loaner</strong>
    {% if can('loaner_manage') and not loan %}
      <form method="post" action="/repairs/{{ r.id }}/loaner-request" style="margin:0">
        <button class="secondary" style="margin:0">{{ 'No loaner needed' if r.loaner_requested else 'Customer needs a loaner' }}</button>
      </form>
    {% endif %}
  </div>
  {% if loan %}
    <p style="margin:6px 0 0"><a href="/loaners/{{ loan.id }}"><b>{{ loan.code }}</b></a> ·
      {% if loan.unit_id %}<a href="/unit/{{ loan.unit_id }}">{{ loan.model or 'stock item' }}</a>{% else %}{{ loan.model or '' }}{% endif %}{% if loan.serial %} · S/N {{ loan.serial }}{% endif %} ·
      {% if loan.ship_status == 'To ship' %}<b>waiting in Shipping → Outbound</b>
      {% else %}out since {{ loan.out_date|day if loan.out_date else '—' }}{% if loan.carrier %} ({{ loan.carrier }}{% if loan.tracking %} {{ loan.tracking }}{% endif %}){% endif %}{% if loan.due_date %} · due {{ loan.due_date|day }}{% endif %}{% endif %}</p>
    {% if late %}<p style="margin:6px 0 0;color:#a23b3b"><b>The repair shipped back {{ r.shipped_at|day }}: get the loaner back.</b>
      {% if can('loaner_manage') %}Mark it returned on <a href="/loaners/{{ loan.id }}">{{ loan.code }}</a>.{% endif %}</p>{% endif %}
  {% elif r.loaner_requested %}
    <p style="margin:6px 0 0"><b style="color:#7a5200">The customer needs a loaner.</b> None picked yet.</p>
  {% else %}
    <p class="muted" style="margin:6px 0 0">No loaner on this repair.</p>
  {% endif %}
  {% if can('loaner_manage') and not loan and r.stage != 'Closed' %}
    <details {% if r.loaner_requested %}open{% endif %} style="margin-top:8px">
      <summary style="cursor:pointer;font-weight:600">Loan out a stock item</summary>
      <datalist id="dl-loanable">{% for u in pool %}<option value="{{ u.label }}" data-name="{{ u.note }}"></option>{% endfor %}</datalist>
      <form method="post" action="/repairs/{{ r.id }}/loaner" style="display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:6px;margin-top:8px">
        <input name="item" data-combo="dl-loanable" data-strict required autocomplete="off" placeholder="CC- code, model or serial" style="grid-column:1/-1">
        <input type="date" name="due_date" title="Due back (optional)">
        <input name="notes" maxlength="2000" placeholder="Notes (optional)">
        <button style="justify-self:start">Loan out</button>
      </form>
      <p class="muted" style="margin:6px 0 0">Items marked Not for sale (loaners) are listed first. The loan goes to {{ r.customer }} and waits in
        Shipping → Outbound until it's shipped.</p>
    </details>
  {% endif %}
  {% if past %}<p class="muted" style="margin:6px 0 0">Earlier loaners: {% for l in past %}<a href="/loaners/{{ l.id }}">{{ l.code }}</a>{{ ', ' if not loop.last }}{% endfor %}</p>{% endif %}
</div>
"""


def register_ticket_loaners(app, conn):
    from flask import render_template_string
    from markupsafe import Markup
    from repairs import CARRIERS, NO_TRACKING, log as repair_log

    def pool(c):
        return [dict(id=u['id'], label=unit_label(u), note='')
                for u in c.execute(LOANABLE_SQL)]

    def ticket_loaner_box(r):
        if r is None or not can('restricted_stock'):
            return ''
        c = conn()
        try:
            loans = c.execute('SELECT * FROM loaners WHERE repair_id=? ORDER BY id DESC', (r['id'],)).fetchall()
            loan = next((l for l in loans if l['status'] == 'Open'), None)
            past = [l for l in loans if l['status'] != 'Open']
            p = pool(c) if can('loaner_manage') and not loan and r['stage'] != 'Closed' else []
        finally:
            c.close()
        if not (loan or past or r['loaner_requested'] or can('loaner_manage')):
            return ''
        late = bool(loan and r['shipped_at'])
        return Markup(render_template_string(TICKET_BOX, r=r, loan=loan, past=past, pool=p, late=late, can=can))

    app.jinja_env.globals['ticket_loaner_box'] = ticket_loaner_box

    def ticket(c, rid):
        r = c.execute('SELECT * FROM customer_repairs WHERE id=?', (rid,)).fetchone()
        if r is None:
            c.close()
            abort(404)
        return r

    @app.post('/repairs/<int:rid>/loaner-request')
    def ticket_loaner_request(rid):
        c = conn()
        r = ticket(c, rid)
        new = 0 if r['loaner_requested'] else 1
        c.execute('UPDATE customer_repairs SET loaner_requested=? WHERE id=?', (new, rid))
        repair_log(c, rid, 'note', 'Customer needs a loaner' if new else 'No loaner needed')
        c.commit()
        c.close()
        flash('Marked: customer needs a loaner.' if new else 'Marked: no loaner needed.')
        return redirect(url_for('repair_detail', rid=rid) + '#loaner')

    @app.post('/repairs/<int:rid>/loaner')
    def ticket_loan_out(rid):
        c = conn()
        r = ticket(c, rid)
        back = redirect(url_for('repair_detail', rid=rid) + '#loaner')
        f = request.form
        text = ' '.join(str(f.get('item') or '').split())
        rows = {u['id']: u for u in c.execute(LOANABLE_SQL)}
        hit = next((u for u in rows.values() if unit_label(u).lower() == text.lower()), None)
        if hit is None and text:
            first = text.split(' · ')[0].strip()
            by_code = c.execute('SELECT id FROM units WHERE UPPER(inventory_code)=UPPER(?)', (first,)).fetchone()
            if by_code:
                hit = rows.get(by_code['id'])
            else:
                ids = [x['id'] for x in c.execute('SELECT id FROM units WHERE UPPER(serial)=UPPER(?)', (first.replace('S/N ', ''),)) if x['id'] in rows]
                hit = rows.get(ids[0]) if len(ids) == 1 else None
        msg = None
        if r['stage'] == 'Closed':
            msg = 'This ticket is closed.'
        elif c.execute("SELECT 1 FROM loaners WHERE repair_id=? AND status='Open'", (rid,)).fetchone():
            msg = 'This repair already has a loaner out.'
        elif hit is None:
            msg = 'Pick the item from the list (in stock, not reserved, not in repair).'
        client = c.execute('SELECT * FROM clients WHERE id=?', (r['client_id'],)).fetchone() if r['client_id'] else None
        if not msg and client is None:
            msg = 'The ticket has no customer from the list; set it first.'
        try:
            due = plain_date(f.get('due_date'))
        except ValueError:
            msg = msg or 'Enter the due date as a day.'
        if msg:
            c.close()
            flash(msg)
            return back
        code_r = r['inventory_code'] or r['rma']
        lid = create_loan(c, unit=hit, client=client, rep=client['account_owner'] or '', estimate=r['rma'] or '',
                          out_date=date.today().isoformat(), due_date=due, notes=clean(f.get('notes'), 2000), actor=g.user['username'])
        c.execute("UPDATE loaners SET repair_id=?, ship_status='To ship' WHERE id=?", (rid, lid))
        code = c.execute('SELECT code FROM loaners WHERE id=?', (lid,)).fetchone()[0]
        # The item stays on its shelf (Shipping picks it from there) but is On loan, so it can't be sold or lent twice.
        c.execute("UPDATE units SET status='On loan' WHERE id=?", (hit['id'],))
        log(c, lid, f"Loaned out for repair {code_r}, waiting in Shipping → Outbound" + (f', due {due}' if due else ''))
        repair_log(c, rid, 'note', f"Loaner {code} ({hit['inventory_code'] or hit['product_raw']}) going out: waiting in Shipping → Outbound")
        c.commit()
        c.close()
        flash(f'Loaner {code} added. It waits in Shipping → Outbound until it ships.')
        return back

    @app.post('/loaners/<int:lid>/ship')
    def loaner_ship(lid):
        c = conn()
        l = c.execute('SELECT * FROM loaners WHERE id=?', (lid,)).fetchone()
        if l is None:
            c.close()
            abort(404)
        back = request.form.get('back', '')
        back = back if back.startswith('/shipping') else url_for('loaner_detail', lid=lid)
        carrier, tracking = request.form.get('carrier', ''), clean(request.form.get('tracking'), 80)
        if l['status'] != 'Open' or l['ship_status'] != 'To ship':
            msg = f"{l['code']} isn't waiting to ship."
        elif carrier not in CARRIERS:
            msg = 'Pick the carrier.'
        elif not tracking and carrier not in NO_TRACKING:
            msg = 'Enter the tracking number.'
        else:
            msg = None
        if msg:
            c.close()
            flash(msg)
            return redirect(back)
        now = now_iso()
        u = c.execute('SELECT * FROM units WHERE id=?', (l['unit_id'],)).fetchone() if l['unit_id'] else None
        c.execute("UPDATE loaners SET ship_status='Shipped', carrier=?, tracking=?, shipped_at=?, shipped_by=?, out_date=?, updated_at=? WHERE id=?",
                  (carrier, tracking or None, now, g.user['username'], date.today().isoformat(), now, lid))
        if u is not None:
            c.execute('INSERT INTO movements(unit_id,old_location,new_location,note,actor) VALUES (?,?,?,?,?)',
                      (u['id'], u['physical_location'], 'Loan', f"Loaned to {l['customer']} ({l['code']})", g.user['username']))
            c.execute("UPDATE units SET physical_location='Loan' WHERE id=?", (u['id'],))
        line = f"Shipped by {carrier}" + (f', tracking {tracking}' if tracking else '')
        log(c, lid, line)
        if l['repair_id']:
            repair_log(c, l['repair_id'], 'note', f"Loaner {l['code']} {line[0].lower() + line[1:]}")
        c.commit()
        c.close()
        flash(f"{l['code']} marked shipped.")
        return redirect(back)
