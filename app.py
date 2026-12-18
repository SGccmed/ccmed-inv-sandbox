import os,sqlite3,re,sys,secrets
from datetime import datetime, timezone, date, timedelta
from pathlib import Path
from flask import Flask,request,render_template_string,redirect,url_for,flash,session,g,send_file,abort
from openpyxl import load_workbook
from auth import register_auth,ensure_user_schema,create_user,add_user_block,validate_password,can,roles_of,seed_users_from_env,ADMIN_ROLES
from clients import register_client_routes,ensure_client_schema,resolve_client,serial_matches,serial_key,client_label
import repairs as R  # customer repair tickets: stages, queues, work log (repairs.py)
import choices  # the location and manufacturer pick lists (choices.py)
import history  # product history on the stock item page, Send to repair (history.py, v1.15)
import review  # v1.24: which stock items need review, and why (review.py)
import theme, shipping  # Light/Dark/OLED themes (theme.py) and the Shipping queue placeholder (shipping.py), v1.16
import loaners, importer  # v1.27: loan records (loaners.py) and Admin → Import data (importer.py)
now_iso=R.now_iso
BASE=Path(__file__).resolve().parent
# The database location can be changed with the CCM_DB_PATH environment variable.
DB=Path(os.environ.get('CCM_DB_PATH') or BASE/'inventory.db')
DB.parent.mkdir(parents=True,exist_ok=True)
def load_secret_key():
 # Use CCM_SECRET if set; otherwise create a random key once and keep it next to the database.
 if os.environ.get('CCM_SECRET'):return os.environ['CCM_SECRET']
 keyfile=DB.parent/'.secret_key'
 if not keyfile.exists():
  keyfile.write_text(secrets.token_hex(32),encoding='utf-8')
  try:os.chmod(keyfile,0o600)
  except OSError:pass
 return keyfile.read_text(encoding='utf-8').strip()
app=Flask(__name__)
app.secret_key=load_secret_key()
app.config.update(
 SESSION_COOKIE_HTTPONLY=True,
 SESSION_COOKIE_SAMESITE='Lax',
 # Secure (HTTPS-only) cookies are on by default; running locally with `python app.py` turns them off.
 SESSION_COOKIE_SECURE=os.environ.get('CCM_SECURE_COOKIES','1')=='1',
 PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
 MAX_CONTENT_LENGTH=100*1024*1024)
# Render and Cloudflare sit in front of the app; trust one proxy hop for the visitor's IP.
from werkzeug.middleware.proxy_fix import ProxyFix
app.wsgi_app=ProxyFix(app.wsgi_app,x_for=1,x_proto=1,x_host=1)
SCHEMA='''CREATE TABLE IF NOT EXISTS units(id INTEGER PRIMARY KEY,source_sheet TEXT,source_row INTEGER,manufacturer TEXT,product_raw TEXT,product_key TEXT,serial TEXT,cost REAL,dom TEXT,notes TEXT,location_raw TEXT,physical_location TEXT,status TEXT,condition TEXT,review TEXT, UNIQUE(source_sheet,source_row)); CREATE TABLE IF NOT EXISTS movements(id INTEGER PRIMARY KEY,unit_id INTEGER,old_location TEXT,new_location TEXT,created_at TEXT DEFAULT CURRENT_TIMESTAMP,note TEXT); CREATE TABLE IF NOT EXISTS repair_orders(id INTEGER PRIMARY KEY,unit_id INTEGER,repair_type TEXT,status TEXT DEFAULT 'Open',notes TEXT,created_at TEXT DEFAULT CURRENT_TIMESTAMP); CREATE TABLE IF NOT EXISTS integration_links(id INTEGER PRIMARY KEY,unit_id INTEGER,system TEXT,external_id TEXT,sync_state TEXT DEFAULT 'not_synced');'''
def conn():
 c=sqlite3.connect(DB,timeout=15);c.row_factory=sqlite3.Row;return c
def norm(s):return re.sub(r'\s+',' ',str(s or '').strip()).upper()
def classify(loc):
 # Used by the spreadsheet import: turns an old "Location" cell into a status and a shelf.
 s=norm(loc)
 if s in ('SOLD','S0LD','CLOSED'):return 'Sold archive',None
 if s in ('PENDING','N'):return 'Pending review',None
 known=choices.location(loc)
 if known:return choices.location_status(known),known
 if re.match(r'^[A-Z]\d+(\s*/\s*[A-Z]\d+)?$',s):return 'Active',s.replace(' ','')
 return 'Needs review',None

def import_file(path):
 w=load_workbook(path,read_only=True,data_only=True);s=w['Location'];c=conn();c.executescript(SCHEMA);added=0
 for rownum,row in enumerate(s.iter_rows(min_row=3,values_only=True),start=3):
  loc,prod,serial,cost,dom,notes=(list(row)+[None]*6)[:6]
  if not prod or not str(prod).strip():continue
  status,physical=classify(loc);product=norm(prod);serial=str(serial).strip() if serial is not None else ''
  issues=[]
  if not serial:issues.append('Missing serial')
  if status=='Needs review':issues.append('Unrecognized location/status')
  if status=='Pending review':issues.append('Pending status')
  if cost is None or str(cost).strip()=='':issues.append('Missing cost')
  try:amount=float(cost) if cost is not None and str(cost).strip() else None
  except (TypeError,ValueError):amount=None;issues.append('Invalid cost')
  if amount==0:issues.append('Zero cost (verify)')
  if 'NEW' in product:condition='New (inferred)'
  elif 'REFURB' in product:condition='Refurbished (inferred)'
  else:condition='Unspecified'
  c.execute('INSERT OR IGNORE INTO units(source_sheet,source_row,manufacturer,product_raw,product_key,serial,cost,dom,notes,location_raw,physical_location,status,condition,review) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)',('Location',rownum,None,str(prod).strip(),product,serial,amount,str(dom or ''),str(notes or ''),str(loc or ''),physical,status,condition,'; '.join(issues)))
  added+=c.execute('SELECT changes()').fetchone()[0]
 # Flag duplicates for review, not merge
 duplicates=c.execute("SELECT UPPER(TRIM(serial)) serial,COUNT(*) n FROM units WHERE TRIM(serial)<>'' GROUP BY UPPER(TRIM(serial)) HAVING COUNT(*)>1").fetchall()
 for d in duplicates:
  c.execute("UPDATE units SET review=TRIM(COALESCE(review,'')||'; Duplicate serial (verify)', '; ') WHERE UPPER(TRIM(serial))=?",(d['serial'],))
 c.commit();c.close();return added,len(duplicates)
# New inventory entry: a single shared, never-reset sequence across CC, RP and CR.
ENTRY_SCHEMA="""CREATE TABLE IF NOT EXISTS inventory_id_sequence (
 seq INTEGER PRIMARY KEY AUTOINCREMENT, prefix TEXT NOT NULL,
 generated_id TEXT UNIQUE, created_at TEXT NOT NULL);
 CREATE TABLE IF NOT EXISTS core_items (
 id INTEGER PRIMARY KEY, inventory_code TEXT NOT NULL UNIQUE,
 manufacturer TEXT, product_raw TEXT NOT NULL, serial TEXT, location TEXT,
 supplier TEXT, original_cost REAL NOT NULL DEFAULT 0,
 stage TEXT NOT NULL DEFAULT 'Needs Repair', notes TEXT,
 qc_result TEXT, qc_technician TEXT, qc_date TEXT, qc_notes TEXT,
 converted_unit_id INTEGER, created_at TEXT NOT NULL);
 CREATE TABLE IF NOT EXISTS core_transactions (
 id INTEGER PRIMARY KEY, core_id INTEGER NOT NULL,
 performed_at TEXT NOT NULL, technician TEXT, description TEXT NOT NULL,
 labor_method TEXT NOT NULL DEFAULT 'manual', labor_hours REAL NOT NULL DEFAULT 0,
 labor_rate REAL NOT NULL DEFAULT 0, labor_cost REAL NOT NULL DEFAULT 0,
 parts_cost REAL NOT NULL DEFAULT 0, other_cost REAL NOT NULL DEFAULT 0);
 CREATE TABLE IF NOT EXISTS receiving_batches (
 id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, item_count INTEGER NOT NULL);
"""

def ensure_entry_schema(c):
 c.executescript(ENTRY_SCHEMA)
 cols={x['name'] for x in c.execute('PRAGMA table_info(units)')}
 for name,typ in [('inventory_code','TEXT'),('supplier','TEXT'),('received_date','TEXT'),('entry_batch_id','INTEGER')]:
  if name not in cols:c.execute('ALTER TABLE units ADD COLUMN '+name+' '+typ)
 cols={x['name'] for x in c.execute('PRAGMA table_info(customer_repairs)')}
 if 'inventory_code' not in cols:c.execute('ALTER TABLE customer_repairs ADD COLUMN inventory_code TEXT')
 # Existing RMA records are retained; IDs are assigned only to new entries.
 c.execute('CREATE UNIQUE INDEX IF NOT EXISTS idx_unit_inventory_code ON units(inventory_code)')
 c.execute('CREATE UNIQUE INDEX IF NOT EXISTS idx_repair_inventory_code ON customer_repairs(inventory_code)')

def new_inventory_code(c,prefix,received_date=None):
 if prefix not in ('CC','RP','CR'):raise ValueError('Unknown inventory prefix')
 today=date.today().strftime('%m%d%y') # Entry date, not historical received date
 now=now_iso()
 cur=c.execute('INSERT INTO inventory_id_sequence(prefix,created_at) VALUES (?,?)',(prefix,now))
 seq=cur.lastrowid
 code=f'{prefix}-{today}-{seq:03d}'
 c.execute('UPDATE inventory_id_sequence SET generated_id=? WHERE seq=?',(code,seq))
 return code

def amount(value,label,required=False):
 raw=str(value or '').strip()
 if not raw:return 0.0 if not required else None
 try:
  n=float(raw)
  if not (0<=n<1e12):raise ValueError()
  return round(n,2)
 except ValueError:raise ValueError(label+' must be a nonnegative number')

def entry_row(f):
 return {k:str(f.get(k,'') or '').strip() for k in ('type','manufacturer','product','serial','location','cost','condition','notes','customer','rma','technician','received_date')}

@app.route('/inventory/new',methods=['GET','POST'])
def inventory_new():
 if request.method=='GET':
  # v1.35: ?arrival=<id> fills the form from an expected arrival (inbound.py)
  aid=request.args.get('arrival',type=int)
  if aid:
   c=conn();a,rows=inbound.prefill_rows(c,aid);c.close()
   if a is None:flash('That expected arrival is already received or cancelled.');return redirect('/shipping?tab=inbound')
   if not rows:flash('Nothing left to receive on '+a['code']+'.');return redirect(f'/shipping/arrivals/{aid}')
   return render_template_string(ENTRY_TEMPLATE,today=date.today().isoformat(),rows_back=rows,arrival=a)
  return render_template_string(ENTRY_TEMPLATE,today=date.today().isoformat())
 # Multiple-row entry is atomic: invalid rows do not result in partial receiving.
 # v1.14: a problem sends the whole form back with everything typed (and the row to fix outlined), not an error page.
 f=request.form;fields=('type','manufacturer','product','serial','location','cost','condition','notes','customer','rma','technician','received_date')
 length=max((len(f.getlist(k+'[]')) for k in fields),default=0)
 pids=f.getlist('product_id[]');alines=f.getlist('arrival_line[]');posted=[]
 for i in range(length):
  row={k:(f.getlist(k+'[]')[i].strip() if i<len(f.getlist(k+'[]')) else '') for k in fields}
  if not any(row.values()):continue
  row['product_id']=pids[i].strip() if i<len(pids) else ''
  row['arrival_line']=alines[i].strip() if i<len(alines) else ''   # v1.35: the expected-arrival line this row receives
  posted.append(row)
 c=conn();ensure_entry_schema(c)
 aid=f.get('arrival_id',type=int);arrival=c.execute('SELECT * FROM arrivals WHERE id=?',(aid,)).fetchone() if aid else None
 def back(n,message):
  c.close()
  return render_template_string(ENTRY_TEMPLATE,today=date.today().isoformat(),rows_back=[dict(r) for r in posted],error_row=n,
   error=(f'Item {n}: ' if n else '')+message,arrival=arrival),400
 rows=[];match=product_matcher(c)
 for n,row in enumerate(posted,1):
  row=dict(row)
  if not row['type'] or row['type'] not in ('CC','CR','RP'):return back(n,'select CC, CR or RP.')
  if not row['product']:return back(n,'model / product is required.')
  if row['type']=='RP' and not row['customer']:return back(n,'a customer is required for RP items (the RMA number is created automatically if left blank).')
  row['client']=None
  if row['type']=='RP':
   row['client']=resolve_client(c,row['customer'])
   if row['client'] is None:return back(n,f'no customer called "{row["customer"]}". Pick one from the list or add it under Customers first.')
  row['manufacturer'],problem=choices.check_manufacturer(row['manufacturer'])
  if problem:return back(n,problem)
  if row['location']:
   loc=choices.location(row['location'])
   if not loc:return back(n,f'"{row["location"]}" is not one of the locations. Pick one from the list.')
   if row['type']!='CC' and loc not in choices.PLACES:return back(n,'Loan and Rental are only for stock (CC) items.')
   row['location']=loc
  try:
   if row['received_date']:date.fromisoformat(row['received_date'])
   row['cost_value']=amount(row['cost'],'Purchase cost')
  except ValueError as e:return back(n,str(e)+'.')
  # Catalog product: the one picked from the drop-down (if it fits the manufacturer), else matched by name.
  row['pid']=None
  if row['product_id'].isdigit():
   p=c.execute('SELECT id,manufacturer FROM products WHERE id=? AND active=1',(int(row['product_id']),)).fetchone()
   p_mfr=p and (choices.manufacturer(p['manufacturer']) or p['manufacturer'])
   if p and (not row['manufacturer'] or row['manufacturer']==p_mfr):
    row['pid']=p['id']
    if not row['manufacturer'] and choices.manufacturer(p['manufacturer']):row['manufacturer']=p_mfr
  if row['pid'] is None:row['pid']=match(row['manufacturer'],row['product'])
  rows.append(row)
 if not rows:return back(None,'Enter at least one item.')
 # Serial numbers are not unique keys (different manufacturers can repeat them), so matches only raise an alert.
 alerts=[];seen={}
 for i,row in enumerate(rows,1):
  k=serial_key(row['serial'])
  if not k:continue
  for m in serial_matches(c,row['serial']):alerts.append(f"S/N {row['serial']} (row {i}) also on {m['code']} — {m['manufacturer']} {m['product']} [{m['status']}]")
  if k in seen:alerts.append(f"S/N {row['serial']} entered on rows {seen[k]} and {i}")
  seen.setdefault(k,i)
 try:
  c.execute('BEGIN IMMEDIATE')
  batch=c.execute('INSERT INTO receiving_batches(created_at,item_count,created_by) VALUES (?,?,?)',(now_iso(),len(rows),g.user['username'])).lastrowid
  codes=[]
  for row in rows:
   typ=row['type'];code=new_inventory_code(c,typ);codes.append(code)
   received=row['received_date'] or date.today().isoformat()
   if typ=='CC':
    # A model that isn't in the Product Database goes to Needs review (Loan/Rental keep their status but
    # get the same flag). link_units() clears it once the product is added to the catalog.
    status=choices.location_status(row['location']);review=''
    if not row['pid']:
     review=NOT_IN_CATALOG
     if status=='Active':status='Needs review'
    c.execute("""INSERT INTO units(manufacturer,product_raw,product_key,serial,cost,dom,notes,location_raw,physical_location,status,condition,review,inventory_code,supplier,received_date,entry_batch_id,product_id,received_by)
     VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
     (row['manufacturer'],row['product'],norm(row['product']),row['serial'],row['cost_value'],'',row['notes'],row['location'],row['location'],status,row['condition'] or 'Unspecified',review,code,None,received,batch,row['pid'],g.user['username']))
   elif typ=='CR':
    c.execute("""INSERT INTO core_items(inventory_code,manufacturer,product_raw,serial,location,supplier,original_cost,notes,created_at,received_by)
     VALUES (?,?,?,?,?,?,?,?,?,?)""",(code,row['manufacturer'],row['product'],row['serial'],row['location'],None,row['cost_value'],row['notes'],now_iso(),g.user['username']))
   else:
    # Customer repair ticket (see repairs.py); a blank RMA gets the next RMA-##### number.
    R.create_ticket(c,client=row['client'],rma=row['rma'],received=received,code=code,
     fields={'manufacturer':row['manufacturer'],'model':row['product'],'serial':row['serial'],'location':row['location'],'notes':row['notes']},
     assigned_to=row['technician'],note='Received through New Inventory')
  link_units(c)      # tie new stock items to their catalog product (see product_database.py)
  # v1.38: a stock item received for a product that has open stock requests ticks off the oldest one (the requester is emailed)
  auto_closed=[]
  for u in c.execute("SELECT id,inventory_code,product_id FROM units WHERE inventory_code IN (%s) AND product_id IS NOT NULL"%','.join('?'*len(codes)),codes).fetchall() if codes else []:
   sr=c.execute("SELECT sr.id,p.display_name FROM stock_requests sr JOIN products p ON p.id=sr.product_id WHERE sr.product_id=? AND sr.status='Open' ORDER BY sr.id LIMIT 1",(u['product_id'],)).fetchone()
   if sr:
    c.execute("UPDATE stock_requests SET status='Closed',closed_by=?,closed_at=? WHERE id=?",(g.user['username'],now_iso(),sr['id']))
    auto_closed.append((sr['id'],sr['display_name'],u['inventory_code']))
  if arrival is not None and arrival['status'] in inbound.OPEN:   # v1.35: tick the units off the expected arrival
   done=inbound.mark_received(c,arrival['id'],[(int(r['arrival_line']),code) for r,code in zip(rows,codes) if r.get('arrival_line','').isdigit()])
   if done:flash(f"{arrival['code']}: {done.lower()}")
  c.commit()
 except (sqlite3.Error,ValueError) as e:
  c.rollback()
  if 'rma' in str(e).lower():return back(None,'An RMA number on this form is already used on another ticket.')
  return back(None,'Receiving not saved: '+str(e))
 c.close();flash('Saved '+str(len(codes))+' items: '+', '.join(codes))
 for rid_,name,code_ in auto_closed:  # v1.38
  flash(f'Stock request for {name} ticked off: {code_} was received.')
  mail.stock_request_closed(conn,rid_,request.host_url,g.user['username'])
 for a in alerts:flash('⚠ Serial number alert: '+a)
 return redirect(url_for('inventory_new'))

TEMPLATE=add_user_block((BASE/'dashboard.html').read_text(encoding='utf-8'))
ENTRY_TEMPLATE=add_user_block((BASE/'inventory_entry.html').read_text(encoding='utf-8'))
# Sold, Loaners and Rental lists are hidden from roles without 'restricted_stock' (the repair team).
# They can still open a single record (for example from a serial number alert).
HIDDEN_STATUSES=('Sold archive','On loan','Rental')
app.jinja_env.globals['hidden_statuses']=HIDDEN_STATUSES
UNIT_SORT={'code':"COALESCE(inventory_code,'')",'product':'product_raw COLLATE NOCASE','serial':'serial COLLATE NOCASE',
 'location':"COALESCE(physical_location,location_raw) COLLATE NOCASE",'status':'status','cost':'cost','row':'source_row','id':'id'}
@app.route('/inventory')
def index():
 view=request.args.get('view','Active');q=request.args.get('q','').strip();page=max(1,request.args.get('page',1,type=int) or 1)
 open_all=can('restricted_stock')
 if not open_all and view in HIDDEN_STATUSES:
  flash('That list is not available for your role. You can still open a single record from search or a link.');return redirect('/inventory')
 c=conn();where=[];params=[]
 if view=='Active':where.append("status IN ('Active','Rental')" if open_all else "status='Active'")
 elif view=='Needs review':where.append(review.NEEDS_REVIEW_SQL)  # v1.24: status, or any problem the review rules found
 elif view!='All':where.append('status=?');params.append(view)
 if view!='Voided':where.append("status<>'Voided'")  # v1.32: voided items only on Admin → Voided records
 if not open_all:where.append("status NOT IN ('Sold archive','On loan','Rental')")
 if q:where.append('(product_raw LIKE ? OR serial LIKE ? OR notes LIKE ? OR location_raw LIKE ? OR inventory_code LIKE ?)');params.extend(['%'+q+'%']*5)
 clause=' WHERE '+' AND '.join(where) if where else ''
 sort=dict(UNIT_SORT)
 if not can('view_cost'):sort.pop('cost')
 order=formatting.order_by(sort,'id')
 stats=c.execute('SELECT COUNT(*) n,COUNT(cost) priced,COALESCE(SUM(cost),0) val FROM units'+clause,params).fetchone()
 overview={r['status']:r['n'] for r in c.execute('SELECT status, COUNT(*) n FROM units GROUP BY status') if open_all or r['status'] not in HIDDEN_STATUSES}
 overview.pop('Voided',None);all_count=sum(overview.values())
 overview['Needs review']=c.execute('SELECT COUNT(*) FROM units WHERE '+review.NEEDS_REVIEW_SQL+('' if open_all else " AND status NOT IN ('Sold archive','On loan','Rental')")).fetchone()[0]
 rows=c.execute('SELECT * FROM units'+clause+' ORDER BY '+order+', id LIMIT 300 OFFSET ?',params+[(page-1)*300]).fetchall()
 marks=sales.marks_map(c);c.close()  # v1.36: Reserved / Not for sale pills
 return render_template_string(TEMPLATE,view=view,q=q,page=page,total=stats['n'],priced=stats['priced'],value=stats['val'],units=rows,unit=None,overview=overview,all_count=all_count,marks=marks,
  sort=request.args.get('sort',''),sdir=request.args.get('dir',''))
@app.route('/unit/<int:uid>')
def unit(uid):
 c=conn();u=c.execute('SELECT * FROM units WHERE id=?',(uid,)).fetchone()
 if not u:c.close();return 'Not found',404
 # v1.15: one Product history (newest first) instead of separate location/repair lists; the core this item came
 # from and its own repair tickets aren't flagged as "same serial" (see history.py).
 rel=history.related(c,u);events=history.timeline(c,u,rel)
 product=c.execute('SELECT id,display_name FROM products WHERE id=?',(u['product_id'],)).fetchone() if u['product_id'] else None
 adjustments=costs.adjustments_for(c,f'/unit/{uid}') if can('view_cost') else []
 loans=loaners.loans_for_unit(c,uid) if can('restricted_stock') else []  # v1.27
 reps=loaners.staff_reps(c) if can('loaner_manage') else []
 c.close()
 return render_template_string(TEMPLATE,view=u['status'],unit=u,overview={},all_count=0,events=events,now_line=history.now_line(u,rel),rel=rel,
  same_serial=rel['others'],adjustments=adjustments,product=product,loans=loans,reps=reps,today=date.today().isoformat())
@app.post('/transfer/<int:uid>')
def transfer(uid):
 # The new location must come from the list (choices.py). Loan and Rental also change the status;
 # any other location makes the item Active again.
 new=choices.location(request.form.get('location'))
 if not new:flash('Pick a location from the list.');return redirect(url_for('unit',uid=uid))
 status=choices.location_status(new)
 c=conn();u=c.execute('SELECT physical_location,status FROM units WHERE id=?',(uid,)).fetchone()
 if not u or u['status']=='Sold archive':c.close();return 'Sold records cannot be transferred',400
 if (u['status'] in HIDDEN_STATUSES or status in HIDDEN_STATUSES) and not can('restricted_stock'):c.close();flash('Loaner and rental items are moved by Shipping or Sales.');return redirect(url_for('unit',uid=uid))
 c.execute('INSERT INTO movements(unit_id,old_location,new_location,note,actor) VALUES (?,?,?,?,?)',(uid,u['physical_location'],new,request.form.get('note','').strip(),g.user['username']));c.execute('UPDATE units SET physical_location=?,status=? WHERE id=?',(new,status,uid));c.commit();c.close()
 flash('Transfer recorded'+(f' · status now {status}' if status!=u['status'] else ''));return redirect(url_for('unit',uid=uid))
@app.post('/unit/<int:uid>/send-to-repair')
def send_to_repair(uid):
 # v1.15 (replaces the old "repair record" box): opens a core ticket linked to this stock item and moves it to
 # the Repair location. Admin, Sales and Shipping (permission send_to_repair); technicians work what's sent in.
 c=conn();u=c.execute('SELECT * FROM units WHERE id=?',(uid,)).fetchone()
 if not u:c.close();return 'Not found',404
 if u['status']=='Sold archive':c.close();flash('Sold items cannot be sent to repair.');return redirect(url_for('unit',uid=uid))
 if history.related(c,u)['open_core']:c.close();flash('This item already has an open repair ticket.');return redirect(url_for('unit',uid=uid))
 reason=request.form.get('reason','').strip()
 if not reason:c.close();flash("Say what's wrong before sending it to repair.");return redirect(url_for('unit',uid=uid))
 try:
  c.execute('BEGIN IMMEDIATE');cid,code=history.send_to_repair(c,u,reason[:500],g.user['username'],new_inventory_code);c.commit()
 except sqlite3.Error as e:
  c.rollback();c.close();flash('Not sent to repair: '+str(e));return redirect(url_for('unit',uid=uid))
 c.close();flash(f'Sent to repair as {code}. It is in the Core Repairs queue; the item is now at the Repair location.')
 return redirect(url_for('unit',uid=uid))
@app.get('/admin/backup')
def backup_download():
 # Admins can download a consistent copy of the whole database.
 if not can('backup'):abort(403)
 import tempfile
 tmp=Path(tempfile.mkdtemp())/('ccmedical-backup-'+datetime.now().strftime('%Y%m%d-%H%M')+'.db')
 src=conn();dst=sqlite3.connect(tmp);src.backup(dst);dst.close();src.close()
 return send_file(tmp,as_attachment=True,download_name=tmp.name)

# v1.18: the safety copy is on by default; skipping it needs a second confirmation that unlocks after 5 seconds (in the
# browser), and the server refuses a restore without the safety copy unless that step was confirmed. v1.28: the page itself
# is the Import data start page (imports.html, "Database file"); /admin/restore only takes the upload.
@app.route('/admin/restore',methods=['GET','POST'])
def restore_upload():
 # Admin-only: replace the live database with an uploaded SQLite file.
 from auth import simple_page
 if not can('restore'):abort(403)
 if request.method=='GET':return redirect('/admin/import?source=db')  # v1.28: restore lives on Import data
 f=request.files.get('file')
 if not f or request.form.get('confirm')!='yes':flash('Choose a file and tick the confirmation box.');return redirect('/admin/import?source=db')
 want_safety=request.form.get('safety')=='yes'
 if not want_safety and request.form.get('skip_confirm')!='yes':
  flash('Confirm skipping the safety snapshot (or tick "Take a safety snapshot first" again).');return redirect('/admin/import?source=db')
 import tempfile
 work=Path(tempfile.mkdtemp());up=work/'upload.db';f.save(up)
 try:
  if up.read_bytes()[:16]!=b'SQLite format 3\x00':raise ValueError('That file is not a SQLite database.')
  t=sqlite3.connect(up)
  try:
   if t.execute('PRAGMA integrity_check').fetchone()[0]!='ok':raise ValueError('That database file is damaged.')
   tables={r[0] for r in t.execute("SELECT name FROM sqlite_master WHERE type='table'")}
   if 'units' not in tables:raise ValueError('That file is not a CC Medical inventory database.')
  finally:t.close()
 except (ValueError,sqlite3.DatabaseError) as e:
  flash(str(e) if isinstance(e,ValueError) else 'That file could not be read as a database.');return redirect('/admin/import?source=db')
 # Keep a safety copy of the current data, then copy the upload into the live database.
 safety=work/('before-restore-'+datetime.now().strftime('%Y%m%d-%H%M')+'.db')
 live=conn();s_db=sqlite3.connect(safety);live.backup(s_db);s_db.close()
 current_users=[dict(r) for r in live.execute('SELECT * FROM users')]
 src=sqlite3.connect(up);src.backup(live);src.close();live.close()
 # If the uploaded file has no accounts, copy the current ones back BEFORE anything else creates users,
 # so everyone keeps the same logins (and the same account IDs). Admins (not SuperAdmins) may restore data since
 # Nov 25, 2026, but never accounts: the file's accounts are dropped and the current ones kept, so a restore can't
 # be used to give anyone more access.
 c=conn();ensure_user_schema(c)
 file_has_users=c.execute('SELECT COUNT(*) FROM users').fetchone()[0]>0
 if file_has_users and 'SuperAdmin' not in roles_of(g.user):
  c.execute('DELETE FROM users');file_has_users=False
 if not file_has_users:
  have={r[1] for r in c.execute('PRAGMA table_info(users)')}
  for u in current_users:
   cols=[k for k in u.keys() if k in have];c.execute('INSERT INTO users('+','.join(cols)+') VALUES ('+','.join('?'*len(cols))+')',[u[k] for k in cols])
 c.commit();c.close()
 init_db()
 name=Path(f.filename or 'the file').name
 c=conn()
 try:
  counts=[c.execute(q).fetchone()[0] for q in ('SELECT COUNT(*) FROM units','SELECT COUNT(*) FROM customer_repairs','SELECT COUNT(*) FROM core_items')]
  importer.log_restore(c,name,counts,want_safety,g.user['username']);c.commit()  # v1.28: listed on Import data
 finally:c.close()
 # The restored file brought its own accounts (IDs may differ), so sign in again.
 if file_has_users:session.clear()
 if want_safety:return send_file(safety,as_attachment=True,download_name=safety.name)
 flash(f'Restored {name}: {counts[0]} stock items, {counts[1]} repair tickets, {counts[2]} cores. No safety copy was downloaded.')
 return redirect('/')

from product_database import register_product_routes, ensure_product_schema, link_units, product_matcher, NOT_IN_CATALOG
register_auth(app,conn)
register_product_routes(app,conn,BASE)
register_client_routes(app,conn)
R.register_repair_routes(app,conn,BASE,new_inventory_code)
import search, salesforce  # search box and results (search.py); Salesforce ID matching (salesforce.py)
import cores, formatting  # core repairs and ticket updates (cores.py); Pacific dates and note formatting (formatting.py)
import home, costs  # home page, favorites and recent pages (home.py); cost adjustments with a reason (costs.py)
formatting.register_formatting(app)
@app.context_processor
def sidebar_helpers():
 # Counts for the shared sidebar (sidebar.html): stock per status, open repair tickets, open cores.
 def sidebar_counts():
  c=conn()
  try:
   n={r[0]:r[1] for r in c.execute('SELECT status,COUNT(*) FROM units GROUP BY status')}
   n['Needs review']=c.execute('SELECT COUNT(*) FROM units WHERE '+review.NEEDS_REVIEW_SQL).fetchone()[0]  # v1.24
   n['repairs']=c.execute("SELECT COUNT(*) FROM customer_repairs WHERE stage<>'Closed'").fetchone()[0]
   n['cores']=c.execute("SELECT COUNT(*) FROM core_items WHERE stage NOT IN ('Converted to Stock','Returned to Stock','Archived','Voided')").fetchone()[0]
   n['ship']=c.execute("SELECT COUNT(*) FROM customer_repairs WHERE stage='Ready to Ship'").fetchone()[0]
   n['to_ship']=sales.to_ship_count(c)  # v1.36: stock sold, waiting to ship
   n['ship']+=n['to_ship']+loaners.to_ship_count(c)  # v1.38: loaners waiting to ship too
   n['loans']=c.execute("SELECT COUNT(*) FROM loaners WHERE status='Open'").fetchone()[0]  # v1.27: open loan records
   n.update(owed.counts(c))  # v1.31: open owed cores (and how many past due), open vendor records
   return n
  finally:c.close()
 return {'sidebar_counts':sidebar_counts}
choices.register_choices(app)
theme.register_theme(app,conn)
shipping.register_shipping_routes(app,conn)
review.register_review(app,conn)
import errors  # v1.24: friendly error pages, /error and the Admin error log (errors.py)
errors.register_error_handlers(app,conn)
@app.get('/assets/<name>')
def asset(name):
 # The rich text editor (Trix, MIT licence) is served from this app so pages don't depend on another site.
 # v1.21: the company logo (sidebar) and its "C" mark (collapsed sidebar, phones)
 files={'trix.js':'application/javascript','trix.css':'text/css','ccmed-logo.svg':'image/svg+xml','ccmed-mark.svg':'image/svg+xml'}
 if name not in files:abort(404)
 return send_file(BASE/name,mimetype=files[name],max_age=86400)
cores.register_core_routes(app,conn,BASE,new_inventory_code,norm)
search.register_search_routes(app,conn)
salesforce.register_salesforce_routes(app,conn)
home.register_home_routes(app,conn,BASE)
import reports  # eval reports on customer repair tickets (reports.py, v1.23)
reports.register_report_routes(app,conn,BASE)
costs.register_cost_routes(app,conn)
loaners.register_loaner_routes(app,conn,BASE)  # v1.27
loaners.register_ticket_loaners(app,conn)  # v1.38: Loaner box on repair tickets, loaners through Shipping → Outbound
importer.register_import_routes(app,conn,BASE,DB,new_inventory_code)  # v1.27
import mail  # v1.29: email through Microsoft 365 (mail.py), Admin → Email
mail.register_mail_routes(app,conn)
import owed  # v1.31: owed cores, cores owed to vendors, returns to vendors (owed.py)
owed.register_owed_routes(app,conn,BASE,new_inventory_code)
import fixes  # v1.32: edit stock items, void / un-void, permanent delete (fixes.py)
fixes.register_fix_routes(app,conn,BASE)
import inbound  # v1.35: expected arrivals, Shipping → Inbound (inbound.py)
inbound.register_inbound_routes(app,conn,BASE)
import sales  # v1.36: sales, Reserved / Not for sale, returns, stock orders in Shipping → Outbound (sales.py)
sales.register_sales_routes(app,conn,BASE)
import signin  # v1.33: password reset (email or Admin with a typed phrase), two-step sign-in for Admins (signin.py)
signin.register_signin_routes(app,conn)
import prefs  # v1.34: per-person stage boxes and columns on the repair lists (prefs.py)
prefs.register_prefs(app,conn,BASE)

def init_db():
 c=conn()
 c.executescript(SCHEMA);R.ensure_repair_schema(c);ensure_entry_schema(c);cores.ensure_core_schema(c);ensure_user_schema(c);ensure_client_schema(c);home.ensure_home_schema(c);costs.ensure_cost_schema(c);ensure_product_schema(c);history.ensure_history_schema(c);theme.ensure_theme_schema(c);reports.ensure_report_schema(c);review.ensure_review_schema(c);errors.ensure_error_schema(c)
 loaners.ensure_loaner_schema(c);importer.ensure_import_schema(c)  # v1.27
 mail.ensure_mail_schema(c)  # v1.29
 owed.ensure_owed_schema(c)  # v1.31
 fixes.ensure_fix_schema(c)  # v1.32
 signin.ensure_signin_schema(c)  # v1.33
 prefs.ensure_prefs_schema(c)  # v1.34
 inbound.ensure_inbound_schema(c)  # v1.35
 sales.ensure_sales_schema(c)  # v1.36
 c.execute("UPDATE units SET status='Rental' WHERE UPPER(TRIM(location_raw))='RENTAL' AND status='On loan'")
 # On a host without a console, the first admin can come from environment variables.
 # This only runs while there are no users at all.
 u,pw=os.environ.get('CCM_INITIAL_ADMIN_USER'),os.environ.get('CCM_INITIAL_ADMIN_PASSWORD')
 if u and pw and c.execute('SELECT COUNT(*) FROM users').fetchone()[0]==0:
  try:create_user(c,u,pw,is_admin=True);print('Created initial admin user',u)
  except ValueError as e:print('Initial admin not created:',e)
 seed_users_from_env(c)
 review.refresh(c)  # v1.24: re-check every stock item (also after a restore)
 c.commit();c.close()
init_db()

def cli_create_admin(username):
 import getpass
 pw=getpass.getpass('Password for '+username+' (at least 10 characters): ')
 if pw!=getpass.getpass('Repeat password: '):print('Passwords do not match.');return 1
 c=conn()
 try:create_user(c,username,pw,is_admin=True);c.commit();print('Admin user created:',username)
 except ValueError as e:print(e);return 1
 finally:c.close()
 return 0

if __name__=='__main__':
 cmd=sys.argv[1] if len(sys.argv)>1 else ''
 if cmd=='import':
  print('Imported records, duplicate serial groups:',import_file(sys.argv[2]));sys.exit()
 if cmd=='create-admin':
  if len(sys.argv)<3:print('Usage: python app.py create-admin USERNAME');sys.exit(1)
  sys.exit(cli_create_admin(sys.argv[2]))
 c=conn();n=c.execute('SELECT COUNT(*) FROM users').fetchone()[0];c.close()
 if n==0:print('No users yet. Create one first:  python app.py create-admin yourname');sys.exit(1)
 # Local use over plain http, so turn off HTTPS-only cookies.
 app.config['SESSION_COOKIE_SECURE']=False
 app.run(host='127.0.0.1',port=5000,debug=False)
