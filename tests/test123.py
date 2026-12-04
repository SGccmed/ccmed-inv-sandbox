"""v1.23 tests: eval report tab (auto-filled facts, recommendation / reported problem / findings, customer and
testing photo groups, print page with logo watermark and page footer, always light), short eval summary,
Draft / Final / Sent with locking, quote on the print for Sales/Admin, attention + previous-repairs lines,
"Reports to write" tile and queue.
Usage: python test123.py <app dir> <db>"""
import base64, io, os, re, sys
appdir, dbfile = sys.argv[1:3]
os.environ.update(CCM_DB_PATH=dbfile, CCM_SECRET='x' * 32, CCM_SECURE_COOKIES='0', CCM_USERS_FILE=os.devnull)
sys.path.insert(0, appdir); os.chdir(appdir)
import app as A, auth
import testkit as TK  # random test accounts and password for this run (testkit.py)
TK.install(A, auth)
c = TK.conn()
for u, r in [('sgascoine', 'SuperAdmin'), ('sales', 'Sales'), ('shipping', 'Shipping'), ('repair', 'Technician')]:
    try: auth.create_user(c, u, TK.PASSWORD, u.title(), roles=r)
    except ValueError: pass
c.commit(); c.close()
TK.remap()
H = {'Origin': 'http://localhost'}
fails = []
def check(cond, msg):
    if not cond: fails.append(msg); print('FAIL', msg)
def login(u):
    cl = A.app.test_client(); cl.post('/login', data={'username': u, 'password': TK.PASSWORD}, headers=H); return cl
def flashes(cl):
    with cl.session_transaction() as s: return [m for _, m in s.pop('_flashes', [])]
sa, sales, ship, tech = (login(u) for u in ('sgascoine', 'sales', 'shipping', 'repair'))
db = TK.conn()
page = lambda cl, p: cl.get(p).get_data(as_text=True)
PNG = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==')
JPG = b'\xff\xd8\xff\xe0' + b'0' * 200
mp = lambda cl, p, data: cl.post(p, data=data, headers=H, content_type='multipart/form-data')

# ---- Eval summary is a short plain box; old rich findings aren't rewritten by Save details ----
rid = db.execute("SELECT id FROM customer_repairs WHERE stage='Eval Complete' AND serial<>'' LIMIT 1").fetchone()[0]
db.execute("UPDATE customer_repairs SET eval_findings='<div>Two <strong>dead</strong> elements</div>', quoted_price=1850, estimate_number='EST-T123' WHERE id=?", (rid,)); db.commit()
t = db.execute('SELECT * FROM customer_repairs WHERE id=?', (rid,)).fetchone()
html = page(tech, f'/repairs/{rid}')
box = re.search(r'<textarea name="eval_findings"[^>]*>(.*?)</textarea>', html, re.S)
check(box and 'data-rich' not in box.group(0) and box.group(1).strip() == 'Two dead elements', 'plain summary box')
tech.post(f'/repairs/{rid}/update', data={'eval_findings': 'Two dead elements'}, headers=H)
check(db.execute('SELECT eval_findings FROM customer_repairs WHERE id=?', (rid,)).fetchone()[0].startswith('<div>'), 'unchanged text keeps the old value')
tech.post(f'/repairs/{rid}/update', data={'eval_findings': 'Two dead elements; lens worn'}, headers=H)
check(db.execute('SELECT eval_findings FROM customer_repairs WHERE id=?', (rid,)).fetchone()[0] == 'Two dead elements; lens worn', 'summary saved as plain text')
check('Eval report →' in html and 'Eval report<span>not started</span>' in html, 'link and tab on the ticket')

# ---- Report tab: facts, order, started from the ticket ----
html = page(tech, f'/repairs/{rid}/report')
for v in (t['rma'], t['customer'], t['serial'], t['model']):
    check(v and v in html, f'auto-filled {v}')
check(html.index('name="reported_problem"') < html.index('name="findings"') < html.index('name="recommendation"') < html.index('name="photos_customer"') < html.index('name="photos_testing"'), 'form order (v1.26: same order as the print, photos last)')
check('Two dead elements; lens worn' in html, 'findings start from the summary')
check('Include the quote' not in html, 'tech has no quote option')
check('name="findings"' not in page(ship, f'/repairs/{rid}/report') and 'No eval report yet' in page(ship, f'/repairs/{rid}/report'), 'shipping read-only (v1.25: Sales can write drafts)')
ship.post(f'/repairs/{rid}/report', data={'findings': 'x'}, headers=H)
check(not db.execute('SELECT 1 FROM repair_reports WHERE repair_id=?', (rid,)).fetchone(), 'shipping cannot save')

# ---- Reports to write: tile and queue ----
need = db.execute('SELECT COUNT(*) FROM customer_repairs r WHERE ' + __import__('reports').NEEDS_REPORT_SQL).fetchone()[0]
check(re.search(r'Reports to write</span>\s*<strong>%d</strong>' % need, page(tech, '/')), 'home tile count')
check('Reports to write' not in page(ship, '/'), 'no tile for shipping')
q = page(tech, '/repairs?queue=reports')
check(f'/repairs/{rid}"' in q and 'Reports to write<span>%d</span>' % need in q, 'queue lists it')

# ---- Save with both photo groups ----
data = {'technician': 'repair', 'report_date': '2026-11-20', 'report_type': 'findings', 'findings': '<div>Element test: 2 dead</div>',
        'recommendation': '<div>Replace the array</div>', 'reported_problem': '<div>Image dropout</div>',
        'new_caption_customer': ['Lens crack'], 'photos_customer': [(io.BytesIO(JPG), 'c.jpg')],
        'new_caption_testing': ['Array', 'Image'], 'photos_testing': [(io.BytesIO(PNG), 'a.png'), (io.BytesIO(JPG), 'b.jpg')]}
mp(tech, f'/repairs/{rid}/report', data)
rep = db.execute('SELECT * FROM repair_reports WHERE repair_id=?', (rid,)).fetchone()
photos = db.execute('SELECT * FROM repair_report_photos WHERE report_id=? ORDER BY id', (rep['id'],)).fetchall() if rep else []
check(rep and rep['status'] == 'Draft' and 'Image dropout' in rep['reported_problem'] and len(photos) == 3, 'saved as a draft with 3 photos')
check([(p['kind'], p['caption']) for p in photos] == [('customer', 'Lens crack'), ('testing', 'Array'), ('testing', 'Image')], 'groups and captions')
check('Repair report written, 3 photos added' in db.execute("SELECT text FROM repair_log WHERE repair_id=? ORDER BY id DESC LIMIT 1", (rid,)).fetchone()[0], 'logged')
r = sales.get(f'/repairs/report-photo/{photos[1]["id"]}')
check(r.status_code == 200 and r.mimetype == 'image/png' and r.data == PNG, 'photo served')
check(A.app.test_client().get(f'/repairs/report-photo/{photos[0]["id"]}').status_code in (302, 401), 'photo needs a login')
flashes(tech)
mp(tech, f'/repairs/{rid}/report', {'findings': 'x', 'photos_testing': [(io.BytesIO(b'GIF89a..'), 'x.gif')]})
check(any('not a JPEG, PNG or WebP' in m for m in flashes(tech)), 'non-photo refused')
mp(tech, f'/repairs/{rid}/report', {'findings': 'x', 'photos_testing': [(io.BytesIO(PNG), f'{i}.png') for i in range(3)]})
check(any('up to 4 photos' in m for m in flashes(tech)), 'max 4 per group')
mp(tech, f'/repairs/{rid}/report', {'findings': '<div>Element test: 2 dead</div>', 'recommendation': '<div>Replace the array</div>',
                                     'reported_problem': '<div>Image dropout</div>', 'technician': 'repair',
                                     f'caption_{photos[1]["id"]}': 'Array close-up', 'remove_photo': str(photos[2]['id'])})
check([x[0] for x in db.execute("SELECT caption FROM repair_report_photos WHERE report_id=? AND kind='testing'", (rep['id'],))] == ['Array close-up'], 'caption edited, one removed')

# ---- Print page ----
earlier = db.execute("SELECT id FROM customer_repairs WHERE id<>? LIMIT 1", (rid,)).fetchone()[0]
db.execute("UPDATE customer_repairs SET serial=?, resolution='Repaired', completed_at='2026-03-20T18:00:00+00:00' WHERE id=?", (t['serial'], earlier)); db.commit()
ecode = db.execute('SELECT inventory_code, rma FROM customer_repairs WHERE id=?', (earlier,)).fetchone()
sales.post('/api/theme', json={'theme': 'oled'}, headers=H)
html = page(sales, f'/repairs/{rid}/report/print')
check('data-theme-off' in html and 'data-theme="oled"' not in html, 'print page stays light')
check('class="watermark" src="/assets/ccmed-logo.svg"' in html and 'ccm-side' not in html and '@page' in html, 'logo + watermark, no sidebar')
check('Technician: <b>Repair</b>' in html and '@bottom-left' not in html and 'counter(pages)' not in html, 'technician in the header; no page footer (v1.26)')
check('class="draftmark">DRAFT' in html and 'tag draft' in html, 'draft marked')
check(html.index('Reported problem</div>') < html.index('Findings</div>') < html.index('Service options</div>') < html.index('Lens crack') < html.index('Photos of testing'), 'print order (v1.25: office sheet order, photos on page 2)')
check('<td' not in html.split('class="grid2 facts-sheet"')[1].split('Part information')[0], 'facts without table cells')
check('Previous repairs on this serial' in html and (ecode['inventory_code'] or ecode['rma']) in html, 'previous repairs line')
contact = db.execute('SELECT name FROM client_contacts WHERE client_id=? AND active=1 ORDER BY is_primary DESC, id LIMIT 1', (t['client_id'],)).fetchone()
if contact:
    check(f'<span>Contact</span><b>{contact["name"]}' in html, 'contact line (v1.25: Contact in the customer block)')
check('class="estimate"' not in html, 'no quote by default')
html = page(sales, f'/repairs/{rid}/report/print?quote=1')
check('$1,850.00' in html and 'EST-T123' in html, 'quote included for sales')
check('$1,850' not in page(tech, f'/repairs/{rid}/report/print?quote=1'), 'tech cannot print the quote')

# ---- Draft / Final / Sent ----
tech.post(f'/repairs/{rid}/report/status', data={'action': 'final'}, headers=H)
check(db.execute('SELECT status FROM repair_reports WHERE repair_id=?', (rid,)).fetchone()[0] == 'Draft', 'tech cannot mark final')
sales.post(f'/repairs/{rid}/report/status', data={'action': 'final'}, headers=H)
rep = db.execute('SELECT * FROM repair_reports WHERE repair_id=?', (rid,)).fetchone()
check(rep['status'] == 'Final' and rep['final_by'] == 'sales', 'sales marks final')
check('class="draftmark"' not in page(sales, f'/repairs/{rid}/report/print'), 'no DRAFT once final')
flashes(tech)
mp(tech, f'/repairs/{rid}/report', {'findings': 'changed'})
check('changed' not in db.execute('SELECT findings FROM repair_reports WHERE repair_id=?', (rid,)).fetchone()[0] and any('locked' in m for m in flashes(tech)), 'final is locked for techs')
check('id="report-form"' not in page(tech, f'/repairs/{rid}/report'), 'no form for techs when final')
sales.post(f'/repairs/{rid}/report/status', data={'action': 'sent'}, headers=H)
rep = db.execute('SELECT * FROM repair_reports WHERE repair_id=?', (rid,)).fetchone()
check(rep['status'] == 'Sent' and rep['sent_by'] == 'sales' and rep['sent_at'], 'sent recorded')
logs = [x[0] for x in db.execute("SELECT text FROM repair_log WHERE repair_id=? AND kind='edit' ORDER BY id", (rid,))]
check('Eval report marked final' in logs and 'Eval report sent to the customer' in logs, 'steps logged')
check('Eval report<span>sent · 2 photos</span>' in page(sales, f'/repairs/{rid}'), 'tab shows status')
check(f'/repairs/{rid}"' not in page(tech, '/repairs?queue=reports'), 'no longer a report to write')
check('Report sent' in page(sa, '/repairs?queue=open'), 'queue pill')
sales.post(f'/repairs/{rid}/report/status', data={'action': 'reopen'}, headers=H)
check(db.execute('SELECT status FROM repair_reports WHERE repair_id=?', (rid,)).fetchone()[0] == 'Sent', 'sales cannot reopen')
check('id="report-form"' in page(sa, f'/repairs/{rid}/report'), 'admin can still edit')
sa.post(f'/repairs/{rid}/report/status', data={'action': 'reopen'}, headers=H)
check(db.execute('SELECT status FROM repair_reports WHERE repair_id=?', (rid,)).fetchone()[0] == 'Draft', 'admin reopens')
print('FAILS:', len(fails))
