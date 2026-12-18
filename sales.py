"""Selling stock and sending it out (v1.36): the going-out half of inventory.

    Stock statuses (owner's calls, Dec 18): an Active stock item is for sale. The exceptions carry a mark
    (table stock_marks, one per item):
      Reserved       held for a customer (customer, rep, hold until, note); can't be sold to anyone else or loaned out.
                     A hold past its date shows as expired but isn't cleared by itself.
      Not for sale   kept back with a reason (parts, demo, loaner, ...); can still be loaned out.
    Sold           Record a sale on the item page: customer, price, sale date, invoice #, customer PO, rep, ship to,
                   and Ship or Customer picks it up. The item becomes Sold archive and the sale gets a code SL-00001.
                     Ship       the sale waits in Shipping → Outbound (To ship) with its shelf; Shipping prints the
                                packing slip (never prices) and marks it Shipped with carrier + tracking.
                     Pick up    skips Shipping: the sale is Picked up at once.
    Returned       a return (or a cancelled sale) puts the item back on a shelf as Active, with a reason; the sale is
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
    return c.execute("""SELECT s.*, u.inventory_code, u.product_raw, u.serial, u.manufacturer,
                               COALESCE(u.physical_location, u.location_raw) shelf
                        FROM sales s JOIN units u ON u.id=s.unit_id WHERE s.status='To ship'
                        ORDER BY s.sale_date, s.id""").fetchall()


def recently_shipped(c, days=14):
    return c.execute("""SELECT s.*, u.inventory_code, u.product_raw, u.serial FROM sales s JOIN units u ON u.id=s.unit_id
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
        """The Sale box on a stock item page (dashboard.html): Record a sale, Reserve, Not for sale, or the sale it went to."""
        if unit is None or not (can('sale_manage') or can('shipping_view')):
            return ''
        c = conn()
        try:
            uid = unit['id']
            mark = mark_for(c, uid)
            sale = latest_sale(c, uid)
            in_repair = c.execute("""SELECT inventory_code FROM core_items WHERE source_unit_id=?
                                     AND stage NOT IN ('Converted to Stock','Returned to Stock','Archived','Voided')""", (uid,)).fetchone()
            reps = staff_reps(c) if can('sale_manage') else []
            names = {r['username']: r['name'] for r in reps}
            if mark and mark['rep'] and mark['rep'] not in names:
                names[mark['rep']] = rep_name(c, mark['rep'])
        finally:
            c.close()
        if not (can('sale_manage') or mark or sale):
            return ''
        return Markup(render_template_string(body, mode='box', u=unit, mark=dict(mark) if mark else None, sale=sale, reps=reps,
                                             names=names, in_repair=in_repair, can=can, today=date.today().isoformat(), MARKS=MARKS))

    app.jinja_env.globals['sale_box'] = sale_box

    def load_unit(c, uid):
        u = c.execute('SELECT * FROM units WHERE id=?', (uid,)).fetchone()
        if u is None:
            c.close()
            abort(404)
        return u

    @app.post('/unit/<int:uid>/sell')
    def unit_sell(uid):
        c = conn()
        u = load_unit(c, uid)
        back = redirect(url_for('unit', uid=uid) + '#sale')
        f = request.form
        try:
            if u['status'] != 'Active':
                raise ValueError('Only an item in stock (Active) can be sold.')
            busy = c.execute("""SELECT inventory_code FROM core_items WHERE source_unit_id=?
                                AND stage NOT IN ('Converted to Stock','Returned to Stock','Archived','Voided')""", (uid,)).fetchone()
            if busy:
                raise ValueError(f"This item is in repair ({busy['inventory_code']}). Return it to stock before selling it.")
            client = resolve_client(c, f.get('customer'))
            if client is None:
                raise ValueError('Pick the customer from the list.')
            mark = mark_for(c, uid)
            if mark and mark['kind'] == 'nfs':
                raise ValueError('This item is marked Not for sale. Clear that first if it should be sold.')
            if mark and mark['kind'] == 'reserved' and mark['client_id'] and mark['client_id'] != client['id']:
                raise ValueError(f"This item is reserved for {mark['customer']}. Clear the hold first to sell it to someone else.")
            price = money(f.get('price'))
            sale_date = a_date(f.get('sale_date'), 'sale date') or date.today().isoformat()
            delivery = 'pickup' if f.get('delivery') == 'pickup' else 'ship'
            ship_to = (f.get('ship_to') or '').strip()[:500] or (client['shipping_address'] or client['billing_address'] or '')
            rep = clean(f.get('rep'), 60) or None
            if rep and rep not in {r['username'] for r in staff_reps(c)}:
                raise ValueError('Pick the rep from the list.')
        except ValueError as e:
            c.close()
            flash(str(e))
            return back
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

    @app.post('/unit/<int:uid>/reserve')
    def unit_reserve(uid):
        c = conn()
        u = load_unit(c, uid)
        back = redirect(url_for('unit', uid=uid) + '#sale')
        f = request.form
        try:
            if u['status'] != 'Active':
                raise ValueError('Only an item in stock (Active) can be reserved.')
            mark = mark_for(c, uid)
            if mark and mark['kind'] == 'nfs':
                raise ValueError('This item is marked Not for sale. Clear that first if it should be reserved.')
            client = resolve_client(c, f.get('customer'))
            if client is None:
                raise ValueError('Pick the customer the item is held for.')
            until = a_date(f.get('hold_until'), 'hold-until date')
            rep = clean(f.get('rep'), 60) or None
            if rep and rep not in {r['username'] for r in staff_reps(c)}:
                raise ValueError('Pick the rep from the list.')
        except ValueError as e:
            c.close()
            flash(str(e))
            return back
        note = clean(f.get('note'), 300) or None
        c.execute('INSERT OR REPLACE INTO stock_marks(unit_id, kind, client_id, customer, rep, hold_until, reason, actor, at) VALUES (?,?,?,?,?,?,?,?,?)',
                  (uid, 'reserved', client['id'], client['name'], rep, until, note, actor(), now_iso()))
        log(c, f"Reserved for {client['name']}" + (f' until {until}' if until else '') + (f' · {note}' if note else ''), uid)
        c.commit()
        c.close()
        flash(f"Reserved for {client['name']}.")
        return back

    @app.post('/unit/<int:uid>/not-for-sale')
    def unit_not_for_sale(uid):
        c = conn()
        u = load_unit(c, uid)
        back = redirect(url_for('unit', uid=uid) + '#sale')
        reason = clean(request.form.get('reason'), 300)
        if u['status'] not in ('Active', 'On loan', 'Rental'):
            c.close()
            flash('Only an item in stock can be marked Not for sale.')
            return back
        if not reason:
            c.close()
            flash('Say why it is not for sale (e.g. loaner, demo, kept for parts).')
            return back
        old = mark_for(c, uid)
        c.execute('INSERT OR REPLACE INTO stock_marks(unit_id, kind, reason, actor, at) VALUES (?,?,?,?,?)',
                  (uid, 'nfs', reason, actor(), now_iso()))
        log(c, 'Marked Not for sale: ' + reason + (f" (was reserved for {old['customer']})" if old and old['kind'] == 'reserved' else ''), uid)
        c.commit()
        c.close()
        flash('Marked Not for sale.')
        return back

    @app.post('/unit/<int:uid>/clear-mark')
    def unit_clear_mark(uid):
        c = conn()
        load_unit(c, uid)
        mark = mark_for(c, uid)
        if mark:
            c.execute('DELETE FROM stock_marks WHERE unit_id=?', (uid,))
            reason = clean(request.form.get('reason'), 300)
            label = f"Hold for {mark['customer']} cleared" if mark['kind'] == 'reserved' else 'Not for sale cleared'
            log(c, label + (f' · {reason}' if reason else ''), uid)
            c.commit()
            flash(label + '. The item is for sale again.')
        c.close()
        return redirect(url_for('unit', uid=uid) + '#sale')

    @app.get('/sales')
    def sales_list():
        show = request.args.get('show', 'open')
        if show not in dict(SHOW):
            show = 'open'
        where = {'open': "s.status='To ship'", 'done': "s.status IN ('Shipped','Picked up')", 'returned': "s.status='Returned'", 'all': '1=1'}[show]
        c = conn()
        try:
            rows = c.execute(f"""SELECT s.*, u.inventory_code, u.product_raw, u.serial FROM sales s JOIN units u ON u.id=s.unit_id
                                 WHERE {where} ORDER BY s.sale_date DESC, s.id DESC LIMIT 500""").fetchall()
            counts = {r['status']: r['n'] for r in c.execute('SELECT status, COUNT(*) n FROM sales GROUP BY status')}
            reserved = c.execute("""SELECT m.*, u.inventory_code, u.product_raw, u.serial FROM stock_marks m JOIN units u ON u.id=m.unit_id
                                    WHERE m.kind='reserved' ORDER BY COALESCE(m.hold_until, '9999'), m.at""").fetchall()
            names = {r['username']: r['name'] for r in staff_reps(c)}
        finally:
            c.close()
        return page('Sales', mode='list', rows=rows, show=show, shows=SHOW, counts=counts, reserved=reserved, names=names)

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
        c.close()
        flash(f"{s['code']} marked {status.lower()}.")
        return redirect(back)

    @app.post('/sales/<int:sid>/return')
    def sale_return(sid):
        c = conn()
        s = c.execute('SELECT * FROM sales WHERE id=?', (sid,)).fetchone()
        if s is None:
            c.close()
            abort(404)
        u = c.execute('SELECT * FROM units WHERE id=?', (s['unit_id'],)).fetchone()
        reason = clean(request.form.get('reason'), 500)
        shelf = choices.location(request.form.get('location'))
        if s['status'] == 'Returned':
            msg = 'This sale was already returned.'
        elif u is None or u['status'] != 'Sold archive':
            msg = 'The item is no longer marked sold, so it cannot be returned from this sale.'
        elif not reason:
            msg = 'Say why it came back (or why the sale is cancelled).'
        elif not shelf or shelf in choices.STATUS_LOCATIONS:
            msg = 'Pick the shelf it goes back to.'
        else:
            msg = None
        if msg:
            c.close()
            flash(msg)
            return redirect(url_for('sale_detail', sid=sid))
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
            c.close()
            raise
        c.close()
        flash(f"{s['code']} returned. The item is back in stock on {shelf}.")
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
        return render_template_string(body, mode='slip', s=s, client=client, contact=contact, today=date.today().isoformat())
