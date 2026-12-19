"""Customer repair tickets (RP).

Each customer repair is a ticket, like an IT helpdesk: it has an ID (RP-...), an RMA
number, a serial number, and one team that owns it at each stage. This file holds the
stage rules, the database setup and the Customer Repairs pages.
"""
from markupsafe import escape
import re
import sqlite3
from datetime import date, datetime, timezone
from pathlib import Path

from flask import flash, g, redirect, render_template_string, request, url_for

from auth import ADMIN_ROLES, add_user_block, can, roles_of
from clients import client_label, resolve_client, serial_matches
from formatting import clean_link, clean_note, today_pacific, work_hours
import costs
import choices

# ---------------------------------------------------------------------------
# Stages
# ---------------------------------------------------------------------------
# For each stage: whose turn it is, whether it is "on hold" (waiting on someone outside
# the team, so the aging colours pause), and the guide text shown on the ticket.
STAGES = {
    'Received': {
        'team': 'Repair team', 'hold': False,
        'guide': "The unit is checked in and orange-taped. Repair team: pick it up and start the "
                 "evaluation. If we don't repair this model in-house, move it to At Partner instead.",
    },
    'In Evaluation': {
        'team': 'Repair team', 'hold': False,
        'guide': "Diagnose the unit and write the eval findings below: what's wrong, parts needed, rough "
                 "labor. Check this serial's past tickets: if the fault comes from our earlier work, tick "
                 "Warranty. If it can't be fixed, move it to Unrepairable.",
    },
    'Eval Complete': {
        'team': 'Sales', 'hold': False,
        'guide': "Sales: price the repair from the findings, enter the quoted price and the QuickBooks "
                 "estimate number, send the quote to the customer, then move it to Awaiting Approval. "
                 "Warranty tickets skip straight to Approved at $0.",
    },
    'Awaiting Approval': {
        'team': 'Sales', 'hold': True,
        'guide': "Waiting on the customer (on hold, so these days don't count against the team). When they "
                 "answer, move it to Approved or Declined.",
    },
    'Approved': {
        'team': 'Repair team', 'hold': False,
        'guide': "Repair order confirmed; this is the bench queue. Repair team: assign yourself and start "
                 "the repair. Outsourced repairs go to At Partner.",
    },
    'In Repair': {
        'team': 'Repair team', 'hold': False,
        'guide': "Fix and test the unit (testing is part of the repair). Stuck waiting for parts? Move it "
                 "to Waiting on Parts. Fixed and tested? Move it to Repair Complete.",
    },
    'Waiting on Parts': {
        'team': 'Repair team', 'hold': True,
        'guide': "Paused until parts arrive (on hold). Add a work-log note saying which part and when it's "
                 "expected. Move it back to In Repair when the parts are here.",
    },
    'Repair Complete': {
        'team': 'Sales', 'hold': False,
        'guide': "Sales: tell the customer it's done, then release it to Shipping (Ready to Ship).",
    },
    'Ready to Ship': {
        'team': 'Shipping', 'hold': False,
        'guide': "Shipping: pack it and send it back to the customer, then post a ticket update moving it to "
                 "Shipped with the carrier and tracking number. Shipping can close it afterwards. Want a tech to "
                 "look it over first (for example a partner repair)? Pick In Repair (send to a tech for inspection).",
    },
    'Shipped': {
        # v1.21: Admin owns it (invoice) but Shipping may close it too, so it shows as "Admin / Shipping" and is in
        # both queues ('also').
        'team': 'Admin', 'hold': False, 'turn': 'Admin / Shipping', 'also': ('Shipping',),
        'guide': "Shipping or Admin: close the ticket once it's out the door (pick the resolution). Admin: turn "
                 "the QuickBooks estimate into an invoice and enter the invoice number; it can still be added "
                 "after the ticket is closed. Warranty and declined tickets have no invoice.",
    },
    'Closed': {
        'team': None, 'hold': False,
        'guide': "Done. The resolution shows how it ended. An Admin can reopen it if needed.",
    },
    'At Partner': {
        'team': 'Sales', 'hold': True,
        'guide': "Outsourced (on hold). Log the partner, their price and any partner RMA in the work log. "
                 "Partner's evaluation in: move to Eval Complete so Sales can quote it. Once approved and repaired: "
                 "Returning from Partner if it comes back to the office (with the partner's tracking), or Shipped if "
                 "the partner ships it straight to the customer on our label. Sales or Shipping can make those moves.",
    },
    'Returning from Partner': {      # v1.20
        'team': 'Shipping', 'hold': False,
        'guide': "On its way back to the office from the partner (tracking below). Shipping: when it arrives, move it "
                 "to Ready to Ship, or to In Repair if a tech should inspect it first.",
    },
    'Declined': {
        'team': 'Sales', 'hold': False,
        'guide': "The customer said no. It goes back free (no eval fee, CC pays shipping): release it to "
                 "Shipping. The ticket will close as Declined.",
    },
    'Unrepairable': {
        'team': 'Sales', 'hold': False,
        'guide': "It can't be fixed. Sales: offer the customer an exchange. If they accept, close the ticket "
                 "as Exchanged (the core and replacement are handled by hand for now). If not, release it "
                 "to Shipping to send it back.",
    },
}
STAGE_NAMES = list(STAGES)
# v1.24: a stage the app doesn't know (an old import, a typo, a stage removed in a later version). The ticket still
# opens, sits in the Admin queue with a red note, and only an Admin can move it (to a real stage). Nothing is
# changed automatically.
UNKNOWN_STAGE = {
    'team': 'Admin', 'hold': False, 'turn': 'Admin (unknown stage)', 'unknown': True,
    'guide': "This ticket's stage isn't one the app knows (an old import or a typo). Admin: check the work log, then "
             "use Status update → \"Admin: any stage\" to put it at the stage it's really at.",
}


def stage_info(stage):
    """The STAGES entry for a stage, or UNKNOWN_STAGE for one the app doesn't know."""
    return STAGES.get(stage) or UNKNOWN_STAGE


def known_stage(stage):
    return stage in STAGES
OPEN_STAGES = [s for s in STAGE_NAMES if s != 'Closed']

# Where a ticket can go next from each stage (admins can also move it anywhere).
NEXT = {
    'Received': ['In Evaluation', 'At Partner'],
    'In Evaluation': ['Eval Complete', 'Unrepairable'],
    'Eval Complete': ['Awaiting Approval', 'Approved'],
    'Awaiting Approval': ['Approved', 'Declined'],
    'Approved': ['In Repair', 'At Partner'],
    'In Repair': ['Waiting on Parts', 'Repair Complete', 'Unrepairable'],
    'Waiting on Parts': ['In Repair'],
    'Repair Complete': ['Ready to Ship'],
    'Ready to Ship': ['Shipped', 'In Repair'],
    'Shipped': ['Closed'],
    'Closed': [],
    'At Partner': ['Eval Complete', 'Returning from Partner', 'Shipped', 'Ready to Ship'],
    'Returning from Partner': ['Ready to Ship', 'In Repair'],
    'Declined': ['Ready to Ship'],
    'Unrepairable': ['Closed', 'Ready to Ship'],
}
# Which role acts for each team. "Admin" means the Admin or SuperAdmin role.
TEAM_ROLE = {'Repair team': 'Technician', 'Sales': 'Sales', 'Shipping': 'Shipping'}
# Moves another team may also make (Sales coordinates outsourced repairs; Shipping closes what it shipped, v1.19).
EXTRA_MOVES = {('Received', 'At Partner'): 'Sales', ('Approved', 'At Partner'): 'Sales', ('Shipped', 'Closed'): 'Shipping',
               ('At Partner', 'Returning from Partner'): 'Shipping', ('At Partner', 'Shipped'): 'Shipping'}   # v1.20
# v1.20: what a move is called in the Status update drop-down when the stage name alone isn't clear.
MOVE_LABELS = {
    ('At Partner', 'Eval Complete'): "Eval Complete (partner's evaluation is in)",
    ('At Partner', 'Returning from Partner'): 'Returning from Partner (coming back to the office)',
    ('At Partner', 'Shipped'): 'Shipped (partner ships straight to the customer)',
    ('At Partner', 'Ready to Ship'): 'Ready to Ship (already back at the office)',
    ('Returning from Partner', 'Ready to Ship'): 'Ready to Ship (arrived at the office)',
    ('Returning from Partner', 'In Repair'): 'In Repair (arrived; send to a tech for inspection)',
    ('Ready to Ship', 'In Repair'): 'In Repair (send to a tech for inspection)',
}
# Moves that take a carrier and tracking number: out to the customer, or back from the partner (v1.20).
TRACKED_MOVES = ('Shipped', 'Returning from Partner')

RESOLUTIONS = ['Repaired', 'Warranty', 'Declined', 'Exchanged', 'Returned unrepaired']
TEAMS = ['Repair team', 'Sales', 'Shipping', 'Admin']

# Stage names used before v1.05, mapped to the new ones.
OLD_STAGES = {'Open Repairs': 'Received', 'Evaled': 'Eval Complete', 'QC': 'In Repair', 'Completed': 'Closed'}


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------
REPAIR_SCHEMA = """
CREATE TABLE IF NOT EXISTS customer_repairs (
    id INTEGER PRIMARY KEY,
    rma TEXT NOT NULL UNIQUE COLLATE NOCASE,
    customer TEXT NOT NULL,
    manufacturer TEXT, model TEXT, part_number TEXT, serial TEXT, location TEXT,
    received_date TEXT NOT NULL,
    technician TEXT,                -- free-text name from before v1.05; assigned_to replaces it
    notes TEXT,                     -- intake notes: what the client reported
    stage TEXT NOT NULL DEFAULT 'Received',
    stage_started_at TEXT NOT NULL,
    created_at TEXT NOT NULL, completed_at TEXT, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS customer_repair_history (   -- stage changes before v1.05 (copied into repair_log)
    id INTEGER PRIMARY KEY,
    repair_id INTEGER NOT NULL REFERENCES customer_repairs(id),
    old_stage TEXT, new_stage TEXT NOT NULL, changed_at TEXT NOT NULL, note TEXT
);
CREATE TABLE IF NOT EXISTS repair_log (                 -- the ticket's work log
    id INTEGER PRIMARY KEY,
    repair_id INTEGER NOT NULL REFERENCES customer_repairs(id),
    at TEXT NOT NULL,
    actor TEXT,                     -- username, or blank for old entries
    kind TEXT NOT NULL,             -- created / stage / note / edit
    old_stage TEXT, new_stage TEXT,
    text TEXT,
    history_id INTEGER UNIQUE       -- set when copied from customer_repair_history
);
CREATE INDEX IF NOT EXISTS idx_repair_log_repair ON repair_log(repair_id);
"""

NEW_COLUMNS = [
    ('assigned_to', 'TEXT'),        # username of the assigned tech
    ('eval_findings', 'TEXT'),
    ('quoted_price', 'REAL'),
    ('estimate_number', 'TEXT'),
    ('invoice_number', 'TEXT'),
    ('warranty', 'INTEGER NOT NULL DEFAULT 0'),
    ('warranty_of_id', 'INTEGER'),  # the earlier ticket this warranty return relates to
    ('resolution', 'TEXT'),
    ('inventory_code', 'TEXT'),
    ('client_id', 'INTEGER'),
    ('carrier', 'TEXT'),            # v1.17: how it went back (CARRIERS), the tracking number and when
    ('tracking_number', 'TEXT'),
    ('shipped_at', 'TEXT'),
    ('inbound_carrier', 'TEXT'),    # v1.20: the partner's shipment back to the office
    ('inbound_tracking', 'TEXT'),
    ('inbound_shipped_at', 'TEXT'),
    ('partner', 'TEXT'),            # v1.27: the repair partner (vendor) the unit went to, and our PO to them
    ('partner_po', 'TEXT'),
    ('import_key', 'TEXT'),         # v1.27: which old-sheet row the ticket came from (re-imports match on it)
    ('loaner_requested', 'INTEGER NOT NULL DEFAULT 0'),   # v1.38: "Customer needs a loaner" (loaners.py: the ticket's Loaner box)
]
# v1.09: a work-log entry can be a "ticket update" with the day worked, start/end time and costs.
LOG_COLUMNS = [('work_date', 'TEXT'), ('work_start', 'TEXT'), ('work_end', 'TEXT'), ('hours', 'REAL'),
               ('parts_cost', 'REAL'), ('other_cost', 'REAL'),
               ('link', 'TEXT')]   # v1.17: an optional link on a ticket update (OneDrive report, photos)

# v1.17: carrier and tracking number when a ticket moves to Shipped.
CARRIERS = ['UPS', 'FedEx', 'USPS', 'DHL', 'Freight', 'Courier', 'Customer pickup', 'Hand delivered', 'Other']
NO_TRACKING = {'Customer pickup', 'Hand delivered'}
TRACKING_URLS = {
    'UPS': 'https://www.ups.com/track?tracknum={}',
    'FedEx': 'https://www.fedex.com/fedextrack/?trknbr={}',
    'USPS': 'https://tools.usps.com/go/TrackConfirmAction?tLabels={}',
    'DHL': 'https://www.dhl.com/us-en/home/tracking/tracking-express.html?submit=1&tracking-id={}',
}


def tracking_url(carrier, number):
    """The carrier's public tracking page for a number, or '' if we don't know one."""
    from urllib.parse import quote
    pattern = TRACKING_URLS.get(carrier or '')
    return pattern.format(quote((number or '').strip())) if pattern and (number or '').strip() else ''




def plain_text(html):
    """Text of a note without its tags, on one line (the eval summary box shows older rich findings this way)."""
    from markupsafe import Markup
    return ' '.join(Markup(str(html or '')).striptags().split())


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def ensure_repair_schema(c):
    """Create the repair tables and bring older databases up to date. Safe to run every start."""
    c.executescript(REPAIR_SCHEMA)
    cols = {r[1] for r in c.execute('PRAGMA table_info(customer_repairs)')}
    for name, typ in NEW_COLUMNS:
        if name not in cols:
            c.execute(f'ALTER TABLE customer_repairs ADD COLUMN {name} {typ}')
    have = {r[1] for r in c.execute('PRAGMA table_info(repair_log)')}
    for name, typ in LOG_COLUMNS:
        if name not in have:
            c.execute(f'ALTER TABLE repair_log ADD COLUMN {name} {typ}')
    # Rename pre-v1.05 stages.
    for old, new in OLD_STAGES.items():
        c.execute('UPDATE customer_repairs SET stage=? WHERE stage=?', (new, old))
    c.execute("UPDATE customer_repairs SET resolution='Repaired' WHERE stage='Closed' AND resolution IS NULL")
    # Copy the old stage history into the work log (once per row).
    c.execute("""INSERT INTO repair_log(repair_id, at, actor, kind, old_stage, new_stage, text, history_id)
                 SELECT repair_id, changed_at, '', CASE WHEN old_stage IS NULL THEN 'created' ELSE 'stage' END,
                        old_stage, new_stage, note, id
                 FROM customer_repair_history
                 WHERE id NOT IN (SELECT history_id FROM repair_log WHERE history_id IS NOT NULL)""")


def current_username():
    try:
        return g.user['username'] if g.get('user') else ''
    except RuntimeError:        # outside a web request (demo data script)
        return ''


REOPEN_ASK = 'Say why the ticket is being reopened (the reason goes in the work log).'   # v1.35


def log(c, rid, kind, text='', old_stage=None, new_stage=None, when=None):
    actor = current_username()
    c.execute('INSERT INTO repair_log(repair_id, at, actor, kind, old_stage, new_stage, text) VALUES (?,?,?,?,?,?,?)',
              (rid, when or now_iso(), actor, kind, old_stage, new_stage, text))


def next_rma(c):
    """Our own RMA numbers, like the stock codes since v1.39: RMA-MMDDYY-NNN, numbered from 001 each day
    (RMA-121826-001, RMA-121826-002, ...). Older tickets keep their RMA-10001-style numbers."""
    day = date.today().strftime('%m%d%y')
    last = c.execute("""SELECT MAX(CAST(SUBSTR(rma, 12) AS INTEGER)) FROM customer_repairs
                        WHERE rma GLOB ?""", (f'RMA-{day}-[0-9][0-9][0-9]*',)).fetchone()[0]
    return f'RMA-{day}-{(last or 0) + 1:03d}'


def tech_list(c):
    """Active staff who can be assigned a repair (Technicians first, then admins)."""
    rows = c.execute("SELECT username, full_name, roles FROM users WHERE active=1 ORDER BY username").fetchall()
    techs = [r for r in rows if 'Technician' in (r['roles'] or '').split(',')]
    others = [r for r in rows if r not in techs and set((r['roles'] or '').split(',')) & ADMIN_ROLES]
    return [{'username': r['username'], 'name': r['full_name'] or r['username']} for r in techs + others]


def sales_reps(c):
    """Everyone who can own a customer: Sales staff plus any account owner already on a customer."""
    names = {r['username'] for r in c.execute("SELECT username, roles FROM users WHERE active=1")
             if 'Sales' in (r['roles'] or '').split(',')}
    names |= {r[0] for r in c.execute("SELECT DISTINCT account_owner FROM clients WHERE COALESCE(account_owner,'')<>''")}
    return sorted(names, key=str.lower)


# ---------------------------------------------------------------------------
# Rules
# ---------------------------------------------------------------------------
def user_teams(user=None):
    roles = roles_of(user or g.user)
    teams = {team for team, role in TEAM_ROLE.items() if role in roles}
    if roles & ADMIN_ROLES:
        teams.add('Admin')
    return teams


def in_team(stage, team):
    """Is this stage in that team's queue? (its owner, or a team listed in 'also', v1.21)"""
    info = stage_info(stage)
    return info.get('team') == team or team in info.get('also', ())


def is_admin(user=None):
    return bool(roles_of(user or g.user) & ADMIN_ROLES)


def allowed_moves(ticket, user=None):
    """Stages this user may move the ticket to next."""
    stage = ticket['stage']
    roles = roles_of(user or g.user)
    if is_admin(user):
        return list(NEXT.get(stage, []))
    team = stage_info(stage)['team']
    out = []
    for target in NEXT.get(stage, []):
        ok = TEAM_ROLE.get(team) in roles or EXTRA_MOVES.get((stage, target)) in roles
        if stage == 'Eval Complete' and target == 'Approved' and not ticket['warranty']:
            ok = False      # only warranty tickets skip the quote
        if ok:
            out.append(target)
    return out


def days_since(ts):
    try:
        then = datetime.fromisoformat(str(ts).replace('Z', '+00:00')).date()
        return max(0, (datetime.now(timezone.utc).date() - then).days)
    except (ValueError, TypeError):
        return 0


def ticket_view(r, users=None):
    """A ticket row plus the things pages show: whose turn, aging colour, display names."""
    d = dict(r)
    info = stage_info(d['stage'])
    d['unknown_stage'] = bool(info.get('unknown'))
    d['team'] = info['team'] or '—'
    d['turn'] = info.get('turn') or d['team']        # what "Whose turn" shows (v1.21: Shipped = Admin / Shipping)
    d['hold'] = info['hold']
    d['stage_days'] = days_since(d['stage_started_at']) if d['stage'] != 'Closed' else 0
    try:
        end = datetime.fromisoformat(str(d['completed_at']).replace('Z', '+00:00')).date() if d['completed_at'] else datetime.now(timezone.utc).date()
        d['total_days'] = max(0, (end - date.fromisoformat(str(d['received_date'] or ''))).days)
    except ValueError:          # a blank or garbled date shouldn't stop the ticket from showing (v1.24)
        d['total_days'] = 0
    if d['stage'] == 'Closed':
        d['age'] = 'closed'
    elif info['hold']:
        d['age'] = 'hold'
    else:
        d['age'] = 'red' if d['stage_days'] > 7 else 'yellow' if d['stage_days'] > 3 else 'normal'
    users = users or {}
    d['assigned_name'] = users.get(d['assigned_to'], d['assigned_to']) if d['assigned_to'] else (d['technician'] or '')
    return d


def amount(text, label):
    text = (text or '').strip().replace('$', '').replace(',', '')
    if not text:
        return None
    try:
        n = round(float(text), 2)
    except ValueError:
        raise ValueError(f'{label} must be a number')
    if n < 0:
        raise ValueError(f'{label} cannot be negative')
    return n


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------
# Set by register_repair_routes: the app's shared CC/CR/RP ID maker.
make_inventory_code = None


def _text(v):
    return str(v or '').lower()


# Queue columns that can be sorted (?sort=...&dir=asc|desc).
QUEUE_SORT = {
    'ticket': lambda t: t['id'],
    'rma': lambda t: _text(t['rma']),
    'client': lambda t: _text(t['customer']),
    'rep': lambda t: _text(t.get('account_owner')),
    'equipment': lambda t: _text(f"{t['manufacturer'] or ''} {t['model'] or ''}"),
    'serial': lambda t: _text(t['serial']),
    'stage': lambda t: STAGE_NAMES.index(t['stage']) if t['stage'] in STAGE_NAMES else 99,
    'team': lambda t: _text(t['team']),
    'assigned': lambda t: _text(t['assigned_name']),
    'in_stage': lambda t: (t['stage_days'], -t['id']),
    'received': lambda t: str(t['received_date'] or ''),
    'total': lambda t: t['total_days'],
}


def register_repair_routes(app, conn, base_dir, inventory_code_maker):
    global make_inventory_code
    make_inventory_code = inventory_code_maker
    template = add_user_block((Path(base_dir) / 'repairs.html').read_text(encoding='utf-8'))

    def render(**ctx):
        ctx.setdefault('fv', {})          # values typed into the new-ticket form (kept when it's sent back)
        return render_template_string(template, stages=STAGES, stage_names=STAGE_NAMES, open_stages=OPEN_STAGES,
                                      teams=TEAMS, resolutions=RESOLUTIONS, carriers=CARRIERS, no_tracking=NO_TRACKING, **ctx)

    def user_names(c):
        return {r['username']: (r['full_name'] or r['username']) for r in c.execute('SELECT username, full_name FROM users')}

    @app.context_processor
    def repair_helpers():
        # Used by the New Inventory form's technician drop-down.
        def tech_options():
            c = conn()
            try:
                return tech_list(c)
            finally:
                c.close()
        return {'tech_options': tech_options, 'tracking_url': tracking_url,
                'move_label': lambda frm, to: MOVE_LABELS.get((frm, to), to)}

    # ----- Queue (list) -----
    @app.route('/repairs')
    def repairs():
        # v1.30: one Repairs page. ?type=core shows the core repairs list (cores.py) under the same page.
        if request.args.get('type') == 'core':
            return app.view_functions['cores']()
        c = conn()
        me = g.user['username']
        teams = user_teams()
        # Default queue depends on the person's role.
        if 'Admin' in teams:
            default = 'open'
        elif 'Sales' in teams:
            default = 'mine'
        elif 'Repair team' in teams:
            default = 'Repair team'
        elif 'Shipping' in teams:
            default = 'Shipping'
        else:
            default = 'open'
        queue = request.args.get('queue', default)
        stage = request.args.get('stage', '')
        rep = request.args.get('rep', '')
        tech = request.args.get('tech', '')
        q = request.args.get('q', '').strip()

        where, args = [], []
        if stage in STAGES:
            where.append('r.stage=?'); args.append(stage)
        elif queue == 'closed':
            where.append("r.stage='Closed' AND r.voided_at IS NULL")   # v1.32: voided tickets only on Admin → Voided records
        else:
            where.append("r.stage<>'Closed'")
            if queue in TEAMS:
                team_stages = [s for s, i in STAGES.items() if in_team(s, queue)]
                cond = 'r.stage IN (%s)' % ','.join('?' * len(team_stages)); args += team_stages
                if queue == 'Admin':        # v1.24: plus any ticket at a stage the app doesn't know
                    cond = '(%s OR r.stage NOT IN (%s))' % (cond, ','.join('?' * len(STAGE_NAMES))); args += STAGE_NAMES
                where.append(cond)
            elif queue == 'mine':
                where.append('(r.assigned_to=? OR cl.account_owner=?)'); args += [me, me]
            elif queue == 'reports':            # v1.23: eval reports still to write (see reports.NEEDS_REPORT_SQL)
                import reports
                where.append(reports.NEEDS_REPORT_SQL)
        if rep:
            where.append('cl.account_owner=?'); args.append(rep)
        if tech:
            where.append('r.assigned_to=?'); args.append(tech)
        if q:
            like = '%' + q + '%'
            where.append('(r.rma LIKE ? OR r.inventory_code LIKE ? OR r.customer LIKE ? OR r.serial LIKE ? '
                         'OR r.model LIKE ? OR r.part_number LIKE ? OR r.location LIKE ?)')
            args += [like] * 7
        sql = ('SELECT r.*, cl.account_owner, (SELECT rr.status FROM repair_reports rr WHERE rr.repair_id=r.id) report_status'
               ' FROM customer_repairs r LEFT JOIN clients cl ON cl.id=r.client_id'
               + (' WHERE ' + ' AND '.join(where) if where else '')
               + ' ORDER BY r.stage_started_at ASC, r.id DESC')
        names = user_names(c)
        rows = [ticket_view(r, names) for r in c.execute(sql, args)]
        import loaners as loaners_mod       # v1.38: the Loaner column (red = repair shipped back, loaner still out)
        out = loaners_mod.ticket_loans(c)
        for d in rows:
            l = out.get(d['id'])
            d['loaner'] = l['code'] if l else ''
            d['loaner_id'] = l['id'] if l else None
            d['loaner_state'] = ('late' if d['shipped_at'] else 'to ship' if l['ship_status'] == 'To ship' else 'out') if l else ('requested' if d['loaner_requested'] else '')
        # Sorting: click a column header. Default is longest in its stage first.
        sort = request.args.get('sort', 'in_stage')
        key = QUEUE_SORT.get(sort, QUEUE_SORT['in_stage'])
        rows.sort(key=key, reverse=request.args.get('dir', 'desc' if sort == 'in_stage' else 'asc') == 'desc')
        counts = {r['stage']: r['n'] for r in c.execute('SELECT stage, COUNT(*) n FROM customer_repairs GROUP BY stage')}
        team_counts = {t: sum(n for s, n in counts.items() if s != 'Closed' and in_team(s, t)) for t in TEAMS}
        mine = c.execute("""SELECT COUNT(*) FROM customer_repairs r LEFT JOIN clients cl ON cl.id=r.client_id
                            WHERE r.stage<>'Closed' AND (r.assigned_to=? OR cl.account_owner=?)""", (me, me)).fetchone()[0]
        reps, techs = sales_reps(c), tech_list(c)
        import reports
        reports_count = c.execute('SELECT COUNT(*) FROM customer_repairs r WHERE ' + reports.NEEDS_REPORT_SQL).fetchone()[0]
        c.close()
        return render(mode='list', rows=rows, counts=counts, team_counts=team_counts, mine_count=mine,
                      queue=queue if stage not in STAGES else '', stage=stage, rep=rep, tech=tech, q=q,
                      reps=reps, techs=techs, reports_count=reports_count, open_count=sum(v for k, v in counts.items() if k != 'Closed'))

    # ----- v1.30: core repairs from + New Repair Ticket -----
    def core_options():
        # Core repair choices: one of our stock items (Send to repair rules) or a new core (receiving rules).
        return {'core_stock_ok': can('send_to_repair'), 'core_new_ok': can('receive')}

    def new_core(c, f, send_back):
        import history
        if f.get('core_source') == 'stock':
            if not can('send_to_repair'):
                return send_back("Your role can't send our stock items to repair.")
            uid = f.get('unit_id', '')
            u = c.execute('SELECT * FROM units WHERE id=?', (int(uid),)).fetchone() if uid.isdigit() else None
            if u is None:
                return send_back('Pick the stock item from the search results.')
            if u['status'] == 'Sold archive':
                return send_back('Sold items cannot be sent to repair.')
            if history.related(c, u)['open_core']:
                return send_back(f"{u['inventory_code'] or 'That item'} already has an open repair ticket.")
            reason = f.get('reason', '').strip()
            if not reason:
                return send_back("Say what's wrong with it.")
            c.execute('BEGIN IMMEDIATE')
            cid, code = history.send_to_repair(c, u, reason[:500], g.user['username'], make_inventory_code)
            c.commit(); c.close()
            flash(f"Created core repair {code} for {u['inventory_code'] or 'the stock item'}. The item is now at the Repair location.")
            return redirect(f'/cores/{cid}')
        if f.get('core_source') != 'new':
            return send_back('Choose one of our stock items, or a new core.')
        if not can('receive'):
            return send_back("Your role can't add new cores. Ask Shipping or an Admin.")
        model = f.get('core_model', '').strip()
        if not model:
            return send_back('Enter the model.')
        maker, problem = choices.check_manufacturer(f.get('core_manufacturer', '').strip())
        if problem:
            return send_back(problem)
        location = f.get('core_location', '').strip()
        if location:
            location = choices.location(location) or ''
            if location not in choices.PLACES:
                return send_back('Pick the location from the list.')
        raw = f.get('core_cost', '').strip().replace('$', '').replace(',', '')
        try:
            cost = float(raw) if raw else None
        except ValueError:
            return send_back('Enter the purchase cost as a number, or leave it blank.')
        if cost is not None and cost < 0:
            return send_back('The purchase cost cannot be negative.')
        serial = f.get('core_serial', '').strip()
        c.execute('BEGIN IMMEDIATE')
        code = make_inventory_code(c, 'CR')
        cur = c.execute("""INSERT INTO core_items(inventory_code, manufacturer, product_raw, serial, location, supplier,
                           original_cost, notes, created_at, received_by) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                        (code, maker or None, model[:200], serial[:120], location or None, None, cost,
                         clean_note(f.get('core_notes', '')), datetime.now(timezone.utc).isoformat(timespec='seconds'),
                         g.user['username']))
        cid = cur.lastrowid
        c.commit()
        prior = serial_matches(c, serial, exclude=('core', cid)) if serial else []
        c.close()
        flash(f'Created core repair {code} in Needs Repair.')
        for m in prior:
            flash('⚠ Serial number alert: this S/N is also on ' + m['code'] + ' — ' + m['manufacturer'] + ' ' + m['product'] + ' [' + m['status'] + ']')
        return redirect(f'/cores/{cid}')

    @app.get('/api/stock-lookup')
    def stock_lookup():
        # v1.30: find one of our stock items by serial, CC code or model, for a core repair on + New Repair Ticket.
        if not can('send_to_repair'):
            return {'results': []}, 403
        q = request.args.get('q', '').strip()
        if len(q) < 2:
            return {'results': []}
        import history
        squash = re.sub(r'\s+', '', q).upper()
        like = '%' + q + '%'
        c = conn()
        try:
            rows = c.execute("""SELECT * FROM units WHERE status<>'Sold archive' AND (REPLACE(UPPER(COALESCE(serial,'')),' ','') LIKE ?
                                OR UPPER(COALESCE(inventory_code,'')) LIKE ? OR product_raw LIKE ?)
                                ORDER BY id DESC LIMIT 12""", ('%' + squash + '%', '%' + q.upper() + '%', like)).fetchall()
            out = [{'id': u['id'], 'code': u['inventory_code'] or f"#{u['id']}", 'product': u['product_raw'] or '',
                    'manufacturer': u['manufacturer'] or '', 'serial': u['serial'] or '', 'location': u['physical_location'] or '',
                    'status': u['status'] or '', 'open_core': bool(history.related(c, u)['open_core'])} for u in rows]
        finally:
            c.close()
        return {'results': out}

    # ----- New ticket -----
    @app.route('/repairs/new', methods=['GET', 'POST'])
    def repair_new():
        c = conn()
        if request.method == 'GET':
            techs = tech_list(c); suggestion = next_rma(c); c.close()
            me = g.user['username'] if 'Technician' in roles_of(g.user) else ''
            kind = request.args.get('kind') if request.args.get('kind') in ('customer', 'core') else 'customer'
            return render(mode='new', today=today_pacific().isoformat(), preset_client=request.args.get('client', ''),
                          techs=techs, rma_suggestion=suggestion, assign_default=me, fv={'kind': kind}, **core_options())
        f = request.form
        if not can('rma_create'):
            c.close(); flash("Your role can't create repair tickets."); return redirect(url_for('repairs'))

        def send_back(message):
            # v1.14: show the form again with everything that was typed, instead of an empty form.
            techs = tech_list(c); suggestion = next_rma(c); c.close()
            flash(message)
            return render(mode='new', today=today_pacific().isoformat(), preset_client='', techs=techs,
                          rma_suggestion=suggestion, assign_default='', fv=f.to_dict(), **core_options()), 400

        if f.get('kind') == 'core':
            return new_core(c, f, send_back)

        client = resolve_client(c, f.get('customer', ''))
        if client is None:
            return send_back('Pick the customer from the list, or add them under Customers first.')
        assigned = f.get('assigned_to', '').strip()
        roles = roles_of(g.user)
        if not assigned and 'Technician' in roles and not (roles & ADMIN_ROLES):
            assigned = g.user['username']          # a tech opening a ticket is assigned to it
        fields = {k: f.get(k, '').strip() for k in ('manufacturer', 'model', 'part_number', 'serial', 'location', 'notes')}
        fields['manufacturer'], problem = choices.check_manufacturer(fields['manufacturer'])
        if problem:
            return send_back(problem)
        if fields['location']:
            fields['location'] = choices.location(fields['location']) or ''
            if fields['location'] not in choices.PLACES:
                return send_back('Pick the location from the list.')
        received = f.get('received_date', '').strip()
        try:
            date.fromisoformat(received)
        except ValueError:
            return send_back('Enter a valid received date.')
        try:
            rid = create_ticket(c, client=client, rma=f.get('rma', ''), received=received,
                                fields=fields,
                                assigned_to=assigned, note='Ticket created')
            if f.get('loaner'):          # v1.38
                c.execute('UPDATE customer_repairs SET loaner_requested=1 WHERE id=?', (rid,))
                log(c, rid, 'note', 'Customer needs a loaner')
            c.commit()
        except sqlite3.IntegrityError:
            c.rollback()
            return send_back('That RMA number is already used. Each repair needs its own RMA.')
        prior = serial_matches(c, f.get('serial', ''), exclude=('repair', rid))
        code = c.execute('SELECT inventory_code, rma FROM customer_repairs WHERE id=?', (rid,)).fetchone()
        c.close()
        flash(f"Created {code['inventory_code']} ({code['rma']}) in Received")
        for m in prior:
            flash('⚠ Serial number alert: this S/N is also on ' + m['code'] + ' — ' + m['manufacturer'] + ' ' + m['product'] + ' [' + m['status'] + ']')
        return redirect(url_for('repair_detail', rid=rid))

    # ----- Ticket page -----
    @app.route('/repairs/<int:rid>')
    def repair_detail(rid):
        c = conn()
        r = c.execute('SELECT r.*, cl.account_owner FROM customer_repairs r LEFT JOIN clients cl ON cl.id=r.client_id WHERE r.id=?', (rid,)).fetchone()
        if r is None:
            c.close(); return 'Repair ticket not found', 404
        names = user_names(c)
        t = ticket_view(r, names)
        work_log = c.execute('SELECT * FROM repair_log WHERE repair_id=? ORDER BY at DESC, id DESC', (rid,)).fetchall()
        client = c.execute('SELECT * FROM clients WHERE id=?', (r['client_id'],)).fetchone() if r['client_id'] else None
        same_serial = serial_matches(c, r['serial'], exclude=('repair', rid))
        # v1.15: our stock items with the same serial AND product are most likely this unit (sold, now back).
        import history
        same_stock = history.same_unit_stock(c, r['serial'], r['manufacturer'], r['model'])
        stock_urls = {f"/unit/{u['id']}" for u in same_stock}
        same_serial = [m for m in same_serial if m['url'] not in stock_urls]
        # Earlier tickets for the same serial: candidates for "warranty return of".
        earlier = [m for m in same_serial if m['url'].startswith('/repairs/')]
        warranty_of = c.execute('SELECT id, inventory_code, rma, stage FROM customer_repairs WHERE id=?', (r['warranty_of_id'],)).fetchone() if r['warranty_of_id'] else None
        returns = c.execute('SELECT id, inventory_code, rma, stage FROM customer_repairs WHERE warranty_of_id=?', (rid,)).fetchall()
        techs = tech_list(c)
        adjustments = costs.adjustments_for(c, f'/repairs/{rid}') if can('view_cost') else []
        c.close()
        updates = [e for e in work_log if e['kind'] == 'update']
        # v1.20: after approval, At Partner's main choices are the ways back; another evaluation stays possible but
        # is listed apart ("Additional eval / re-quote") so a repaired unit doesn't loop back to Sales by mistake.
        approved_before = any(e['new_stage'] == 'Approved' for e in work_log)
        c2 = conn()
        try:
            import reports
            report = reports.report_summary(c2, rid)       # v1.23: for the Ticket / Eval report tabs
        finally:
            c2.close()
        return render(mode='detail', today=today_pacific().isoformat(), adjustments=adjustments, same_stock=same_stock,
                      total_hours=sum(e['hours'] or 0 for e in updates),
                      parts_total=sum(e['parts_cost'] or 0 for e in updates),
                      other_total=sum(e['other_cost'] or 0 for e in updates),
                      me=g.user['full_name'] or g.user['username'], is_admin=is_admin(), r=t, guide=stage_info(t['stage'])['guide'], moves=allowed_moves(r),
                      all_moves=[s for s in STAGE_NAMES if s != t['stage']] if is_admin() else [],
                      work_log=work_log, client=client, client_text=client_label(client) if client else r['customer'],
                      same_serial=same_serial, earlier=earlier, warranty_of=warranty_of, returns=returns,
                      techs=techs, names=names, approved_before=approved_before, report=report)

    # ----- Move to another stage -----
    @app.post('/repairs/<int:rid>/move')
    def repair_move(rid):
        c = conn()
        r = c.execute('SELECT * FROM customer_repairs WHERE id=?', (rid,)).fetchone()
        if r is None:
            c.close(); return 'Repair ticket not found', 404
        target = request.form.get('stage', '')
        note = request.form.get('note', '').strip()
        if target not in STAGES or target == r['stage']:
            c.close(); flash('Pick a stage to move to.'); return redirect(url_for('repair_detail', rid=rid))
        if target not in allowed_moves(r) and not is_admin():
            c.close(); flash(f"Your role can't move this ticket from {r['stage']} to {target}.")
            return redirect(url_for('repair_detail', rid=rid))
        reason = ' '.join((request.form.get('reopen_reason') or '').split())[:500]
        if r['stage'] == 'Closed' and not reason:      # v1.35: reopening needs a reason
            c.close(); flash(REOPEN_ASK); return redirect(url_for('repair_detail', rid=rid))
        if r['stage'] == 'Closed':
            note = f'Reopened. Reason: {reason}' + (f' · {note}' if note else '')
        move_ticket(c, r, target, note, request.form.get('resolution', ''))
        c.commit(); c.close()
        flash(f'Moved to {target}')
        return redirect(url_for('repair_detail', rid=rid))

    # ----- Save ticket details -----
    @app.post('/repairs/<int:rid>/update')
    def repair_update(rid):
        c = conn()
        r = c.execute('SELECT * FROM customer_repairs WHERE id=?', (rid,)).fetchone()
        if r is None:
            c.close(); return 'Repair ticket not found', 404
        if not can('rma_edit'):
            c.close(); flash("Your role can't edit repair tickets."); return redirect(url_for('repair_detail', rid=rid))
        f = request.form
        changes = {}

        def text(name):
            return f.get(name, '').strip()

        # Location: anyone who can edit tickets (techs move units between racks).
        if 'location' in f and text('location') != (r['location'] or ''):
            loc = choices.location(text('location')) if text('location') else ''
            if loc is None or (loc and loc not in choices.PLACES):
                c.close(); flash('Pick the location from the list.'); return redirect(url_for('repair_detail', rid=rid))
            changes['location'] = loc
        # Equipment corrections (serial, model, ...): Shipping, Sales and Admins, not technicians.
        if can('repair_equipment_edit'):
            for name in ('manufacturer', 'model', 'part_number', 'serial'):
                if name in f:
                    changes[name] = text(name)
            if 'manufacturer' in changes:   # an unchanged old value is kept; a new one must be on the list
                changes['manufacturer'], problem = choices.check_manufacturer(changes['manufacturer'], r['manufacturer'])
                if problem:
                    c.close(); flash(problem); return redirect(url_for('repair_detail', rid=rid))
        # Client and RMA: Shipping, Sales and Admins.
        if can('rma_client_edit'):
            if 'customer' in f:
                client = resolve_client(c, f.get('customer', ''))
                if client is None:
                    c.close(); flash('Pick the customer from the list.'); return redirect(url_for('repair_detail', rid=rid))
                changes['customer'] = client['name']; changes['client_id'] = client['id']
            if 'rma' in f and text('rma'):
                changes['rma'] = text('rma')
        if can('repair_equipment_edit'):
            if 'carrier' in f:
                carrier = text('carrier')
                if carrier and carrier not in CARRIERS:
                    c.close(); flash('Pick the carrier from the list.'); return redirect(url_for('repair_detail', rid=rid))
                changes['carrier'] = carrier or None
            if 'tracking_number' in f:
                changes['tracking_number'] = text('tracking_number')[:100] or None
            if 'inbound_carrier' in f:
                carrier = text('inbound_carrier')
                if carrier and carrier not in CARRIERS:
                    c.close(); flash('Pick the carrier from the list.'); return redirect(url_for('repair_detail', rid=rid))
                changes['inbound_carrier'] = carrier or None
            if 'inbound_tracking' in f:
                changes['inbound_tracking'] = text('inbound_tracking')[:100] or None
            if 'partner' in f:                                  # v1.27
                changes['partner'] = text('partner')[:120] or None
            if 'partner_po' in f:
                changes['partner_po'] = text('partner_po')[:60] or None
        if can('repair_assign') and 'assigned_to' in f:
            changes['assigned_to'] = text('assigned_to') or None
        if can('repair_eval') and 'eval_findings' in f:
            # v1.23: a short plain-text summary (the full write-up is the Eval report); saved only when it changed,
            # so older rich-text findings aren't rewritten by every Save details.
            new = ' '.join(f.get('eval_findings', '').split())[:500]
            if new != plain_text(r['eval_findings']):
                changes['eval_findings'] = new
        if can('repair_eval') or can('repair_price'):
            if 'warranty_form' in f:
                changes['warranty'] = 1 if f.get('warranty') else 0
                link = f.get('warranty_of_id', '')
                changes['warranty_of_id'] = int(link) if link.isdigit() and changes['warranty'] else None
        try:
            if can('repair_price'):
                if 'quoted_price' in f:
                    changes['quoted_price'] = amount(f.get('quoted_price'), 'Quoted price')
                if 'estimate_number' in f:
                    changes['estimate_number'] = text('estimate_number')
            if can('repair_invoice'):
                if 'invoice_number' in f:
                    changes['invoice_number'] = text('invoice_number')
                if 'resolution' in f and r['stage'] == 'Closed' and f.get('resolution') in RESOLUTIONS:
                    changes['resolution'] = f.get('resolution')
        except ValueError as e:
            c.close(); flash(str(e)); return redirect(url_for('repair_detail', rid=rid))

        changed = {k: v for k, v in changes.items() if (r[k] if r[k] != '' else None) != (v if v != '' else None)}
        if changed:
            sets = ', '.join(f'{k}=?' for k in changed)
            try:
                c.execute(f'UPDATE customer_repairs SET {sets}, updated_at=? WHERE id=?', [*changed.values(), now_iso(), rid])
            except sqlite3.IntegrityError:
                c.close(); flash('That RMA number is already used on another ticket.'); return redirect(url_for('repair_detail', rid=rid))
            log(c, rid, 'edit', describe_changes(r, changed))
            c.commit(); flash('Ticket saved')
        else:
            flash('No changes to save')
        c.close()
        return redirect(url_for('repair_detail', rid=rid))

    # ----- Ticket update (v1.17: the one form on a ticket, like the core one) -----
    # A ticket update can hold the work done (day, start/end, text, parts, additional cost, a link) and a status
    # change from the Status update drop-down. Moving to Shipped asks for the carrier and tracking number. The
    # stage rules are the same as before (allowed_moves; Admins can pick any stage). An update that only changes
    # the stage is logged as a plain stage move; otherwise one work-log entry carries both.
    @app.post('/repairs/<int:rid>/note')
    def repair_note(rid):
        back_to = request.form.get('back', '')       # v1.37: Shipping → Outbound's quick Shipped form comes back to the queue
        back = redirect(back_to if back_to.startswith('/shipping') else url_for('repair_detail', rid=rid))
        if not can('rma_edit'):
            flash("Your role can't post ticket updates."); return back
        f = request.form
        body = clean_note(f.get('note', ''))
        try:
            parts = amount(f.get('parts'), 'Parts cost') or 0
            other = amount(f.get('other'), 'Additional cost') or 0
            link = clean_link(f.get('link'))
        except ValueError as e:
            flash(str(e)); return back
        work_date = f.get('work_date', '').strip() or today_pacific().isoformat()
        try:
            date.fromisoformat(work_date)
        except ValueError:
            flash('Enter a valid day worked on.'); return back
        start, end = f.get('work_start', '').strip(), f.get('work_end', '').strip()
        hrs, problem = work_hours(start, end)
        if problem:
            flash(problem); return back
        c = conn()
        r = c.execute('SELECT * FROM customer_repairs WHERE id=?', (rid,)).fetchone()
        if r is None:
            c.close(); return 'Repair ticket not found', 404
        target = f.get('status', '').strip()
        if target == r['stage']:
            target = ''
        if target:
            if target not in STAGES:
                c.close(); flash('Pick a status from the list.'); return back
            if target not in allowed_moves(r) and not is_admin():
                c.close(); flash(f"Your role can't move this ticket from {r['stage']} to {target}."); return back
        reopen_reason = ' '.join((f.get('reopen_reason') or '').split())[:500]
        if target and r['stage'] == 'Closed' and not reopen_reason:      # v1.35: reopening needs a reason
            c.close(); flash(REOPEN_ASK); return back
        ship = {}
        if target in TRACKED_MOVES:
            carrier, tracking = f.get('carrier', '').strip(), f.get('tracking_number', '').strip()
            if carrier not in CARRIERS:
                c.close(); flash('Pick the carrier it shipped with.'); return back
            if carrier not in NO_TRACKING and not tracking:
                c.close(); flash('Enter the tracking number (or pick Customer pickup / Hand delivered).'); return back
            ship = {'carrier': carrier, 'tracking_number': tracking[:100] or None}
        if not (body or parts or other or hrs or link or target):
            c.close(); flash('Write the update, add a time, a cost or a link, or change the status before submitting.'); return back
        # Who did the work: the signed-in person, or (Admins only) a technician picked from the list.
        actor = g.user['username']
        pick = f.get('technician', '').strip()
        if pick and pick != actor and is_admin():
            if c.execute('SELECT 1 FROM users WHERE username=?', (pick,)).fetchone():
                actor = pick
        now = now_iso()
        ship_line = ''
        if ship and target == 'Shipped':
            c.execute('UPDATE customer_repairs SET carrier=?, tracking_number=?, shipped_at=? WHERE id=?',
                      (ship['carrier'], ship['tracking_number'], now, rid))
            ship_line = f"Shipped by {ship['carrier']}" + (f", tracking {ship['tracking_number']}" if ship['tracking_number'] else '')
        elif ship:      # v1.20: Returning from Partner
            c.execute('UPDATE customer_repairs SET inbound_carrier=?, inbound_tracking=?, inbound_shipped_at=? WHERE id=?',
                      (ship['carrier'], ship['tracking_number'], now, rid))
            ship_line = f"Partner shipped it back by {ship['carrier']}" + (f", tracking {ship['tracking_number']}" if ship['tracking_number'] else '')
        if target and r['stage'] == 'Closed':
            ship_line = f'Reopened. Reason: {escape(reopen_reason)}' if not ship_line else ship_line + f' · Reopened. Reason: {escape(reopen_reason)}'
        only_move = target and not (body or parts or other or hrs or link)
        if target:
            move_ticket(c, r, target, ship_line, f.get('resolution', ''), when=now, log_it=bool(only_move))
        if not only_move:
            text = body
            if ship_line:
                text = f'<div>{ship_line}</div>' + (body or '')
            c.execute("""INSERT INTO repair_log(repair_id, at, actor, kind, text, work_date, work_start, work_end, hours,
                         parts_cost, other_cost, link, old_stage, new_stage)
                         VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                      (rid, now, actor, 'update', text, work_date, start if hrs else None, end if hrs else None, hrs,
                       parts or None, other or None, link, r['stage'] if target else None, target or None))
        c.execute('UPDATE customer_repairs SET updated_at=? WHERE id=?', (now, rid))
        c.commit(); c.close()
        flash(('Update posted' if not only_move else 'Status changed') + (f' · now {target}' if target else ''))
        return back


# ---------------------------------------------------------------------------
# Shared actions (also used by New Inventory and the demo data)
# ---------------------------------------------------------------------------
LABELS = {'manufacturer': 'manufacturer', 'model': 'model', 'part_number': 'part number', 'serial': 'serial',
          'location': 'location', 'customer': 'client', 'rma': 'RMA', 'assigned_to': 'assigned tech',
          'eval_findings': 'eval summary', 'quoted_price': 'quoted price', 'estimate_number': 'estimate number',
          'invoice_number': 'invoice number', 'warranty': 'warranty', 'warranty_of_id': 'warranty link',
          'resolution': 'resolution', 'carrier': 'carrier', 'tracking_number': 'tracking number',
          'inbound_carrier': 'partner carrier', 'inbound_tracking': 'partner tracking number',
          'partner': 'partner', 'partner_po': 'PO to partner'}
QUIET = {'eval_findings', 'quoted_price', 'client_id', 'warranty_of_id'}   # logged without values


def describe_changes(old, changed):
    parts = []
    for k, v in changed.items():
        if k == 'client_id':
            continue
        if k in QUIET:
            parts.append(f'{LABELS[k]} updated')
        elif k == 'warranty':
            parts.append('marked as warranty' if v else 'warranty removed')
        else:
            parts.append(f"{LABELS.get(k, k)}: {old[k] or '—'} → {v or '—'}")
    return 'Updated ' + '; '.join(parts)


def create_ticket(c, client, rma, received, fields, assigned_to='', note='Ticket created', code=None, when=None):
    """Insert a new ticket in Received. Returns its id. Raises sqlite3.IntegrityError on a duplicate RMA."""
    when = when or now_iso()
    rma = (rma or '').strip() or next_rma(c)
    code = code or make_inventory_code(c, 'RP')
    cur = c.execute("""INSERT INTO customer_repairs(rma, customer, client_id, manufacturer, model, part_number, serial, location,
                       received_date, notes, assigned_to, stage, stage_started_at, created_at, updated_at, inventory_code)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (rma, client['name'], client['id'], fields.get('manufacturer', ''), fields.get('model', ''),
                     fields.get('part_number', ''), fields.get('serial', ''), fields.get('location', ''), received,
                     clean_note(fields.get('notes')), assigned_to or None, 'Received', when, when, when, code))
    rid = cur.lastrowid
    log(c, rid, 'created', note, new_stage='Received', when=when)
    return rid


def move_ticket(c, r, target, note='', resolution='', when=None, log_it=True):
    """Move a ticket to a new stage, set its resolution when it ends, and log it (log_it=False when the caller
    records the move on its own ticket update, v1.17)."""
    when = when or now_iso()
    sets = {'stage': target, 'stage_started_at': when, 'updated_at': when}
    if target == 'Declined':
        sets['resolution'] = 'Declined'
    elif r['stage'] == 'Unrepairable' and target == 'Ready to Ship':
        sets['resolution'] = 'Returned unrepaired'
    if target == 'Closed':
        sets['completed_at'] = when
        if resolution in RESOLUTIONS:
            sets['resolution'] = resolution
        elif r['stage'] == 'Unrepairable':
            sets['resolution'] = 'Exchanged'
        elif not r['resolution']:
            sets['resolution'] = 'Warranty' if r['warranty'] else 'Repaired'
    elif r['stage'] == 'Closed':      # reopened
        sets['completed_at'] = None
        sets['resolution'] = None
    c.execute('UPDATE customer_repairs SET ' + ', '.join(f'{k}=?' for k in sets) + ' WHERE id=?', [*sets.values(), r['id']])
    if log_it:
        log(c, r['id'], 'stage', note, old_stage=r['stage'], new_stage=target, when=when)
