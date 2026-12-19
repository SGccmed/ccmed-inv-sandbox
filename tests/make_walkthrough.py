"""Build walkthrough_inventory.db: demo data + Walkthrough Demo Clinic + an earlier closed repair on WT-C16-0001."""
import os, sys
appdir, out = sys.argv[1], os.path.abspath(sys.argv[2])
os.chdir(appdir); sys.path.insert(0, appdir)
if os.path.exists(out): os.remove(out)
import subprocess; subprocess.run([sys.executable, 'seed_demo.py', out], check=True, stdout=subprocess.DEVNULL)
os.environ.update(CCM_DB_PATH=out, CCM_SECRET='seed-only', CCM_USERS_FILE=os.devnull)
from datetime import datetime, timedelta, timezone, date
import app as A, repairs as R
NOW = datetime.now(timezone.utc).replace(microsecond=0)
ts = lambda d: (NOW - timedelta(days=d)).isoformat()
c = A.conn(); now = ts(120)
cid = c.execute("""INSERT INTO clients(name,account_type,status,phone,email,billing_address,shipping_address,payment_terms,account_owner,notes,created_at,updated_at)
 VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""", ('Walkthrough Demo Clinic','Imaging Center','Active','(555) 0199-0000','frontdesk@walkthrough.example',
 '100 Demo Way\nSampletown, CA 90000','100 Demo Way\nSampletown, CA 90000','Net 30','sgascoine','DEMO customer for the staff walkthrough.',now,now)).lastrowid
c.execute('UPDATE clients SET client_code=? WHERE id=?', (f'CL-{cid:05d}', cid))
c.execute('INSERT INTO client_contacts(client_id,name,title,phone,email,is_primary,created_at) VALUES (?,?,?,?,?,?,?)', (cid,'Pat Example','Biomed Manager','(555) 0199-0101','pat@walkthrough.example',1,now))
c.execute('INSERT INTO client_activity(client_id,kind,subject,details,actor,created_at) VALUES (?,?,?,?,?,?)',(cid,'System','Client created','Walkthrough demo client','sgascoine',now))
client = {'id': cid, 'name': 'Walkthrough Demo Clinic'}
start = 64
code = A.new_inventory_code(c, 'RP'); code = 'RP-' + (NOW - timedelta(days=start)).strftime('%m%d%y') + code[9:]
rid = R.create_ticket(c, client=client, rma='RMA-DEMO-0900', received=(NOW - timedelta(days=start)).date().isoformat(),
    fields={'manufacturer':'GE','model':'C1-6-D','serial':'WT-C16-0001','location':'Repair','notes':'Image dropout; cable looks worn near the connector'},
    assigned_to='repair', when=ts(start), note='Demo ticket created', code=code)
c.execute("UPDATE customer_repairs SET eval_findings=?, quoted_price=?, estimate_number=?, invoice_number=? WHERE id=?",
          ('Cable conductor break near strain relief. Re-terminate cable, ~2 h labor.', 650.0, 'EST-DEMO-5001', 'INV-DEMO-5001', rid))
for i, st in enumerate(['In Evaluation','Eval Complete','Awaiting Approval','Approved','In Repair','Repair Complete','Ready to Ship','Shipped','Closed'], 1):
    row = c.execute('SELECT * FROM customer_repairs WHERE id=?', (rid,)).fetchone()
    R.move_ticket(c, row, st, 'Demo stage change', when=ts(start - i * 3))
    if st == 'Shipped': R.log(c, rid, 'note', 'Shipped UPS Ground, tracking 1ZDEMO900900', when=ts(start - i * 3))
c.commit()
print(cid, code, c.execute('select count(*) from customer_repairs').fetchone()[0])

# ---- v1.36–v1.38: selling stock and loaners on repair tickets, all for Walkthrough Demo Clinic (fake data) ----
import loaners as L
from datetime import date as _d
day = lambda d: (NOW - timedelta(days=d)).date().isoformat()
free = [r[0] for r in c.execute("""SELECT id FROM units u WHERE status='Active' AND voided_at IS NULL AND inventory_code IS NOT NULL
        AND physical_location IS NOT NULL AND physical_location NOT IN ('Repair')
        AND NOT EXISTS (SELECT 1 FROM core_items k WHERE k.source_unit_id=u.id)
        AND NOT EXISTS (SELECT 1 FROM loaners l WHERE l.unit_id=u.id) AND NOT EXISTS (SELECT 1 FROM stock_marks m WHERE m.unit_id=u.id)
        AND NOT EXISTS (SELECT 1 FROM sales s WHERE s.unit_id=u.id) ORDER BY id LIMIT 8""")]
unit = lambda uid: c.execute('SELECT * FROM units WHERE id=?', (uid,)).fetchone()
cl_row = c.execute('SELECT * FROM clients WHERE id=?', (cid,)).fetchone()
addr = cl_row['shipping_address']
next_sale = (c.execute('SELECT COALESCE(MAX(id),0) FROM sales').fetchone()[0] or 0) + 1
def sale(uid, price, days, status, carrier=None, tracking=None, ship_days=None, returned=None, delivery='ship'):
    global next_sale
    sid = next_sale; next_sale += 1; code = f'SL-{sid:05d}'; u = unit(uid)
    c.execute("""INSERT INTO sales(id, code, unit_id, client_id, customer, rep, price, sale_date, invoice, po, delivery, ship_to, status, carrier, tracking,
                 shipped_at, shipped_by, returned_at, return_reason, created_by, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
              (sid, code, uid, cid, 'Walkthrough Demo Clinic', 'sales', price, day(days), f'INV-WT-{sid}', f'PO-WT-{sid}', delivery, addr, status,
               carrier, tracking, ts(ship_days) if ship_days is not None else None, 'shipping' if ship_days is not None else None,
               ts(returned[0]) if returned else None, returned[1] if returned else None, 'sales', ts(days), ts(days)))
    c.execute("UPDATE units SET status=? WHERE id=?", ('Active' if returned else 'Sold archive', uid))
    c.execute('INSERT INTO sale_log(unit_id, sale_id, at, actor, text, public_text) VALUES (?,?,?,?,?,?)',
              (uid, sid, ts(days), 'sales', f'Sold to Walkthrough Demo Clinic ({code}) · ${price:,.2f} · invoice INV-WT-{sid}', f'Sold to Walkthrough Demo Clinic ({code})'))
    if ship_days is not None:
        c.execute('INSERT INTO sale_log(unit_id, sale_id, at, actor, text) VALUES (?,?,?,?,?)',
                  (uid, sid, ts(ship_days), 'shipping', f'{code} {status.lower() if status != "Returned" else "shipped"}' + (f' · {carrier} {tracking}' if carrier else '')))
    if returned:
        c.execute('INSERT INTO sale_log(unit_id, sale_id, at, actor, text) VALUES (?,?,?,?,?)',
                  (uid, sid, ts(returned[0]), 'sales', f'{code} returned by the customer · {returned[1]}'))
    return code
sale(free[0], 2400.0, 1, 'To ship')                                                                 # waiting in Shipping → Outbound
sale(free[1], 5100.0, 12, 'Shipped', 'UPS', '1ZWALK0001', 10)                                         # shipped
sale(free[2], 850.0, 5, 'Picked up', None, None, 5, delivery='pickup')                               # customer picked it up
sale(free[3], 1200.0, 30, 'Returned', 'FedEx', 'FXWALK0002', 28, returned=(20, 'Demo: dead on arrival, returned under the 30-day policy'))
c.execute("INSERT INTO stock_marks(unit_id, kind, client_id, customer, rep, hold_until, reason, actor, at) VALUES (?,?,?,?,?,?,?,?,?)",
          (free[4], 'reserved', cid, 'Walkthrough Demo Clinic', 'sales', day(-7), 'Demo: quote Q-WT-1', 'sales', ts(2)))
c.execute("INSERT INTO sale_log(unit_id, at, actor, text) VALUES (?,?,?,?)", (free[4], ts(2), 'sales', 'Reserved for Walkthrough Demo Clinic · Demo: quote Q-WT-1'))
for uid in free[5:7]:                                                                                  # two loaners kept back from sale
    c.execute("INSERT INTO stock_marks(unit_id, kind, reason, actor, at) VALUES (?,?,?,?,?)", (uid, 'nfs', 'Demo: loaner', 'admin', ts(40)))
    c.execute("INSERT INTO sale_log(unit_id, at, actor, text) VALUES (?,?,?,?)", (uid, ts(40), 'admin', 'Marked Not for sale: Demo: loaner'))

def ticket(serial, model, start, stages, requested=1):
    code = A.new_inventory_code(c, 'RP'); code = 'RP-' + (NOW - timedelta(days=start)).strftime('%m%d%y') + code[9:]
    t = R.create_ticket(c, client=client, rma='', received=day(start), fields={'manufacturer': 'GE', 'model': model, 'serial': serial, 'location': 'Repair',
                        'notes': 'Demo: loaner walkthrough'}, assigned_to='repair', when=ts(start), note='Demo ticket created', code=code)
    c.execute('UPDATE customer_repairs SET loaner_requested=? WHERE id=?', (requested, t))
    R.log(c, t, 'note', 'Customer needs a loaner', when=ts(start))
    for i, st in enumerate(stages, 1):
        row = c.execute('SELECT * FROM customer_repairs WHERE id=?', (t,)).fetchone()
        R.move_ticket(c, row, st, 'Demo stage change', when=ts(start - i))
        if st == 'Shipped':
            c.execute("UPDATE customer_repairs SET carrier='UPS', tracking_number='1ZWALKREP1', shipped_at=? WHERE id=?", (ts(start - i), t))
    return t, code
def loan(t, tcode, uid, days, shipped_days=None, due=None):
    u = unit(uid)
    lid = L.create_loan(c, unit=u, client=cl_row, rep='sgascoine', estimate='', out_date=day(shipped_days or days), due_date=due,
                        notes='Demo loaner for ' + tcode, actor='sales', when=ts(days))
    lcode = c.execute('SELECT code FROM loaners WHERE id=?', (lid,)).fetchone()[0]
    c.execute("UPDATE loaners SET repair_id=?, ship_status=? WHERE id=?", (t, 'Shipped' if shipped_days is not None else 'To ship', lid))
    c.execute("UPDATE units SET status='On loan' WHERE id=?", (uid,))
    L.log(c, lid, f'Loaned out for repair {tcode}, waiting in Shipping → Outbound', 'sales', ts(days))
    R.log(c, t, 'note', f"Loaner {lcode} ({u['inventory_code']}) going out: waiting in Shipping → Outbound", when=ts(days))
    if shipped_days is not None:
        c.execute("UPDATE loaners SET carrier='UPS', tracking=?, shipped_at=?, shipped_by='shipping' WHERE id=?", (f'1ZWALKLN{lid}', ts(shipped_days), lid))
        c.execute('INSERT INTO movements(unit_id,old_location,new_location,note,actor,created_at) VALUES (?,?,?,?,?,?)',
                  (uid, u['physical_location'], 'Loan', f'Loaned to Walkthrough Demo Clinic ({lcode})', 'shipping', ts(shipped_days)))
        c.execute("UPDATE units SET physical_location='Loan' WHERE id=?", (uid,))
        L.log(c, lid, f'Shipped by UPS, tracking 1ZWALKLN{lid}', 'shipping', ts(shipped_days))
        R.log(c, t, 'note', f'Loaner {lcode} shipped by UPS, tracking 1ZWALKLN{lid}', when=ts(shipped_days))
    return lcode
t1, c1 = ticket('WT-LN-0001', 'C2-9-D', 3, ['In Evaluation'])                                         # loaner needed, none picked yet
t2, c2 = ticket('WT-LN-0002', 'L3-12-D', 8, ['In Evaluation', 'Eval Complete'])
loan(t2, c2, free[5], 7)                                                                              # loaner waiting to ship
t3, c3 = ticket('WT-LN-0003', '9L-D', 20, ['In Evaluation', 'Eval Complete', 'Awaiting Approval', 'Approved', 'In Repair'])
loan(t3, c3, free[6], 19, shipped_days=18, due=day(-10))                                              # loaner out with the customer
t4, c4 = ticket('WT-LN-0004', 'ML6-15-D', 30, ['In Evaluation', 'Eval Complete', 'Awaiting Approval', 'Approved', 'In Repair',
                                              'Repair Complete', 'Ready to Ship', 'Shipped'])
loan(t4, c4, free[7], 29, shipped_days=28)                                                            # repair shipped back, loaner still out (red)
c.commit()
print('v1.36–v1.38 walkthrough:', c.execute("SELECT COUNT(*) FROM sales").fetchone()[0], 'sales,',
      c.execute("SELECT COUNT(*) FROM loaners WHERE repair_id IS NOT NULL").fetchone()[0], 'ticket loaners')
