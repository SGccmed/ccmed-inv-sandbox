"""Expected arrivals (v1.35): Shipping → Inbound.

    What's on its way to the office, entered before it arrives, so receiving is a confirmation:
      Purchase (PO)      stock or cores we bought: vendor, PO #, lines (CC stock or CR core, manufacturer, model, qty,
                         unit cost for cost roles), carrier / tracking, expected date
      Customer repair    a customer is shipping a unit in: customer, RMA (optional; blank = next on receiving),
                         manufacturer, model, serial
    Code EA-00001. Status Expected → Part received → Received, or Cancelled (reason). Receive (receive permission:
    Admin, SuperAdmin, Shipping) opens + New Inventory with one row per unit still expected, filled in from the
    arrival (each row carries arrival_line[]); saving the form ticks those units off and links the new codes.

    The Inbound tab also lists what's already tracked elsewhere and coming back: repairs Returning from Partner,
    open loans (due date), open owed cores, and cores At Vendor. Those are received on their own pages.

    Who: arrival_manage (SuperAdmin, Admin, Sales, Shipping) adds, edits and cancels; Receive needs `receive`.
"""
from datetime import date, datetime, timezone
from pathlib import Path

from flask import abort, flash, g, redirect, request, url_for

from auth import can, simple_page
from clients import resolve_client
import choices

SCHEMA = """
CREATE TABLE IF NOT EXISTS arrivals (
 id INTEGER PRIMARY KEY, code TEXT UNIQUE, kind TEXT NOT NULL, vendor TEXT, client_id INTEGER, customer TEXT, po TEXT, rma TEXT,
 carrier TEXT, tracking TEXT, expected_date TEXT, status TEXT NOT NULL DEFAULT 'Expected', notes TEXT,
 created_by TEXT, created_at TEXT NOT NULL, updated_at TEXT, closed_at TEXT, close_reason TEXT);
CREATE TABLE IF NOT EXISTS arrival_lines (
 id INTEGER PRIMARY KEY, arrival_id INTEGER NOT NULL, type TEXT NOT NULL, manufacturer TEXT, model TEXT, product_id INTEGER,
 serial TEXT, qty INTEGER NOT NULL DEFAULT 1, received_qty INTEGER NOT NULL DEFAULT 0, cost REAL, notes TEXT);
CREATE TABLE IF NOT EXISTS arrival_received (
 id INTEGER PRIMARY KEY, arrival_id INTEGER NOT NULL, line_id INTEGER, code TEXT, at TEXT NOT NULL, actor TEXT);
CREATE TABLE IF NOT EXISTS arrival_log (
 id INTEGER PRIMARY KEY, arrival_id INTEGER NOT NULL, at TEXT NOT NULL, actor TEXT, text TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_arrival_lines ON arrival_lines(arrival_id);
CREATE INDEX IF NOT EXISTS idx_arrival_received ON arrival_received(arrival_id);
"""
KINDS = {'purchase': 'Purchase (PO)', 'repair': 'Customer repair'}
OPEN = ('Expected', 'Part received')
MAX_LINES, MAX_QTY, MAX_ROWS = 10, 50, 60


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def clean(x, n=200):
    return ' '.join(str(x or '').split())[:n]


def ensure_inbound_schema(c):
    c.executescript(SCHEMA)


def log(c, aid, text, actor=None):
    c.execute('INSERT INTO arrival_log(arrival_id, at, actor, text) VALUES (?,?,?,?)',
              (aid, now_iso(), actor or (g.user['username'] if g.get('user') else 'system'), text))


def view(row):
    d = dict(row)
    try:
        exp = date.fromisoformat(str(row['expected_date'] or '')[:10])
    except ValueError:
        exp = None
    d['overdue'] = bool(exp and row['status'] in OPEN and exp < date.today())
    return d


def open_arrivals(c):
    rows = c.execute(f"""SELECT a.*, (SELECT COALESCE(SUM(qty),0) FROM arrival_lines l WHERE l.arrival_id=a.id) qty,
                         (SELECT COALESCE(SUM(received_qty),0) FROM arrival_lines l WHERE l.arrival_id=a.id) got,
                         (SELECT GROUP_CONCAT(COALESCE(l.manufacturer || ' ', '') || l.model, ', ') FROM arrival_lines l WHERE l.arrival_id=a.id) items
                         FROM arrivals a WHERE a.status IN ('Expected','Part received')
                         ORDER BY COALESCE(a.expected_date, '9999'), a.id""").fetchall()
    return [view(r) for r in rows]


def overdue_count(c):
    """v1.38: open arrivals whose expected date has passed (Home tile, red on the Inbound tab)."""
    return c.execute("""SELECT COUNT(*) FROM arrivals WHERE status IN ('Expected','Part received')
                         AND expected_date IS NOT NULL AND expected_date < ?""", (date.today().isoformat(),)).fetchone()[0]


def coming_back(c):
    """Things already tracked on their own pages that are on their way back (shown on the Inbound tab)."""
    out = {}
    out['loans'] = c.execute("""SELECT id, code, customer, model, serial, due_date FROM loaners WHERE status='Open' AND COALESCE(ship_status,'')<>'To ship'
                                ORDER BY COALESCE(due_date, '9999'), id""").fetchall()
    out['owed'] = c.execute("""SELECT id, code, customer, model, serial, due_date FROM owed_cores WHERE status='Open'
                               ORDER BY COALESCE(due_date, '9999'), id""").fetchall()
    out['vendor'] = c.execute("""SELECT id, inventory_code, product_raw, serial, vendor, vendor_po, stage_started_at FROM core_items
                                 WHERE stage='At Vendor' ORDER BY stage_started_at, id""").fetchall()
    return out


def prefill_rows(c, aid):
    """+ New Inventory rows for what's still expected on an arrival (None if it can't be received)."""
    a = c.execute('SELECT * FROM arrivals WHERE id=?', (aid,)).fetchone()
    if a is None or a['status'] not in OPEN:
        return None, None
    rows = []
    client = c.execute('SELECT client_code, name FROM clients WHERE id=?', (a['client_id'],)).fetchone() if a['client_id'] else None
    for l in c.execute('SELECT * FROM arrival_lines WHERE arrival_id=? ORDER BY id', (aid,)):
        for _ in range(max(0, l['qty'] - l['received_qty'])):
            if len(rows) >= MAX_ROWS:
                break
            note = ' · '.join(x for x in [f"PO {a['po']}" if a['po'] else '', f"from {a['vendor']}" if a['vendor'] else '', a['code']] if x)
            rows.append({'type': l['type'], 'manufacturer': l['manufacturer'] or '', 'product': l['model'] or '',
                         'product_id': str(l['product_id'] or ''), 'serial': (l['serial'] or '') if l['qty'] == 1 else '',
                         'cost': ('%.2f' % l['cost']) if l['cost'] is not None and can('view_cost') else '',
                         'notes': note, 'customer': f"{client['client_code']} · {client['name']}" if client else '',
                         'rma': a['rma'] or '', 'arrival_line': str(l['id'])})
    return a, rows


def mark_received(c, aid, received):
    """received = [(line_id, code)] from a saved + New Inventory form. Ticks units off and sets the status."""
    when, actor = now_iso(), g.user['username']
    codes = []
    for line_id, code in received:
        line = c.execute('SELECT * FROM arrival_lines WHERE id=? AND arrival_id=?', (line_id, aid)).fetchone()
        if line is None:
            continue
        c.execute('UPDATE arrival_lines SET received_qty=received_qty+1 WHERE id=?', (line_id,))
        c.execute('INSERT INTO arrival_received(arrival_id, line_id, code, at, actor) VALUES (?,?,?,?,?)', (aid, line_id, code, when, actor))
        codes.append(code)
    if not codes:
        return None
    left = c.execute('SELECT COALESCE(SUM(MAX(qty-received_qty,0)),0) FROM arrival_lines WHERE arrival_id=?', (aid,)).fetchone()[0]
    status = 'Received' if left <= 0 else 'Part received'
    c.execute('UPDATE arrivals SET status=?, updated_at=?, closed_at=? WHERE id=?', (status, when, when if status == 'Received' else None, aid))
    log(c, aid, f"Received {len(codes)}: {', '.join(codes)}" + (f' ({left} still expected)' if left > 0 else ''))
    return status


def read_lines(f, kind):
    """The line rows typed on the form: [{type, manufacturer, model, product_id, serial, qty, cost}], or raise ValueError."""
    lines = []
    types, makers, models = f.getlist('l_type'), f.getlist('l_manufacturer'), f.getlist('l_model')
    pids, serials, qtys, costs = f.getlist('product_id[]'), f.getlist('l_serial'), f.getlist('l_qty'), f.getlist('l_cost')
    for i in range(min(len(models), MAX_LINES)):
        model = clean(models[i], 200)
        if not model:
            continue
        typ = 'RP' if kind == 'repair' else (types[i] if i < len(types) and types[i] in ('CC', 'CR') else 'CC')
        maker, problem = choices.check_manufacturer(makers[i] if i < len(makers) else '')
        if problem:
            raise ValueError(f'Line {i + 1}: {problem}')
        try:
            qty = int((qtys[i] if i < len(qtys) else '') or 1)
        except ValueError:
            raise ValueError(f'Line {i + 1}: quantity must be a whole number.')
        if not 1 <= qty <= MAX_QTY or (kind == 'repair' and qty != 1):
            raise ValueError(f'Line {i + 1}: quantity must be 1–{MAX_QTY}' + (' (1 for a customer repair).' if kind == 'repair' else '.'))
        cost = None
        raw = (costs[i] if i < len(costs) else '').strip().replace('$', '').replace(',', '')
        if raw and can('view_cost'):
            try:
                cost = round(float(raw), 2)
            except ValueError:
                raise ValueError(f'Line {i + 1}: unit cost must be a number.')
            if cost < 0:
                raise ValueError(f'Line {i + 1}: unit cost can’t be negative.')
        pid = pids[i] if i < len(pids) else ''
        lines.append({'type': typ, 'manufacturer': maker or '', 'model': model, 'product_id': int(pid) if pid.isdigit() else None,
                      'serial': clean(serials[i] if i < len(serials) else '', 120), 'qty': qty, 'cost': cost})
    return lines


def raw_lines(f):
    """The line rows exactly as typed, to send the form back after a problem."""
    keys = ['type', 'manufacturer', 'model', 'product_id', 'serial', 'qty', 'cost']
    cols = {k: f.getlist('product_id[]' if k == 'product_id' else 'l_' + k) for k in keys}
    n = max((len(v) for v in cols.values()), default=0)
    return [{k: (cols[k][i] if i < len(cols[k]) else '') for k in keys} for i in range(n)]


def register_inbound_routes(app, conn, base_dir):
    body = (Path(base_dir) / 'inbound.html').read_text(encoding='utf-8')

    def render(title, **ctx):
        return simple_page(title, body, width=1150, **ctx)

    def form_page(form, status=200):
        lines = raw_lines(request.form) if request.method == 'POST' else []
        return render('New expected arrival', mode='form', form=form, kinds=KINDS, lines=lines, max_lines=MAX_LINES,
                      today=date.today().isoformat(), carriers=carriers()), status

    def carriers():
        from repairs import CARRIERS
        return CARRIERS

    @app.route('/shipping/arrivals/new', methods=['GET', 'POST'])
    def arrival_new():
        if request.method == 'GET':
            return form_page({'kind': request.args.get('kind', 'purchase')})
        f = request.form
        kind = f.get('kind') if f.get('kind') in KINDS else 'purchase'
        c = conn()
        try:
            client = None
            if kind == 'repair':
                client = resolve_client(c, f.get('customer'))
                if client is None:
                    return form_page(f.to_dict() | {'error': 'Pick the customer from the list.'}, 400)
            vendor = clean(f.get('vendor'), 120)
            if kind == 'purchase' and not vendor:
                return form_page(f.to_dict() | {'error': 'Say which vendor it comes from.'}, 400)
            try:
                lines = read_lines(f, kind)
                exp = clean(f.get('expected_date'), 10)
                if exp:
                    date.fromisoformat(exp)
            except ValueError as e:
                return form_page(f.to_dict() | {'error': str(e) if 'Line' in str(e) or 'quantity' in str(e) else 'Enter the expected date as a day.'}, 400)
            if not lines:
                return form_page(f.to_dict() | {'error': 'Add at least one item (model).'}, 400)
            rma = clean(f.get('rma'), 60)
            if rma and c.execute('SELECT 1 FROM customer_repairs WHERE rma=? COLLATE NOCASE', (rma,)).fetchone():
                return form_page(f.to_dict() | {'error': f'RMA {rma} is already used on a repair ticket.'}, 400)
            now = now_iso()
            aid = c.execute("""INSERT INTO arrivals(kind, vendor, client_id, customer, po, rma, carrier, tracking, expected_date, notes,
                               created_by, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                            (kind, vendor or None, client['id'] if client else None, client['name'] if client else None, clean(f.get('po'), 60) or None,
                             rma or None, clean(f.get('carrier'), 40) or None, clean(f.get('tracking'), 80) or None, exp or None,
                             clean(f.get('notes'), 1000) or None, g.user['username'], now, now)).lastrowid
            c.execute('UPDATE arrivals SET code=? WHERE id=?', (f'EA-{aid:05d}', aid))
            for l in lines:
                c.execute("""INSERT INTO arrival_lines(arrival_id, type, manufacturer, model, product_id, serial, qty, cost)
                             VALUES (?,?,?,?,?,?,?,?)""", (aid, l['type'], l['manufacturer'] or None, l['model'], l['product_id'], l['serial'] or None, l['qty'], l['cost']))
            n = sum(l['qty'] for l in lines)
            log(c, aid, f"Expected: {n} item{'s' if n != 1 else ''}" + (f" from {vendor}" if vendor else f" from {client['name']}") +
                (f", due {exp}" if exp else ''))
            c.commit()
        finally:
            c.close()
        flash(f'Expected arrival EA-{aid:05d} added')
        return redirect(url_for('arrival_detail', aid=aid))

    def load(c, aid):
        a = c.execute('SELECT * FROM arrivals WHERE id=?', (aid,)).fetchone()
        if a is None:
            c.close(); abort(404)
        return a

    @app.get('/shipping/arrivals/<int:aid>')
    def arrival_detail(aid):
        c = conn()
        a = load(c, aid)
        lines = c.execute('SELECT * FROM arrival_lines WHERE arrival_id=? ORDER BY id', (aid,)).fetchall()
        got = c.execute("""SELECT r.*, COALESCE((SELECT id FROM units WHERE inventory_code=r.code), 0) uid,
                           COALESCE((SELECT id FROM core_items WHERE inventory_code=r.code), 0) cid,
                           COALESCE((SELECT id FROM customer_repairs WHERE inventory_code=r.code), 0) rid
                           FROM arrival_received r WHERE arrival_id=? ORDER BY id""", (aid,)).fetchall()
        entries = c.execute('SELECT * FROM arrival_log WHERE arrival_id=? ORDER BY at DESC, id DESC', (aid,)).fetchall()
        client = c.execute('SELECT id, client_code, name FROM clients WHERE id=?', (a['client_id'],)).fetchone() if a['client_id'] else None
        c.close()
        return render(a['code'], mode='detail', a=view(a), lines=lines, got=got, entries=entries, client=client, kinds=KINDS,
                      open_states=OPEN, carriers=carriers())

    @app.post('/shipping/arrivals/<int:aid>/edit')
    def arrival_edit(aid):
        c = conn()
        a = load(c, aid)
        back = redirect(url_for('arrival_detail', aid=aid))
        f = request.form
        new = {'po': clean(f.get('po'), 60), 'carrier': clean(f.get('carrier'), 40), 'tracking': clean(f.get('tracking'), 80),
               'expected_date': clean(f.get('expected_date'), 10), 'notes': clean(f.get('notes'), 1000)}
        if a['kind'] == 'purchase':
            new['vendor'] = clean(f.get('vendor'), 120)
            if not new['vendor']:
                c.close(); flash('The vendor can’t be empty.'); return back
        try:
            if new['expected_date']:
                date.fromisoformat(new['expected_date'])
        except ValueError:
            c.close(); flash('Enter the expected date as a day.'); return back
        labels = {'po': 'PO #', 'carrier': 'carrier', 'tracking': 'tracking', 'expected_date': 'expected', 'notes': 'notes', 'vendor': 'vendor'}
        changed = {k: v for k, v in new.items() if (a[k] or '') != v}
        if changed:
            c.execute('UPDATE arrivals SET ' + ', '.join(f'{k}=?' for k in changed) + ', updated_at=? WHERE id=?',
                      [v or None for v in changed.values()] + [now_iso(), aid])
            log(c, aid, 'Updated ' + '; '.join('notes' if k == 'notes' else f"{labels[k]}: {a[k] or '—'} → {v or '—'}" for k, v in changed.items()))
            c.commit()
        c.close()
        flash('Saved' if changed else 'No changes')
        return back

    @app.post('/shipping/arrivals/<int:aid>/cancel')
    def arrival_cancel(aid):
        c = conn()
        a = load(c, aid)
        back = redirect(url_for('arrival_detail', aid=aid))
        reason = clean(request.form.get('reason'), 500)
        if a['status'] not in OPEN:
            c.close(); flash('Only an expected arrival can be cancelled.'); return back
        if not reason:
            c.close(); flash('Say why it’s cancelled (e.g. order cancelled, partly received and the rest isn’t coming).'); return back
        c.execute("UPDATE arrivals SET status='Cancelled', close_reason=?, closed_at=?, updated_at=? WHERE id=?", (reason, now_iso(), now_iso(), aid))
        log(c, aid, f'Cancelled. Reason: {reason}')
        c.commit(); c.close()
        flash(f"{a['code']} cancelled")
        return back
