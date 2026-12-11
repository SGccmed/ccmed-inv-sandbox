"""Owed cores and vendor returns (v1.31): who owes whom a core, and what we've sent back to vendors for credit.

Three trackers, built like Loaners (v1.27): a list with status tabs and a search, a record page with its facts,
an Edit box, the next step, and a log.

    Owed cores (OC-00001)        a customer owes us a core (after an exchange or a sale). Open -> Received or Closed.
                                 Reminder emails to staff only (the customer's sales rep + Admins): 15 and 30 days after
                                 the day it was owed, and a final one on the due date (day 45 when there's no due date).
                                 Each goes once; the dates are shown like the old sheet's 15 day / 30 day / Final EM
                                 columns and can be ticked by hand. "Mark received" can open a core repair ticket (CR-).
    Cores owed to vendors (VO-)  we owe a vendor a core. Open -> Shipped (tracking) -> Closed.
    Returns to vendors (VR-)     parts or probes sent back for credit. Open -> Shipped -> Credited (credit memo #) or Closed.

    /owed-cores, /owed-cores/<id>              list (+ New owed core) and one record
    /vendor-returns?type=cores|returns         the two vendor lists as tabs (+ New), /vendor-returns/<id> one record

Who: owed_manage (SuperAdmin, Admin, Sales, Shipping) views and edits all three; Technicians don't see them.
Archived = open on the old sheet for more than 6 months (set by the import, importer.py).
Reminders run at most once an hour, on a page load (the free plan sleeps, so they are only reliable on the paid
plan), and only when email is set up (mail.configured()). Nothing is ever emailed to a customer.
"""
import threading
import time
from datetime import date, datetime, timedelta, timezone
from html import escape
from pathlib import Path

from flask import abort, flash, g, redirect, request, url_for

from auth import can, simple_page
from clients import resolve_client
import choices
import mail

SCHEMA = """
CREATE TABLE IF NOT EXISTS owed_cores (
 id INTEGER PRIMARY KEY, code TEXT UNIQUE, client_id INTEGER, customer TEXT, repair_id INTEGER, po TEXT, rma TEXT,
 model TEXT, serial TEXT, owed_date TEXT, due_date TEXT, status TEXT NOT NULL DEFAULT 'Open', notes TEXT,
 rem15_at TEXT, rem30_at TEXT, remfinal_at TEXT, core_id INTEGER, received_date TEXT, closed_reason TEXT,
 created_by TEXT, created_at TEXT NOT NULL, updated_at TEXT, import_key TEXT);
CREATE TABLE IF NOT EXISTS owed_log (
 id INTEGER PRIMARY KEY, owed_id INTEGER NOT NULL, at TEXT NOT NULL, actor TEXT, text TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS vendor_items (
 id INTEGER PRIMARY KEY, code TEXT UNIQUE, kind TEXT NOT NULL, vendor TEXT, po TEXT, rma TEXT, credit_memo TEXT,
 model TEXT, serial TEXT, tracking TEXT, item_date TEXT, due_date TEXT, status TEXT NOT NULL DEFAULT 'Open', notes TEXT,
 link_code TEXT, created_by TEXT, created_at TEXT NOT NULL, updated_at TEXT, import_key TEXT);
CREATE TABLE IF NOT EXISTS vendor_log (
 id INTEGER PRIMARY KEY, item_id INTEGER NOT NULL, at TEXT NOT NULL, actor TEXT, text TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_owed_client ON owed_cores(client_id);
CREATE INDEX IF NOT EXISTS idx_owed_log ON owed_log(owed_id);
CREATE INDEX IF NOT EXISTS idx_vendor_kind ON vendor_items(kind, status);
CREATE INDEX IF NOT EXISTS idx_vendor_log ON vendor_log(item_id);
"""
OWED_STATUSES = ['Open', 'Received', 'Closed', 'Archived']
TYPES = {'cores': {'kind': 'core', 'prefix': 'VO', 'label': 'Cores owed to vendors', 'one': 'core owed to a vendor',
                   'statuses': ['Open', 'Shipped', 'Closed', 'Archived']},
         'returns': {'kind': 'return', 'prefix': 'VR', 'label': 'Returns to vendors', 'one': 'return to a vendor',
                     'statuses': ['Open', 'Shipped', 'Credited', 'Closed', 'Archived']}}
KIND_TYPE = {v['kind']: k for k, v in TYPES.items()}
# The next step offered on a vendor record: status -> [(new status, button label)]
VENDOR_NEXT = {'core': {'Open': [('Shipped', 'Mark shipped')], 'Shipped': [('Closed', 'Close (vendor has it)')]},
               'return': {'Open': [('Shipped', 'Mark shipped')], 'Shipped': [('Credited', 'Mark credited'), ('Closed', 'Close without credit')]}}
FINAL_DAY = 45          # final reminder when an owed core has no due date
REMINDERS = [('rem15_at', '15-day'), ('rem30_at', '30-day'), ('remfinal_at', 'Final')]
REMINDER_ROLES = ('Admin', 'SuperAdmin')
CHECK_EVERY = 3600      # seconds between reminder checks
_last_check = 0.0
_check_lock = threading.Lock()


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def ensure_owed_schema(c):
    c.executescript(SCHEMA)


def clean(x, n=200):
    return ' '.join(str(x or '').split())[:n]


def plain_date(text):
    """A typed day (YYYY-MM-DD) or ''; raises ValueError for anything else."""
    text = clean(text, 20)
    if not text:
        return ''
    return date.fromisoformat(text).isoformat()


def as_day(v):
    try:
        return date.fromisoformat(str(v or '')[:10])
    except ValueError:
        return None


def actor_name():
    return g.user['username'] if g.get('user') else 'system'


def log_owed(c, oid, text, actor=None, when=None):
    c.execute('INSERT INTO owed_log(owed_id, at, actor, text) VALUES (?,?,?,?)', (oid, when or now_iso(), actor or actor_name(), text))


def log_vendor(c, vid, text, actor=None, when=None):
    c.execute('INSERT INTO vendor_log(item_id, at, actor, text) VALUES (?,?,?,?)', (vid, when or now_iso(), actor or actor_name(), text))


# ---------------------------------------------------------------- records
def create_owed(c, *, client=None, customer='', repair_id=None, po='', rma='', model='', serial='', owed_date='', due_date='',
                status='Open', notes='', stamps=None, actor='system', import_key=None, when=None):
    """Insert an owed core and give it the next OC-##### code. Returns its id."""
    when = when or now_iso()
    stamps = stamps or {}
    oid = c.execute("""INSERT INTO owed_cores(client_id, customer, repair_id, po, rma, model, serial, owed_date, due_date, status, notes,
                       rem15_at, rem30_at, remfinal_at, created_by, created_at, updated_at, import_key)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (client['id'] if client else None, client['name'] if client else (customer or None), repair_id, po or None, rma or None,
                     model or None, serial or None, owed_date or None, due_date or None, status, notes or None,
                     stamps.get('rem15_at'), stamps.get('rem30_at'), stamps.get('remfinal_at'), actor, when, when, import_key)).lastrowid
    c.execute('UPDATE owed_cores SET code=? WHERE id=?', (f'OC-{oid:05d}', oid))
    return oid


def create_vendor(c, kind, *, vendor='', po='', rma='', credit_memo='', model='', serial='', tracking='', item_date='', due_date='',
                  status='Open', notes='', link_code='', actor='system', import_key=None, when=None):
    """Insert a vendor record (kind 'core' -> VO-#####, 'return' -> VR-#####). Returns its id."""
    when = when or now_iso()
    vid = c.execute("""INSERT INTO vendor_items(kind, vendor, po, rma, credit_memo, model, serial, tracking, item_date, due_date, status,
                       notes, link_code, created_by, created_at, updated_at, import_key) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (kind, vendor or None, po or None, rma or None, credit_memo or None, model or None, serial or None, tracking or None,
                     item_date or None, due_date or None, status, notes or None, link_code or None, actor, when, when, import_key)).lastrowid
    c.execute('UPDATE vendor_items SET code=? WHERE id=?', (f"{TYPES[KIND_TYPE[kind]]['prefix']}-{vid:05d}", vid))
    return vid


def final_due(row):
    """The day the final reminder is due: the due date, else FINAL_DAY days after the day it was owed."""
    d = as_day(row['due_date'])
    if d:
        return d
    o = as_day(row['owed_date'])
    return o + timedelta(days=FINAL_DAY) if o else None


def reminders_due(row, today=None):
    """[(column, label)] of reminders that are due and not sent yet, in order. Nothing after the final one."""
    if row['status'] != 'Open' or row['remfinal_at']:
        return []
    today = today or date.today()
    owed = as_day(row['owed_date'])
    out = []
    if owed and not row['rem15_at'] and today >= owed + timedelta(days=15):
        out.append(('rem15_at', '15-day'))
    if owed and not row['rem30_at'] and today >= owed + timedelta(days=30):
        out.append(('rem30_at', '30-day'))
    fd = final_due(row)
    if fd and today >= fd:
        out.append(('remfinal_at', 'Final'))
    return out


def owed_view(row):
    d = dict(row)
    owed = as_day(row['owed_date'])
    d['days'] = (date.today() - owed).days if owed and row['status'] == 'Open' else None
    due = as_day(row['due_date'])
    d['overdue'] = bool(row['status'] == 'Open' and due and due < date.today())
    fd = final_due(row)
    d['final_due'] = fd.isoformat() if fd else ''
    return d


def vendor_view(row):
    d = dict(row)
    due = as_day(row['due_date'])
    d['overdue'] = bool(row['status'] == 'Open' and due and due < date.today())
    start = as_day(row['item_date']) or as_day(row['created_at'])
    d['days'] = (date.today() - start).days if start and row['status'] in ('Open', 'Shipped') else None
    return d


def find_repair(c, text):
    """A customer repair ticket by RP- code or RMA (capitals and spaces ignored). Returns the row or None."""
    k = ''.join(str(text or '').split()).upper()
    if not k:
        return None
    return c.execute("SELECT id, inventory_code, rma, client_id FROM customer_repairs WHERE UPPER(REPLACE(inventory_code,' ',''))=? "
                     "OR UPPER(REPLACE(rma,' ',''))=? ORDER BY id DESC LIMIT 1", (k, k)).fetchone()


def find_link(c, text):
    """A stock item (CC-) or core (CR-) by its code: (url, code) or (None, None)."""
    k = ''.join(str(text or '').split()).upper()
    if not k:
        return None, None
    u = c.execute("SELECT id, inventory_code FROM units WHERE UPPER(inventory_code)=?", (k,)).fetchone()
    if u:
        return f'/unit/{u["id"]}', u['inventory_code']
    r = c.execute("SELECT id, inventory_code FROM core_items WHERE UPPER(inventory_code)=?", (k,)).fetchone()
    if r:
        return f'/cores/{r["id"]}', r['inventory_code']
    return None, None


def owed_for_client(c, cid):
    return [owed_view(r) for r in c.execute("""SELECT * FROM owed_cores WHERE client_id=?
                                               ORDER BY CASE status WHEN 'Open' THEN 0 ELSE 1 END, COALESCE(owed_date, created_at) DESC""", (cid,))]


def counts(c):
    """Sidebar numbers: open owed cores, how many of them are past due, open vendor records."""
    today = date.today().isoformat()
    owed = c.execute("SELECT COUNT(*), SUM(CASE WHEN due_date<>'' AND due_date<? THEN 1 ELSE 0 END) FROM owed_cores WHERE status='Open'",
                     (today,)).fetchone()
    vend = c.execute("SELECT COUNT(*) FROM vendor_items WHERE status IN ('Open','Shipped')").fetchone()[0]
    return {'owed': owed[0] or 0, 'owed_late': owed[1] or 0, 'vendor': vend or 0}


# ---------------------------------------------------------------- reminder emails (staff only)
def reminder_recipients(c, row):
    """The customer's sales rep (if they have an email) and every active Admin / SuperAdmin with one."""
    to = set(mail.staff_with_roles(c, REMINDER_ROLES))
    if row['client_id']:
        rep = c.execute("""SELECT u.email FROM clients cl JOIN users u ON u.username=cl.account_owner
                           WHERE cl.id=? AND u.active=1 AND COALESCE(u.email,'')<>''""", (row['client_id'],)).fetchone()
        if rep:
            to.add(rep[0].lower())
    return sorted(to)


def reminder_email(c, row, label, base_url):
    owed = as_day(row['owed_date'])
    days = (date.today() - owed).days if owed else None
    repair = c.execute('SELECT inventory_code, rma FROM customer_repairs WHERE id=?', (row['repair_id'],)).fetchone() if row['repair_id'] else None
    facts = [('Customer', row['customer'] or '—'), ('Item', row['model'] or '—'), ('Serial', row['serial'] or '—'),
             ('PO #', row['po'] or '—'), ('RMA #', row['rma'] or '—'),
             ('Owed since', (owed.strftime('%b %d, %Y') + (f' ({days} days)' if days is not None else '')) if owed else '—'),
             ('Due', as_day(row['due_date']).strftime('%b %d, %Y') if as_day(row['due_date']) else '—')]
    if repair:
        facts.append(('Repair ticket', repair['inventory_code'] or repair['rma']))
    table = ''.join(f'<tr><td style="color:#6b7c8c;padding:3px 14px 3px 0">{escape(k)}</td><td><b>{escape(str(v))}</b></td></tr>' for k, v in facts)
    intro = (f"<p>{escape(row['customer'] or 'A customer')} still owes us a core. "
             + ('This is the final reminder: please chase it today.' if label == 'Final' else 'Please follow up with the customer.')
             + '</p>')
    link = (base_url.rstrip('/') + f"/owed-cores/{row['id']}") if base_url else None
    subject = f"{label} reminder: core owed by {row['customer'] or 'a customer'} ({row['code']})"
    return subject, mail.wrap(f'Owed core: {label.lower()} reminder', intro + f'<table>{table}</table>', link, 'Open the owed core')


def check_reminders(conn, base_url=''):
    """Send every reminder that's due. Each owed core gets one email per check (the latest reminder due; earlier ones that
    were missed are stamped with it). A failed send is put back to try again at the next check."""
    if not mail.configured():
        return 0
    c = conn()
    sent = 0
    try:
        rows = c.execute("SELECT * FROM owed_cores WHERE status='Open' AND remfinal_at IS NULL").fetchall()
        for row in rows:
            due = reminders_due(row)
            if not due:
                continue
            cols = [col for col, _ in due]
            label = due[-1][1]
            stamp = now_iso()
            cur = c.execute(f"UPDATE owed_cores SET {', '.join(f'{x}=?' for x in cols)} WHERE id=? AND status='Open' AND {cols[-1]} IS NULL",
                            [stamp] * len(cols) + [row['id']])
            c.commit()
            if cur.rowcount == 0:          # another check got there first
                continue
            to = reminder_recipients(c, row)
            if not to:
                log_owed(c, row['id'], f'{label} reminder due, but no staff with an email to send it to', 'system')
                c.commit()
                continue
            subject, html = reminder_email(c, row, label, base_url)
            ok, msg = mail.send(c, to, subject, html, 'owed core reminder', 'system')
            if ok:
                log_owed(c, row['id'], f'{label} reminder emailed to ' + ', '.join(to), 'system')
                sent += 1
            else:
                c.execute(f"UPDATE owed_cores SET {', '.join(f'{x}=NULL' for x in cols)} WHERE id=?", (row['id'],))
            c.commit()
    finally:
        c.close()
    return sent


def maybe_check(conn, base_url):
    """At most once an hour (and on the first page load after start-up), check reminders in the background."""
    global _last_check
    if time.time() - _last_check < CHECK_EVERY or not mail.configured():
        return
    with _check_lock:
        if time.time() - _last_check < CHECK_EVERY:
            return
        _last_check = time.time()

    def run():
        try:
            check_reminders(conn, base_url)
        except Exception as e:     # never stops a page
            print(f'[owed] reminder check: {e}', flush=True)
    if mail.ASYNC:
        threading.Thread(target=run, daemon=True).start()
    else:
        run()


# ---------------------------------------------------------------- pages
OWED_SHOW = [('open', 'Open'), ('received', 'Received'), ('closed', 'Closed'), ('archived', 'Archived'), ('all', 'All')]


def register_owed_routes(app, conn, base_dir, code_maker):
    body = (Path(base_dir) / 'owed.html').read_text(encoding='utf-8')

    def render(title, **ctx):
        return simple_page(title, body, width=1200, **ctx)

    @app.before_request
    def owed_reminder_check():
        if g.get('user') is not None and request.endpoint not in (None, 'static', 'asset', 'healthz'):
            maybe_check(conn, request.host_url)

    # ---------- owed cores
    @app.get('/owed-cores')
    def owed_list():
        show = request.args.get('show', 'open')
        if show not in dict(OWED_SHOW):
            show = 'open'
        q = clean(request.args.get('q'), 80)
        where, args = [], []
        if show != 'all':
            where.append('o.status=?'); args.append(dict(OWED_SHOW)[show])
        if q:
            like = f'%{q}%'
            where.append('(o.code LIKE ? OR o.customer LIKE ? OR o.serial LIKE ? OR o.model LIKE ? OR o.po LIKE ? OR o.rma LIKE ?)')
            args += [like] * 6
        c = conn()
        rows = c.execute(f"""SELECT o.*, r.inventory_code repair_code, k.inventory_code core_code FROM owed_cores o
                             LEFT JOIN customer_repairs r ON r.id=o.repair_id LEFT JOIN core_items k ON k.id=o.core_id
                             {'WHERE ' + ' AND '.join(where) if where else ''}
                             ORDER BY CASE o.status WHEN 'Open' THEN 0 ELSE 1 END, COALESCE(o.owed_date, o.created_at) ASC, o.id""",
                          args).fetchall()
        tally = {r[0]: r[1] for r in c.execute('SELECT status, COUNT(*) FROM owed_cores GROUP BY status')}
        c.close()
        items = [owed_view(r) for r in rows]
        form = g.pop('owed_form', None) or {}
        return render('Owed cores', mode='owed_list', items=items, show=show, shows=OWED_SHOW, q=q, tally=tally, form=form,
                      overdue_n=sum(1 for x in items if x['overdue']), today=date.today().isoformat(),
                      email_on=mail.configured())

    @app.post('/owed-cores/new')
    def owed_new():
        f = request.form
        c = conn()

        def back(msg):
            c.close()
            flash(msg)
            g.owed_form = f.to_dict()
            request.args = request.args.copy()
            return owed_list(), 400
        client = resolve_client(c, f.get('customer'))
        if client is None:
            return back('Pick the customer from the list.')
        model = clean(f.get('model'), 200)
        if not model:
            return back('Say what the core is (item / model).')
        repair = None
        if clean(f.get('repair')):
            repair = find_repair(c, f.get('repair'))
            if repair is None:
                return back(f'No repair ticket with the code or RMA "{clean(f.get("repair"), 40)}".')
        try:
            owed_date = plain_date(f.get('owed_date')) or date.today().isoformat()
            due = plain_date(f.get('due_date'))
        except ValueError:
            return back('Enter dates as a day (YYYY-MM-DD).')
        if due and due < owed_date:
            return back('The due date is before the day it was owed.')
        oid = create_owed(c, client=client, repair_id=repair['id'] if repair else None, po=clean(f.get('po'), 60), rma=clean(f.get('rma'), 60),
                          model=model, serial=clean(f.get('serial'), 120), owed_date=owed_date, due_date=due,
                          notes=clean(f.get('notes'), 2000), actor=actor_name())
        code = c.execute('SELECT code FROM owed_cores WHERE id=?', (oid,)).fetchone()[0]
        log_owed(c, oid, f"Owed by {client['name']}" + (f', due {due}' if due else '')
                 + (f" (repair {repair['inventory_code'] or repair['rma']})" if repair else ''))
        c.commit(); c.close()
        flash(f'Owed core {code} added')
        return redirect(url_for('owed_detail', oid=oid))

    def load_owed(c, oid):
        row = c.execute('SELECT * FROM owed_cores WHERE id=?', (oid,)).fetchone()
        if row is None:
            c.close(); abort(404)
        return row

    @app.get('/owed-cores/<int:oid>')
    def owed_detail(oid):
        c = conn()
        row = load_owed(c, oid)
        client = c.execute('SELECT id, client_code, name, account_owner FROM clients WHERE id=?', (row['client_id'],)).fetchone() if row['client_id'] else None
        repair = c.execute('SELECT id, inventory_code, rma, stage FROM customer_repairs WHERE id=?', (row['repair_id'],)).fetchone() if row['repair_id'] else None
        core = c.execute('SELECT id, inventory_code, stage FROM core_items WHERE id=?', (row['core_id'],)).fetchone() if row['core_id'] else None
        entries = c.execute('SELECT * FROM owed_log WHERE owed_id=? ORDER BY at DESC, id DESC', (oid,)).fetchall()
        to = reminder_recipients(c, row)
        c.close()
        return render(row['code'], mode='owed_detail', o=owed_view(row), client=client, repair=repair, core=core, entries=entries,
                      reminders=REMINDERS, recipients=to, email_on=mail.configured(), final_day=FINAL_DAY,
                      today=date.today().isoformat(), can_core=can('receive'))

    @app.post('/owed-cores/<int:oid>/edit')
    def owed_edit(oid):
        c = conn()
        row = load_owed(c, oid)
        back = redirect(url_for('owed_detail', oid=oid))
        f = request.form
        try:
            new = {'po': clean(f.get('po'), 60), 'rma': clean(f.get('rma'), 60), 'model': clean(f.get('model'), 200),
                   'serial': clean(f.get('serial'), 120), 'owed_date': plain_date(f.get('owed_date')) or (row['owed_date'] or ''),
                   'due_date': plain_date(f.get('due_date')), 'notes': clean(f.get('notes'), 2000)}
        except ValueError:
            c.close(); flash('Enter dates as a day (YYYY-MM-DD).'); return back
        if not new['model']:
            c.close(); flash('The item / model can’t be empty.'); return back
        if new['due_date'] and new['owed_date'] and new['due_date'] < new['owed_date']:
            c.close(); flash('The due date is before the day it was owed.'); return back
        if clean(f.get('customer')):
            client = resolve_client(c, f.get('customer'))
            if client is None:
                c.close(); flash('Pick the customer from the list.'); return back
            if client['id'] != row['client_id']:
                new['client_id'], new['customer'] = client['id'], client['name']
        rtext = clean(f.get('repair'))
        if rtext:
            repair = find_repair(c, rtext)
            if repair is None:
                c.close(); flash(f'No repair ticket with the code or RMA "{rtext[:40]}".'); return back
            if repair['id'] != row['repair_id']:
                new['repair_id'] = repair['id']
        elif row['repair_id'] and 'repair' in f:
            new['repair_id'] = None
        labels = {'po': 'PO #', 'rma': 'RMA #', 'model': 'item', 'serial': 'serial', 'owed_date': 'owed since', 'due_date': 'due date',
                  'notes': 'notes', 'customer': 'customer', 'repair_id': 'repair ticket'}
        changed = {k: v for k, v in new.items() if k != 'client_id' and (row[k] or '') != (v or '')}
        if 'client_id' in new:
            changed['client_id'] = new['client_id']
        if changed:
            c.execute('UPDATE owed_cores SET ' + ', '.join(f'{k}=?' for k in changed) + ', updated_at=? WHERE id=?',
                      [v if v not in ('',) else None for v in changed.values()] + [now_iso(), oid])
            parts = []
            for k, v in changed.items():
                if k == 'client_id':
                    continue
                if k == 'notes':
                    parts.append('notes updated')
                elif k == 'repair_id':
                    parts.append('repair ticket ' + (f"→ {rtext}" if v else 'removed'))
                else:
                    parts.append(f"{labels[k]}: {row[k] or '—'} → {v or '—'}")
            log_owed(c, oid, 'Updated ' + '; '.join(parts))
            c.commit()
        c.close()
        flash('Owed core saved' if changed else 'No changes')
        return back

    @app.post('/owed-cores/<int:oid>/reminders')
    def owed_reminders(oid):
        """Tick reminders as sent by hand (e.g. phoned the customer, or emailed before the app did)."""
        c = conn()
        row = load_owed(c, oid)
        stamp = now_iso()
        did = []
        for col, label in REMINDERS:
            want = request.form.get(col) == 'yes'
            if want and not row[col]:
                c.execute(f'UPDATE owed_cores SET {col}=? WHERE id=?', (stamp, oid)); did.append(f'{label} ticked as done')
            elif not want and row[col]:
                c.execute(f'UPDATE owed_cores SET {col}=NULL WHERE id=?', (oid,)); did.append(f'{label} unticked (will be sent again when due)')
        if did:
            log_owed(c, oid, 'Reminders: ' + '; '.join(did))
            c.commit()
        c.close()
        flash('Reminders updated' if did else 'No changes')
        return redirect(url_for('owed_detail', oid=oid))

    @app.post('/owed-cores/<int:oid>/receive')
    def owed_receive(oid):
        c = conn()
        row = load_owed(c, oid)
        back = redirect(url_for('owed_detail', oid=oid))
        if row['status'] != 'Open':
            c.close(); flash('Only an open owed core can be marked received.'); return back
        f = request.form
        try:
            got = plain_date(f.get('received_date')) or date.today().isoformat()
        except ValueError:
            c.close(); flash('Enter the day it arrived as YYYY-MM-DD.'); return back
        note = clean(f.get('note'), 500)
        core_id, core_code = None, None
        if f.get('make_core') == 'yes':
            if not can('receive'):
                c.close(); flash('Opening a core repair ticket needs receiving rights (Admin or Shipping).'); return back
            loc = clean(f.get('location'), 40)
            place = choices.location(loc) if loc else None
            if loc and (not place or place not in choices.PLACES):
                c.close(); flash('Pick the core’s location from the list.'); return back
            maker, problem = choices.check_manufacturer(f.get('manufacturer'))
            if problem:
                c.close(); flash(problem); return back
            core_code = code_maker(c, 'CR')
            core_id = c.execute("""INSERT INTO core_items(inventory_code, manufacturer, product_raw, serial, location, supplier, original_cost,
                                   notes, created_at, received_by) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                                (core_code, maker or None, row['model'] or 'Core', clean(f.get('serial'), 120) or row['serial'] or '', place, None,
                                 0, f"Owed core {row['code']} from {row['customer'] or 'a customer'}" + (f'. {note}' if note else ''),
                                 now_iso(), actor_name())).lastrowid
        c.execute("UPDATE owed_cores SET status='Received', received_date=?, core_id=?, updated_at=? WHERE id=?", (got, core_id, now_iso(), oid))
        log_owed(c, oid, f'Received {got}' + (f', core repair ticket {core_code} opened' if core_code else '') + (f'. {note}' if note else ''))
        c.commit(); c.close()
        flash('Marked received' + (f' · core repair ticket {core_code} in Needs Repair' if core_code else ''))
        return back

    @app.post('/owed-cores/<int:oid>/close')
    def owed_close(oid):
        c = conn()
        row = load_owed(c, oid)
        back = redirect(url_for('owed_detail', oid=oid))
        reason = clean(request.form.get('reason'), 500)
        if row['status'] != 'Open':
            c.close(); flash('This owed core is already closed.'); return back
        if not reason:
            c.close(); flash('Say why it’s closed without the core (e.g. customer paid for it instead).'); return back
        c.execute("UPDATE owed_cores SET status='Closed', closed_reason=?, updated_at=? WHERE id=?", (reason, now_iso(), oid))
        log_owed(c, oid, f'Closed without the core. Reason: {reason}')
        c.commit(); c.close()
        flash('Owed core closed')
        return back

    @app.post('/owed-cores/<int:oid>/reopen')
    def owed_reopen(oid):
        c = conn()
        row = load_owed(c, oid)
        back = redirect(url_for('owed_detail', oid=oid))
        reason = clean(request.form.get('reason'), 500)
        if row['status'] == 'Open':
            c.close(); flash('It’s already open.'); return back
        if not reason:
            c.close(); flash('Say why it’s being reopened.'); return back
        c.execute("UPDATE owed_cores SET status='Open', updated_at=? WHERE id=?", (now_iso(), oid))
        log_owed(c, oid, f"Reopened (was {row['status']}). Reason: {reason}"
                 + (' The core repair ticket it opened stays as it is.' if row['core_id'] else ''))
        c.commit(); c.close()
        flash('Owed core reopened')
        return back

    # ---------- vendor returns (two lists)
    @app.get('/vendor-returns')
    def vendor_list():
        typ = request.args.get('type', 'cores')
        if typ not in TYPES:
            typ = 'cores'
        t = TYPES[typ]
        shows = [(s.lower(), s) for s in t['statuses']] + [('all', 'All')]
        show = request.args.get('show', 'open')
        if show not in dict(shows):
            show = 'open'
        q = clean(request.args.get('q'), 80)
        where, args = ['kind=?'], [t['kind']]
        if show != 'all':
            where.append('status=?'); args.append(dict(shows)[show])
        if q:
            like = f'%{q}%'
            where.append('(code LIKE ? OR vendor LIKE ? OR serial LIKE ? OR model LIKE ? OR po LIKE ? OR rma LIKE ? OR credit_memo LIKE ? OR tracking LIKE ?)')
            args += [like] * 8
        c = conn()
        rows = c.execute(f"""SELECT * FROM vendor_items WHERE {' AND '.join(where)}
                             ORDER BY CASE status WHEN 'Open' THEN 0 WHEN 'Shipped' THEN 1 ELSE 2 END, COALESCE(item_date, created_at) ASC, id""",
                         args).fetchall()
        tally = {r[0]: r[1] for r in c.execute('SELECT status, COUNT(*) FROM vendor_items WHERE kind=? GROUP BY status', (t['kind'],))}
        open_n = {k: c.execute("SELECT COUNT(*) FROM vendor_items WHERE kind=? AND status IN ('Open','Shipped')", (v['kind'],)).fetchone()[0]
                  for k, v in TYPES.items()}
        vendors = [r[0] for r in c.execute("SELECT DISTINCT vendor FROM vendor_items WHERE COALESCE(vendor,'')<>'' ORDER BY vendor")]
        c.close()
        items = [vendor_view(r) for r in rows]
        form = g.pop('vendor_form', None) or {}
        return render(t['label'], mode='vendor_list', typ=typ, t=t, types=TYPES, items=items, show=show, shows=shows, q=q, tally=tally,
                      open_n=open_n, vendors=vendors, form=form, overdue_n=sum(1 for x in items if x['overdue']), today=date.today().isoformat())

    @app.post('/vendor-returns/new')
    def vendor_new():
        f = request.form
        typ = f.get('type') if f.get('type') in TYPES else 'cores'
        t = TYPES[typ]
        c = conn()

        def back(msg):
            c.close()
            flash(msg)
            g.vendor_form = f.to_dict()
            request.args = request.args.copy()
            request.args['type'] = typ
            return vendor_list(), 400
        vendor, model = clean(f.get('vendor'), 120), clean(f.get('model'), 200)
        if not vendor and t['kind'] == 'core':
            return back('Say which vendor we owe the core to.')
        if not model:
            return back('Say what the item is (item / model).')
        try:
            d = plain_date(f.get('item_date')) or date.today().isoformat()
            due = plain_date(f.get('due_date'))
        except ValueError:
            return back('Enter dates as a day (YYYY-MM-DD).')
        link = clean(f.get('link_code'), 40)
        if link and find_link(c, link)[0] is None:
            return back(f'No stock item or core with the code "{link}".')
        vid = create_vendor(c, t['kind'], vendor=vendor, po=clean(f.get('po'), 60), rma=clean(f.get('rma'), 60), model=model,
                            serial=clean(f.get('serial'), 120), item_date=d, due_date=due, notes=clean(f.get('notes'), 2000),
                            link_code=find_link(c, link)[1] if link else '', actor=actor_name())
        code = c.execute('SELECT code FROM vendor_items WHERE id=?', (vid,)).fetchone()[0]
        log_vendor(c, vid, 'Added' + (f' for {vendor}' if vendor else '') + (f', due {due}' if due else ''))
        c.commit(); c.close()
        flash(f'{code} added')
        return redirect(url_for('vendor_detail', vid=vid))

    def load_vendor(c, vid):
        row = c.execute('SELECT * FROM vendor_items WHERE id=?', (vid,)).fetchone()
        if row is None:
            c.close(); abort(404)
        return row

    @app.get('/vendor-returns/<int:vid>')
    def vendor_detail(vid):
        c = conn()
        row = load_vendor(c, vid)
        entries = c.execute('SELECT * FROM vendor_log WHERE item_id=? ORDER BY at DESC, id DESC', (vid,)).fetchall()
        link_url, link_code = find_link(c, row['link_code'])
        vendors = [r[0] for r in c.execute("SELECT DISTINCT vendor FROM vendor_items WHERE COALESCE(vendor,'')<>'' ORDER BY vendor")]
        c.close()
        typ = KIND_TYPE[row['kind']]
        return render(row['code'], mode='vendor_detail', v=vendor_view(row), typ=typ, t=TYPES[typ], entries=entries, link_url=link_url,
                      link_code=link_code, nexts=VENDOR_NEXT[row['kind']].get(row['status'], []), vendors=vendors, today=date.today().isoformat())

    @app.post('/vendor-returns/<int:vid>/edit')
    def vendor_edit(vid):
        c = conn()
        row = load_vendor(c, vid)
        back = redirect(url_for('vendor_detail', vid=vid))
        f = request.form
        try:
            new = {'vendor': clean(f.get('vendor'), 120), 'po': clean(f.get('po'), 60), 'rma': clean(f.get('rma'), 60),
                   'credit_memo': clean(f.get('credit_memo'), 60), 'model': clean(f.get('model'), 200), 'serial': clean(f.get('serial'), 120),
                   'tracking': clean(f.get('tracking'), 80), 'item_date': plain_date(f.get('item_date')) or (row['item_date'] or ''),
                   'due_date': plain_date(f.get('due_date')), 'notes': clean(f.get('notes'), 2000)}
        except ValueError:
            c.close(); flash('Enter dates as a day (YYYY-MM-DD).'); return back
        if not new['model']:
            c.close(); flash('The item / model can’t be empty.'); return back
        link = clean(f.get('link_code'), 40)
        if link:
            url, code = find_link(c, link)
            if url is None:
                c.close(); flash(f'No stock item or core with the code "{link}".'); return back
            new['link_code'] = code
        else:
            new['link_code'] = ''
        labels = {'vendor': 'vendor', 'po': 'PO #', 'rma': 'RMA #', 'credit_memo': 'credit memo #', 'model': 'item', 'serial': 'serial',
                  'tracking': 'tracking', 'item_date': 'date', 'due_date': 'due date', 'notes': 'notes', 'link_code': 'linked record'}
        changed = {k: v for k, v in new.items() if (row[k] or '') != (v or '')}
        if changed:
            c.execute('UPDATE vendor_items SET ' + ', '.join(f'{k}=?' for k in changed) + ', updated_at=? WHERE id=?',
                      [v or None for v in changed.values()] + [now_iso(), vid])
            log_vendor(c, vid, 'Updated ' + '; '.join('notes updated' if k == 'notes' else f"{labels[k]}: {row[k] or '—'} → {v or '—'}"
                                                      for k, v in changed.items()))
            c.commit()
        c.close()
        flash('Saved' if changed else 'No changes')
        return back

    @app.post('/vendor-returns/<int:vid>/status')
    def vendor_status(vid):
        c = conn()
        row = load_vendor(c, vid)
        back = redirect(url_for('vendor_detail', vid=vid))
        f = request.form
        to = f.get('to', '')
        allowed = [s for s, _ in VENDOR_NEXT[row['kind']].get(row['status'], [])]
        reopen = to == 'Open' and row['status'] != 'Open'
        if to not in allowed and not reopen:
            c.close(); flash('That step isn’t possible from here.'); return back
        note = clean(f.get('note'), 500)
        sets = {'status': to}
        if to == 'Shipped':
            tracking = clean(f.get('tracking'), 80) or (row['tracking'] or '')
            if not tracking:
                c.close(); flash('Enter the tracking number it went back with.'); return back
            sets['tracking'] = tracking
        if to == 'Credited':
            memo = clean(f.get('credit_memo'), 60) or (row['credit_memo'] or '')
            if not memo:
                c.close(); flash('Enter the vendor’s credit memo #.'); return back
            sets['credit_memo'] = memo
        if reopen and not note:
            c.close(); flash('Say why it’s being reopened.'); return back
        c.execute('UPDATE vendor_items SET ' + ', '.join(f'{k}=?' for k in sets) + ', updated_at=? WHERE id=?', [*sets.values(), now_iso(), vid])
        text = {'Shipped': f"Shipped, tracking {sets.get('tracking', '')}", 'Credited': f"Credited, credit memo {sets.get('credit_memo', '')}",
                'Closed': 'Closed', 'Open': f"Reopened (was {row['status']})"}[to]
        log_vendor(c, vid, text + (f'. {note}' if note else ''))
        c.commit(); c.close()
        flash({'Shipped': 'Marked shipped', 'Credited': 'Marked credited', 'Closed': 'Closed', 'Open': 'Reopened'}[to])
        return back
