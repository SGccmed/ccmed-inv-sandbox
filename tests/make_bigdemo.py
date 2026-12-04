"""Build bigdemo_inventory.db: the walkthrough data plus a lot more, with problems to find (all fake).

Usage: python make_bigdemo.py <app folder> <walkthrough_inventory.db> <bigdemo_inventory.db>

Adds, on top of walkthrough_inventory.db:
  customers   10 more (two without any contact, one On Hold, one Prospect)
  stock       enough items that every status has 6-10: Active, On loan, Rental, Sold, Pending review, Needs review.
              Problems: missing or $0 cost, missing serial, a model that isn't in the Product Database, an unknown
              location, the same serial on two different manufacturers, an old Needs review item.
  cores       6 in every status (Needs Repair ... Converted to Stock, Returned to Stock), some old enough to be red
  repairs     6 tickets in every stage, including Returning from Partner (with the partner's tracking) and Shipped
              (with tracking). Some unassigned, some over 7 days in their stage, warranty and declined paths.
  eval reports  Draft, Final and Sent reports (a few with small generated photos); several Eval Complete tickets
              with no report, so "Reports to write" has work in it
  requests    stock requests, open and closed
No user accounts (restoring it keeps the site's logins), no real names or customers.
"""
import io, os, random, shutil, sqlite3, sys
appdir, src, out = sys.argv[1], os.path.abspath(sys.argv[2]), os.path.abspath(sys.argv[3])
shutil.copy(src, out)
os.chdir(appdir); sys.path.insert(0, appdir)
os.environ.update(CCM_DB_PATH=out, CCM_SECRET='seed-only', CCM_USERS_FILE=os.devnull)
from datetime import datetime, timedelta, timezone
import app as A, repairs as R, clients as CL, product_database as PD
rnd = random.Random(1125)
NOW = datetime.now(timezone.utc).replace(microsecond=0)
ts = lambda days: (NOW - timedelta(days=days, hours=rnd.randint(0, 8))).isoformat()
day = lambda days: (NOW - timedelta(days=days)).date().isoformat()
c = A.conn()
R.make_inventory_code = A.new_inventory_code


def code(prefix, days_ago):
    raw = A.new_inventory_code(c, prefix)
    return f"{prefix}-{(NOW - timedelta(days=days_ago)).strftime('%m%d%y')}-{raw.split('-')[-1]}"


def serial():
    return 'DM' + ''.join(rnd.choice('ABCDEFGHJKLMNPQRSTUVWXYZ0123456789') for _ in range(8))


# ---------- Customers ----------
NEW_CLIENTS = [('Harbor Demo Medical Center', 'Hospital', 'Active'), ('Lakeside Sample Imaging', 'Imaging Center', 'Active'),
               ('Pinecrest Test Cardiology', 'Cardiology', 'Active'), ('Summit Placeholder OB/GYN', "OB/GYN / Women's Health", 'Active'),
               ('Riverbend Mock Vet Clinic', 'Veterinary', 'Active'), ('Desert Example Urgent Care', 'Clinic / Physician Office', 'On Hold'),
               ('Coastal Fictional Mobile Scans', 'Mobile Ultrasound', 'Active'), ('Northside Demo Biomed', 'Biomed / ISO', 'Prospect'),
               ('Valley Pretend Surgical', 'Hospital', 'Active'), ('Meadow Sample Family Practice', 'Clinic / Physician Office', 'Active')]
FIRST = ['Alex', 'Jordan', 'Taylor', 'Casey', 'Morgan', 'Riley', 'Jamie', 'Drew', 'Avery', 'Quinn']
LAST = ['Sample', 'Demo', 'Tester', 'Example', 'Mockley', 'Placeholder']
for i, (name, typ, status) in enumerate(NEW_CLIENTS):
    cid = CL.create_client(c, name, 'sgascoine', account_type=typ, status=status, phone=f'(555) 02{i:02d}-{rnd.randint(1000, 9999)}',
                           email=f"info@{name.lower().replace(' ', '').replace('/', '')[:16]}.example", payment_terms=rnd.choice(CL.PAYMENT_TERMS),
                           account_owner=rnd.choice(['sales', 'sgascoine']), notes='DEMO customer: fake contact details.')
    if i not in (3, 7):        # two customers have no contacts at all (nothing for "Attention:")
        for k in range(rnd.randint(1, 3)):
            c.execute('INSERT INTO client_contacts(client_id,name,title,phone,email,is_primary,created_at) VALUES (?,?,?,?,?,?,?)',
                      (cid, f'{rnd.choice(FIRST)} {rnd.choice(LAST)}', rnd.choice(['Biomed Manager', 'Purchasing', 'Lead Sonographer']),
                       f'(555) 03{i:02d}-{rnd.randint(1000, 9999)}', f'contact{k}@demo.example', 1 if k == 0 else 0, ts(200)))
clients = c.execute("SELECT id, name FROM clients WHERE status<>'Inactive'").fetchall()

# ---------- Stock: 6-10 items in every status, with problems ----------
products = c.execute("SELECT id, manufacturer, model, display_name, category FROM products WHERE active=1").fetchall()
probes = [p for p in products if p['category'] == 'PRB'] or products
SHELVES = ['A1', 'A2', 'A3', 'A4', 'B1', 'B2', 'B3', 'B4', 'C1', 'C2', 'C3', 'C4', 'T1', 'UG', '2D']


def add_unit(status, location, cost=None, review='', product=None, raw=None, sn=None, mfr=None, age=None):
    p = product or rnd.choice(probes)
    age = age if age is not None else rnd.randint(3, 120)
    raw = raw or f"{p['display_name']} {rnd.choice(['REFURB', 'NEW', 'USED'])}"
    cost = cost if cost is not None else float(rnd.randrange(250, 9000, 50))
    c.execute("""INSERT INTO units(manufacturer,product_raw,product_key,serial,cost,dom,notes,location_raw,physical_location,status,condition,review,
                 inventory_code,received_date,received_by) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
              (mfr if mfr is not None else p['manufacturer'], raw, A.norm(raw), sn if sn is not None else serial(), cost or None if cost != 0 else 0.0,
               '', 'Demo item', location or '', location, status, rnd.choice(['Refurbished', 'Used', 'New']), review, code('CC', age), day(age), 'shipping'))


have = {r[0]: r[1] for r in c.execute('SELECT status, COUNT(*) FROM units GROUP BY status')}
for _ in range(6):                                                     # a few more ordinary Active items
    add_unit('Active', rnd.choice(SHELVES))
for _ in range(max(0, 8 - have.get('On loan', 0))):
    add_unit('On loan', 'Loan')
for _ in range(max(0, 8 - have.get('Rental', 0))):
    add_unit('Rental', 'Rental')
for _ in range(max(0, 8 - have.get('Sold archive', 0))):
    add_unit('Sold archive', None, age=rnd.randint(30, 300))
for _ in range(max(0, 7 - have.get('Pending review', 0))):
    add_unit('Pending review', None, review='Pending status')
# Needs review, each with a different problem
dup_sn = serial()
NEEDS = [dict(review='Missing cost', cost=False), dict(review='Zero cost (verify)', cost=0),
         dict(review='Missing serial', sn=''), dict(review=PD.NOT_IN_CATALOG, raw='Demo LA523 linear (not in catalog)', mfr=''),
         dict(review='Unrecognized location/status', location=None), dict(review='Duplicate serial (verify)', sn=dup_sn),
         dict(review='Missing cost; Model not in the Product Database', cost=False, raw='Unknown Demo Probe X9'),
         dict(review='Needs review since summer', age=140)]
for n in NEEDS:
    loc = n.pop('location', rnd.choice(SHELVES)) if 'location' in n else rnd.choice(SHELVES)
    cost = n.pop('cost', None)
    add_unit('Needs review', loc, cost=(None if cost is False else cost), **n)
    if cost is False:
        c.execute('UPDATE units SET cost=NULL WHERE id=(SELECT MAX(id) FROM units)')
# The same serial on a different manufacturer's product (should only warn)
other = next(p for p in probes if p['manufacturer'] != probes[0]['manufacturer'])
add_unit('Active', 'B2', product=other, sn=dup_sn)

# ---------- Cores: 6 in every status ----------
CORE_STAGES = ['Needs Repair', 'In Repair', 'Waiting on Parts', 'On Hold', 'Ready for Stock', 'Converted to Stock', 'Returned to Stock']
have = {r[0]: r[1] for r in c.execute('SELECT stage, COUNT(*) FROM core_items GROUP BY stage')}
NOTES = {'In Repair': 'Element test: 3 weak elements. Relens started.', 'Waiting on Parts': 'Waiting on a replacement strain relief (ordered).',
         'On Hold': 'Not worth repairing right now; parked until a donor probe comes in.', 'Ready for Stock': 'Re-tested: all elements pass. Image test OK.'}
for stage in CORE_STAGES:
    for k in range(max(0, 6 - have.get(stage, 0))):
        p = rnd.choice(probes); age = rnd.randint(5, 90); in_stage = rnd.choice([1, 2, 4, 9, 15])
        cid_ = c.execute("""INSERT INTO core_items(inventory_code,manufacturer,product_raw,serial,location,original_cost,stage,notes,created_at,stage_started_at,received_by)
                            VALUES (?,?,?,?,?,?,?,?,?,?,?)""", (code('CR', age), p['manufacturer'], p['display_name'], serial(), rnd.choice(['C1', 'C2', 'C3', 'Repair']),
                            float(rnd.randrange(100, 1500, 25)), stage, 'Demo core', ts(age), ts(min(in_stage, age)), 'shipping')).lastrowid
        if stage != 'Needs Repair':
            c.execute("""INSERT INTO core_transactions(core_id,performed_at,technician,description,labor_method,labor_hours,labor_rate,labor_cost,
                         parts_cost,other_cost,work_date,actor,old_stage,new_stage,work_start,work_end,hours) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                      (cid_, ts(min(in_stage, age)), 'Repair Tech (demo)', NOTES.get(stage, 'Repair done and tested.'), 'none', 0, 0, 0,
                       float(rnd.randrange(0, 400, 10)), 0, day(min(in_stage, age)), 'repair', 'Needs Repair', stage if stage in NOTES else 'Ready for Stock', '09:00', '10:30', 1.5))
        if stage == 'Converted to Stock':
            core = c.execute('SELECT * FROM core_items WHERE id=?', (cid_,)).fetchone()
            uid = c.execute("""INSERT INTO units(manufacturer,product_raw,product_key,serial,cost,notes,location_raw,physical_location,status,condition,review,inventory_code,received_date)
                               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""", (core['manufacturer'], core['product_raw'], A.norm(core['product_raw']), core['serial'],
                               core['original_cost'] + 200, 'Converted from ' + core['inventory_code'], 'A3', 'A3', 'Active', 'Refurbished', '', code('CC', 1), day(1))).lastrowid
            c.execute('UPDATE core_items SET converted_unit_id=? WHERE id=?', (uid, cid_))
        if stage == 'Returned to Stock':
            u = c.execute("SELECT * FROM units WHERE status='Active' ORDER BY RANDOM() LIMIT 1").fetchone()
            c.execute('UPDATE core_items SET source_unit_id=?, manufacturer=?, product_raw=?, serial=?, original_cost=0, location=? WHERE id=?',
                      (u['id'], u['manufacturer'], u['product_raw'], u['serial'], u['physical_location'], cid_))

# ---------- Customer repairs: 6 tickets in every stage ----------
STD = ['Received', 'In Evaluation', 'Eval Complete', 'Awaiting Approval', 'Approved', 'In Repair', 'Repair Complete', 'Ready to Ship', 'Shipped', 'Closed']
PATHS = {s: STD[:STD.index(s) + 1] for s in STD}
PATHS['Waiting on Parts'] = STD[:6] + ['Waiting on Parts']
PATHS['Declined'] = STD[:4] + ['Declined']
PATHS['Unrepairable'] = ['Received', 'In Evaluation', 'Unrepairable']
PATHS['At Partner'] = ['Received', 'At Partner']
PATHS['Returning from Partner'] = ['Received', 'At Partner', 'Eval Complete', 'Awaiting Approval', 'Approved', 'At Partner', 'Returning from Partner']
CARRIERS = ['UPS', 'FedEx', 'USPS', 'DHL']
FINDINGS = ['Two dead elements near the center of the array', 'Lens delaminated; needs relensing', 'Cable conductor break near strain relief',
            'Connector pins bent; housing cracked', 'Intermittent image dropout; cable flex test fails']
COMPLAINTS = ['Image dropout in the middle', 'Cracked lens', 'Will not power on', 'Cable strain relief torn', 'Intermittent connector fault',
              'Lines in the image', 'Probe gets warm']
report_targets = []
n_rma = 2000
for stage in R.STAGE_NAMES:
    path = PATHS[stage]
    for k in range(6):
        cl = rnd.choice(clients); p = rnd.choice(probes); n_rma += 1
        total = rnd.randint(len(path) * 2, len(path) * 2 + 25)
        in_stage = rnd.choice([0, 1, 2, 4, 6, 9, 12]) if stage != 'Closed' else 0
        whens = [ts(round(total - (total - in_stage) * i / max(1, len(path) - 1))) for i in range(len(path))]
        rid = R.create_ticket(c, client={'id': cl['id'], 'name': cl['name']}, rma=f'RMA-DEMO-{n_rma}', received=day(total),
                              code=code('RP', total), when=whens[0], note='Demo ticket created',
                              fields={'manufacturer': p['manufacturer'], 'model': p['model'], 'serial': serial(), 'location': 'Repair',
                                      'notes': rnd.choice(COMPLAINTS)},
                              assigned_to=None if (k == 0 or path[1:2] == ['At Partner']) else 'repair')
        upd = {}
        if 'Eval Complete' in path or 'Unrepairable' in path:
            upd['eval_findings'] = rnd.choice(FINDINGS)
        if 'Awaiting Approval' in path:
            upd.update(quoted_price=float(rnd.randrange(350, 2600, 25)), estimate_number=f'EST-DEMO-{rnd.randint(1000, 9999)}')
        if stage == 'Closed' and k < 4:
            upd['invoice_number'] = f'INV-DEMO-{rnd.randint(1000, 9999)}'
        if k == 5 and stage in ('Approved', 'In Repair', 'Repair Complete', 'Closed'):
            upd.update(warranty=1, quoted_price=0.0)
        if upd:
            c.execute('UPDATE customer_repairs SET ' + ', '.join(f'{x}=?' for x in upd) + ' WHERE id=?', [*upd.values(), rid])
        for st, when in zip(path[1:], whens[1:]):
            row = c.execute('SELECT * FROM customer_repairs WHERE id=?', (rid,)).fetchone()
            R.move_ticket(c, row, st, 'Demo stage change', when=when)
            if st == 'Shipped':
                car = rnd.choice(CARRIERS)
                c.execute('UPDATE customer_repairs SET carrier=?, tracking_number=?, shipped_at=? WHERE id=?',
                          (car, ('1ZDEMO' if car == 'UPS' else 'DEMO') + str(rnd.randint(10 ** 9, 10 ** 10)), when, rid))
            if st == 'Returning from Partner':
                c.execute('UPDATE customer_repairs SET inbound_carrier=?, inbound_tracking=?, inbound_shipped_at=? WHERE id=?',
                          ('FedEx', 'DEMO' + str(rnd.randint(10 ** 9, 10 ** 10)), when, rid))
            if st == 'At Partner':
                R.log(c, rid, 'note', 'Sent to Demo Probe Partners; partner RMA PR-DEMO-' + str(rnd.randint(100, 999)), when=when)
        if 'Eval Complete' in path and stage not in ('At Partner', 'Returning from Partner'):
            report_targets.append((rid, stage, k))

# ---------- Eval reports: Draft / Final / Sent, a few with photos ----------
try:
    from PIL import Image, ImageDraw
except ImportError:
    Image = None


def demo_photo(label, dead):
    if Image is None:
        return None
    im = Image.new('RGB', (800, 500), (30, 34, 40)); d = ImageDraw.Draw(im)
    for i in range(48):
        x = 40 + i * 15
        d.rectangle([x, 150, x + 9, 350], fill=(40, 40, 40) if i in dead else (205, 205, 205))
    d.text((20, 20), label, fill=(220, 220, 220))
    b = io.BytesIO(); im.save(b, 'JPEG', quality=80); return b.getvalue()


photos_left = 4
for rid, stage, k in report_targets:
    if stage == 'Eval Complete' and k < 3:
        continue                               # left for "Reports to write"
    t = c.execute('SELECT * FROM customer_repairs WHERE id=?', (rid,)).fetchone()
    status = 'Draft' if stage == 'Eval Complete' else ('Final' if stage in ('Awaiting Approval', 'Declined') and k % 2 else 'Sent')
    when = ts(rnd.randint(1, 20))
    rep_id = c.execute("""INSERT INTO repair_reports(repair_id,technician,report_date,findings,recommendation,reported_problem,status,
                          final_by,final_at,sent_by,sent_at,created_at,created_by,updated_at,updated_by) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                       (rid, 'repair', when[:10], f"<div>{t['eval_findings'] or rnd.choice(FINDINGS)}. Cable, strain relief and connector pass.</div>",
                        '<div>Repair: replace the affected parts and re-test. Turnaround about 2 weeks after approval.</div>',
                        f"<div>{t['notes']}</div>", status,
                        'sales' if status != 'Draft' else None, when if status != 'Draft' else None,
                        'sales' if status == 'Sent' else None, when if status == 'Sent' else None, when, 'repair', when, 'repair')).lastrowid
    if photos_left > 0:
        img = demo_photo(f'Element test (demo) - {t["inventory_code"]}', {10, 11})
        if img:
            c.execute('INSERT INTO repair_report_photos(report_id,kind,mime,data,caption,created_at,created_by) VALUES (?,?,?,?,?,?,?)',
                      (rep_id, 'testing', 'image/jpeg', sqlite3.Binary(img), 'Element test: two dead elements (demo image)', when, 'repair'))
            photos_left -= 1

# ---------- Stock requests ----------
for k in range(9):
    p = rnd.choice(probes); cl = rnd.choice(clients)
    closed = k >= 6
    c.execute("""INSERT INTO stock_requests(product_id,quantity,client_id,customer_name,note,requested_by,created_at,status,closed_by,closed_at)
                 VALUES (?,?,?,?,?,?,?,?,?,?)""", (p['id'], rnd.randint(1, 3), cl['id'], cl['name'], rnd.choice(['Needed by Friday', 'Any condition', '']),
                 'sales', ts(rnd.randint(1, 30)), 'Closed' if closed else 'Open', 'sgascoine' if closed else None, ts(1) if closed else None))

PD.link_units(c)
c.execute('DELETE FROM users')        # no accounts in the file: restoring it keeps the site's logins
c.commit()
for label, q in (('stock', 'SELECT status, COUNT(*) FROM units GROUP BY status'), ('cores', 'SELECT stage, COUNT(*) FROM core_items GROUP BY stage'),
                 ('repairs', 'SELECT stage, COUNT(*) FROM customer_repairs GROUP BY stage'), ('reports', 'SELECT status, COUNT(*) FROM repair_reports GROUP BY status')):
    print(label, dict(c.execute(q).fetchall()))
print('customers', c.execute('SELECT COUNT(*) FROM clients').fetchone()[0])
