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
