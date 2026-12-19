"""Shipping queue (v1.16 placeholder): /shipping, under the Shipping (truck) group in the sidebar.

Until the Shipping rework (see claude/HANDOFF.md, roadmap), this page gathers what Shipping can already act on:
    Outbound   stock sold and waiting to ship (v1.36, sales.py: shelf, packing slip, Mark shipped with carrier + tracking),
               customer repairs in Ready to Ship (v1.37: a quick Shipped form posts the ticket update), and one Recently
               shipped list for both kinds (last 14 days, carrier and tracking)
    Inbound    expected arrivals (v1.35, inbound.py), customer repairs Returning from Partner with the partner's tracking
               (v1.20), and what's coming back that other pages track (open loans, open owed cores, cores At Vendor)
    Loaners    stock items On loan or in Rental (real data); due dates and returns come with the loaner work
Who sees it: permission shipping_view (SuperAdmin, Admin, Sales, Shipping).
"""
from datetime import date

from markupsafe import escape

from flask import request

from auth import can, simple_page
from repairs import days_since

TABS = [('outbound', 'Outbound'), ('inbound', 'Inbound'), ('loaners', 'Loaners')]

BODY = '''
<style>.ship-page .panel { overflow-x: auto; }</style>
<div class="ship-page">
<h1 style="margin-bottom:4px">Shipping queue</h1>
<p class="muted" style="margin:0 0 14px">Outbound: stock orders and repairs ready to ship.
Inbound: expected arrivals and what's coming back. Loaners: items out on loan or rental.</p>
<div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:14px">
  {% for key, label in tabs %}
    <a href="/shipping?tab={{ key }}" style="padding:7px 13px;border-radius:8px;text-decoration:none;font-weight:600;
      {% if key == tab %}background:#245d86;color:#ffffff{% else %}background:#e7f0f6;color:#245d86{% endif %}">{{ label }}{% if key == 'outbound' %} ({{ outbound|length + orders|length + loans_out|length }}){% elif key == 'inbound' %} ({{ arrivals|length + inbound|length }}){% elif key == 'loaners' %} ({{ loaners|length }}){% endif %}</a>
  {% endfor %}
</div>

{% if tab == 'outbound' %}
  {#- v1.39: one layout for every outbound list: item first (manufacturer and model; S/N and code under), condition, shelf,
      customer, date, packing slip, and the quick Shipped form on one line -#}
  {%- macro obtable(title, intro, rows, empty, date_label) -%}
  <div class="panel">
    <h2 style="margin:0 0 6px;font-size:17px">{{ title }}</h2>
    <p class="muted" style="margin:0 0 10px">{{ intro }}</p>
    <div style="overflow-x:auto">
    <table class="ob">
      <colgroup><col><col style="width:120px"><col style="width:72px"><col style="width:190px"><col style="width:112px"><col style="width:76px"><col style="width:330px"></colgroup>
      <tr><th>Item</th><th>Condition</th><th>Shelf</th><th>Customer</th><th>{{ date_label }}</th><th>Slip</th><th>Ship it</th></tr>
      {% for x in rows %}
        <tr><td><a href="{{ x.url }}" title="{{ x.code }}"><b>{{ x.title }}</b></a><br>
              <span class="muted" style="white-space:nowrap">{% if x.serial %}S/N {{ x.serial }}{% else %}no S/N{% endif %}</span><br>
              <span class="muted" style="white-space:nowrap">{% if x.unit_url %}<a href="{{ x.unit_url }}">{{ x.item_code }}</a>{% else %}{{ x.item_code }}{% endif %}</span></td>
          <td>{{ x.cond }}</td><td><b>{{ x.shelf or '—' }}</b></td>
          <td>{{ x.customer or '—' }}{% if x.extra %}<br><span class="muted">{{ x.extra|safe }}</span>{% endif %}</td>
          <td style="white-space:nowrap">{{ x.date|day if x.date else '—' }}</td>
          <td><a href="{{ x.slip }}" target="_blank" rel="noopener">Packing slip</a></td>
          <td>{% if x.can_ship %}
            <form method="post" action="{{ x.action }}" class="ob-ship">
              <input type="hidden" name="back" value="/shipping?tab=outbound">
              {% if x.status %}<input type="hidden" name="status" value="{{ x.status }}">{% endif %}
              <select name="carrier" required><option value="">Carrier</option>{% for c_ in carriers %}<option>{{ c_ }}</option>{% endfor %}</select>
              <input name="{{ x.track }}" maxlength="100" placeholder="Tracking #">
              <button>Shipped</button>
            </form>{% else %}<span class="muted">Shipping marks it shipped</span>{% endif %}</td></tr>
      {% else %}
        <tr><td colspan="7" class="muted">{{ empty }}</td></tr>
      {% endfor %}
    </table>
    </div>
  </div>
  {%- endmacro %}
  <style>
    table.ob { table-layout: fixed; width: 100%; min-width: 1060px; }
    table.ob td { vertical-align: middle; overflow-wrap: anywhere; }
    form.ob-ship { display: flex; gap: 6px; flex-wrap: nowrap; margin: 0; align-items: center; }
    form.ob-ship select { width: 112px; flex: none; }
    form.ob-ship input { flex: 1; min-width: 0; }
    form.ob-ship button { margin: 0; flex: none; }
  </style>
  {{ obtable('Stock orders to ship', 'Sold by Sales, oldest first. Pick the item from its shelf, print the packing slip (no prices on it), then carrier, tracking and Shipped.', ob_orders, 'No stock orders waiting to ship.', 'Sold') }}
  {{ obtable('Loaners to ship', 'Stock items lent to a customer while their unit is in repair. Pick it from its shelf, print the slip, then carrier, tracking and Shipped: the loan and the repair ticket both get the update.', ob_loans, 'No loaners waiting to ship.', 'Loaned') }}
  {{ obtable('Customer repairs ready to ship', 'Sales released these to Shipping. Carrier, tracking and Shipped post the ticket update and move the ticket to Shipped. Open the ticket (click the item) for anything else.', ob_repairs, 'No repairs are waiting to ship.', 'Ready since') }}
  <div class="panel">
    <h2 style="margin:0 0 6px;font-size:17px">Recently shipped</h2>
    <p class="muted" style="margin:0 0 10px">Stock orders, loaners and customer repairs shipped in the last 14 days, newest first. A repair marked
      <b>Not closed</b> gets a ticket update with Status update → Closed once it's delivered.</p>
    <div style="overflow-x:auto">
    <table class="ob" style="min-width:900px">
      <colgroup><col><col style="width:190px"><col style="width:112px"><col style="width:110px"><col style="width:190px"><col style="width:110px"></colgroup>
      <tr><th>Item</th><th>Customer</th><th>Shipped</th><th>Carrier</th><th>Tracking</th><th></th></tr>
      {% for x in recent %}
        <tr><td><a href="{{ x.url }}" title="{{ x.code }}"><b>{{ x.title }}</b></a><br><span class="muted">{% if x.serial %}S/N {{ x.serial }} · {% endif %}{{ x.item_code }}</span></td>
          <td>{{ x.customer or '—' }}</td><td style="white-space:nowrap">{{ x.at|day }}</td><td>{{ x.carrier or '—' }}</td>
          <td>{% if tracking_url(x.carrier, x.tracking) %}<a href="{{ tracking_url(x.carrier, x.tracking) }}" target="_blank" rel="noopener">{{ x.tracking }}</a>{% else %}{{ x.tracking or '—' }}{% endif %}{% if x.tracking %}<span data-copy="{{ x.tracking }}"></span>{% endif %}</td>
          <td><span class="muted">{{ x.kind }}</span>{% if x.kind == 'repair' %}<br>{% if x.closed %}<span class="muted">Closed</span>{% else %}<b>Not closed</b>{% endif %}{% endif %}</td></tr>
      {% else %}
        <tr><td colspan="6" class="muted">Nothing shipped in the last 14 days.</td></tr>
      {% endfor %}
    </table>
    </div>
  </div>
{% elif tab == 'inbound' %}
  <div class="panel">
    <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap">
      <h2 style="margin:0;font-size:17px">Expected arrivals</h2>
      {% if can('arrival_manage') %}<a class="btn" href="/shipping/arrivals/new">+ New expected arrival</a>{% endif %}
    </div>
    <p class="muted" style="margin:4px 0 10px">Purchases and customer repairs on their way (v1.35). Open one and click Receive when it arrives:
      + New Inventory opens with the items filled in.</p>
    <table>
      <tr><th>Arrival</th><th>From</th><th>What</th><th>PO / RMA</th><th>Expected</th><th>Tracking</th><th>Received</th></tr>
      {% for a in arrivals %}
        <tr><td><a href="/shipping/arrivals/{{ a.id }}"><b>{{ a.code }}</b></a>{% if a.kind == 'repair' %} <span class="muted">repair</span>{% endif %}</td>
          <td>{{ a.vendor or a.customer or '—' }}</td><td>{{ a['items'] or '—' }}</td><td>{{ a.po or a.rma or '—' }}</td>
          <td style="white-space:nowrap{% if a.expected_date and a.expected_date < today %};color:#a23b3b;font-weight:700{% endif %}" {% if a.expected_date and a.expected_date < today %}title="Overdue"{% endif %}>{{ a.expected_date|day if a.expected_date else '—' }}{% if a.expected_date and a.expected_date < today %} · overdue{% endif %}</td>
          <td>{% if a.tracking %}{% if tracking_url(a.carrier, a.tracking) %}<a href="{{ tracking_url(a.carrier, a.tracking) }}" target="_blank" rel="noopener">{{ a.tracking }}</a>{% else %}{{ a.tracking }}{% endif %}{% else %}—{% endif %}</td>
          <td>{{ a.got }} of {{ a.qty }}</td></tr>
      {% else %}
        <tr><td colspan="7" class="muted">Nothing expected. Add purchases and customer repairs on their way with + New expected arrival.</td></tr>
      {% endfor %}
    </table>
  </div>
  <div class="panel">
    <h2 style="margin:0 0 6px;font-size:17px">Repairs returning from a partner</h2>
    <p class="muted" style="margin:0 0 10px">On their way back to the office (v1.20). When one arrives, open the ticket and move it to
      Ready to Ship, or to In Repair if a tech should inspect it first.</p>
    <table>
      <tr><th>Ticket</th><th>Customer</th><th>Equipment</th><th>Sent back</th><th>Carrier</th><th>Tracking</th><th>Days</th></tr>
      {% for r in inbound %}
        <tr><td><a href="/repairs/{{ r.id }}">{{ r.inventory_code or r.rma }}</a></td><td>{{ r.customer }}</td>
          <td>{{ r.manufacturer or '' }} {{ r.model or '' }}{% if r.serial %} · S/N {{ r.serial }}{% endif %}</td>
          <td>{{ r.inbound_shipped_at|day if r.inbound_shipped_at else r.stage_started_at|day }}</td><td>{{ r.inbound_carrier or '—' }}</td>
          <td>{% if tracking_url(r.inbound_carrier, r.inbound_tracking) %}<a href="{{ tracking_url(r.inbound_carrier, r.inbound_tracking) }}" target="_blank" rel="noopener">{{ r.inbound_tracking }}</a>{% else %}{{ r.inbound_tracking or '—' }}{% endif %}{% if r.inbound_tracking %}<span data-copy="{{ r.inbound_tracking }}"></span>{% endif %}</td>
          <td>{{ r.days }}</td></tr>
      {% else %}
        <tr><td colspan="7" class="muted">No repairs are on their way back from a partner.</td></tr>
      {% endfor %}
    </table>
  </div>
  <div class="panel">
    <h2 style="margin:0 0 6px;font-size:17px">Also coming back</h2>
    <p class="muted" style="margin:0 0 10px">Tracked on their own pages; receive them there (Mark returned, Mark received, a core ticket update).</p>
    <table>
      <tr><th>Record</th><th>What</th><th>From</th><th>Due</th></tr>
      {% for x in back.loans %}
        <tr><td><a href="/loaners/{{ x.id }}">{{ x.code }}</a> <span class="muted">loan</span></td><td>{{ x.model or '—' }}{% if x.serial %} · S/N {{ x.serial }}{% endif %}</td><td>{{ x.customer or '—' }}</td><td>{{ x.due_date|day if x.due_date else '—' }}</td></tr>
      {% endfor %}
      {% for x in back.owed %}
        <tr><td><a href="/owed-cores/{{ x.id }}">{{ x.code }}</a> <span class="muted">owed core</span></td><td>{{ x.model or '—' }}{% if x.serial %} · S/N {{ x.serial }}{% endif %}</td><td>{{ x.customer or '—' }}</td><td>{{ x.due_date|day if x.due_date else '—' }}</td></tr>
      {% endfor %}
      {% for x in back.vendor %}
        <tr><td><a href="/cores/{{ x.id }}">{{ x.inventory_code }}</a> <span class="muted">core at vendor</span></td><td>{{ x.product_raw }}{% if x.serial %} · S/N {{ x.serial }}{% endif %}</td><td>{{ x.vendor or '—' }}{% if x.vendor_po %} · PO {{ x.vendor_po }}{% endif %}</td><td>—</td></tr>
      {% endfor %}
      {% if not (back.loans or back.owed or back.vendor) %}<tr><td colspan="4" class="muted">Nothing out.</td></tr>{% endif %}
    </table>
  </div>
{% else %}
  <div class="panel">
    <h2 style="margin:0 0 6px;font-size:17px">Out on loan or rental</h2>
    <p class="muted" style="margin:0 0 10px">Stock items at the Loan or Rental location. Who has them, due dates and returns come with the loaner work.</p>
    <table>
      <tr><th>Item</th><th>Product</th><th>Serial</th><th>Status</th><th>Moved there</th></tr>
      {% for u in loaners %}
        <tr><td><a href="/unit/{{ u.id }}">{{ u.inventory_code or ('#' ~ u.id) }}</a></td><td>{{ u.product_raw }}</td><td>{{ u.serial or '—' }}</td>
          <td>{{ u.status }}</td><td>{{ u.moved|day if u.moved else '—' }}</td></tr>
      {% else %}
        <tr><td colspan="5" class="muted">Nothing is out on loan or rental.</td></tr>
      {% endfor %}
    </table>
  </div>
{% endif %}
</div>
'''


import inbound as inbound_mod
import sales as sales_mod
import loaners as loaners_mod
from repairs import CARRIERS, allowed_moves, is_admin


def register_shipping_routes(app, conn):
    @app.get('/shipping')
    def shipping():
        tab = request.args.get('tab', 'outbound')
        if tab not in dict(TABS):
            tab = 'outbound'
        c = conn()
        try:
            outbound = c.execute("""SELECT * FROM customer_repairs WHERE stage='Ready to Ship'
                                    ORDER BY stage_started_at, id""").fetchall()
            # v1.20: repairs on their way back from a partner
            inbound = [dict(r, days=days_since(r['stage_started_at'])) for r in c.execute(
                """SELECT * FROM customer_repairs WHERE stage='Returning from Partner' ORDER BY stage_started_at, id""")]
            shipped = c.execute("""SELECT * FROM customer_repairs WHERE shipped_at IS NOT NULL
                                   AND shipped_at >= datetime('now', '-14 days') ORDER BY shipped_at DESC""").fetchall()
            loaners = c.execute("""SELECT u.*, (SELECT MAX(m.created_at) FROM movements m WHERE m.unit_id=u.id
                                    AND m.new_location IN ('Loan','Rental')) moved
                                   FROM units u WHERE u.status IN ('On loan','Rental') ORDER BY u.status, u.product_raw""").fetchall()
            arrivals = inbound_mod.open_arrivals(c)      # v1.35
            back = inbound_mod.coming_back(c)
            orders = sales_mod.to_ship(c)              # v1.36
            loans_out = loaners_mod.to_ship(c)         # v1.38
            def title(mfr, model):
                mfr, model = (mfr or '').strip(), (model or '').strip()
                return (model if model.lower().startswith(mfr.lower()) else f'{mfr} {model}').strip() or 'Item'
            def cond(x):
                return (x or '').replace(' (inferred)', '') or '—'
            recent = [dict(at=r['shipped_at'], kind='repair', code=r['rma'] or '', url=f"/repairs/{r['id']}", customer=r['customer'],
                           title=title(r['manufacturer'], r['model']), serial=r['serial'], item_code=r['inventory_code'] or r['rma'],
                           carrier=r['carrier'], tracking=r['tracking_number'], closed=r['stage'] == 'Closed') for r in shipped]
            recent += [dict(at=s['shipped_at'], kind='stock', code=s['code'], url=f"/sales/{s['id']}", customer=s['customer'],
                            title=title(s['manufacturer'], s['product_raw']), serial=s['serial'], item_code=s['inventory_code'] or '',
                            carrier=s['carrier'], tracking=s['tracking'], closed=True) for s in sales_mod.recently_shipped(c)]
            recent += [dict(at=l['shipped_at'], kind='loaner', code=l['code'], url=f"/loaners/{l['id']}", customer=l['customer'],
                            title=title(l['unit_mfr'], l['product_raw'] or l['model']), serial=l['unit_serial'] or l['serial'],
                            item_code=l['inventory_code'] or '', carrier=l['carrier'], tracking=l['tracking'], closed=True)
                       for l in loaners_mod.recently_shipped(c)]
            recent.sort(key=lambda x: str(x['at'] or ''), reverse=True)    # one list for all three
            ob_orders = [dict(code=o['code'], url=f"/sales/{o['id']}", title=title(o['manufacturer'], o['product_raw']), serial=o['serial'],
                              item_code=o['inventory_code'] or '', unit_url=f"/unit/{o['unit_id']}", cond=cond(o['condition']), shelf=o['shelf'],
                              customer=o['customer'], extra=f"PO {escape(o['po'])}" if o['po'] else '', date=o['sale_date'],
                              slip=f"/sales/{o['id']}/slip", action=f"/sales/{o['id']}/ship", track='tracking', status='',
                              can_ship=can('outbound_ship')) for o in orders]
            ob_loans = [dict(code=l['code'], url=f"/loaners/{l['id']}", title=title(l['unit_mfr'], l['product_raw'] or l['model']),
                             serial=l['unit_serial'] or l['serial'], item_code=l['inventory_code'] or '',
                             unit_url=f"/unit/{l['unit_id']}" if l['unit_id'] else '', cond=cond(l['condition']), shelf=l['shelf'],
                             customer=l['customer'], date=l['out_date'], slip=f"/loaners/{l['id']}/slip", action=f"/loaners/{l['id']}/ship",
                             extra=f"for <a href=\"/repairs/{l['repair_id']}\">{escape(l['ticket_code'] or l['rma'] or 'repair')}</a>" if l['repair_id'] else '',
                             track='tracking', status='', can_ship=can('outbound_ship')) for l in loans_out]
            ship_moves = {r['id']: 'Shipped' in allowed_moves(r) or is_admin() for r in outbound}
            outbound = [dict(r, can_ship=can('rma_edit') and ship_moves[r['id']]) for r in outbound]
            ob_repairs = [dict(code=r['rma'] or '', url=f"/repairs/{r['id']}", title=title(r['manufacturer'], r['model']), serial=r['serial'],
                               item_code=r['inventory_code'] or r['rma'], unit_url='', cond='Customer unit', shelf=r['location'],
                               customer=r['customer'], extra=f"RMA {escape(r['rma'])}" if r['rma'] and r['inventory_code'] else '',
                               date=r['stage_started_at'], slip=f"/repairs/{r['id']}/slip", action=f"/repairs/{r['id']}/note",
                               track='tracking_number', status='Shipped', can_ship=r['can_ship']) for r in outbound]
        finally:
            c.close()
        return simple_page('Shipping queue', BODY, width=1150, tabs=TABS, tab=tab, outbound=outbound, shipped=shipped, inbound=inbound,
                           loaners=loaners, can=can, arrivals=arrivals, back=back, orders=orders, recent=recent, loans_out=loans_out, ob_orders=ob_orders, ob_loans=ob_loans, ob_repairs=ob_repairs, today=date.today().isoformat(),
                           carriers=CARRIERS)
