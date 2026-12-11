"""Stock items that need a person to look at them (v1.24).

Before v1.24 the Needs Review list only showed items whose *status* was "Needs review", so an Active item with
no cost, no serial or a location that isn't on the list sat in the Active list looking fine. Now every stock
item is checked against the rules below and anything that fails one is listed under Needs Review as well (it
keeps its own status, so an item on loan still shows under Loaners too). The reasons are saved in
units.review_flags and shown on the item's page and in the list.

Checked again at start-up (so a restored database is checked) and after every saved form, so fixing the
problem (for example adding the cost) takes the item off the list by itself.

Not checked: Pending review items (they already have their own list) and sold items, except a sold item that
still has a shelf location. Very high costs are left alone (owner's call).
"""
from collections import defaultdict
from flask import request

import choices

STATUSES = ('Active', 'On loan', 'Rental', 'Sold archive', 'Pending review', 'Needs review')
NOT_IN_CATALOG = 'Model not in the Product Database'       # same wording as product_database.NOT_IN_CATALOG
# Older notes written at import/receiving that the rules below now work out for themselves (and drop once fixed).
COVERED_NOTES = {'missing cost', 'missing serial', 'zero cost (verify)', 'duplicate serial (verify)', 'invalid cost',
                 'unrecognized location/status', 'pending status', NOT_IN_CATALOG.lower()}
# The Needs Review list: the status says so, or a rule found something.
NEEDS_REVIEW_SQL = "(status='Needs review' OR COALESCE(review_flags,'')<>'')"


def ensure_review_schema(c):
    if 'review_flags' not in {r[1] for r in c.execute('PRAGMA table_info(units)')}:
        c.execute('ALTER TABLE units ADD COLUMN review_flags TEXT')


def serial_key(text):
    return ''.join(str(text or '').split()).upper()


def maker_key(text):
    return choices.manufacturer(text) or str(text or '').strip().lower()


def unit_maker(u, products):
    """The item's manufacturer, or its catalog product's when the item has none (old spreadsheet rows)."""
    return maker_key(u['manufacturer'] or (products.get(u['product_id']) or (None, ''))[1])


def problems(u, products, dups):
    """Why this stock item needs a look (empty list = nothing)."""
    status = str(u['status'] or '').strip()
    loc = str(u['physical_location'] or '').strip()
    if status in ('Pending review', 'Voided'):      # v1.32: voided items aren't reviewed
        return []
    if status == 'Sold archive':
        return [f'Sold, but its location is still {loc}'] if loc else []
    out = []
    if not status:
        out.append('No status')
    elif status not in STATUSES:
        out.append(f'Status "{status}" is not a stock status')
    if not loc:
        out.append('No location')
    elif not choices.location(loc):
        out.append(f'Location "{loc}" is not on the location list')
    elif status in ('Active', 'On loan', 'Rental') and choices.location_status(choices.location(loc)) != status:
        out.append(f'Status is {status} but the location is {loc}')
    if not str(u['serial'] or '').strip():
        out.append('No serial number')
    mfr = str(u['manufacturer'] or '').strip()
    canon = choices.manufacturer(mfr)
    linked = products.get(u['product_id'])
    if not mfr and not (linked and linked[1]):
        # Items from the old spreadsheet have the make inside the model text; their catalog product supplies it.
        out.append('No manufacturer')
    elif mfr and not canon:
        out.append(f'Manufacturer "{mfr}" is not on the list')
    elif mfr and canon != mfr:
        out.append(f'Manufacturer spelled "{mfr}" (list spelling: {canon})')
    if not str(u['product_raw'] or '').strip():
        out.append('No model')
    if not u['product_id']:
        out.append(NOT_IN_CATALOG)
    elif u['product_id'] not in products:
        out.append('Its catalog product was deleted')
    elif not linked[0]:
        out.append('Its catalog product is retired (inactive)')
    if u['cost'] is None:
        out.append('No cost recorded')
    elif u['cost'] == 0:
        out.append('Cost is $0.00')
    elif u['cost'] < 0:
        out.append('Cost is negative')
    k = (unit_maker(u, products), serial_key(u['serial']))
    if k[1] and len(dups.get(k, ())) > 1:
        others = [code for uid, code in dups[k] if uid != u['id']]
        out.append('Same serial as ' + ', '.join(others[:3]) + (' and more' if len(others) > 3 else ''))
    # Keep any other note someone wrote (things the rules can't work out).
    for note in str(u['review'] or '').split(';'):
        if note.strip() and note.strip().lower() not in COVERED_NOTES and note.strip() not in out:
            out.append(note.strip())
    return out


def refresh(c):
    """Re-check every stock item and save the reasons. Returns how many items need review."""
    products = {r[0]: (bool(r[1]), r[2]) for r in c.execute('SELECT id, active, manufacturer FROM products')}
    units = c.execute('SELECT id, inventory_code, source_row, status, physical_location, serial, manufacturer, product_raw,'
                      ' product_id, cost, review, review_flags FROM units').fetchall()
    dups = defaultdict(list)
    for u in units:
        if u['status'] not in ('Sold archive',) and serial_key(u['serial']):
            dups[(unit_maker(u, products), serial_key(u['serial']))].append(
                (u['id'], u['inventory_code'] or f"Legacy #{u['source_row'] or u['id']}"))
    flagged = 0
    for u in units:
        flags = '; '.join(problems(u, products, dups))
        flagged += bool(flags) or u['status'] == 'Needs review'
        if flags != (u['review_flags'] or ''):
            c.execute('UPDATE units SET review_flags=? WHERE id=?', (flags, u['id']))
    return flagged


def register_review(app, conn):
    @app.after_request
    def recheck_after_save(resp):
        # Any saved form may have fixed (or caused) a problem, so re-check after every successful POST.
        if request.method == 'POST' and resp.status_code < 400:
            try:
                c = conn()
                try:
                    refresh(c); c.commit()
                finally:
                    c.close()
            except Exception as e:      # never let the check itself break a save
                app.logger.warning('review check failed: %s', e)
        return resp
