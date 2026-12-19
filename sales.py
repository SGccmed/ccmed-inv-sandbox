"""Selling stock and sending it out (v1.36): the going-out half of inventory.

    Stock statuses (owner's calls, Dec 18): an Active stock item is for sale. The exceptions carry a mark
    (table stock_marks, one per item):
      Reserved       held for a customer (customer, rep, hold until, note); can't be sold to anyone else or loaned out.
                     A hold past its date shows as expired but isn't cleared by itself.
      Not for sale   kept back with a reason (parts, demo, loaner, ...); can still be loaned out.
    Sold           Record a sale on the Sales page (v1.37; on the item page in v1.36): pick the item, customer, price, sale date, invoice #, customer PO, rep, ship to,
                   and Ship or Customer picks it up. The item becomes Sold archive and the sale gets a code SL-00001.
                     Ship       the sale waits in Shipping → Outbound (To ship) with its shelf; Shipping prints the
                                packing slip (never prices) and marks it Shipped with carrier + tracking.
                     Pick up    skips Shipping: the sale is Picked up at once.
    Returned       a return (Sales page: pick the sold item; or the sale's own page), or a cancelled sale, puts the item back on a shelf as Active, with a reason; the sale is
                   kept, marked Returned.

    Who: sale_manage (SuperAdmin, Admin, Sales) records sales, holds, Not for sale and returns, and is the only role
    that sees prices and invoice numbers. outbound_ship (SuperAdmin, Admin, Shipping) marks sales shipped. A sale's page
    and packing slip need shipping_view (no prices unless sale_manage). Everything lands in the item's Product history.
"""
from datetime import date, datetime, timezone
from pathlib import Path

from flask import abort, flash, g, redirect, render_template_string, request, url_for
from markupsafe import Markup

from auth import can, simple_page
from clients import resolve_client
import choices

SCHEMA = """
CREATE TABLE IF NOT EXISTS sales (
 id INTEGER PRIMARY KEY, code TEXT UNIQUE, unit_id INTEGER NOT NULL, client_id INTEGER, customer TEXT, rep TEXT,
 price REAL, sale_date TEXT, invoice TEXT, po TEXT, delivery TEXT NOT NULL DEFAULT 'ship', ship_to TEXT,
 status TEXT NOT NULL DEFAULT 'To ship', carrier TEXT, tracking TEXT, shipped_at TEXT, shipped_by TEXT,
 returned_at TEXT, return_reason TEXT, notes TEXT, created_by TEXT, created_at TEXT NOT NULL, updated_at TEXT);
CREATE TABLE IF NOT EXISTS stock_marks (
 unit_id INTEGER PRIMARY KEY, kind TEXT NOT NULL, client_id INTEGER, customer TEXT, rep TEXT, hold_until TEXT,
 reason TEXT, actor TEXT, at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sale_log (
 id INTEGER PRIMARY KEY, unit_id INTEGER, sale_id INTEGER, at TEXT NOT NULL, actor TEXT, text TEXT NOT NULL, public_text TEXT);
CREATE INDEX IF NOT EXISTS idx_sales_unit ON sales(unit_id);
CREATE INDEX IF NOT EXISTS idx_sales_status ON sales(status);
CREATE INDEX IF NOT EXISTS idx_sale_log_unit ON sale_log(unit_id);
CREATE INDEX IF NOT EXISTS idx_sale_log_sale ON sale_log(sale_id);
"""
OPEN = ('To ship',)
DONE = ('Shipped', 'Picked up')
SHOW = [('open', 'To ship'), ('done', 'Shipped / picked up'), ('returned', 'Returned'), ('all', 'All')]
MARKS = {'reserved': 'Reserved', 'nfs': 'Not for sale'}


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def clean(x, n=200):
    return ' '.join(str(x or '').split())[:n]


def ensure_sales_schema(c):
    c.executescript(SCHEMA)


def actor():
    return g.user['username'] if g.get('user') else 'system'


def log(c, text, unit_id=None, sale_id=None, public=None):
    """public = the same line without price or invoice # (what roles without sale_manage see); None = nothing private."""
    c.execute('INSERT INTO sale_log(unit_id, sale_id, at, actor, text, public_text) VALUES (?,?,?,?,?,?)',
              (unit_id, sale_id, now_iso(), actor(), text, public))


def shown(entry):
    """A log line as the signed-in person may see it."""
    return entry['text'] if can('sale_manage') or not entry['public_text'] else entry['public_text']


def money(text):
    text = (text or '').strip().replace('$', '').replace(',', '')
    if not text:
        raise ValueError('Enter the sale price.')
    try:
        n = round(float(text), 2)
    except ValueError:
        raise ValueError('The price must be a number, e.g. 1250.00.')
    if n < 0:
        raise ValueError("The price can't be negative.")
    return n


def a_date(text, label, required=False):
    text = (text or '').strip()
    if not text:
        if required:
            raise ValueError(f'Enter the {label}.')
        return None
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        raise ValueError(f'The {label} is not a date.')


def mark_for(c, uid):
    return c.execute('SELECT * FROM stock_marks WHERE unit_id=?', (uid,)).fetchone()


def marks_map(c):
    """Every Reserved / Not for sale mark by item id (the stock list shows them as a second pill)."""
    today = date.today().isoformat()
    return {r['unit_id']: dict(r, label=MARKS.get(r['kind'], r['kind']), expired=bool(r['hold_until'] and r['hold_until'] < today))
            for r in c.execute('SELECT * FROM stock_marks')}


def latest_sale(c, uid):
    return c.execute('SELECT * FROM sales WHERE unit_id=? ORDER BY id DESC LIMIT 1', (uid,)).fetchone()


def to_ship(c):
    """Sales waiting in Shipping → Outbound, oldest first, with the item and its shelf."""
    return c.execute("""SELECT s.*, u.inventory_code, u.product_raw, u.serial, u.manufacturer, u.condition, u.dom,
                               COALESCE(u.physical_location, u.location_raw) shelf
                        FROM sales s JOIN units u ON u.id=s.unit_id WHERE s.status='To ship'
                        ORDER BY s.sale_date, s.id""").fetchall()


def recently_shipped(c, days=14):
    return c.execute("""SELECT s.*, u.inventory_code, u.product_raw, u.serial, u.manufacturer FROM sales s JOIN units u ON u.id=s.unit_id
                        WHERE s.status='Shipped' AND s.shipped_at >= datetime('now', ?) ORDER BY s.shipped_at DESC""",
                     (f'-{int(days)} days',)).fetchall()


def to_ship_count(c):
    return c.execute("SELECT COUNT(*) FROM sales WHERE status='To ship'").fetchone()[0]


def history_events(c, uid):
    """Lines for the item's Product history (history.timeline): (when, title, detail, url)."""
    out = []
    for x in c.execute('SELECT l.*, s.code FROM sale_log l LEFT JOIN sales s ON s.id=l.sale_id WHERE l.unit_id=? ORDER BY l.id', (uid,)):
        out.append((x['at'], shown(x), f"by {x['actor']}" if x['actor'] else '', f"/sales/{x['sale_id']}" if x['sale_id'] else ''))
    return out


def sale_line(s, prices):
    bits = [f"Sold to {s['customer'] or 'a customer'} ({s['code']})"]
    if prices:
        if s['price'] is not None:
            bits.append(f"${s['price']:,.2f}")
        if s['invoice']:
            bits.append(f"invoice {s['invoice']}")
    return ' · '.join(bits)


def register_sales_routes(app, conn, base_dir):
    body = (Path(base_dir) / 'sales.html').read_text(encoding='utf-8')
    from repairs import CARRIERS, NO_TRACKING, tracking_url
    from loaners import staff_reps, rep_name

    def page(title, **ctx):
        return simple_page(title, body, width=1100, can=can, carriers=CARRIERS, no_tracking=NO_TRACKING,
                           tracking_url=tracking_url, today=date.today().isoformat(), **ctx)

    def sale_box(unit):
        """A read-only Sale line on a stock item page (dashboard.html) since v1.37: what it was sold or held as, linking to
        the Sales page, where everything is done."""
        if unit is None or not (can('sale_manage') or can('shipping_view')):
            return ''
        c = conn()
        try:
            uid = unit['id']
            mark = mark_for(c, uid)
            sale = latest_sale(c, uid)
            names = {}
            if mark and mark['rep']:
                names[mark['rep']] = rep_name(c, mark['rep'])
        finally:
            c.close()
        if not (mark or sale):
            return ''
        return Markup(render_template_string(body, mode='box', u=unit, mark=dict(mark) if mark else None, sale=sale,
                                             names=names, can=can, today=date.today().isoformat(), MARKS=MARKS))

    app.jinja_env.globals['sale_box'] = sale_box

    # ---- Item pickers on the Sales page (v1.37): a CC- code or serial, picked from a list of the items that qualify ----
    OPEN_CORE = """EXISTS (SELECT 1 FROM core_items k WHERE k.source_unit_id=u.id
                   AND k.stage NOT IN ('Converted to Stock','Returned to Stock','Archived','Voided'))"""

    def label(u):
        return ' · '.join(x for x in [u['inventory_code'] or f"#{u['id']}", u['product_raw'] or '',
                                      f"S/N {u['serial']}" if u['serial'] else ''] if x)

    def parts(u):
        """What the Manufacturer → Model → item picker shows (v1.39): condition · DOM · serial · code."""
        mfr = (u['manufacturer'] or '').strip() or 'Other'
        model = (u['product_raw'] or '').strip()
        if model.lower().startswith(mfr.lower() + ' '):
            model = model[len(mfr) + 1:]
        cond = (u['condition'] or '').replace(' (inferred)', '') or 'Unspecified'
        return dict(mfr=mfr, model=model or '(no model)',
                    pick=' · '.join(x for x in [cond, f"DOM {u['dom']}" if u['dom'] else '', f"S/N {u['serial']}" if u['serial'] else 'no S/N',
                                                 u['inventory_code'] or f"#{u['id']}"] if x))

    def pools(c):
        """The three pick lists: for sale (Active, not Not for sale, not in repair), markable (in stock or out on loan /
        rental), and sold (its latest sale isn't returned). Each row: id, label, note."""
        forsale = [dict(id=u['id'], label=label(u), note=f"reserved for {u['held_for']}" if u['held_for'] else '', **parts(u))
                   for u in c.execute(f"""SELECT u.*, m.customer held_for FROM units u LEFT JOIN stock_marks m ON m.unit_id=u.id
                                          WHERE u.status='Active' AND u.voided_at IS NULL AND COALESCE(m.kind,'')<>'nfs'
                                          AND NOT {OPEN_CORE} ORDER BY u.inventory_code, u.id""")]
        markable = [dict(id=u['id'], label=label(u), note=u['status'] if u['status'] != 'Active' else '', **parts(u))
                    for u in c.execute("""SELECT u.* FROM units u LEFT JOIN stock_marks m ON m.unit_id=u.id
                                          WHERE u.status IN ('Active','On loan','Rental') AND u.voided_at IS NULL AND m.unit_id IS NULL
                                          ORDER BY u.inventory_code, u.id""")]
        sold = [dict(id=u['id'], label=label(u) + f" · {u['code']}", note=f"{u['customer'] or ''} · {u['sale_status']}", sale_id=u['sale_id'])
                for u in c.execute("""SELECT u.*, s.id sale_id, s.code, s.customer, s.status sale_status FROM sales s JOIN units u ON u.id=s.unit_id
                                      WHERE s.status<>'Returned' AND u.status='Sold archive'
                                      AND s.id=(SELECT MAX(id) FROM sales x WHERE x.unit_id=u.id) ORDER BY s.id DESC""")]
        return {'forsale': forsale, 'markable': markable, 'sold': sold}

    def pick(c, text, pool):
        """The pool row for what was typed or picked: the list's text, a CC- code, #id, or a serial. None if not in the pool."""
        text = ' '.join(str(text or '').split())
        if not text:
            return None
        by_id = {p['id']: p for p in pool}
        for p in pool:
            if p['label'].lower() == text.lower():
                return p
        first = text.split(' · ')[0].strip()
        if first.startswith('#') and first[1:].isdigit():
            return by_id.get(int(first[1:]))
        row = c.execute('SELECT id FROM units WHERE UPPER(inventory_code)=UPPER(?)', (first,)).fetchone()
        if row:
            return by_id.get(row['id'])
        hits = [r['id'] for r in c.execute('SELECT id FROM units WHERE UPPER(serial)=UPPER(?)', (first.replace('S/N ', ''),)) if r['id'] in by_id]
        return by_id.get(hits[0]) if len(hits) == 1 else None

    def is_admin_like():
        roles = set((g.user['roles'] or '').split(',')) if g.get('user') else set()
        return bool(roles & {'Admin', 'SuperAdmin'})

    def render_sales(form=None, panel=None, error=None, status=200):
        show = request.args.get('show', 'open')
        if show not in dict(SHOW):
            show = 'open'
        who = request.args.get('who') or ('all' if is_admin_like() else 'mine')
        if who not in ('mine', 'all'):
            who = 'mine'
        me = g.user['username']
        where = {'open': "s.status='To ship'", 'done': "s.status IN ('Shipped','Picked up')", 'returned': "s.status='Returned'", 'all': '1=1'}[show]
        params = []
        if who == 'mine':
            where += ' AND (s.rep=? OR s.created_by=?)'
            params = [me, me]
        c = conn()
        try:
            rows = c.execute(f"""SELECT s.*, u.inventory_code, u.product_raw, u.serial FROM sales s JOIN units u ON u.id=s.unit_id
                                 WHERE {where} ORDER BY s.sale_date DESC, s.id DESC LIMIT 500""", params).fetchall()
            mine_sql = ' WHERE (rep=? OR created_by=?)' if who == 'mine' else ''
            counts = {r['status']: r['n'] for r in c.execute('SELECT status, COUNT(*) n FROM sales' + mine_sql + ' GROUP BY status', params)}
            marks = c.execute("""SELECT m.*, u.inventory_code, u.product_raw, u.serial FROM stock_marks m JOIN units u ON u.id=m.unit_id
                                 ORDER BY m.kind DESC, COALESCE(m.hold_until, '9999'), m.at""").fetchall()
            reps = staff_reps(c)
            names = {r['username']: r['name'] for r in reps}
            lists = pools(c)
        finally:
            c.close()
        return page('Sales', mode='list', rows=rows, show=show, who=who, shows=SHOW, counts=counts, marks=marks, names=names, reps=reps,
                    form=form or {}, panel=panel, error=error, **lists), status

    @app.get('/sales')
    def sales_list():
        return render_sales(panel=request.args.get('open'))

    @app.post('/sales/new')
    def sales_new():
        f = request.form
        c = conn()
        try:
            p = pick(c, f.get('item'), pools(c)['forsale'])
            if p is None:
                raise ValueError('Pick the item from the list: in stock, not marked Not for sale, not in repair.')
            uid = p['id']
            client = resolve_client(c, f.get('customer'))
            if client is None:
                raise ValueError('Pick the customer from the list.')
            mark = mark_for(c, uid)
            if mark and mark['kind'] == 'reserved' and mark['client_id'] and mark['client_id'] != client['id']:
                raise ValueError(f"That item is reserved for {mark['customer']}. Clear the hold first to sell it to someone else.")
            price = money(f.get('price'))
            sale_date = a_date(f.get('sale_date'), 'sale date') or date.today().isoformat()
            delivery = 'pickup' if f.get('delivery') == 'pickup' else 'ship'
            ship_to = (f.get('ship_to') or '').strip()[:500] or (client['shipping_address'] or client['billing_address'] or '')
            rep = clean(f.get('rep'), 60) or None
            if rep and rep not in {r['username'] for r in staff_reps(c)}:
                raise ValueError('Pick the rep from the list.')
        except ValueError as e:
            c.close()
            return render_sales(form=f, panel='sell', error=str(e), status=400)
        now = now_iso()
        status = 'Picked up' if delivery == 'pickup' else 'To ship'
        try:
            c.execute('BEGIN IMMEDIATE')
            cur = c.execute("""INSERT INTO sales(unit_id, client_id, customer, rep, price, sale_date, invoice, po, delivery, ship_to, status,
                                 shipped_at, shipped_by, notes, created_by, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                            (uid, client['id'], client['name'], rep, price, sale_date, clean(f.get('invoice'), 60) or None,
                             clean(f.get('po'), 60) or None, delivery, ship_to or None, status,
                             now if delivery == 'pickup' else None, actor() if delivery == 'pickup' else None,
                             (f.get('notes') or '').strip()[:2000] or None, actor(), now, now))
            sid = cur.lastrowid
            code = f'SL-{sid:05d}'
            c.execute('UPDATE sales SET code=? WHERE id=?', (code, sid))
            c.execute("UPDATE units SET status='Sold archive' WHERE id=?", (uid,))
            c.execute('DELETE FROM stock_marks WHERE unit_id=?', (uid,))
            s = c.execute('SELECT * FROM sales WHERE id=?', (sid,)).fetchone()
            log(c, sale_line(s, True), uid, sid, public=sale_line(s, False))
            if delivery == 'pickup':
                log(c, f'Picked up by the customer ({code})', uid, sid)
            c.commit()
        except Exception:
            c.rollback()
            c.close()
            raise
        c.close()
        flash(f'Sold as {code}. ' + ('Marked picked up.' if delivery == 'pickup' else "It's in Shipping → Outbound, waiting to ship."))
        return redirect(url_for('sale_detail', sid=sid))

    @app.post('/sales/mark')
    def sales_mark():
        f = request.form
        kind = f.get('kind')
        c = conn()
        try:
            p = pick(c, f.get('item'), pools(c)['markable'])
            if p is None:
                raise ValueError('Pick the item from the list (in stock or out on loan, and not already reserved or marked).')
            uid = p['id']
            status = c.execute('SELECT status FROM units WHERE id=?', (uid,)).fetchone()['status']
            if kind == 'reserved':
                if status != 'Active':
                    raise ValueError('Only an item in stock (Active) can be reserved.')
                client = resolve_client(c, f.get('customer'))
                if client is None:
                    raise ValueError('Pick the customer the item is held for.')
                until = a_date(f.get('hold_until'), 'hold-until date')
                rep = clean(f.get('rep'), 60) or None
                if rep and rep not in {r['username'] for r in staff_reps(c)}:
                    raise ValueError('Pick the rep from the list.')
            elif kind == 'nfs':
                if not clean(f.get('reason'), 300):
                    raise ValueError('Say why it is not for sale (e.g. loaner, demo, kept for parts).')
            else:
                raise ValueError('Pick Reserve or Not for sale.')
        except ValueError as e:
            c.close()
            return render_sales(form=f, panel='mark', error=str(e), status=400)
        note = clean(f.get('reason'), 300) or None
        if kind == 'reserved':
            c.execute('INSERT INTO stock_marks(unit_id, kind, client_id, customer, rep, hold_until, reason, actor, at) VALUES (?,?,?,?,?,?,?,?,?)',
                      (uid, 'reserved', client['id'], client['name'], rep, until, note, actor(), now_iso()))
            log(c, f"Reserved for {client['name']}" + (f' until {until}' if until else '') + (f' · {note}' if note else ''), uid)
            msg = f"{p['label'].split(' · ')[0]} reserved for {client['name']}."
        else:
            c.execute('INSERT INTO stock_marks(unit_id, kind, reason, actor, at) VALUES (?,?,?,?,?)', (uid, 'nfs', note, actor(), now_iso()))
            log(c, 'Marked Not for sale: ' + note, uid)
            msg = f"{p['label'].split(' · ')[0]} marked Not for sale."
        c.commit()
        c.close()
        flash(msg)
        return redirect(url_for('sales_list') + '#marks')

    @app.post('/sales/clear/<int:uid>')
    def sales_clear(uid):
        c = conn()
        mark = mark_for(c, uid)
        if mark:
            c.execute('DELETE FROM stock_marks WHERE unit_id=?', (uid,))
            reason = clean(request.form.get('reason'), 300)
            label_ = f"Hold for {mark['customer']} cleared" if mark['kind'] == 'reserved' else 'Not for sale cleared'
            log(c, label_ + (f' · {reason}' if reason else ''), uid)
            c.commit()
            flash(label_ + '. The item is for sale again.')
        c.close()
        return redirect(url_for('sales_list') + '#marks')

    @app.post('/sales/return')
    def sales_return_pick():
        f = request.form
        c = conn()
        p = pick(c, f.get('item'), pools(c)['sold'])
        if p is None:
            c.close()
            return render_sales(form=f, panel='return', error='Pick the item from the list of sold items.', status=400)
        msg = do_return(c, p['sale_id'], f)
        c.close()
        if msg:
            return render_sales(form=f, panel='return', error=msg, status=400)
        return redirect(url_for('sale_detail', sid=p['sale_id']))

    def do_return(c, sid, f):
        """Return or cancel a sale. Returns an error message, or None when done (and flashes the result)."""
        s = c.execute('SELECT * FROM sales WHERE id=?', (sid,)).fetchone()
        u = c.execute('SELECT * FROM units WHERE id=?', (s['unit_id'],)).fetchone()
        reason = clean(f.get('reason'), 500)
        shelf = choices.location(f.get('location'))
        if s['status'] == 'Returned':
            return 'This sale was already returned.'
        if u is None or u['status'] != 'Sold archive':
            return 'The item is no longer marked sold, so it cannot be returned from this sale.'
        if not reason:
            return 'Say why it came back (or why the sale is cancelled).'
        if not shelf or shelf in choices.STATUS_LOCATIONS:
            return 'Pick the shelf it goes back to.'
        now = now_iso()
        was = s['status']
        try:
            c.execute('BEGIN IMMEDIATE')
            c.execute("UPDATE sales SET status='Returned', returned_at=?, return_reason=?, updated_at=? WHERE id=?", (now, reason, now, sid))
            c.execute('INSERT INTO movements(unit_id,old_location,new_location,note,actor) VALUES (?,?,?,?,?)',
                      (u['id'], u['physical_location'], shelf, f"Returned from sale {s['code']}", actor()))
            c.execute("UPDATE units SET status='Active', physical_location=? WHERE id=?", (shelf, u['id']))
            log(c, f"{s['code']} {'cancelled before shipping' if was == 'To ship' else 'returned by the customer'} · {reason}", u['id'], sid)
            c.commit()
        except Exception:
            c.rollback()
            raise
        flash(f"{s['code']} returned. The item is back in stock on {shelf}.")
        return None

    @app.get('/sales/<int:sid>')
    def sale_detail(sid):
        c = conn()
        try:
            s = c.execute("""SELECT s.*, u.inventory_code, u.product_raw, u.serial, u.manufacturer, u.status unit_status,
                                    COALESCE(u.physical_location, u.location_raw) shelf
                             FROM sales s JOIN units u ON u.id=s.unit_id WHERE s.id=?""", (sid,)).fetchone()
            if s is None:
                abort(404)
            entries = c.execute('SELECT * FROM sale_log WHERE sale_id=? ORDER BY id DESC', (sid,)).fetchall()
            reps = staff_reps(c) if can('sale_manage') else []
            rep = rep_name(c, s['rep']) if s['rep'] else ''
        finally:
            c.close()
        entries = [dict(e, text=shown(e)) for e in entries]
        return page(s['code'], mode='detail', s=s, log=entries, reps=reps, rep=rep)

    @app.post('/sales/<int:sid>/edit')
    def sale_edit(sid):
        c = conn()
        s = c.execute('SELECT * FROM sales WHERE id=?', (sid,)).fetchone()
        if s is None:
            c.close()
            abort(404)
        f = request.form
        try:
            if s['status'] == 'Returned':
                raise ValueError('A returned sale can no longer be changed.')
            new = {'price': money(f.get('price')), 'invoice': clean(f.get('invoice'), 60) or None, 'po': clean(f.get('po'), 60) or None,
                   'sale_date': a_date(f.get('sale_date'), 'sale date', True), 'ship_to': (f.get('ship_to') or '').strip()[:500] or None,
                   'rep': clean(f.get('rep'), 60) or None, 'notes': (f.get('notes') or '').strip()[:2000] or None}
            if new['rep'] and new['rep'] not in {r['username'] for r in staff_reps(c)}:
                raise ValueError('Pick the rep from the list.')
        except ValueError as e:
            c.close()
            flash(str(e))
            return redirect(url_for('sale_detail', sid=sid))
        labels = {'price': 'price', 'invoice': 'invoice #', 'po': 'customer PO', 'sale_date': 'sale date', 'ship_to': 'ship to', 'rep': 'rep', 'notes': 'notes'}
        changed, public = [], []
        for k, v in new.items():
            if (s[k] or None) != v:
                if k == 'price':
                    changed.append(f"price ${s['price'] or 0:,.2f} → ${v:,.2f}")
                elif k in ('notes', 'ship_to'):
                    changed.append(labels[k])
                else:
                    changed.append(f"{labels[k]} {s[k] or '—'} → {v or '—'}")
                if k not in ('price', 'invoice'):
                    public.append(changed[-1])
        if changed:
            c.execute('UPDATE sales SET price=?, invoice=?, po=?, sale_date=?, ship_to=?, rep=?, notes=?, updated_at=? WHERE id=?',
                      (new['price'], new['invoice'], new['po'], new['sale_date'], new['ship_to'], new['rep'], new['notes'], now_iso(), sid))
            # the sale's own log keeps the full line; the item's history gets it without prices for other roles (history_events)
            log(c, f"{s['code']} changed: " + ' · '.join(changed), s['unit_id'], sid,
                public=f"{s['code']} changed: " + (' · '.join(public) if public else 'sale details'))
            c.commit()
            flash('Sale updated.')
        c.close()
        return redirect(url_for('sale_detail', sid=sid))

    @app.post('/sales/<int:sid>/ship')
    def sale_ship(sid):
        c = conn()
        s = c.execute('SELECT * FROM sales WHERE id=?', (sid,)).fetchone()
        if s is None:
            c.close()
            abort(404)
        back = request.form.get('back') or url_for('sale_detail', sid=sid)
        if not back.startswith('/'):
            back = url_for('sale_detail', sid=sid)
        carrier = request.form.get('carrier', '')
        tracking = clean(request.form.get('tracking'), 80)
        if s['status'] != 'To ship':
            msg = f"{s['code']} is already {s['status'].lower()}."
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
        status = 'Picked up' if carrier == 'Customer pickup' else 'Shipped'
        c.execute('UPDATE sales SET status=?, carrier=?, tracking=?, shipped_at=?, shipped_by=?, updated_at=? WHERE id=?',
                  (status, carrier, tracking or None, now_iso(), actor(), now_iso(), sid))
        log(c, f"{s['code']} {status.lower()}" + (f' · {carrier}' if status == 'Shipped' else '') + (f' {tracking}' if tracking else ''),
            s['unit_id'], sid)
        c.commit()
        rep = c.execute('SELECT email, active FROM users WHERE username=?', (s['rep'],)).fetchone() if s['rep'] else None
        unit_row = c.execute('SELECT inventory_code, product_raw, serial FROM units WHERE id=?', (s['unit_id'],)).fetchone()
        c.close()
        if rep and rep['email'] and rep['active'] and status == 'Shipped':
            # v1.38: tell the sales rep their sale is on its way (staff only; the customer is never emailed)
            import mail
            from markupsafe import escape
            item = ' '.join(x for x in [unit_row['inventory_code'], unit_row['product_raw']] if x) if unit_row else ''
            body = (f"<p>Your sale <b>{escape(s['code'])}</b> to <b>{escape(s['customer'] or '')}</b> shipped.</p>"
                    f"<p>{escape(item)}{' · S/N ' + escape(unit_row['serial']) if unit_row and unit_row['serial'] else ''}<br>"
                    f"{escape(carrier)}{' · tracking ' + escape(tracking) if tracking else ''}</p>")
            mail.send_later(conn, [rep['email']], f"Shipped: {s['code']} to {s['customer'] or ''}",
                            mail.wrap('Your sale shipped', body, request.host_url.rstrip('/') + f'/sales/{sid}', 'Open the sale'),
                            'sale shipped', actor())
        flash(f"{s['code']} marked {status.lower()}.")
        return redirect(back)

    @app.post('/sales/<int:sid>/return')
    def sale_return(sid):
        c = conn()
        if c.execute('SELECT 1 FROM sales WHERE id=?', (sid,)).fetchone() is None:
            c.close()
            abort(404)
        msg = do_return(c, sid, request.form)
        c.close()
        if msg:
            flash(msg)
        return redirect(url_for('sale_detail', sid=sid))

    @app.get('/sales/<int:sid>/slip')
    def sale_slip(sid):
        c = conn()
        try:
            s = c.execute("""SELECT s.*, u.inventory_code, u.product_raw, u.serial, u.manufacturer FROM sales s
                             JOIN units u ON u.id=s.unit_id WHERE s.id=?""", (sid,)).fetchone()
            if s is None:
                abort(404)
            client = c.execute('SELECT * FROM clients WHERE id=?', (s['client_id'],)).fetchone() if s['client_id'] else None
            contact = c.execute('SELECT * FROM client_contacts WHERE client_id=? AND active=1 ORDER BY is_primary DESC, id LIMIT 1', (s['client_id'],)).fetchone() if s['client_id'] else None
        finally:
            c.close()
        # A page of its own (no sidebar), made to print. Never shows a price.
        return render_template_string(body, mode='slip', s=s, client=client, contact=contact, today=date.today().isoformat(),
                                      doc=dict(label='Sale', back=f'/sales/{sid}', note=''))

    def slip_for(kind, row, client):
        """v1.39: the same packing slip for a loaner or a customer repair going back (no prices on either)."""
        c = conn()
        try:
            contact = c.execute('SELECT * FROM client_contacts WHERE client_id=? AND active=1 ORDER BY is_primary DESC, id LIMIT 1',
                                (client['id'],)).fetchone() if client else None
        finally:
            c.close()
        return render_template_string(body, mode='slip', s=row, client=client, contact=contact, today=date.today().isoformat(), doc=kind)

    @app.get('/loaners/<int:lid>/slip')
    def loaner_slip(lid):
        c = conn()
        try:
            l = c.execute("""SELECT l.*, u.inventory_code, u.product_raw, u.manufacturer, u.serial unit_serial, r.inventory_code ticket_code, r.rma
                             FROM loaners l LEFT JOIN units u ON u.id=l.unit_id LEFT JOIN customer_repairs r ON r.id=l.repair_id
                             WHERE l.id=?""", (lid,)).fetchone()
            if l is None:
                abort(404)
            client = c.execute('SELECT * FROM clients WHERE id=?', (l['client_id'],)).fetchone() if l['client_id'] else None
        finally:
            c.close()
        row = dict(code=l['code'], sale_date=l['out_date'], po='', customer=l['customer'],
                   ship_to=(client['shipping_address'] or client['billing_address']) if client else '', manufacturer=l['manufacturer'] or '',
                   product_raw=l['product_raw'] or l['model'] or '', serial=l['unit_serial'] or l['serial'], inventory_code=l['inventory_code'] or '')
        note = 'Loaner while your unit is in repair' + (f" ({l['ticket_code'] or l['rma']})" if l['repair_id'] else '') + \
               (f"; please return it by {l['due_date']}" if l['due_date'] else '; please return it when your unit is back')
        return slip_for(dict(label='Loaner', back=f'/loaners/{lid}', note=note), row, client)

    @app.get('/repairs/<int:rid>/slip')
    def repair_slip(rid):
        c = conn()
        try:
            r = c.execute('SELECT * FROM customer_repairs WHERE id=?', (rid,)).fetchone()
            if r is None:
                abort(404)
            client = c.execute('SELECT * FROM clients WHERE id=?', (r['client_id'],)).fetchone() if r['client_id'] else None
        finally:
            c.close()
        row = dict(code=r['inventory_code'] or r['rma'], sale_date=date.today().isoformat(), po=r['customer_po'] if 'customer_po' in r.keys() else '',
                   customer=r['customer'], ship_to=(client['shipping_address'] or client['billing_address']) if client else '',
                   manufacturer=r['manufacturer'] or '', product_raw=r['model'] or '', serial=r['serial'], inventory_code=r['rma'] or '')
        return slip_for(dict(label='Repair', back=f'/repairs/{rid}', note=f"Your unit, returned after repair (RMA {r['rma']})" if r['rma'] else 'Your unit, returned after repair'),
                        row, client)
