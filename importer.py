"""Import data (v1.27; guided import v1.28): bring the old Excel sheets into the app, checked before anything is saved.

Admin → Import data (/admin/import; permission import_data: SuperAdmin, Admin). Since v1.28 the same start page also
restores a whole database file (.db, app.py's /admin/restore); both start with the safety snapshot ticked.

v1.28 (guided import): after the upload, an overview, then one step per tab (issues on top with their choices, the
sheet's columns matched to fields with a sample of the rows and a "looks right" tick, then every row), a Customers
step, an All issues page and Review & import. Every page works the upload out by running ALL steps in one database
transaction and rolling it back (run_upload), so nothing is saved until the last step's "Take snapshot and import",
which runs the same thing and commits it: everything or nothing. Rows are marked ✓ ok / ⚑ check / ⚑ problem
(level()); a tab whose rows are all already in the app gets a "no changes" flag. Choices are kept on the upload until
then: column mapping and location values (import_files.mapping), rows left out and the "looks right" tick
(import_files.options), customer decisions (import_batches.customer_picks).

The v1.27 description below still holds for what each step does with a row:

1. Upload one sheet or several at once. Every tab of every file becomes one step; its kind (ultrasound stock, other
   stock, cores on shelves, customer repairs at vendors, our items at vendors, loaners) is guessed from the file name
   and the column names, and can be changed (v1.31 adds customer owed cores, cores owed to vendors and returns to
   vendors). Tabs that hold only totals or reference lists are skipped with the reason shown.
2. The steps run in a fixed order: stock → cores on shelves → customers → repairs at vendors → our items at
   vendors → loaners → owed cores → cores owed to vendors → returns to vendors (v1.31), so later steps can link to
   what earlier ones made. A step opens once the ones before it are imported or skipped.
3. Each step: **Columns** (which sheet column fills which field, with sample values; location values are mapped
   to the location list) and **Preview** (every row marked New, Already here, Link, Archive, Problem or Skip,
   with the reason). Nothing is saved until "Import". The column choices are remembered for the next sheet of
   the same kind (table import_mappings).
4. Customers: every customer name in the batch is listed once. Same name (ignoring capitals, spaces and
   punctuation) = one customer. A name close to an existing customer or to another name in the batch asks
   "Do you mean ...?" (Yes links it, No creates a new customer). A name that is only a number (e.g. "626") is
   created and flagged for a look.
5. A snapshot of the data (accounts left out) is taken right before the import (v1.28: only if the upload's
   "Take a safety snapshot first" was left ticked), downloadable from the upload; a bad import is undone by restoring
   it (Import data → Database file). There's no per-import Undo (owner's call).
6. Re-imports: **the app wins.** A row that's already in the app (same sheet row key, or the same serial and
   model) is never changed; the differences between the sheet and the app are written to the Import log.
7. Open records more than 6 months old (by the sheet's date) are archived on import (STALE_DAYS).

Tables: import_batches, import_files (the uploaded tabs' cells as JSON, mapping, options, state), import_customer_names
(customer names already decided: re-imports match them straight away),
import_results (one line per row: what happened), import_mappings (remembered column choices).
"""
import difflib
import io
import json
import re
import sqlite3
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from flask import abort, flash, g, redirect, request, send_file, url_for
from openpyxl import load_workbook

import choices
from auth import simple_page
from clients import create_client, log as client_log, serial_key, squash
import loaners as LN
import owed as OW
import product_database as PD

STALE_DAYS = 183            # "older than 6 months" (owner, Dec 4, 2026)
MAX_ROWS = 5000             # per tab
MAX_FILES = 20

SCHEMA = """
CREATE TABLE IF NOT EXISTS import_batches (
 id INTEGER PRIMARY KEY, created_by TEXT, created_at TEXT NOT NULL, finished_at TEXT, backup_file TEXT,
 customers TEXT);
CREATE TABLE IF NOT EXISTS import_files (
 id INTEGER PRIMARY KEY, batch_id INTEGER NOT NULL, filename TEXT, sheet TEXT, kind TEXT, note TEXT,
 header_row INTEGER, headers TEXT, cells TEXT, mapping TEXT, options TEXT,
 state TEXT NOT NULL DEFAULT 'new', imported_at TEXT, result TEXT);
CREATE TABLE IF NOT EXISTS import_results (
 id INTEGER PRIMARY KEY, batch_id INTEGER NOT NULL, file_id INTEGER, row_no INTEGER, action TEXT,
 record_url TEXT, record_label TEXT, message TEXT);
CREATE TABLE IF NOT EXISTS import_customer_names (       -- a name on the sheets -> the customer it was matched to
 name_key TEXT PRIMARY KEY, client_id INTEGER NOT NULL, decided_by TEXT, decided_at TEXT);
CREATE TABLE IF NOT EXISTS import_mappings (
 kind TEXT PRIMARY KEY, mapping TEXT NOT NULL, updated_at TEXT);
CREATE TABLE IF NOT EXISTS restore_log (                 -- v1.28: database restores, listed on Import data
 id INTEGER PRIMARY KEY, at TEXT NOT NULL, by TEXT, filename TEXT, units INTEGER, repairs INTEGER, cores INTEGER, safety INTEGER);
CREATE INDEX IF NOT EXISTS idx_import_files ON import_files(batch_id);
CREATE INDEX IF NOT EXISTS idx_import_results ON import_results(batch_id, file_id);
"""


def ensure_import_schema(c):
    c.executescript(SCHEMA)
    have = {r[1] for r in c.execute('PRAGMA table_info(units)')}
    if 'import_key' not in have:
        c.execute('ALTER TABLE units ADD COLUMN import_key TEXT')
    have = {r[1] for r in c.execute('PRAGMA table_info(import_batches)')}
    for name, typ in (('safety', 'INTEGER NOT NULL DEFAULT 1'), ('customer_picks', 'TEXT')):     # v1.28
        if name not in have:
            c.execute(f'ALTER TABLE import_batches ADD COLUMN {name} {typ}')


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


# ---------------------------------------------------------------- the kinds of sheet
# fields: (key, label, required, header names it usually has)
KINDS = {
    'stock_us': {
        'label': 'Ultrasound stock', 'order': 1, 'names': ['inventory ultrasound', 'ultrasound inventory'],
        'fields': [('location', 'Location / status', False, ['location']), ('model', 'Model', True, ['module', 'model', 'item', 'product']),
                   ('serial', 'Serial', False, ['serial', 'serial number', 'sn', 'serial #']), ('cost', 'Cost (what we paid)', False, ['cost', 'price']),
                   ('dom', 'Date of manufacture', False, ['dom', 'date of manufacture']), ('info', 'Condition / info', False, ['info', 'condition']),
                   ('notes', 'Notes', False, ['notes', 'note'])],
        'about': 'Probes and systems we own. SOLD, LOANER and PENDING in the location column set the status.'},
    'stock_other': {
        'label': 'Other stock (non-ultrasound)', 'order': 2, 'names': ['non ultrasound inventory', 'non ultrasound', 'nonultrasound'],
        'fields': [('location', 'Location / status', False, ['location']), ('manufacturer', 'Manufacturer', False, ['make', 'manufacturer', 'oem']),
                   ('name', 'Name', False, ['name']), ('model', 'Model', True, ['model', 'item']),
                   ('serial', 'Serial', False, ['serial number', 'serial', 'sn']), ('options', 'Options', False, ['options']),
                   ('cost', 'Cost (what we paid)', False, ['cost', 'price']), ('notes', 'Notes', False, ['notes', 'note'])],
        'about': 'Patient monitors, tools and other equipment (product type Patient monitoring / Other).'},
    'cores_shelf': {
        'label': 'Cores on shelves (no serials)', 'order': 3, 'names': ['core locations'],
        'fields': [],
        'about': 'Each column is a shelf, each cell a core model. Imported as core repair tickets (Needs Repair) without serials.'},
    'repairs_vendor': {
        'label': 'Customer repairs at vendors', 'order': 5, 'names': ['outsourced customer'],
        'fields': [('date', 'Date sent', True, ['date']), ('status', 'Status', True, ['status', 'satus']),
                   ('customer', 'Customer', True, ['customer']), ('estimate', 'Estimate #', False, ['est #', 'est', 'estimate', 'estimate #', 'est#']),
                   ('model', 'Item / model', True, ['item', 'model']), ('serial', 'Serial', False, ['serial number', 'serial', 'sn']),
                   ('vendor', 'Repair vendor', False, ['repair vendor', 'vendor', 'repair company']),
                   ('po', 'Our PO to the vendor', False, ['cc med po#', 'po#', 'po', 'repair po'])],
        'about': 'Customer units out at a repair partner: open ones become tickets At Partner, closed ones closed tickets.'},
    'cores_vendor': {
        'label': 'Our items at vendors', 'order': 6, 'names': ['outsource repairs', 'cc medical outsource'],
        'fields': [('date', 'Date sent', False, ['date']), ('status', 'Status', True, ['status', 'satus']),
                   ('ownership', 'Ownership', False, ['ownership']), ('model', 'Item / model', True, ['item', 'model']),
                   ('vendor', 'Repair vendor', False, ['repair company', 'repair vendor', 'vendor']),
                   ('serial', 'Serial', False, ['serial number', 'serial', 'sn']), ('rma', 'Vendor RMA #', False, ['rma#', 'rma', 'rma #']),
                   ('po', 'Our PO to the vendor', False, ['repair po', 'po#', 'po'])],
        'about': 'Our own items out for repair: core repair tickets At Vendor (or linked to an open customer repair with the same serial).'},
    'loaners': {
        'label': 'Loaners', 'order': 7, 'names': ['loaner'],
        'fields': [('date', 'Date out', False, ['date']), ('status', 'Status', True, ['status']),
                   ('estimate', 'Estimate #', False, ['est #', 'estimate number', 'estimate', 'est']),
                   ('customer', 'Customer', True, ['customer']), ('rep', 'Rep', False, ['rep', 'sales rep']),
                   ('model', 'Item / model', True, ['item', 'model']), ('serial', 'Serial', False, ['serial', 'serial number', 'sn']),
                   ('notes', 'Notes', False, ['notes', 'note'])],
        'about': 'Loans to customers: become loaner records (LN-), linked to the stock item with the same serial.'},
    # v1.31: the three trackers in owed.py
    'owed_cores': {
        'label': 'Customer owed cores', 'order': 8, 'names': ['customer owed cores', 'owed cores'],
        'fields': [('date', 'Date owed', False, ['date']), ('status', 'Status', True, ['status', 'satus']),
                   ('customer', 'Customer', True, ['customer']), ('po', 'PO #', False, ['po#', 'po', 'po #']),
                   ('rma', 'RMA #', False, ['rma#', 'rma', 'rma #']), ('model', 'Item / model', True, ['item', 'model']),
                   ('due', 'Due date', False, ['due date', 'due']), ('notes', 'Notes', False, ['notes', 'note']),
                   ('notes2', 'More notes', False, ['notes', 'note']),
                   ('rem15', '15 day email', False, ['15 day em', '15 day email', '15 day']),
                   ('rem30', '30 day email', False, ['30 day em', '30 day email', '30 day']),
                   ('remfinal', 'Final email', False, ['final em', 'final email', 'final'])],
        'about': 'Cores customers owe us: owed core records (OC-). Anything in the 15 day / 30 day / Final EM columns counts as '
                 'that reminder already sent, so the app won\'t send it again.'},
    'vendor_cores': {
        'label': 'Cores owed to vendors', 'order': 9, 'names': ['cores owed to vendor'],
        'fields': [('date', 'Date', False, ['date']), ('status', 'Status', True, ['status', 'satus']),
                   ('vendor', 'Vendor', True, ['vendor', 'repair vendor']), ('po', 'PO #', False, ['po#', 'po', 'po #']),
                   ('model', 'Item', True, ['item', 'model']), ('due', 'Due date', False, ['due date', 'due']),
                   ('tracking', 'Tracking back to vendor', False, ['tracking back to vendor', 'tracking']),
                   ('notes', 'Notes', False, ['notes', 'note'])],
        'about': 'Cores we owe vendors: VO- records (Open, Shipped when there is tracking, Closed).'},
    'vendor_returns': {
        'label': 'Returns to vendors', 'order': 10, 'names': ['parts returns', 'vendor returns'],
        'fields': [('date', 'Date', False, ['date']), ('status', 'Status', True, ['status', 'satus']),
                   ('vendor', 'Vendor', False, ['vendor']), ('po', 'PO #', False, ['po#', 'po', 'po #']),
                   ('rma', 'RMA #', False, ['rma#', 'rma', 'rma #']),
                   ('credit_memo', 'Credit memo #', False, ['credit memo', 'credit memo #', 'credit memo#']),
                   ('model', 'Model', True, ['model', 'probe model', 'item']), ('serial', 'Serial', False, ['sn', 'serial', 'serial number']),
                   ('tracking', 'Tracking', False, ['tracking']), ('notes', 'Notes', False, ['notes', 'note'])],
        'about': 'Parts and probes sent back for credit: VR- records (Credited with the credit memo #).'},
}
CUSTOMERS_ORDER = 4
CUSTOMER_KINDS = ('repairs_vendor', 'loaners', 'owed_cores')    # steps that need the Customers step first
# Tabs we recognise but don't import (yet).
PARKED = [(['where to send'], 'Which vendor repairs what: reference only, not imported')]
KIND_CHOICES = [(k, v['label']) for k, v in sorted(KINDS.items(), key=lambda kv: kv[1]['order'])] + [('skip', "Don't import")]

VENDORS = {'2d': '2D', 'gurus': 'Gurus', 'lenard': 'Lenard', 'acertara': 'Acertara', 'probo': 'Probo', 'sentinelimaging': 'Sentinel Imaging',
           'resolve': 'Resolve', 'dat': 'Dat', 'avantewest': 'Avante West', 'avante': 'Avante', 'sonovision': 'Sonovision', 'allparts': 'Allparts'}

# Location-column values that aren't shelves.
SPECIAL_LOCATIONS = {'sold': ('Sold archive', ''), 'sol': ('Sold archive', ''), 's0ld': ('Sold archive', ''),
                     'loaner': ('On loan', 'Loan'), 'loan': ('On loan', 'Loan'), 'onloan': ('On loan', 'Loan'),
                     'rental': ('Rental', 'Rental'), 'pending': ('Pending review', '')}
VALUE_TARGETS = ['Sold', 'Pending', 'No location', 'Keep as typed'] + choices.LOCATIONS


# ---------------------------------------------------------------- small helpers
def txt(v):
    if v is None:
        return ''
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return ' '.join(str(v).replace('\xa0', ' ').split())


def hkey(h):
    return ' '.join(str(h or '').replace('\xa0', ' ').lower().split()).strip(' :')


def as_date(v):
    """A sheet date (datetime, 'YYYY-MM-DD', 'M/D/YY'...) as YYYY-MM-DD, or ''."""
    if isinstance(v, (datetime, date)):
        return v.strftime('%Y-%m-%d')
    s = txt(v)
    if not s:
        return ''
    for fmt in ('%Y-%m-%d', '%Y-%m-%dT%H:%M:%S', '%m/%d/%Y', '%m/%d/%y', '%m-%d-%Y', '%m-%d-%y'):
        try:
            return datetime.strptime(s[:19], fmt).strftime('%Y-%m-%d')
        except ValueError:
            pass
    return ''


def as_money(v):
    if isinstance(v, (int, float)):
        return round(float(v), 2) if 0 <= v < 1e9 else None
    s = txt(v).replace('$', '').replace(',', '')
    try:
        n = round(float(s), 2)
        return n if 0 <= n < 1e9 else None
    except ValueError:
        return None


def open_status(v):
    s = txt(v).lower()
    if s.startswith('open'):
        return True
    if any(w in s for w in ('clos', 'complet', 'compled', 'done', 'return', 'credit')):
        return False
    return None


def stale(d):
    try:
        return bool(d) and date.fromisoformat(d) < date.today() - timedelta(days=STALE_DAYS)
    except ValueError:
        return False


def vendor_name(v, common=None):
    s = txt(v)
    if not s:
        return ''
    k = squash(s)
    if k in VENDORS:
        return VENDORS[k]
    if common and k in common:
        return common[k]
    return s.title() if s.islower() or s.isupper() else s


GS1 = re.compile(r'^01\d{14}21([A-Z0-9]+?)(?=9[01]|$)')


def extract_serial(raw):
    """The serial inside barcode text: 'PN:M8105A SN:DE21053962 SRV:865024^' -> DE21053962;
    '0100884838...21DE455B5282 90...' (GS1) -> DE455B5282; 'M8105A DE74809437^' -> DE74809437. Else the text as is."""
    s = txt(raw)
    if not s:
        return '', ''
    m = re.search(r'\bSN:\s*([A-Za-z0-9-]+)', s)
    if m:
        return m.group(1), s
    m = GS1.match(s.replace(' ', ''))
    if m and len(m.group(1)) >= 6:
        return m.group(1), s
    if s.endswith('^') and ' ' in s:
        return s.rstrip('^').split()[-1], s
    if s.lower() in ('see notes', 'n/a', 'na', 'none', 'unknown'):
        return '', s
    return s, ''


def clean_model(v):
    """Model text without 'BAD' markers; returns (model, marked_bad)."""
    s = txt(v)
    bad = bool(re.search(r'\bBAD\b', s, re.I))
    s = re.sub(r'\(\s*BAD\s*\)|\bBAD\b', '', s, flags=re.I)
    return ' '.join(s.split()), bad


MAKER_RULES = [   # (manufacturer, pattern on the upper-case model) for when the sheet has no manufacturer column
    ('Siemens/Acuson', r'^(ACUSON|SIEMENS)\b|^\d{1,2}(C|L|V|EC|VC|P)\d+[A-Z]?( HD)?$'),
    ('SonoSite', r'^(SONOSITE|FUJIFILM)\b|^(C\d+X|L\d+XP?|HFL\d+XP?|P\d+XP?|ICTX|HSL\d+|C\d+XP?)(-\d+)?\b'),
    ('Canon/Toshiba', r'^(CANON|TOSHIBA)\b|^P[VLSC][A-Z]-\d+'),
    ('GE', r'^(GE|LOGIQ|VIVID|VOLUSON)\b|-(D|RS)\b|^\d+(L|S|C|T|VC|SC|TC)(-RS|-D)?$|^(RIC|IC|ML|RAB|RNA|E8C|6VT|4VC|M5S|3SC)'),
    ('Philips', r'^(PHILIPS)\b|\bCOMPACT\b|\bEXP\b|^(X|C|S|L|V|D|MC|VL|BP|XL|3D)\d+-\d+|^D2CWC'),
]


def guess_maker(model, catalog):
    """Manufacturer for a model when the sheet doesn't say: first word, the Product Database, then naming rules."""
    up = model.upper()
    first = choices.manufacturer(up.split()[0]) if up.split() else None
    if first:
        return first, False
    hit = catalog.get(squash(model))
    if hit:
        return hit, False
    for maker, pattern in MAKER_RULES:
        if re.search(pattern, up):
            return maker, True
    return '', False


def catalog_makers(c):
    """squash(model) -> manufacturer, for models whose catalog entries agree on one manufacturer."""
    seen = {}
    for p in c.execute('SELECT model, display_name, manufacturer FROM products'):
        for k in {squash(p['model']), squash(p['display_name'])}:
            if k:
                seen.setdefault(k, set()).add(p['manufacturer'] or '')
    return {k: next(iter(v)) for k, v in seen.items() if len(v) == 1 and next(iter(v))}


# ---------------------------------------------------------------- reading the upload
def jsonable(v):
    if isinstance(v, (datetime, date)):
        return v.strftime('%Y-%m-%d')
    if isinstance(v, float) and v.is_integer():
        return int(v)
    if isinstance(v, (int, float)) or v is None:
        return v
    return str(v)


def detect(filename, sheet, headers):
    """(kind, note) for a tab."""
    name = re.sub(r'[_\-]+', ' ', (filename or '').lower())
    tab = (sheet or '').lower().strip()
    for words, why in PARKED:                       # the tab's own name first ("Cores owed to Vendor" in the owed-cores file)
        if any(w in tab for w in words):
            return 'skip', why
    for words, why in PARKED:
        if any(w in name for w in words):
            return 'skip', why
    hs = {hkey(h) for h in headers if h is not None}
    if tab in ('count', 'analysis') or (tab == 'count' and len(hs) <= 4):
        return 'skip', 'Totals or a count, not records: not imported'
    # The tab's own name first (v1.31: "Cores owed to Vendor" is a tab of the owed-cores file), then the file name.
    # Longest matching name wins ("non ultrasound inventory" is other stock, not "ultrasound inventory").
    for source in (tab, name):
        named = sorted(((len(w), kind) for kind, k in KINDS.items() for w in k['names'] if w in source), reverse=True)
        for _, kind in named:
            k = KINDS[kind]
            if kind == 'cores_shelf' or sum(1 for f in k['fields'] if any(a in hs for a in f[3])) >= 2:
                return kind, ''
    best, score = 'skip', 1
    for kind, k in KINDS.items():
        s = sum(1 for f in k['fields'] if any(a in hs for a in f[3]))
        if s > score:
            best, score = kind, s
    return best, ('' if best != 'skip' else "Couldn't tell what this tab holds: pick a kind, or leave it out")


def header_row(rows):
    """Index of the header row: the first of the top 5 rows that names two or more known columns."""
    known = {a for k in KINDS.values() for f in k['fields'] for a in f[3]}
    for i, r in enumerate(rows[:5]):
        if sum(1 for v in r if hkey(v) in known) >= 2:
            return i
    return 0


def read_upload(storage):
    """[(sheet, header_index, headers, rows)] for every non-empty tab of an uploaded .xlsx."""
    data = storage.read()
    if not data:
        raise ValueError('is empty')
    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception:
        raise ValueError("isn't an Excel workbook (.xlsx)")
    out = []
    for ws in wb.worksheets:
        rows = []
        for r in ws.iter_rows(values_only=True):
            rows.append([jsonable(v) for v in r])
            if len(rows) > MAX_ROWS + 10:
                break
        while rows and not any(txt(v) for v in rows[-1]):
            rows.pop()
        if not rows:
            continue
        width = max(len(r) for r in rows)
        rows = [r + [None] * (width - len(r)) for r in rows]
        h = header_row(rows)
        out.append((ws.title, h, rows[h], rows[h + 1:h + 1 + MAX_ROWS]))
    wb.close()
    return out


# ---------------------------------------------------------------- mapping
def auto_mapping(kind, headers, rows):
    """{'fields': {key: column index or None}, 'values': {}} guessed from the header names (columns that hold
    data win when two headers match, e.g. 'Estimate' (empty) and 'Estimate number')."""
    fields = {}
    used = set()
    filled = [sum(1 for r in rows if i < len(r) and txt(r[i])) for i in range(len(headers))]
    for key, label, req, aliases in KINDS.get(kind, {}).get('fields', []):
        cands = [i for i, h in enumerate(headers) if hkey(h) in aliases and i not in used]
        if not cands:
            cands = [i for i, h in enumerate(headers) if any(hkey(h).startswith(a) for a in aliases) and i not in used and hkey(h)]
        cands.sort(key=lambda i: (-(filled[i] > 0), aliases.index(hkey(headers[i])) if hkey(headers[i]) in aliases else 99))
        fields[key] = cands[0] if cands else None
        if cands:
            used.add(cands[0])
    return {'fields': fields, 'values': {}}


def default_location(raw):
    """(status, location) for a location cell; location None = keep the text as typed (it isn't on the list)."""
    k = squash(raw)
    if not k:
        return 'Active', ''
    if k in SPECIAL_LOCATIONS:
        return SPECIAL_LOCATIONS[k]
    loc = choices.location(raw)
    if loc:
        return choices.location_status(loc), loc
    return 'Active', None


def value_target_default(raw):
    status, loc = default_location(raw)
    if status == 'Sold archive':
        return 'Sold'
    if status == 'Pending review':
        return 'Pending'
    if loc == '':
        return 'No location'
    if loc is None:
        return 'Keep as typed'
    return loc


def apply_value_target(raw, target):
    """(status, location) from the chosen target for a location value."""
    if target == 'Sold':
        return 'Sold archive', ''
    if target == 'Pending':
        return 'Pending review', ''
    if target == 'No location':
        return 'Active', ''
    if target in choices.LOCATIONS:
        return choices.location_status(target), target
    return 'Active', txt(raw)


def location_values(kind, headers, rows, mapping):
    """Distinct location values with counts (stock), or the shelf headers (cores on shelves)."""
    if kind == 'cores_shelf':
        return [(txt(h), sum(1 for r in rows if i < len(r) and txt(r[i]))) for i, h in enumerate(headers) if txt(h)]
    col = mapping['fields'].get('location')
    if col is None or kind not in ('stock_us', 'stock_other'):
        return []
    counts = Counter(txt(r[col]) for r in rows if col < len(r))
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))


# ---------------------------------------------------------------- customers
def customer_groups(c, files):
    """Customer names across the batch, grouped: [{key, name, count, kind: match|similar|new|flag, client, suggest}]."""
    names = Counter()
    spell = {}
    for f in files:
        if f['kind'] not in CUSTOMER_KINDS or f['state'] == 'skipped':
            continue
        col = json.loads(f['mapping'] or '{}').get('fields', {}).get('customer')
        if col is None:
            continue
        for r in json.loads(f['cells'] or '[]'):
            n = txt(r[col]) if col < len(r) else ''
            if n:
                k = squash(n)
                if k:
                    names[k] += 1
                    spell.setdefault(k, Counter())[n] += 1
    clients = c.execute('SELECT id, client_code, name FROM clients').fetchall()
    by_key = {squash(x['name']): x for x in clients}
    # Names decided in an earlier import ("Fakeview Helth Center" -> Fakeview Health Center) match straight away.
    by_id = {x['id']: x for x in clients}
    for r in c.execute('SELECT name_key, client_id FROM import_customer_names'):
        if r['client_id'] in by_id:
            by_key.setdefault(r['name_key'], by_id[r['client_id']])
    out = []
    keys = sorted(names, key=lambda k: -names[k])
    for k in keys:
        name = spell[k].most_common(1)[0][0]
        g_ = {'key': k, 'name': name, 'count': names[k], 'client': None, 'suggest': None, 'suggest_key': None, 'sure': False}
        if k in by_key:
            g_['kind'], g_['client'] = 'match', dict(by_key[k])
        else:
            best, best_score = None, 0.0
            for x in clients:
                sc = similarity(name, x['name'])
                if sc > best_score:
                    best, best_score = x, sc
            other, other_score = None, 0.0
            for k2 in keys:                 # another name in this upload, used on more rows (ties: the first one listed)
                if k2 != k and (names[k2], k2) > (names[k], k):
                    sc = similarity(name, spell[k2].most_common(1)[0][0])
                    if sc > other_score:
                        other, other_score = k2, sc
            if best is not None and best_score >= 0.8 and best_score >= other_score:
                g_['kind'], g_['suggest'], g_['sure'] = 'similar', dict(best), near_identical(name, best['name'])
            elif other is not None and other_score >= 0.8:
                g_['kind'], g_['suggest_key'], g_['sure'] = 'similar', other, near_identical(name, spell[other].most_common(1)[0][0])
                g_['suggest'] = {'name': spell[other].most_common(1)[0][0], 'client_code': 'new in this import'}
            else:
                g_['kind'] = 'flag' if name.replace(' ', '').isdigit() else 'new'
        out.append(g_)
    return out


GENERIC_WORDS = {'medical', 'med', 'center', 'centre', 'ctr', 'hospital', 'hosp', 'health', 'healthcare', 'the', 'of', 'st', 'saint',
                 'regional', 'mc', 'clinic', 'inc', 'llc', 'system', 'systems', 'and', 'campus', 'hospitals', 'centers', 'loan'}


def core_name(name):
    """A customer name without the words every hospital has ('Mercy Medical Center' -> 'mercy')."""
    words = [w for w in re.split(r'[^a-z0-9]+', str(name or '').lower()) if w]
    kept = [w for w in words if w not in GENERIC_WORDS]
    return ''.join(kept or words)


def near_identical(a, b):
    """Close enough to tick "Yes" for the person: the whole name and its distinctive part both nearly the same
    (typos, MED/MEDICAL, CTR/CENTER). Anything looser is asked with "No" ticked."""
    fa, fb, ca, cb = squash(a), squash(b), core_name(a), core_name(b)
    full = difflib.SequenceMatcher(None, fa, fb).ratio()
    if full >= 0.93:
        return True
    core = difflib.SequenceMatcher(None, ca, cb).ratio() if ca and cb else 0.0
    return full >= 0.75 and core >= 0.85 and min(len(ca), len(cb)) >= 4 and (full >= 0.9 or fa in fb or fb in fa)


def similarity(a, b):
    """How alike two customer names are, 0..1. Typos score high ('NCH Baker Hosptial' / 'NCH Baker Hospital');
    names that only share the generic words ('Lovelace Medical Center' / 'Cleveland Medical Center') don't."""
    fa, fb = squash(a), squash(b)
    ca, cb = core_name(a), core_name(b)
    if not fa or not fb:
        return 0.0
    full = difflib.SequenceMatcher(None, fa, fb).ratio()
    core = difflib.SequenceMatcher(None, ca, cb).ratio() if ca and cb else 0.0
    inside = 0.82 if len(ca) >= 5 and len(cb) >= 5 and (ca in cb or cb in ca) else 0.0
    return max(full if full >= 0.9 else 0.0, core if core >= 0.8 else 0.0, inside)


# ---------------------------------------------------------------- evaluating rows (preview and import share this)
class Ctx:
    """What a step needs to judge its rows: the database, the batch's customer choices, the catalog."""

    def __init__(self, c, batch):
        self.c = c
        self.batch = batch
        self.customers = json.loads(batch['customers'] or '{}')    # squash(name) -> client id
        self.catalog = catalog_makers(c)
        self.users = c.execute('SELECT username, full_name FROM users').fetchall()

    def rep(self, text):
        k = squash(text)
        if not k:
            return '', ''
        for u in self.users:
            first = squash((u['full_name'] or '').split()[0]) if (u['full_name'] or '').split() else ''
            if k in (squash(u['username']), first, squash(u['full_name'])):
                return u['username'], ''
        return txt(text), f'Rep "{txt(text)}" has no account'


def get(row, mapping, key):
    i = mapping['fields'].get(key)
    return row[i] if i is not None and i < len(row) else None


def evaluate(ctx, f):
    """[{n, action, what, msgs, rec, key, diffs}] for a step. action: new, exists, link, archive, problem, skip."""
    kind = f['kind']
    mapping = json.loads(f['mapping'] or '{}') or {'fields': {}, 'values': {}}
    options = json.loads(f['options'] or '{}')
    rows = json.loads(f['cells'] or '[]')
    first = (f['header_row'] or 0) + 2           # spreadsheet row number of the first data row
    return {'stock_us': eval_stock, 'stock_other': eval_stock, 'cores_shelf': eval_cores_shelf, 'repairs_vendor': eval_repairs,
            'cores_vendor': eval_cores_vendor, 'loaners': eval_loaners, 'owed_cores': eval_owed, 'vendor_cores': eval_vendor,
            'vendor_returns': eval_vendor}[kind](ctx, kind, rows, mapping, options, first)


def eval_stock(ctx, kind, rows, m, opts, first):
    c, out, seen = ctx.c, [], set()
    values = m.get('values', {})
    for i, r in enumerate(rows):
        n = first + i
        model = txt(get(r, m, 'model')) or (txt(get(r, m, 'name')) if kind == 'stock_other' else '')
        raw_loc = txt(get(r, m, 'location'))
        serial, raw_serial = extract_serial(get(r, m, 'serial'))
        if not model and not serial and not raw_loc:
            continue
        msgs, notes = [], []
        if not model:
            out.append({'n': n, 'action': 'problem', 'what': raw_serial or serial or raw_loc, 'msgs': ['No model'], 'rec': None, 'key': None, 'diffs': []})
            continue
        status, loc = apply_value_target(raw_loc, values.get(raw_loc, value_target_default(raw_loc)))
        if raw_loc and loc == txt(raw_loc) and not choices.location(loc):
            msgs.append(f'Location "{raw_loc}" isn\'t on the list (goes to Needs Review)')
        if kind == 'stock_other':
            make = txt(get(r, m, 'manufacturer'))
            maker = choices.manufacturer(make) or make
            if make and not choices.manufacturer(make):
                msgs.append(f'Manufacturer "{make}" isn\'t on the list')
            name = txt(get(r, m, 'name'))
            if name and squash(name) not in squash(model):
                notes.append(f'Name: {name}')
            if txt(get(r, m, 'options')):
                notes.append('Options: ' + txt(get(r, m, 'options')))
        else:
            maker, guessed = guess_maker(model, ctx.catalog)
            if guessed:
                msgs.append(f'Manufacturer worked out from the model: {maker}')
            elif not maker:
                msgs.append('No manufacturer: the model isn\'t in the Product Database')
        info = txt(get(r, m, 'info'))
        condition = ('Refurbished (OEM)' if 'refurb' in info.lower() else 'New (open box)' if 'open box' in info.lower()
                     else 'New' if info.lower().startswith('new') else 'Unspecified')
        if info and condition == 'Unspecified':
            notes.append(info)
        note = txt(get(r, m, 'notes'))
        dom = txt(get(r, m, 'dom'))
        dm = re.match(r'^DOM\s*(\d{4})$', note, re.I)
        if dm and not dom:
            dom, note = dm.group(1), ''
        if note:
            notes.append(note)
        if raw_serial:
            notes.append(f'Serial as scanned: {raw_serial}')
        cost = as_money(get(r, m, 'cost'))
        key = f'{kind}|{serial_key(serial)}|{squash(model)}' if serial else f'{kind}|noserial|{n}|{squash(model)}'
        rec = {'manufacturer': maker, 'model': model, 'serial': serial, 'status': status, 'location': loc or None, 'location_raw': raw_loc,
               'cost': cost, 'dom': dom, 'condition': condition, 'notes': '; '.join(notes)}
        what = f'{maker} {model}'.strip() + (f' · S/N {serial}' if serial else '') + f' · {status}' + (f' at {loc}' if loc else '')
        if key in seen:
            out.append({'n': n, 'action': 'skip', 'what': what, 'msgs': ['The same row is already in this sheet'], 'rec': None, 'key': key, 'diffs': []})
            continue
        seen.add(key)
        old = c.execute('SELECT * FROM units WHERE import_key=?', (key,)).fetchone()
        if old is None and serial:
            for u in c.execute("SELECT * FROM units WHERE REPLACE(UPPER(TRIM(serial)),' ','')=?", (serial_key(serial),)):
                if squash(u['product_raw']) == squash(model) or squash(model) in squash(u['product_raw']):
                    old = u
                    break
        if old is not None:
            diffs = []
            if (old['status'] or '') != status:
                diffs.append(f'status: app {old["status"] or "—"}, sheet {status}')
            if (old['physical_location'] or '') != (loc or ''):
                diffs.append(f'location: app {old["physical_location"] or "—"}, sheet {loc or raw_loc or "—"}')
            if cost is not None and old['cost'] != cost:
                diffs.append(f'cost: app {old["cost"]}, sheet {cost}')
            out.append({'n': n, 'action': 'exists', 'what': what, 'msgs': ['Already in the app as ' + (old['inventory_code'] or f'#{old["id"]}')],
                        'rec': {'id': old['id'], 'url': f'/unit/{old["id"]}', 'label': old['inventory_code'] or f'#{old["id"]}'}, 'key': key, 'diffs': diffs})
            continue
        if not serial:
            msgs.append('No serial number')
        out.append({'n': n, 'action': 'new', 'what': what, 'msgs': msgs, 'rec': rec, 'key': key, 'diffs': []})
    return out


def eval_cores_shelf(ctx, kind, rows, m, opts, first, headers=None):
    c, out = ctx.c, []
    shelves = m.get('shelves', [])
    limit = opts.get('limit', 50)
    taken = 0
    for i, r in enumerate(rows):
        for col, shelf in enumerate(shelves):
            if not shelf or col >= len(r):
                continue
            model, bad = clean_model(r[col])
            if not model:
                continue
            n = first + i
            key = f'cores_shelf|{squash(shelf)}|{n}|{squash(model)}'
            maker, guessed = guess_maker(model, ctx.catalog)
            what = f'{maker} {model}'.strip() + f' · shelf {shelf}' + (' · marked BAD' if bad else '')
            old = c.execute('SELECT id, inventory_code FROM core_items WHERE import_key=?', (key,)).fetchone()
            if old is not None:
                out.append({'n': n, 'action': 'exists', 'what': what, 'msgs': ['Already in the app as ' + old['inventory_code']],
                            'rec': {'url': f'/cores/{old["id"]}', 'label': old['inventory_code']}, 'key': key, 'diffs': []})
                continue
            if taken >= limit:
                out.append({'n': n, 'action': 'skip', 'what': what, 'msgs': [f'Over the limit of {limit} for this import'], 'rec': None, 'key': key, 'diffs': []})
                continue
            taken += 1
            msgs = [f'Manufacturer worked out from the model: {maker}'] if guessed else ([] if maker else ['Manufacturer unknown'])
            notes = ["From the core shelf list (no serial)."] + (['Marked BAD on the list.'] if bad else [])
            out.append({'n': n, 'action': 'new', 'what': what, 'msgs': msgs, 'key': key, 'diffs': [],
                        'rec': {'manufacturer': maker, 'model': model, 'location': shelf, 'notes': ' '.join(notes)}})
    return out


def customer_for(ctx, name):
    k = squash(name)
    cid = ctx.customers.get(k)
    if cid:
        row = ctx.c.execute('SELECT id, client_code, name FROM clients WHERE id=?', (cid,)).fetchone()
        if row:
            return row
    return None


def common_spellings(rows, col):
    """squash -> the most common spelling in this sheet (for vendor names)."""
    seen = {}
    for r in rows:
        v = txt(r[col]) if col is not None and col < len(r) else ''
        if v:
            seen.setdefault(squash(v), Counter())[v] += 1
    return {k: (v.most_common(1)[0][0].title() if v.most_common(1)[0][0].islower() else v.most_common(1)[0][0]) for k, v in seen.items()}


def eval_repairs(ctx, kind, rows, m, opts, first):
    c, out, seen = ctx.c, [], set()
    vendors = common_spellings(rows, m['fields'].get('vendor'))
    for i, r in enumerate(rows):
        n = first + i
        model = txt(get(r, m, 'model'))
        serial, raw_serial = extract_serial(get(r, m, 'serial'))
        name = txt(get(r, m, 'customer'))
        if not model and not serial and not name:
            continue
        msgs = []
        d = as_date(get(r, m, 'date'))
        is_open = open_status(get(r, m, 'status'))
        est = txt(get(r, m, 'estimate'))
        est = '' if est.lower() in ('no est', 'yes', 'n/a', 'none') else est
        po = txt(get(r, m, 'po'))
        notes = []
        if po and not re.search(r'\d', po):
            notes.append(f'PO column: {po}'); po = ''
        if raw_serial:
            notes.append(f'Serial as written: {raw_serial}')
        vendor = vendor_name(get(r, m, 'vendor'), vendors)
        maker, guessed = guess_maker(model, ctx.catalog)
        key = f'repairs_vendor|{serial_key(serial)}|{est or d}|{squash(model)}'
        what = f'{name} · {maker} {model}'.strip() + (f' · S/N {serial}' if serial else '') + (f' · {vendor}' if vendor else '')
        if key in seen:
            out.append({'n': n, 'action': 'skip', 'what': what, 'msgs': ['The same row is already in this sheet'], 'rec': None, 'key': key, 'diffs': []})
            continue
        seen.add(key)
        if not name:
            out.append({'n': n, 'action': 'problem', 'what': what, 'msgs': ['No customer'], 'rec': None, 'key': key, 'diffs': []})
            continue
        client = customer_for(ctx, name)
        if client is None:
            out.append({'n': n, 'action': 'problem', 'what': what, 'msgs': [f'Customer "{name}" not decided yet (Customers step)'], 'rec': None, 'key': key, 'diffs': []})
            continue
        if is_open is None:
            msgs.append(f'Status "{txt(get(r, m, "status"))}" read as closed')
            is_open = False
        if not d:
            msgs.append('No date: received set to the import day')
        action = 'new'
        stage = 'At Partner' if is_open else 'Closed'
        if is_open and stale(d):
            action, stage = 'archive', 'Closed'
            msgs.append('Open for more than 6 months: imported as closed (archived)')
        if guessed:
            msgs.append(f'Manufacturer worked out from the model: {maker}')
        old = c.execute('SELECT id, inventory_code, rma, stage FROM customer_repairs WHERE import_key=?', (key,)).fetchone()
        if old is None and serial:
            old = c.execute("SELECT id, inventory_code, rma, stage FROM customer_repairs WHERE REPLACE(UPPER(TRIM(serial)),' ','')=? AND stage<>'Closed'",
                            (serial_key(serial),)).fetchone()
        if old is not None:
            diffs = [f'stage: app {old["stage"]}, sheet {stage}'] if old['stage'] != stage else []
            out.append({'n': n, 'action': 'exists', 'what': what, 'msgs': [f'Already in the app as {old["inventory_code"] or old["rma"]}'],
                        'rec': {'url': f'/repairs/{old["id"]}', 'label': old['inventory_code'] or old['rma']}, 'key': key, 'diffs': diffs})
            continue
        out.append({'n': n, 'action': action, 'what': what, 'msgs': msgs, 'key': key, 'diffs': [],
                    'rec': {'client_id': client['id'], 'manufacturer': maker, 'model': model, 'serial': serial, 'date': d, 'stage': stage,
                            'estimate': est, 'vendor': vendor, 'po': po, 'notes': '; '.join(notes)}})
    return out


def eval_cores_vendor(ctx, kind, rows, m, opts, first):
    c, out, seen = ctx.c, [], set()
    vendors = common_spellings(rows, m['fields'].get('vendor'))
    for i, r in enumerate(rows):
        n = first + i
        model, bad = clean_model(get(r, m, 'model'))
        serial, raw_serial = extract_serial(get(r, m, 'serial'))
        if not model and not serial:
            continue
        msgs, notes = [], []
        d = as_date(get(r, m, 'date'))
        is_open = open_status(get(r, m, 'status'))
        vendor = vendor_name(get(r, m, 'vendor'), vendors)
        rma, po = txt(get(r, m, 'rma')), txt(get(r, m, 'po'))
        owner = txt(get(r, m, 'ownership'))
        if owner and squash(owner) not in ('ccmedical', 'ccmedica', 'ccmedicl', 'cc'):
            msgs.append(f'Ownership says "{owner}"'); notes.append(f'Ownership on the sheet: {owner}')
        if raw_serial:
            notes.append(f'Serial as written: {raw_serial}')
        maker, guessed = guess_maker(model, ctx.catalog)
        key = f'cores_vendor|{serial_key(serial)}|{po or rma or d}|{squash(model)}'
        what = f'{maker} {model}'.strip() + (f' · S/N {serial}' if serial else '') + (f' · {vendor}' if vendor else '')
        if key in seen:
            out.append({'n': n, 'action': 'skip', 'what': what, 'msgs': ['The same row is already in this sheet'], 'rec': None, 'key': key, 'diffs': []})
            continue
        seen.add(key)
        if is_open is None:
            msgs.append(f'Status "{txt(get(r, m, "status"))}" read as closed')
            is_open = False
        old = c.execute('SELECT id, inventory_code, stage FROM core_items WHERE import_key=?', (key,)).fetchone()
        if old is not None:
            out.append({'n': n, 'action': 'exists', 'what': what, 'msgs': ['Already in the app as ' + old['inventory_code']],
                        'rec': {'url': f'/cores/{old["id"]}', 'label': old['inventory_code']}, 'key': key, 'diffs': []})
            continue
        if serial and is_open:
            t = c.execute("SELECT id, inventory_code, rma, partner, partner_po FROM customer_repairs WHERE REPLACE(UPPER(TRIM(serial)),' ','')=? AND stage<>'Closed'",
                          (serial_key(serial),)).fetchone()
            if t is not None:
                out.append({'n': n, 'action': 'link', 'what': what, 'msgs': [f'Same serial as open customer repair {t["inventory_code"] or t["rma"]}: '
                                                                             'linked to it, no core ticket'],
                            'rec': {'repair_id': t['id'], 'label': t['inventory_code'] or t['rma'], 'vendor': vendor, 'po': po, 'rma': rma},
                            'key': key, 'diffs': []})
                continue
        action, stage = 'new', ('At Vendor' if is_open else 'Archived')
        if not is_open:
            msgs.append('Closed on the sheet: kept as history (Archived)')
        elif stale(d):
            action, stage = 'archive', 'Archived'
            msgs.append('Open for more than 6 months: archived')
        if guessed:
            msgs.append(f'Manufacturer worked out from the model: {maker}')
        if not d:
            msgs.append('No date on the sheet')
        out.append({'n': n, 'action': action, 'what': what, 'msgs': msgs, 'key': key, 'diffs': [],
                    'rec': {'manufacturer': maker, 'model': model, 'serial': serial, 'date': d, 'stage': stage, 'vendor': vendor,
                            'po': po, 'rma': rma, 'notes': '; '.join(notes + (['Marked BAD.'] if bad else []))}})
    return out


def eval_loaners(ctx, kind, rows, m, opts, first):
    c, out, seen = ctx.c, [], set()
    for i, r in enumerate(rows):
        n = first + i
        model = txt(get(r, m, 'model'))
        serial, raw_serial = extract_serial(get(r, m, 'serial'))
        name = txt(get(r, m, 'customer'))
        if not model and not serial and not name:
            continue
        msgs, notes = [], []
        d = as_date(get(r, m, 'date'))
        raw_status = txt(get(r, m, 'status'))
        is_open = open_status(raw_status)
        est = txt(get(r, m, 'estimate'))
        if est.lower() in ('yes', 'y', 'no', 'n', 'n/a'):
            notes.append(f'Estimate column: {est}'); est = ''
        rep, problem = ctx.rep(get(r, m, 'rep'))
        if problem:
            msgs.append(problem)
        if txt(get(r, m, 'notes')):
            notes.append(txt(get(r, m, 'notes')))
        if raw_serial:
            notes.append(f'Serial as written: {raw_serial}')
        key = f'loaners|{serial_key(serial)}|{d}|{squash(name)}|{squash(model)}'
        what = f'{name} · {model}' + (f' · S/N {serial}' if serial else '') + (f' · out {d}' if d else '')
        if key in seen:
            out.append({'n': n, 'action': 'skip', 'what': what, 'msgs': ['The same row is already in this sheet'], 'rec': None, 'key': key, 'diffs': []})
            continue
        seen.add(key)
        if not name:
            out.append({'n': n, 'action': 'problem', 'what': what, 'msgs': ['No customer'], 'rec': None, 'key': key, 'diffs': []})
            continue
        client = customer_for(ctx, name)
        if client is None:
            out.append({'n': n, 'action': 'problem', 'what': what, 'msgs': [f'Customer "{name}" not decided yet (Customers step)'], 'rec': None, 'key': key, 'diffs': []})
            continue
        if is_open is None:
            msgs.append(f'Status "{raw_status}" read as returned')
            is_open = False
        status, action = ('Open' if is_open else 'Returned'), 'new'
        if is_open and stale(d):
            status, action = 'Archived', 'archive'
            msgs.append('Open for more than 6 months: archived')
        if is_open and not d:
            msgs.append('Open with no date out')
        unit = None
        if serial:
            for u in c.execute("SELECT * FROM units WHERE REPLACE(UPPER(TRIM(serial)),' ','')=? ORDER BY status='On loan' DESC, id DESC", (serial_key(serial),)):
                unit = u
                break
        diffs = []
        if unit is None:
            msgs.append('No stock item with this serial')
        elif status == 'Open' and unit['status'] != 'On loan':
            diffs.append(f'stock item {unit["inventory_code"] or unit["id"]} is {unit["status"]} in the app, on loan on the sheet (app kept)')
        old = c.execute('SELECT id, code, status FROM loaners WHERE import_key=?', (key,)).fetchone()
        if old is not None:
            if old['status'] != status:
                diffs.append(f'status: app {old["status"]}, sheet {status}')
            out.append({'n': n, 'action': 'exists', 'what': what, 'msgs': [f'Already in the app as {old["code"]}'],
                        'rec': {'url': f'/loaners/{old["id"]}', 'label': old['code']}, 'key': key, 'diffs': diffs})
            continue
        out.append({'n': n, 'action': action, 'what': what, 'msgs': msgs, 'key': key, 'diffs': diffs,
                    'rec': {'client_id': client['id'], 'unit_id': unit['id'] if unit else None, 'rep': rep, 'estimate': est, 'model': model,
                            'serial': serial, 'date': d, 'status': status, 'notes': '; '.join(notes)}})
    return out


REMINDER_COLS = (('rem15', 'rem15_at'), ('rem30', 'rem30_at'), ('remfinal', 'remfinal_at'))


def eval_owed(ctx, kind, rows, m, opts, first):
    """v1.31: Customer owed cores -> OC- records. Reminder columns with anything in them count as sent."""
    c, out, seen = ctx.c, [], set()
    for i, r in enumerate(rows):
        n = first + i
        model = txt(get(r, m, 'model'))
        name = txt(get(r, m, 'customer'))
        if not model and not name:
            continue
        msgs, notes = [], []
        d = as_date(get(r, m, 'date'))
        due = as_date(get(r, m, 'due'))
        raw_status = txt(get(r, m, 'status'))
        is_open = open_status(raw_status)
        po, rma = txt(get(r, m, 'po')), txt(get(r, m, 'rma'))
        for k in ('notes', 'notes2'):
            if txt(get(r, m, k)):
                notes.append(txt(get(r, m, k)))
        stamps = {}
        for k, col in REMINDER_COLS:
            v = get(r, m, k)
            if txt(v) and txt(v).lower() not in ('no', 'n', '-', 'n/a', 'na'):
                day = as_date(v)
                stamps[col] = (day + 'T12:00:00+00:00') if day else now_iso()
        key = f'owed|{squash(name)}|{d}|{squash(po)}|{squash(rma)}|{squash(model)}'
        what = f'{name} · {model}' + (f' · PO {po}' if po else '') + (f' · owed {d}' if d else '')
        if key in seen:
            out.append({'n': n, 'action': 'skip', 'what': what, 'msgs': ['The same row is already in this sheet'], 'rec': None, 'key': key, 'diffs': []})
            continue
        seen.add(key)
        if not name:
            out.append({'n': n, 'action': 'problem', 'what': what, 'msgs': ['No customer'], 'rec': None, 'key': key, 'diffs': []})
            continue
        client = customer_for(ctx, name)
        if client is None:
            out.append({'n': n, 'action': 'problem', 'what': what, 'msgs': [f'Customer "{name}" not decided yet (Customers step)'], 'rec': None, 'key': key, 'diffs': []})
            continue
        if is_open is None:
            msgs.append(f'Status "{raw_status}" read as closed')
            is_open = False
        action = 'new'
        if is_open:
            status = 'Open'
            if stale(d):
                status, action = 'Archived', 'archive'
                msgs.append('Open for more than 6 months: archived')
            elif not d:
                msgs.append('Open with no date owed (no reminders until one is set)')
        else:
            status = 'Received' if 'receiv' in raw_status.lower() else 'Closed'
            msgs.append('Closed on the sheet: kept as history')
        old = c.execute('SELECT id, code, status FROM owed_cores WHERE import_key=?', (key,)).fetchone()
        if old is not None:
            diffs = [f'status: app {old["status"]}, sheet {status}'] if old['status'] != status else []
            out.append({'n': n, 'action': 'exists', 'what': what, 'msgs': [f'Already in the app as {old["code"]}'],
                        'rec': {'url': f'/owed-cores/{old["id"]}', 'label': old['code']}, 'key': key, 'diffs': diffs})
            continue
        out.append({'n': n, 'action': action, 'what': what, 'msgs': msgs, 'key': key, 'diffs': [],
                    'rec': {'client_id': client['id'], 'po': po, 'rma': rma, 'model': model, 'date': d, 'due': due, 'status': status,
                            'stamps': stamps, 'notes': '; '.join(notes)}})
    return out


def eval_vendor(ctx, kind, rows, m, opts, first):
    """v1.31: Cores owed to vendors (VO-) and returns to vendors for credit (VR-)."""
    c, out, seen = ctx.c, [], set()
    vendors = common_spellings(rows, m['fields'].get('vendor'))
    vkind = 'core' if kind == 'vendor_cores' else 'return'
    for i, r in enumerate(rows):
        n = first + i
        model = txt(get(r, m, 'model'))
        serial, raw_serial = extract_serial(get(r, m, 'serial'))
        if not model and not serial:
            continue
        msgs, notes = [], []
        d = as_date(get(r, m, 'date'))
        due = as_date(get(r, m, 'due'))
        raw_status = txt(get(r, m, 'status'))
        is_open = open_status(raw_status)
        vendor = vendor_name(get(r, m, 'vendor'), vendors)
        po, rma, memo, tracking = txt(get(r, m, 'po')), txt(get(r, m, 'rma')), txt(get(r, m, 'credit_memo')), txt(get(r, m, 'tracking'))
        if txt(get(r, m, 'notes')):
            notes.append(txt(get(r, m, 'notes')))
        if raw_serial:
            notes.append(f'Serial as written: {raw_serial}')
        if vkind == 'core':
            key = f'vcore|{squash(vendor)}|{d}|{squash(po)}|{squash(model)}'
        else:
            key = f'vret|{d}|{squash(po)}|{squash(rma)}|{serial_key(serial)}|{squash(model)}'
        what = (f'{vendor} · ' if vendor else '') + model + (f' · S/N {serial}' if serial else '') + (f' · PO {po}' if po else '')
        if key in seen:
            out.append({'n': n, 'action': 'skip', 'what': what, 'msgs': ['The same row is already in this sheet'], 'rec': None, 'key': key, 'diffs': []})
            continue
        seen.add(key)
        if vkind == 'core' and not vendor:
            msgs.append('No vendor')
        if is_open is None:
            msgs.append(f'Status "{raw_status}" read as closed')
            is_open = False
        action = 'new'
        if is_open:
            status = 'Shipped' if tracking else 'Open'
            if stale(d):
                status, action = 'Archived', 'archive'
                msgs.append('Open for more than 6 months: archived')
        else:
            status = 'Credited' if (vkind == 'return' and ('credit' in raw_status.lower() or memo)) else 'Closed'
            msgs.append('Closed on the sheet: kept as history')
        old = c.execute('SELECT id, code, status FROM vendor_items WHERE import_key=?', (key,)).fetchone()
        if old is not None:
            diffs = [f'status: app {old["status"]}, sheet {status}'] if old['status'] != status else []
            out.append({'n': n, 'action': 'exists', 'what': what, 'msgs': [f'Already in the app as {old["code"]}'],
                        'rec': {'url': f'/vendor-returns/{old["id"]}', 'label': old['code']}, 'key': key, 'diffs': diffs})
            continue
        out.append({'n': n, 'action': action, 'what': what, 'msgs': msgs, 'key': key, 'diffs': [],
                    'rec': {'kind': vkind, 'vendor': vendor, 'po': po, 'rma': rma, 'credit_memo': memo, 'model': model, 'serial': serial,
                            'tracking': tracking, 'date': d, 'due': due, 'status': status, 'notes': '; '.join(notes)}})
    return out


# ---------------------------------------------------------------- saving
def backup_copy(db_path, bid):
    """Copy the database (accounts left out) to backups/before-import-<batch>-<time>.db; returns the file name."""
    folder = Path(db_path).parent / 'backups'
    folder.mkdir(exist_ok=True)
    name = f'before-import-{bid}-{datetime.now().strftime("%Y%m%d-%H%M%S")}.db'
    src = sqlite3.connect(db_path)
    dst = sqlite3.connect(folder / name)
    with dst:
        src.backup(dst)
    src.close()
    dst.execute('DELETE FROM users')
    dst.commit()
    dst.execute('VACUUM')
    dst.close()
    return name


def apply_rows(ctx, f, rows, code_maker):
    """Save the New / Archive / Link rows of a step; returns (counts, results). Rows marked exists are logged only."""
    c, kind, actor = ctx.c, f['kind'], g.user['username']
    results, counts = [], Counter()
    created = now_iso()
    add_products = json.loads(f['options'] or '{}').get('add_products', kind == 'stock_other')
    matcher = PD.product_matcher(c) if kind in ('stock_us', 'stock_other') else None
    for row in rows:
        a, rec = row['action'], row['rec']
        counts[a] += 1
        url = label = None
        msg = '; '.join(row['msgs'] + row['diffs'])
        if a in ('new', 'archive') and kind in ('stock_us', 'stock_other'):
            if add_products and rec['manufacturer'] and not matcher(rec['manufacturer'], rec['model']):
                cat = 'OTH' if kind == 'stock_other' else 'PRB'
                c.execute("INSERT OR IGNORE INTO products(category, manufacturer, model, display_name, review_status, active) VALUES (?,?,?,?,?,1)",
                          (cat, rec['manufacturer'], rec['model'], f"{rec['manufacturer']} {rec['model']}", 'Pending Review'))
                matcher = PD.product_matcher(c)        # v1.28: rebuilt only when a product was added (was once per row)
            code = code_maker(c, 'CC')
            uid = c.execute("""INSERT INTO units(source_sheet, source_row, manufacturer, product_raw, product_key, serial, cost, dom, notes,
                               location_raw, physical_location, status, condition, review, inventory_code, received_by, import_key)
                               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                            (f"import:{f['id']}", row['n'], rec['manufacturer'] or None, rec['model'], rec['model'].upper(), rec['serial'],
                             rec['cost'], rec['dom'], rec['notes'], rec['location_raw'], rec['location'], rec['status'], rec['condition'],
                             '', code, actor, row['key'])).lastrowid
            c.execute('INSERT INTO movements(unit_id, old_location, new_location, note, actor) VALUES (?,?,?,?,?)',
                      (uid, None, rec['location'] or rec['status'], f"Imported from {f['filename']} ({f['sheet']}, row {row['n']})", actor))
            url, label = f'/unit/{uid}', code
        elif a == 'new' and kind == 'cores_shelf':
            code = code_maker(c, 'CR')
            cid = c.execute("""INSERT INTO core_items(inventory_code, manufacturer, product_raw, serial, location, original_cost, stage, notes,
                               created_at, stage_started_at, received_by, import_key) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                            (code, rec['manufacturer'] or None, rec['model'], '', rec['location'], 0, 'Needs Repair', rec['notes'], created, created,
                             actor, row['key'])).lastrowid
            url, label = f'/cores/{cid}', code
        elif a in ('new', 'archive') and kind == 'cores_vendor':
            code = code_maker(c, 'CR')
            when = (rec['date'] + 'T12:00:00+00:00') if rec['date'] else created
            cid = c.execute("""INSERT INTO core_items(inventory_code, manufacturer, product_raw, serial, location, original_cost, stage, notes,
                               created_at, stage_started_at, received_by, vendor, vendor_po, vendor_rma, import_key)
                               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                            (code, rec['manufacturer'] or None, rec['model'], rec['serial'], None, 0, rec['stage'], rec['notes'], when, when, actor,
                             rec['vendor'] or None, rec['po'] or None, rec['rma'] or None, row['key'])).lastrowid
            c.execute("""INSERT INTO core_transactions(core_id, performed_at, technician, description, labor_method, labor_hours, labor_rate,
                         labor_cost, parts_cost, other_cost, work_date, actor, new_stage) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                      (cid, created, 'Import', f"Imported from {f['filename']} (row {row['n']})"
                       + (f": at {rec['vendor']}" if rec['vendor'] else '') + (f", PO {rec['po']}" if rec['po'] else '')
                       + (f", RMA {rec['rma']}" if rec['rma'] else '') + ('. ' + '; '.join(row['msgs']) if row['msgs'] else ''),
                       'none', 0, 0, 0, 0, 0, rec['date'] or date.today().isoformat(), actor, rec['stage']))
            url, label = f'/cores/{cid}', code
        elif a == 'link' and kind == 'cores_vendor':
            t = c.execute('SELECT * FROM customer_repairs WHERE id=?', (rec['repair_id'],)).fetchone()
            sets = {}
            if rec['vendor'] and not t['partner']:
                sets['partner'] = rec['vendor']
            if rec['po'] and not t['partner_po']:
                sets['partner_po'] = rec['po']
            if sets:
                c.execute('UPDATE customer_repairs SET ' + ', '.join(f'{k}=?' for k in sets) + ' WHERE id=?', [*sets.values(), t['id']])
            c.execute('INSERT INTO repair_log(repair_id, at, actor, kind, text) VALUES (?,?,?,?,?)',
                      (t['id'], created, actor, 'edit', f"Also on the old outsource-repairs sheet ({f['filename']}, row {row['n']})"
                       + (f": {rec['vendor']}" if rec['vendor'] else '') + (f", PO {rec['po']}" if rec['po'] else '') + (f", RMA {rec['rma']}" if rec['rma'] else '')))
            url, label = f'/repairs/{t["id"]}', rec['label']
        elif a in ('new', 'archive') and kind == 'repairs_vendor':
            import repairs as R
            client = c.execute('SELECT id, name FROM clients WHERE id=?', (rec['client_id'],)).fetchone()
            when = (rec['date'] + 'T12:00:00+00:00') if rec['date'] else created
            received = rec['date'] or date.today().isoformat()
            fields = {'manufacturer': rec['manufacturer'], 'model': rec['model'], 'serial': rec['serial'], 'location': '',
                      'notes': rec['notes']}
            rid = R.create_ticket(c, client, '', received, fields, note=f"Imported from {f['filename']} (row {row['n']})",
                                  code=code_maker(c, 'RP'), when=when)
            sets = {'stage': rec['stage'], 'stage_started_at': when, 'estimate_number': rec['estimate'] or None, 'partner': rec['vendor'] or None,
                    'partner_po': rec['po'] or None, 'import_key': row['key']}
            if rec['stage'] == 'Closed':
                sets['completed_at'] = when
            c.execute('UPDATE customer_repairs SET ' + ', '.join(f'{k}=?' for k in sets) + ' WHERE id=?', [*sets.values(), rid])
            R.log(c, rid, 'stage', 'Imported: ' + ('at the repair partner' if rec['stage'] == 'At Partner' else
                                                    'closed on the old sheet' if a == 'new' else 'archived (open for more than 6 months)')
                  + (f" ({rec['vendor']})" if rec['vendor'] else ''), old_stage='Received', new_stage=rec['stage'], when=when)
            r = c.execute('SELECT inventory_code FROM customer_repairs WHERE id=?', (rid,)).fetchone()
            url, label = f'/repairs/{rid}', r['inventory_code']
        elif a in ('new', 'archive') and kind == 'loaners':
            unit = c.execute('SELECT * FROM units WHERE id=?', (rec['unit_id'],)).fetchone() if rec['unit_id'] else None
            client = c.execute('SELECT id, name FROM clients WHERE id=?', (rec['client_id'],)).fetchone()
            lid = LN.create_loan(c, unit=unit, client=client, rep=rec['rep'], estimate=rec['estimate'], model=rec['model'], serial=rec['serial'],
                                 out_date=rec['date'], status=rec['status'], notes=rec['notes'], actor=actor, import_key=row['key'], when=created)
            LN.log(c, lid, f"Imported from {f['filename']} ({f['sheet']}, row {row['n']})" + ('. ' + '; '.join(row['msgs']) if row['msgs'] else ''), actor)
            code = c.execute('SELECT code FROM loaners WHERE id=?', (lid,)).fetchone()[0]
            url, label = f'/loaners/{lid}', code
        elif a in ('new', 'archive') and kind == 'owed_cores':
            client = c.execute('SELECT id, name FROM clients WHERE id=?', (rec['client_id'],)).fetchone()
            oid = OW.create_owed(c, client=client, po=rec['po'], rma=rec['rma'], model=rec['model'], owed_date=rec['date'], due_date=rec['due'],
                                 status=rec['status'], notes=rec['notes'], stamps=rec['stamps'], actor=actor, import_key=row['key'], when=created)
            OW.log_owed(c, oid, f"Imported from {f['filename']} ({f['sheet']}, row {row['n']})" + ('. ' + '; '.join(row['msgs']) if row['msgs'] else ''), actor)
            label = c.execute('SELECT code FROM owed_cores WHERE id=?', (oid,)).fetchone()[0]
            url = f'/owed-cores/{oid}'
        elif a in ('new', 'archive') and kind in ('vendor_cores', 'vendor_returns'):
            vid = OW.create_vendor(c, rec['kind'], vendor=rec['vendor'], po=rec['po'], rma=rec['rma'], credit_memo=rec['credit_memo'], model=rec['model'],
                                   serial=rec['serial'], tracking=rec['tracking'], item_date=rec['date'], due_date=rec['due'], status=rec['status'],
                                   notes=rec['notes'], actor=actor, import_key=row['key'], when=created)
            OW.log_vendor(c, vid, f"Imported from {f['filename']} ({f['sheet']}, row {row['n']})" + ('. ' + '; '.join(row['msgs']) if row['msgs'] else ''), actor)
            label = c.execute('SELECT code FROM vendor_items WHERE id=?', (vid,)).fetchone()[0]
            url = f'/vendor-returns/{vid}'
        elif a == 'exists':
            url, label = (rec or {}).get('url'), (rec or {}).get('label')
        c.execute('INSERT INTO import_results(batch_id, file_id, row_no, action, record_url, record_label, message) VALUES (?,?,?,?,?,?,?)',
                  (f['batch_id'], f['id'], row['n'], a, url, label, msg))
        results.append(row)
    if kind in ('stock_us', 'stock_other'):
        PD.link_units(c)
    return dict(counts), results


def apply_customers(c, batch, groups, choices_):
    """Create or link the batch's customers. choices_: key -> 'link:<id>' | 'merge:<key>' | 'new'. Returns counts."""
    mapping = json.loads(batch['customers'] or '{}')
    made = Counter()
    pending_merge = []
    for gr in groups:
        pick = choices_.get(gr['key'], '')
        if pick.startswith('link:') and pick[5:].isdigit():
            mapping[gr['key']] = int(pick[5:]); made['linked'] += 1
        elif pick.startswith('merge:'):
            pending_merge.append((gr, pick[6:]))
        else:
            existing = mapping.get(gr['key'])
            if existing and c.execute('SELECT 1 FROM clients WHERE id=?', (existing,)).fetchone():
                continue
            flagged = gr['kind'] == 'flag'
            cid = create_client(c, gr['name'], actor=g.user['username'],
                                notes=('Check this customer: the old sheets only had the number "%s" as its name.' % gr['name']) if flagged else None)
            client_log(c, cid, 'System', 'Created by the import', f"From the old sheets ({gr['count']} row{'s' if gr['count'] != 1 else ''})",
                       g.user['username'])
            mapping[gr['key']] = cid; made['created'] += 1
            if flagged:
                made['flagged'] += 1
    for gr, target in pending_merge:
        if target in mapping:
            mapping[gr['key']] = mapping[target]; made['merged'] += 1
        else:
            cid = create_client(c, gr['name'], actor=g.user['username'])
            mapping[gr['key']] = cid; made['created'] += 1
    c.execute('UPDATE import_batches SET customers=? WHERE id=?', (json.dumps(mapping), batch['id']))
    for key, cid in mapping.items():          # remembered for the next import of the sheets
        c.execute('INSERT OR REPLACE INTO import_customer_names(name_key, client_id, decided_by, decided_at) VALUES (?,?,?,?)',
                  (key, cid, g.user['username'], now_iso()))
    return dict(made)


# ---------------------------------------------------------------- v1.28: one run for the whole upload
# Every step is worked out by running the whole upload, in step order, inside one database transaction: stock first,
# then cores on shelves, customers, repairs, our items at vendors, loaners, so a later step sees what an earlier one
# would add (a loan links to the stock item step 1 creates). For the previews the transaction is rolled back, so
# nothing is saved; the final "Take snapshot and import" runs the very same thing and commits it, all or nothing.
SAVED = ('new', 'archive', 'link')
INFO = ('Manufacturer worked out from the model', 'Already in the app as', 'Closed on the sheet: kept as history')
LEFT_OUT = 'Left out (your choice)'


def level(row):
    """ok (✓ green, goes in as it is), ck (⚑ yellow, a small thing to look at) or pr (⚑ red, left out unless fixed)."""
    if row['action'] == 'problem':
        return 'pr'
    if row['action'] in ('skip', 'archive', 'link') or row['diffs']:
        return 'ck'
    if any(not m.startswith(INFO) for m in row['msgs']):
        return 'ck'
    return 'ok'


def row_id(row):
    return row['key'] or f"row{row['n']}"


def default_picks(groups):
    out = {}
    for gr in groups:
        if gr['kind'] == 'match':
            out[gr['key']] = f"link:{gr['client']['id']}"
        elif gr['kind'] == 'similar' and gr['sure']:
            out[gr['key']] = f"merge:{gr['suggest_key']}" if gr['suggest_key'] else f"link:{gr['suggest']['id']}"
        else:
            out[gr['key']] = 'new'
    return out


def customer_level(gr, pick):
    return 'ck' if gr['kind'] in ('similar', 'flag') else 'ok'


def plan_steps(batch, files):
    """The upload's steps in run order: one per tab being imported, plus Customers when repairs or loaners need them."""
    items = [{'type': 'file', 'order': KINDS[f['kind']]['order'], 'f': f, 'key': f'f{f["id"]}',
              'label': KINDS[f['kind']]['label'], 'confirmed': bool(json.loads(f['options'] or '{}').get('confirmed'))}
             for f in files if f['kind'] in KINDS and f['state'] != 'skipped']
    if any(s['f']['kind'] in CUSTOMER_KINDS for s in items):
        items.append({'type': 'customers', 'order': CUSTOMERS_ORDER, 'f': None, 'key': 'customers', 'label': 'Customers',
                      'confirmed': batch['customer_picks'] is not None})
    items.sort(key=lambda s: (s['order'], s['f']['id'] if s['f'] else 0))
    for i, s in enumerate(items, 1):
        s['n'] = i
    return items


def run_upload(c, bid, code_maker, keep=False):
    """Work out (keep=False, rolled back) or import (keep=True, committed) a whole upload. Returns what each step found:
    {'plan', 'rows': {file id: rows}, 'counts': {file id: Counter}, 'groups', 'picks', 'made'}."""
    c.execute('BEGIN IMMEDIATE')
    try:
        b = c.execute('SELECT * FROM import_batches WHERE id=?', (bid,)).fetchone()
        if keep and b['finished_at']:
            raise ValueError('already imported')
        files = c.execute('SELECT * FROM import_files WHERE batch_id=? ORDER BY id', (bid,)).fetchall()
        plan = plan_steps(b, files)
        res = {'plan': plan, 'rows': {}, 'counts': {}, 'groups': [], 'picks': {}, 'made': {}}
        for s in plan:
            if s['type'] == 'customers':
                groups = customer_groups(c, files)
                picks = default_picks(groups)
                picks.update({k: v for k, v in json.loads(b['customer_picks'] or '{}').items() if k in picks})
                res['groups'], res['picks'] = groups, picks
                res['made'] = apply_customers(c, b, groups, picks)
                if keep:
                    for gr in groups:
                        c.execute('INSERT INTO import_results(batch_id, file_id, row_no, action, record_url, record_label, message) VALUES (?,?,?,?,?,?,?)',
                                  (bid, None, None, 'customer', None, gr['name'], f"{picks.get(gr['key']) or 'new'} ({gr['count']} rows)"))
                b = c.execute('SELECT * FROM import_batches WHERE id=?', (bid,)).fetchone()
                continue
            f = s['f']
            ctx = Ctx(c, b)
            rows = evaluate(ctx, f)
            out = set(json.loads(f['options'] or '{}').get('leave_out', []))
            for r in rows:
                if r['action'] in SAVED and row_id(r) in out:
                    r['action'], r['msgs'] = 'skip', [LEFT_OUT] + r['msgs']
                r['level'], r['id'], r['chosen_out'] = level(r), row_id(r), row_id(r) in out
            res['rows'][f['id']] = rows
            counts, _ = apply_rows(ctx, f, rows, code_maker)
            res['counts'][f['id']] = Counter(counts)
            if keep:
                c.execute("UPDATE import_files SET state='imported', imported_at=?, result=? WHERE id=?", (now_iso(), json.dumps(counts), f['id']))
        if keep:
            c.execute('UPDATE import_batches SET finished_at=? WHERE id=?', (now_iso(), bid))
            c.commit()
        else:
            c.rollback()
    except Exception:
        c.rollback()
        raise
    return res


def summarise(res):
    """Per step: counts of ✓ / ⚑ / ⚑, rows saved, already here, no-changes flag and an overall status."""
    out = {}
    for s in res['plan']:
        if s['type'] == 'customers':
            lv = Counter(customer_level(gr, res['picks'].get(gr['key'])) for gr in res['groups'])
            d = {'ok': lv['ok'], 'ck': lv['ck'], 'pr': 0, 'n': len(res['groups']), 'saved': len(res['groups']), 'exists': 0, 'no_changes': False}
        else:
            rows = res['rows'].get(s['f']['id'], [])
            lv = Counter(r['level'] for r in rows)
            acts = Counter(r['action'] for r in rows)
            saved = sum(acts[a] for a in SAVED)
            d = {'ok': lv['ok'], 'ck': lv['ck'], 'pr': lv['pr'], 'n': len(rows), 'saved': saved, 'exists': acts['exists'], 'acts': acts,
                 'no_changes': saved == 0 and acts['exists'] > 0}
        d['status'] = 'pr' if d['pr'] else 'ck' if d['ck'] or d['no_changes'] else 'ok'
        out[s['key']] = d
    return out


def issue_list(res):
    """Every row that needs a look, red first: [{step, fid, f, row}] plus customer groups to decide."""
    items = []
    for s in res['plan']:
        if s['type'] == 'file':
            for r in res['rows'].get(s['f']['id'], []):
                if r['level'] != 'ok':
                    items.append({'step': s, 'f': s['f'], 'row': r, 'level': r['level']})
    items.sort(key=lambda x: (x['level'] != 'pr', x['step']['n'], x['row']['n']))
    custs = [gr for gr in res['groups'] if gr['kind'] in ('similar', 'flag')]
    return items, custs


def log_restore(c, filename, counts, safety, actor):
    """v1.28: a database restore is listed on Import data with the Excel uploads (written into the restored database)."""
    c.execute('INSERT INTO restore_log(at, by, filename, units, repairs, cores, safety) VALUES (?,?,?,?,?,?,?)',
              (now_iso(), actor, filename[:200], counts[0], counts[1], counts[2], 1 if safety else 0))


# ---------------------------------------------------------------- routes
def register_import_routes(app, conn, base_dir, db_path, code_maker):
    body = (Path(base_dir) / 'imports.html').read_text(encoding='utf-8')

    def render(**ctx):
        return simple_page('Import data', body, width=1240, kinds=KINDS, kind_choices=KIND_CHOICES, **ctx)

    def load_batch(c, bid):
        b = c.execute('SELECT * FROM import_batches WHERE id=?', (bid,)).fetchone()
        if b is None:
            c.close(); abort(404)
        return b

    def files_of(c, bid):
        return c.execute('SELECT * FROM import_files WHERE batch_id=? ORDER BY id', (bid,)).fetchall()

    def work_out(bid):
        """The rolled-back run of the whole upload (see run_upload) and its summary."""
        c = conn()
        try:
            res = run_upload(c, bid, code_maker)
        finally:
            c.close()
        return res, summarise(res)

    def step_url(bid, s):
        return url_for('import_customers', bid=bid) if s['type'] == 'customers' else url_for('import_step', bid=bid, fid=s['f']['id'])

    def neighbours(bid, plan, key):
        i = next((j for j, s in enumerate(plan) if s['key'] == key), 0)
        prev = step_url(bid, plan[i - 1]) if i > 0 else url_for('import_batch', bid=bid)
        nxt = step_url(bid, plan[i + 1]) if i + 1 < len(plan) else url_for('import_review', bid=bid)
        return prev, nxt, i + 1

    def finished_guard(b):
        if b['finished_at']:
            flash('This upload is already imported.')
            return redirect(url_for('import_batch', bid=b['id']))
        return None

    # ----- start: Excel sheets or a database file -----
    @app.get('/admin/import')
    def import_home():
        c = conn()
        batches = c.execute("""SELECT b.*, (SELECT COUNT(*) FROM import_files f WHERE f.batch_id=b.id) n_files,
                               (SELECT COUNT(*) FROM import_results r WHERE r.batch_id=b.id AND r.action IN ('new','archive','link')) n_saved,
                               (SELECT COUNT(*) FROM import_results r WHERE r.batch_id=b.id AND r.action IN ('problem','skip')) n_out
                               FROM import_batches b ORDER BY b.id DESC LIMIT 30""").fetchall()
        restores = c.execute('SELECT * FROM restore_log ORDER BY id DESC LIMIT 30').fetchall()
        c.close()
        recent = [{'type': 'excel', 'at': b['created_at'], 'b': b} for b in batches] + [{'type': 'db', 'at': r['at'], 'r': r} for r in restores]
        recent.sort(key=lambda x: x['at'] or '', reverse=True)
        from auth import roles_of
        return render(mode='start', recent=recent[:30], src=request.args.get('source', 'excel'),
                      is_super='SuperAdmin' in roles_of(g.user), can_restore=__import__('auth').can('restore'))

    @app.post('/admin/import')
    def import_upload():
        if request.form.get('safety') != 'yes' and request.form.get('skip_confirm') != 'yes':
            flash('Confirm skipping the safety snapshot (or tick "Take a safety snapshot first" again).'); return redirect(url_for('import_home'))
        uploads = [u for u in request.files.getlist('files') if u and u.filename]
        if not uploads:
            flash('Pick one or more Excel files (.xlsx).'); return redirect(url_for('import_home'))
        if len(uploads) > MAX_FILES:
            flash(f'Up to {MAX_FILES} files at a time.'); return redirect(url_for('import_home'))
        read, problems = [], []
        for u in uploads:
            name = Path(u.filename).name[:200]
            try:
                read.append((name, read_upload(u)))
            except ValueError as e:
                problems.append(f'{name} {e}')
        if problems:
            flash('Nothing uploaded: ' + '; '.join(problems)); return redirect(url_for('import_home'))
        c = conn()
        bid = c.execute('INSERT INTO import_batches(created_by, created_at, safety) VALUES (?,?,?)',
                        (g.user['username'], now_iso(), 1 if request.form.get('safety') == 'yes' else 0)).lastrowid
        remembered = {r['kind']: json.loads(r['mapping']) for r in c.execute('SELECT * FROM import_mappings')}
        for name, tabs in read:
            for sheet, hrow, headers, rows in tabs:
                kind, note = detect(name, sheet, headers)
                mapping = auto_mapping(kind, headers, rows) if kind in KINDS else {'fields': {}, 'values': {}}
                if kind in remembered:
                    old = remembered[kind]
                    for key, col in (old.get('header_names') or {}).items():
                        idx = [i for i, h in enumerate(headers) if hkey(h) == col]
                        if idx:
                            mapping['fields'][key] = idx[0]
                    mapping['values'].update(old.get('values', {}))
                if kind == 'cores_shelf':
                    mapping['shelves'] = [choices.location(h) or '' for h in headers]
                c.execute("""INSERT INTO import_files(batch_id, filename, sheet, kind, note, header_row, headers, cells, mapping, options, state)
                             VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                          (bid, name, sheet, kind, note, hrow, json.dumps(headers), json.dumps(rows), json.dumps(mapping),
                           json.dumps(default_options(kind)), 'skipped' if kind == 'skip' else 'new'))
        c.commit(); c.close()
        flash(f'Uploaded {len(read)} file{"s" if len(read) != 1 else ""}. Nothing is saved until the last step.')
        return redirect(url_for('import_batch', bid=bid))

    # ----- overview of an upload -----
    @app.get('/admin/import/<int:bid>')
    def import_batch(bid):
        c = conn()
        b = load_batch(c, bid)
        fs = files_of(c, bid)
        if b['finished_at']:
            counts = {r['file_id']: dict(n=r['n'], saved=r['saved'], out=r['out']) for r in c.execute(
                """SELECT file_id, COUNT(*) n, SUM(action IN ('new','archive','link')) saved, SUM(action IN ('problem','skip')) out
                   FROM import_results WHERE batch_id=? GROUP BY file_id""", (bid,))}
            c.close()
            return render(mode='done', b=b, files=fs, counts=counts)
        c.close()
        res, summ = work_out(bid)
        issues, custs = issue_list(res)
        totals = {k: sum(d[k] for d in summ.values()) for k in ('ok', 'ck', 'pr')}
        totals['no_changes'] = sum(1 for d in summ.values() if d['no_changes'])
        first_open = next((s for s in res['plan'] if not s['confirmed']), None)
        order = {s['f']['id']: s['n'] for s in res['plan'] if s['f']}
        fs = sorted(fs, key=lambda f: (order.get(f['id'], 999), f['id']))     # step order, tabs left out last
        return render(mode='overview', b=b, files=fs, plan=res['plan'], summ=summ, totals=totals, issues=issues[:6], custs=custs[:3],
                      n_issues=len(issues) + len(custs), start_url=step_url(bid, first_open) if first_open else url_for('import_review', bid=bid),
                      step_of={s['f']['id']: s for s in res['plan'] if s['f']}, here='overview')

    @app.post('/admin/import/<int:bid>/file/<int:fid>/kind')
    def import_kind(bid, fid):
        c = conn()
        b = load_batch(c, bid)
        f = c.execute('SELECT * FROM import_files WHERE id=? AND batch_id=?', (fid, bid)).fetchone()
        if f is None:
            c.close(); abort(404)
        if b['finished_at']:
            c.close(); flash('This upload is already imported.'); return redirect(url_for('import_batch', bid=bid))
        kind = request.form.get('kind', '')
        if kind not in KINDS and kind != 'skip':
            c.close(); flash('Pick what the tab holds.'); return redirect(url_for('import_batch', bid=bid))
        headers, rows = json.loads(f['headers']), json.loads(f['cells'])
        mapping = auto_mapping(kind, headers, rows) if kind in KINDS else {'fields': {}, 'values': {}}
        if kind == 'cores_shelf':
            mapping['shelves'] = [choices.location(h) or '' for h in headers]
        c.execute("UPDATE import_files SET kind=?, mapping=?, options=?, state=?, note=? WHERE id=?",
                  (kind, json.dumps(mapping), json.dumps(default_options(kind)), 'skipped' if kind == 'skip' else 'new',
                   "Left out by " + g.user['username'] if kind == 'skip' else '', fid))
        c.commit(); c.close()
        flash('Saved')
        return redirect(url_for('import_batch', bid=bid))

    # ----- one guided step: issues, fields + sample, every row -----
    @app.route('/admin/import/<int:bid>/step/<int:fid>', methods=['GET', 'POST'])
    def import_step(bid, fid):
        c = conn()
        b = load_batch(c, bid)
        f = c.execute('SELECT * FROM import_files WHERE id=? AND batch_id=?', (fid, bid)).fetchone()
        if f is None or f['kind'] not in KINDS or f['state'] == 'skipped':
            c.close(); abort(404)
        stop = finished_guard(b)
        if stop:
            c.close(); return stop
        headers, cells = json.loads(f['headers']), json.loads(f['cells'])
        mapping = json.loads(f['mapping'] or '{}') or {'fields': {}, 'values': {}}
        options = json.loads(f['options'] or '{}')
        if request.method == 'POST':
            form = request.form
            problem = None
            if f['kind'] == 'cores_shelf':
                mapping['shelves'] = [form.get(f'shelf_{i}', '') if form.get(f'shelf_{i}', '') in choices.LOCATIONS else '' for i in range(len(headers))]
                lim = form.get('limit', '50')
                options['limit'] = max(0, min(int(lim), MAX_ROWS)) if lim.isdigit() else 50
            elif any(k.startswith('map_') for k in form):
                fields, keys = {}, {k for k, *_ in KINDS[f['kind']]['fields']}
                for i in range(len(headers)):
                    key = form.get(f'map_{i}', '')
                    if key in keys:
                        if key in fields:
                            problem = f'Two columns go to the same field ({dict((k, l) for k, l, *_ in KINDS[f["kind"]]["fields"])[key]}). Pick one.'
                        fields[key] = i
                missing = [label for key, label, req, _ in KINDS[f['kind']]['fields'] if req and key not in fields]
                if missing and not problem:
                    problem = 'Pick a column for: ' + ', '.join(missing)
                if not problem:
                    mapping['fields'] = {k: fields.get(k) for k in keys}
            values = {}
            for i, (raw, count) in enumerate(location_values(f['kind'], headers, cells, mapping)):
                target = form.get(f'val_{i}', '')
                if target in VALUE_TARGETS:
                    values[raw] = target
            if f['kind'] != 'cores_shelf' and values:
                mapping['values'] = values
            if f['kind'] in ('stock_us', 'stock_other'):
                options['add_products'] = bool(form.get('add_products'))
            out = set(options.get('leave_out', []))
            for k in form:
                if k.startswith('row|'):
                    rid = k[4:]
                    (out.add if form.get('out|' + rid) == 'out' else out.discard)(rid)
            options['leave_out'] = sorted(out)
            options['confirmed'] = form.get('confirmed') == 'yes'
            c.execute('UPDATE import_files SET mapping=?, options=? WHERE id=?', (json.dumps(mapping), json.dumps(options), fid))
            names = {k: hkey(headers[v]) for k, v in mapping.get('fields', {}).items() if v is not None and v < len(headers)}
            c.execute('INSERT OR REPLACE INTO import_mappings(kind, mapping, updated_at) VALUES (?,?,?)',
                      (f['kind'], json.dumps({'header_names': names, 'values': mapping.get('values', {})}), now_iso()))
            c.commit(); c.close()
            if problem:
                flash(problem); return redirect(url_for('import_step', bid=bid, fid=fid))
            if form.get('go') == 'next':
                if not options['confirmed']:
                    flash('Tick "The fields and samples look right" first.'); return redirect(url_for('import_step', bid=bid, fid=fid))
                res, _ = work_out(bid)
                return redirect(neighbours(bid, res['plan'], f'f{fid}')[1])
            flash('Saved. The rows below are checked again with your choices.')
            return redirect(url_for('import_step', bid=bid, fid=fid, show=request.args.get('show', '')))
        c.close()
        res, summ = work_out(bid)
        rows = res['rows'].get(fid, [])
        prev, nxt, n = neighbours(bid, res['plan'], f'f{fid}')
        show = request.args.get('show', '')
        by_n = {}
        for r in rows:
            by_n.setdefault(r['n'], r['level'] if r['level'] != 'ok' or r['n'] not in by_n else by_n[r['n']])
        first = (f['header_row'] or 0) + 2
        sample = [{'n': first + i, 'cells': [txt(v) for v in r], 'level': by_n.get(first + i, '')}
                  for i, r in enumerate(cells) if any(txt(v) for v in r)][:8]
        cols = [i for i, h in enumerate(headers) if txt(h) or any(i < len(r) and txt(r[i]) for r in cells)]
        empty_cols = [txt(h) or f'Column {i + 1}' for i, h in enumerate(headers) if i not in cols]
        field_of = {v: k for k, v in mapping.get('fields', {}).items() if v is not None}
        values = location_values(f['kind'], headers, cells, mapping)
        return render(mode='step', b=b, f=f, kind=KINDS[f['kind']], plan=res['plan'], summ=summ, here=f'f{fid}', step_n=n,
                      d=summ[f'f{fid}'], issues=[r for r in rows if r['level'] != 'ok'][:300], rows=[r for r in rows if not show or r['level'] == show][:2000],
                      show=show, prev=prev, nxt=nxt, headers=headers, cols=cols, empty_cols=empty_cols, sample=sample, field_of=field_of,
                      fields=KINDS[f['kind']]['fields'], options=options, mapping=mapping, locations=choices.LOCATIONS,
                      values=[(raw, count, mapping.get('values', {}).get(raw, value_target_default(raw))) for raw, count in values]
                      if f['kind'] != 'cores_shelf' else [], value_targets=VALUE_TARGETS,
                      shelves=(mapping.get('shelves') or []) + [''] * len(headers))

    @app.get('/admin/import/<int:bid>/file/<int:fid>/columns')
    def import_columns(bid, fid):
        return redirect(url_for('import_step', bid=bid, fid=fid))           # v1.27 links

    @app.get('/admin/import/<int:bid>/file/<int:fid>/preview')
    def import_rows(bid, fid):
        return redirect(url_for('import_step', bid=bid, fid=fid))

    # ----- customers step -----
    @app.route('/admin/import/<int:bid>/customers', methods=['GET', 'POST'])
    def import_customers(bid):
        c = conn()
        b = load_batch(c, bid)
        stop = finished_guard(b)
        if stop:
            c.close(); return stop
        if request.method == 'POST':
            picks = json.loads(b['customer_picks'] or '{}')
            for k, v in request.form.items():
                if k.startswith('pick_') and (v == 'new' or re.match(r'^(link:\d+|merge:[a-z0-9]+)$', v)):
                    picks[k[5:]] = v
            c.execute('UPDATE import_batches SET customer_picks=? WHERE id=?', (json.dumps(picks), bid))
            c.commit(); c.close()
            res, _ = work_out(bid)
            if request.form.get('go') == 'next':
                return redirect(neighbours(bid, res['plan'], 'customers')[1])
            flash('Saved.')
            return redirect(url_for('import_customers', bid=bid))
        c.close()
        res, summ = work_out(bid)
        if not any(s['type'] == 'customers' for s in res['plan']):
            return redirect(url_for('import_batch', bid=bid))
        prev, nxt, n = neighbours(bid, res['plan'], 'customers')
        return render(mode='customers', b=b, plan=res['plan'], summ=summ, here='customers', step_n=n, d=summ['customers'],
                      groups=res['groups'], picks=res['picks'], prev=prev, nxt=nxt)

    # ----- all issues -----
    @app.route('/admin/import/<int:bid>/issues', methods=['GET', 'POST'])
    def import_issues(bid):
        c = conn()
        b = load_batch(c, bid)
        stop = finished_guard(b)
        if stop:
            c.close(); return stop
        if request.method == 'POST':
            form = request.form
            for f in files_of(c, bid):
                opts = json.loads(f['options'] or '{}')
                out = set(opts.get('leave_out', []))
                pre = f'row|{f["id"]}|'
                touched = False
                for k in form:
                    if k.startswith(pre):
                        rid = k[len(pre):]
                        (out.add if form.get(f'out|{f["id"]}|{rid}') == 'out' else out.discard)(rid)
                        touched = True
                if touched:
                    opts['leave_out'] = sorted(out)
                    c.execute('UPDATE import_files SET options=? WHERE id=?', (json.dumps(opts), f['id']))
            picks = json.loads(b['customer_picks'] or '{}') if b['customer_picks'] else None
            new_picks = {k[5:]: v for k, v in form.items() if k.startswith('pick_') and (v == 'new' or re.match(r'^(link:\d+|merge:[a-z0-9]+)$', v))}
            if new_picks:
                picks = picks or {}
                picks.update(new_picks)
                c.execute('UPDATE import_batches SET customer_picks=? WHERE id=?', (json.dumps(picks), bid))
            c.commit(); c.close()
            flash('Choices saved.')
            return redirect(url_for('import_issues', bid=bid, sev=request.args.get('sev', ''), tab=request.args.get('tab', '')))
        c.close()
        res, summ = work_out(bid)
        issues, custs = issue_list(res)
        sev, tab = request.args.get('sev', ''), request.args.get('tab', '')
        shown = [x for x in issues if (not sev or x['level'] == sev) and (not tab or x['step']['key'] == tab)]
        shown_custs = custs if (sev in ('', 'ck') and tab in ('', 'customers')) else []
        return render(mode='issues', b=b, plan=res['plan'], summ=summ, here='issues', items=shown[:1000], custs=shown_custs, picks=res['picks'],
                      sev=sev, tab=tab, n_pr=sum(1 for x in issues if x['level'] == 'pr'), n_ck=sum(1 for x in issues if x['level'] == 'ck') + len(custs),
                      n_all=len(issues) + len(custs), hidden=max(0, len(shown) - 1000))

    # ----- review and the one real import -----
    @app.get('/admin/import/<int:bid>/review')
    def import_review(bid):
        c = conn()
        b = load_batch(c, bid)
        stop = finished_guard(b)
        if stop:
            c.close(); return stop
        c.close()
        res, summ = work_out(bid)
        issues, custs = issue_list(res)
        unconfirmed = [s for s in res['plan'] if not s['confirmed']]
        totals = Counter()
        for s in res['plan']:
            if s['f']:
                totals.update(res['counts'].get(s['f']['id'], {}))
        return render(mode='review', b=b, plan=res['plan'], summ=summ, here='review', res=res, problems=[x for x in issues if x['level'] == 'pr'][:50],
                      n_problems=sum(1 for x in issues if x['level'] == 'pr'), unconfirmed=unconfirmed, totals=totals,
                      step_url=lambda s: step_url(bid, s))

    @app.post('/admin/import/<int:bid>/run')
    def import_run(bid):
        c = conn()
        b = load_batch(c, bid)
        stop = finished_guard(b)
        if stop:
            c.close(); return stop
        plan = plan_steps(b, files_of(c, bid))
        if not plan:
            c.close(); flash('Nothing to import in this upload.'); return redirect(url_for('import_batch', bid=bid))
        if any(not s['confirmed'] for s in plan):
            c.close(); flash('Go through every step first (each needs its "looks right" tick, and Customers saved).')
            return redirect(url_for('import_review', bid=bid))
        if b['safety']:
            c.execute('UPDATE import_batches SET backup_file=? WHERE id=?', (backup_copy(db_path, bid), bid))
            c.commit()
        try:
            res = run_upload(c, bid, code_maker, keep=True)       # one transaction: everything, or nothing if it fails
        except ValueError:
            c.close(); flash('This upload is already imported.'); return redirect(url_for('import_batch', bid=bid))
        finally:
            c.close()
        totals = Counter()
        for cnt in res['counts'].values():
            totals.update(cnt)
        made = res['made']
        flash(f"Imported: {sum(totals[a] for a in SAVED)} saved ({totals['new']} new, {totals['link']} linked, {totals['archive']} archived), "
              f"{totals['exists']} already here, {totals['problem'] + totals['skip']} left out"
              + (f"; customers: {made.get('created', 0)} created, {made.get('linked', 0) + made.get('merged', 0)} matched" if res['groups'] else '') + '.')
        return redirect(url_for('import_batch', bid=bid))

    @app.get('/admin/import/<int:bid>/log')
    def import_log(bid):
        c = conn()
        b = load_batch(c, bid)
        fid = request.args.get('file', '')
        action = request.args.get('action', '')
        where, args = ['r.batch_id=?'], [bid]
        if fid.isdigit():
            where.append('r.file_id=?'); args.append(int(fid))
        if action in ('new', 'archive', 'link', 'exists', 'problem', 'skip', 'customer', 'diff'):
            if action == 'diff':
                where.append("r.action='exists' AND r.message LIKE '%app %'")
            else:
                where.append('r.action=?'); args.append(action)
        rows = c.execute(f"""SELECT r.*, f.filename, f.sheet FROM import_results r LEFT JOIN import_files f ON f.id=r.file_id
                             WHERE {' AND '.join(where)} ORDER BY r.id LIMIT 3000""", args).fetchall()
        counts = Counter(r['action'] for r in c.execute('SELECT action FROM import_results WHERE batch_id=?', (bid,)))
        fs = files_of(c, bid)
        c.close()
        return render(mode='log', b=b, rows=rows, counts=counts, files=fs, fid=fid, action=action)

    @app.get('/admin/import/<int:bid>/backup')
    def import_backup(bid):
        c = conn()
        b = load_batch(c, bid)
        c.close()
        if not b['backup_file']:
            abort(404)
        path = Path(db_path).parent / 'backups' / b['backup_file']
        if not path.exists():
            flash('That snapshot file is no longer on the server (the free plan clears files on restart).')
            return redirect(url_for('import_batch', bid=bid))
        return send_file(path, as_attachment=True, download_name=b['backup_file'], mimetype='application/octet-stream')


def default_options(kind):
    return {'limit': 50} if kind == 'cores_shelf' else ({'add_products': kind == 'stock_other'} if kind in ('stock_us', 'stock_other') else {})
