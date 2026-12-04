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
