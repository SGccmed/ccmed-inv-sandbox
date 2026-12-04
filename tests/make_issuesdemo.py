"""Build issues_inventory.db: the walkthrough data plus records with deliberate data problems (all fake).

Usage: python make_issuesdemo.py <app folder> <walkthrough_inventory.db> <issues_inventory.db>

For testing what staff see when data is messy (old spreadsheet imports, typos, half-finished records) and that no
page breaks when one record points at another that no longer exists. The records are written straight into the
database, skipping the app's checks on purpose, because that's how bad data gets in (imports, old versions,
someone editing the file).

Every planted record has "ISSUE:" in its notes (or name) saying what's wrong with it, so search for "ISSUE" in
the app to find them. ISSUES (below) is the checklist, also printed when the script runs.
No user accounts (restoring it keeps the site's logins), no real names or customers.
"""
import os, shutil, sqlite3, sys
from datetime import datetime, timedelta, timezone
appdir, src, out = os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2]), os.path.abspath(sys.argv[3])
shutil.copy(src, out)
NOW = datetime.now(timezone.utc).replace(microsecond=0)
ts = lambda d: (NOW - timedelta(days=d)).isoformat()
day = lambda d: (NOW - timedelta(days=d)).date().isoformat()
c = sqlite3.connect(out); c.row_factory = sqlite3.Row
c.execute('PRAGMA foreign_keys=OFF')
ISSUES = []
GONE = 900000          # ids at or above this never exist: "points at a deleted record"


def issue(area, text):
    ISSUES.append((area, text))
    return 'ISSUE: ' + text


def ins(table, **row):
    cols = ','.join(row)
    return c.execute(f'INSERT INTO {table}({cols}) VALUES ({",".join("?" * len(row))})', list(row.values())).lastrowid


seq = [5000]
def code(prefix, d=0):
    seq[0] += 1
    return f"{prefix}-{(NOW - timedelta(days=d)).strftime('%m%d%y')}-{seq[0]}"


prod = c.execute("SELECT id, manufacturer, model, display_name FROM products WHERE active=1 ORDER BY id LIMIT 1").fetchone()
client = c.execute("SELECT id, name FROM clients ORDER BY id LIMIT 1").fetchone()


# ---------------- Customers (messy) ----------------
def client_row(name, note, **kw):
    n = c.execute('SELECT COUNT(*) FROM clients').fetchone()[0] + 1
    row = dict(client_code=f'CL-{n:05d}', name=name, account_type='Hospital', status='Active', phone='', email='',
               account_owner='sales', notes=note, created_at=ts(90), updated_at=ts(90))
    row.update(kw)
    return ins('clients', **row)


base = client['name']
client_row(base + ' ', issue('Customers', f'Looks like a duplicate of "{base}" (same name with a trailing space).'))
client_row(base.lower() + ', inc.', issue('Customers', f'Looks like a duplicate of "{base}" (lower case, ", inc.").'))
cid_inactive = client_row('Closed Demo Clinic', issue('Customers', 'Inactive customer that still has an open repair ticket.'), status='Inactive')
cid_twoprim = client_row('Two Primaries Demo Hospital', issue('Customers', 'Two contacts both marked primary.'))
for k in range(2):
    ins('client_contacts', client_id=cid_twoprim, name=f'Primary {k + 1} Demo', title='Biomed', phone='(555) 010-000' + str(k),
        email=f'p{k}@demo.example', is_primary=1, active=1, created_at=ts(80))
client_row('Bad Salesforce Demo Imaging', issue('Customers', 'Salesforce Account ID "12345" is not a valid ID (should be 15/18 characters starting 001).'),
           salesforce_id='12345')
client_row('Ex-Rep Demo Cardiology', issue('Customers', 'Sales rep "former_rep" has no account on this site.'), account_owner='former_rep')
client_row('No Details Demo Practice', issue('Customers', 'No phone, email, address, payment terms or contacts.'))
client_row('Bad Email Demo Center', issue('Customers', 'Email and phone are not valid ("not-an-email", "call Bob").'),
           email='not-an-email', phone='call Bob')
client_row('<b>Tagged</b> Demo & Co "Quotes"', issue('Customers', 'Name contains HTML, an ampersand and quotes (must show as plain text, not bold).'))
ins('client_contacts', client_id=GONE + 1, name='Orphan Contact Demo', title='Buyer', phone='', email='orphan@demo.example',
    is_primary=1, active=1, created_at=ts(60))
issue('Broken links', 'A contact belongs to a customer that was deleted (not visible anywhere; check nothing breaks).')


# ---------------- Stock (messy) ----------------
def unit(product, note, d=30, **kw):
    row = dict(manufacturer='GE', product_raw=product, product_key=product.upper(), serial='', cost=100.0, notes=note,
               location_raw='A1', physical_location='A1', status='Active', condition='Used', review='',
               inventory_code=code('CC', d), received_date=day(d), received_by='shipping')
    row.update(kw)
    return ins('units', **row)


for k in range(3):
    unit('GE C1-5-D', issue('Stock', 'Same serial DMDUP0001 on three GE C1-5-D items (true duplicates?).') if k == 0 else 'ISSUE: duplicate serial DMDUP0001 (see first copy).',
         serial='DMDUP0001', location_raw='A2', physical_location='A2', cost=450.0)
unit('Philips C5-1', issue('Stock', 'Serial typed with spaces and lower case ("dm 77 xy 12"); matches DM77XY12 on the next item.'), manufacturer='Philips', serial='dm 77 xy 12')
unit('Philips C5-1', 'ISSUE: same unit as the item above, serial typed differently.', manufacturer='Philips', serial='DM77XY12')
unit('GE 4C-RS', issue('Stock', 'No serial number.'), serial='')
unit('GE 9L-D', issue('Stock', 'No cost recorded.'), serial='DMNOCOST1', cost=None, review='Missing cost')
unit('GE 9L-D', issue('Stock', 'Cost is $0.00.'), serial='DMZERO001', cost=0.0, review='Zero cost (verify)')
unit('GE 9L-D', issue('Stock', 'Negative cost (-$50.00) from an old import.'), serial='DMNEG0001', cost=-50.0)
unit('GE Logiq E10', issue('Stock', 'Cost $999,999.00 (typo?).'), serial='DMBIG0001', cost=999999.0)
unit('Resona 7 L11-3U', issue('Stock', 'Manufacturer "Mindray" is not on the manufacturer list.'), manufacturer='Mindray', serial='DMMIND001')
unit('Lumify', issue('Stock', 'Manufacturer typed as lower-case "philips" (not tidied).'), manufacturer='philips', serial='DMLOWER01')
unit('GE C2-9', issue('Stock', 'No manufacturer.'), manufacturer=None, serial='DMNOMFR01')
unit('Mystery Probe XYZ', issue('Stock', 'Model not in the Product Database, but marked Active (should be Needs review).'), serial='DMMYST001')
unit('', issue('Stock', 'Model is blank.'), serial='DMBLANK01')
unit('<script>alert(1)</script> Probe', issue('Stock', 'Model contains a script tag (must show as text; no pop-up).'), serial='DMXSS0001')
unit('GE L8-18i', issue('Stock', 'Old location "R1" (not on the location list).'), serial='DMOLDLOC1', location_raw='R1', physical_location='R1')
unit('GE L8-18i', issue('Stock', 'Old location "B1/R2".'), serial='DMOLDLOC2', location_raw='B1/R2', physical_location='B1/R2')
unit('GE L8-18i', issue('Stock', 'Active but no location at all.'), serial='DMNOLOC01', location_raw='', physical_location=None)
unit('GE 3Sc-RS', issue('Stock', 'Status "In Repair" is not a stock status (there is no In Repair list).'), serial='DMSTAT001', status='In Repair')
unit('GE 3Sc-RS', issue('Stock', 'Status is blank.'), serial='DMSTAT002', status='')
unit('GE 3Sc-RS', issue('Stock', 'Sold, but still on shelf B3.'), serial='DMSOLD001', status='Sold archive', location_raw='B3', physical_location='B3')
unit('GE 3Sc-RS', issue('Stock', 'Status On loan, but location is shelf C2 (not Loan).'), serial='DMLOAN001', status='On loan', location_raw='C2', physical_location='C2')
unit('GE M5Sc-D', issue('Stock', 'Received date is in the future.'), serial='DMFUTURE1', received_date=(NOW + timedelta(days=40)).date().isoformat())
unit('GE M5Sc-D', issue('Stock', 'Received date "13/45/2026" is not a real date.'), serial='DMBADDAT1', received_date='13/45/2026')
unit('GE M5Sc-D', issue('Stock', 'Needs review for 400 days.'), serial='DMOLDREV1', status='Needs review', review='Unrecognized location/status', d=400,
     location_raw='?', physical_location=None)
unit('GE M5Sc-D', issue('Stock', 'Very long note (6,000 characters).') + ' ' + ('Lorem ipsum demo text. ' * 260), serial='DMLONG001')
unit('GE M5Sc-D', issue('Stock', 'Note with emoji and accents: probe cable ✂️ frayed, café réparé 🙂.'), serial='DMUNICODE')
unit('GE M5Sc-D', issue('Stock', 'Legacy item with no CC- code (shows as Legacy #).'), serial='DMLEGACY1', inventory_code=None,
     source_sheet='Location', source_row=9001)
gone_prod_unit = unit('GE 6S-D', issue('Broken links', 'Stock item linked to a catalog product that was deleted.'), serial='DMNOPROD1', product_id=GONE + 2)
if prod:
    ins('products', category='Probe', manufacturer=prod[1], model=prod[2], display_name=prod[3], short_description='ISSUE: duplicate of an existing catalog product.',
        review_status='Approved', active=1, created_at=ts(50))
    issue('Product Database', f'"{prod[3]}" is in the catalog twice.')
    pid_off = ins('products', category='Probe', manufacturer='GE', model='RETIRED-1', display_name='GE RETIRED-1',
                  short_description='ISSUE: inactive product that still has stock linked to it.', review_status='Approved', active=0, created_at=ts(50))
    unit('GE RETIRED-1', issue('Product Database', 'Stock item linked to an inactive (retired) product.'), serial='DMRETIRE1', product_id=pid_off)
ins('movements', unit_id=GONE + 3, old_location='A1', new_location='B2', created_at=ts(10), note='ISSUE: move for a deleted item', actor='shipping')
issue('Broken links', 'A shelf move belongs to a stock item that was deleted (not visible; check nothing breaks).')
mv_unit = unit('GE C1-6-D', issue('Stock', 'Shelf move history done by a user that no longer exists ("former_tech").'), serial='DMMOVE001')
ins('movements', unit_id=mv_unit, old_location='A1', new_location='A3', created_at=ts(5), note='moved', actor='former_tech')


# ---------------- Cores ----------------
def core(product, note, d=20, **kw):
    row = dict(inventory_code=code('CR', d), manufacturer='GE', product_raw=product, serial='DMCORE' + str(seq[0]), location='Repair',
               original_cost=75.0, stage='Needs Repair', notes=note, created_at=ts(d), stage_started_at=ts(d), received_by='shipping')
    row.update(kw)
    return ins('core_items', **row)


core('GE C1-5-D', issue('Broken links', 'Core says Converted to Stock, but the stock item it became was deleted.'), stage='Converted to Stock', converted_unit_id=GONE + 4)
core('GE 9L-D', issue('Broken links', 'Core is a repair of stock item that was deleted (Return to stock has nowhere to go).'), stage='Ready for Stock', source_unit_id=GONE + 5)
core('GE 4C-RS', issue('Cores', 'Ready for Stock for 200 days (never converted).'), stage='Ready for Stock', d=200)
core('GE 4C-RS', issue('Cores', 'Status "Scrapped" is not one of the core statuses.'), stage='Scrapped')
core('GE 4C-RS', issue('Cores', 'Negative purchase cost (-$20.00).'), original_cost=-20.0)
core('GE 4C-RS', issue('Cores', 'No serial and no location.'), serial='', location=None)
cw = core('GE 4C-RS', issue('Cores', 'Ticket update posted by a user that no longer exists, with 30 hours on one update.'))
ins('core_transactions', core_id=cw, performed_at=ts(3), technician='former_tech', actor='former_tech', description='Replaced lens; ISSUE: 30 hours logged',
    work_date=day(3), work_start='08:00', work_end='14:00', hours=30.0, parts_cost=10.0, other_cost=0)
ins('core_transactions', core_id=GONE + 6, performed_at=ts(3), technician='repair', actor='repair', description='ISSUE: update for a deleted core',
    work_date=day(3), hours=1.0, parts_cost=0, other_cost=0)
issue('Broken links', 'A core ticket update belongs to a core that was deleted (not visible; check nothing breaks).')


# ---------------- Customer repairs ----------------
rma_n = [99000]
def ticket(model, note, d=10, **kw):
    rma_n[0] += 1
    row = dict(rma=f'RMA-{rma_n[0]}', customer=client['name'], client_id=client['id'], manufacturer='GE', model=model, serial='DMRP' + str(rma_n[0]),
               location='Repair', received_date=day(d), notes=note, stage='Received', stage_started_at=ts(d), created_at=ts(d), updated_at=ts(d),
               inventory_code=code('RP', d), warranty=0)
    row.update(kw)
    return ins('customer_repairs', **row)


ticket('GE C1-5-D', issue('Broken links', 'Repair ticket for a customer that was deleted (customer name kept as text only).'),
       customer='Deleted Demo Clinic', client_id=GONE + 7)
ticket('GE C1-5-D', issue('Repairs', 'Old-style ticket with only a typed customer name, not linked to a customer record.'), customer='Walk-in typed name', client_id=None)
ticket('GE C1-5-D', issue('Repairs', 'Open ticket for an Inactive customer.'), customer='Closed Demo Clinic', client_id=cid_inactive, stage='In Evaluation')
ticket('GE 9L-D', issue('Repairs', 'Shipped with no carrier and no tracking number.'), stage='Shipped', shipped_at=ts(4))
ticket('GE 9L-D', issue('Repairs', 'Closed with no resolution and no completed date.'), stage='Closed')
ticket('GE 9L-D', issue('Repairs', 'Stage "Mystery Stage" is not a repair stage.'), stage='Mystery Stage')
ticket('GE 9L-D', issue('Repairs', 'Assigned to "former_tech", who has no account.'), stage='In Repair', assigned_to='former_tech')
ticket('GE 9L-D', issue('Broken links', 'Warranty ticket linked to an earlier repair that was deleted.'), warranty=1, warranty_of_id=GONE + 8)
self_id = ticket('GE 9L-D', issue('Repairs', 'Warranty ticket linked to itself.'), warranty=1)
c.execute('UPDATE customer_repairs SET warranty_of_id=? WHERE id=?', (self_id, self_id))
ticket('GE 9L-D', issue('Repairs', 'Blank stage start date and blank received date.'), stage_started_at='', received_date='')
ticket('GE 9L-D', issue('Repairs', 'Quoted price is negative (-$100.00).'), stage='Awaiting Approval', quoted_price=-100.0)
ticket('GE 9L-D', issue('Repairs', 'Stuck in Received for 120 days.'), d=120)
ticket('GE 9L-D', issue('Repairs', 'Returning from Partner with no partner tracking.'), stage='Returning from Partner')
ticket('GE C1-5-D', issue('Repairs', 'Customer ticket on serial DMDUP0001, which is also on three stock items.'), serial='DMDUP0001')
ticket('GE C1-5-D', issue('Repairs', 'Same serial as another open ticket for a different customer.'), serial='DMTWICE01', stage='In Evaluation')
ticket('GE C1-5-D', 'ISSUE: second open ticket on serial DMTWICE01.', serial='DMTWICE01', customer='Closed Demo Clinic', client_id=cid_inactive)
ins('repair_log', repair_id=GONE + 9, at=ts(2), actor='repair', kind='update', text='ISSUE: work log entry for a deleted ticket', hours=1.0)
issue('Broken links', 'A work log entry belongs to a repair ticket that was deleted (not visible; check nothing breaks).')
rep_t = ticket('GE 9L-D', issue('Repairs', 'Eval report with a photo that is not a real image (the picture should just not show).'), stage='Eval Complete')
cols = {r[1] for r in c.execute('PRAGMA table_info(repair_reports)')}
rid = ins('repair_reports', **{k: v for k, v in dict(repair_id=rep_t, technician='repair', report_date=day(1), recommendation='Replace lens.',
                                                       findings='Lens delaminated.', status='Draft', created_at=ts(1), updated_at=ts(1)).items() if k in cols})
pcols = {r[1] for r in c.execute('PRAGMA table_info(repair_report_photos)')}
photo = dict(report_id=rid, repair_id=rep_t, kind='testing', caption='ISSUE: broken image file', mime='image/jpeg',
             data=b'not really a jpeg', created_at=ts(1), created_by='repair')
ins('repair_report_photos', **{k: v for k, v in photo.items() if k in pcols})


# ---------------- Stock requests ----------------
req = dict(quantity=1, note='', requested_by='sales', created_at=ts(5), status='Open')
ins('stock_requests', product_id=GONE + 10, client_id=client['id'], customer_name=client['name'], **dict(req, note='ISSUE: request for a deleted product'))
issue('Broken links', 'An open stock request is for a catalog product that was deleted.')
if prod:
    ins('stock_requests', product_id=prod[0], client_id=GONE + 11, customer_name='Deleted Demo Clinic', **dict(req, note='ISSUE: request for a deleted customer'))
    issue('Broken links', 'An open stock request is for a customer that was deleted.')
    ins('stock_requests', product_id=prod[0], client_id=None, customer_name='', **dict(req, quantity=0, requested_by='former_rep',
                                                                                         note='ISSUE: quantity 0, requested by a user with no account'))
    issue('Product Database', 'An open stock request for quantity 0, made by "former_rep" (no account).')

c.execute('DELETE FROM users')
c.commit(); c.close()

# Open it once with the app so start-up runs (schema upgrades, product linking) exactly as a restore would.
os.chdir(appdir); sys.path.insert(0, appdir)
os.environ.update(CCM_DB_PATH=out, CCM_SECRET='seed-only', CCM_USERS_FILE=os.devnull)
import app as A  # noqa: E402  (runs init_db on the new file)
c = A.conn(); c.execute('DELETE FROM users'); c.commit(); c.close()
for area in dict.fromkeys(a for a, _ in ISSUES):
    print(f'\n{area}')
    for a, t in ISSUES:
        if a == area:
            print('  -', t)
print(f'\n{len(ISSUES)} issues planted in {out}')
