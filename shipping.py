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
  <div class="panel">
    <h2 style="margin:0 0 6px;font-size:17px">Stock orders to ship</h2>
    <p class="muted" style="margin:0 0 10px">Sold by Sales (v1.36), oldest first. Pick the item from its shelf, print the packing slip (no prices on it),
      then enter the carrier and tracking and click Shipped.</p>
    <div style="overflow-x:auto">
    <table>
      <tr><th>Sale</th><th>Item</th><th>Shelf</th><th>Customer</th><th>Sold</th><th>Slip</th><th>Ship it</th></tr>
      {% for s in orders %}
        <tr><td style="white-space:nowrap"><a href="/sales/{{ s.id }}"><b>{{ s.code }}</b></a>{% if s.po %}<br><span class="muted">PO {{ s.po }}</span>{% endif %}</td>
          <td><a href="/unit/{{ s.unit_id }}">{{ s.inventory_code or '' }}</a> {{ s.product_raw or '' }}{% if s.serial %}<br><span class="muted">S/N {{ s.serial }}</span>{% endif %}</td>
          <td><b>{{ s.shelf or '—' }}</b></td><td>{{ s.customer or '—' }}</td><td style="white-space:nowrap">{{ s.sale_date|day }}</td>
          <td><a href="/sales/{{ s.id }}/slip" target="_blank" rel="noopener">Packing slip</a></td>
          <td>{% if can('outbound_ship') %}
            <form method="post" action="/sales/{{ s.id }}/ship" style="display:flex;gap:6px;flex-wrap:wrap;margin:0">
              <input type="hidden" name="back" value="/shipping?tab=outbound">
              <select name="carrier" required style="width:auto"><option value="">Carrier</option>{% for x in carriers %}<option>{{ x }}</option>{% endfor %}</select>
              <input name="tracking" maxlength="80" placeholder="Tracking #" style="width:150px">
              <button style="margin:0">Shipped</button>
            </form>{% else %}<span class="muted">Shipping marks it shipped</span>{% endif %}</td></tr>
      {% else %}
        <tr><td colspan="7" class="muted">No stock orders waiting to ship.</td></tr>
      {% endfor %}
    </table>
    </div>
  </div>
  <div class="panel">
    <h2 style="margin:0 0 6px;font-size:17px">Loaners to ship</h2>
    <p class="muted" style="margin:0 0 10px">Stock items lent to a customer while their unit is in repair (v1.38). Pick it from its shelf, then
      carrier, tracking and Shipped; the loan and the repair ticket both get the update.</p>
    <div style="overflow-x:auto">
    <table>
      <tr><th>Loan</th><th>Item</th><th>Shelf</th><th>Customer</th><th>For repair</th><th>Ship it</th></tr>
      {% for l in loans_out %}
        <tr><td style="white-space:nowrap"><a href="/loaners/{{ l.id }}"><b>{{ l.code }}</b></a></td>
          <td>{% if l.unit_id %}<a href="/unit/{{ l.unit_id }}">{{ l.inventory_code or '' }}</a>{% endif %} {{ l.product_raw or l.model or '' }}{% if l.serial %}<br><span class="muted">S/N {{ l.serial }}</span>{% endif %}</td>
          <td><b>{{ l.shelf or '—' }}</b></td><td>{{ l.customer or '—' }}</td>
          <td>{% if l.repair_id %}<a href="/repairs/{{ l.repair_id }}">{{ l.ticket_code or l.rma }}</a>{% else %}—{% endif %}</td>
          <td>{% if can('outbound_ship') %}
            <form method="post" action="/loaners/{{ l.id }}/ship" style="display:flex;gap:6px;flex-wrap:wrap;margin:0">
              <input type="hidden" name="back" value="/shipping?tab=outbound">
              <select name="carrier" required style="width:auto"><option value="">Carrier</option>{% for x in carriers %}<option>{{ x }}</option>{% endfor %}</select>
              <input name="tracking" maxlength="80" placeholder="Tracking #" style="width:150px">
              <button style="margin:0">Shipped</button>
            </form>{% else %}<span class="muted">Shipping marks it shipped</span>{% endif %}</td></tr>
      {% else %}
        <tr><td colspan="6" class="muted">No loaners waiting to ship.</td></tr>
      {% endfor %}
    </table>
    </div>
  </div>
  <div class="panel">
    <h2 style="margin:0 0 6px;font-size:17px">Customer repairs ready to ship</h2>
    <p class="muted" style="margin:0 0 10px">Sales released these to Shipping. Enter the carrier and tracking and click Shipped: that posts the ticket update
      and moves the ticket to Shipped (v1.37). Open the ticket for anything else.</p>
    <div style="overflow-x:auto">
    <table>
      <tr><th>Ticket</th><th>Customer</th><th>Equipment</th><th>Location</th><th>Ready since</th><th>Ship it</th></tr>
      {% for r in outbound %}
        <tr><td style="white-space:nowrap"><a href="/repairs/{{ r.id }}"><b>{{ r.inventory_code or r.rma }}</b></a><br><span class="muted">{{ r.rma }}</span></td><td>{{ r.customer }}</td>
          <td>{{ r.manufacturer or '' }} {{ r.model or '' }}{% if r.serial %}<br><span class="muted">S/N {{ r.serial }}</span>{% endif %}</td><td><b>{{ r.location or '—' }}</b></td>
          <td style="white-space:nowrap">{{ r.stage_started_at|day }}</td>
          <td>{% if r.can_ship %}
            <form method="post" action="/repairs/{{ r.id }}/note" style="display:flex;gap:6px;flex-wrap:wrap;margin:0">
              <input type="hidden" name="back" value="/shipping?tab=outbound">
              <input type="hidden" name="status" value="Shipped">
              <select name="carrier" required style="width:auto"><option value="">Carrier</option>{% for x in carriers %}<option>{{ x }}</option>{% endfor %}</select>
              <input name="tracking_number" maxlength="100" placeholder="Tracking #" style="width:150px">
              <button style="margin:0">Shipped</button>
            </form>{% else %}<span class="muted">Shipping marks it shipped</span>{% endif %}</td></tr>
      {% else %}
        <tr><td colspan="6" class="muted">No repairs are waiting to ship.</td></tr>
      {% endfor %}
    </table>
    </div>
  </div>
  <div class="panel">
    <h2 style="margin:0 0 6px;font-size:17px">Recently shipped</h2>
    <p class="muted" style="margin:0 0 10px">Stock orders, loaners and customer repairs shipped in the last 14 days, newest first. A repair marked
      <b>Not closed</b> gets a ticket update with Status update → Closed once it's delivered (v1.19).</p>
    <div style="overflow-x:auto">
    <table>
      <tr><th>Shipped</th><th>What</th><th>Customer</th><th>Item</th><th>Carrier</th><th>Tracking</th><th></th></tr>
      {% for x in recent %}
        <tr><td style="white-space:nowrap">{{ x.at|day }}</td>
          <td style="white-space:nowrap"><a href="{{ x.url }}">{{ x.code }}</a> <span class="muted">{{ x.kind }}</span></td>
          <td>{{ x.customer or '—' }}</td><td>{{ x.item }}</td><td>{{ x.carrier or '—' }}</td>
          <td>{% if tracking_url(x.carrier, x.tracking) %}<a href="{{ tracking_url(x.carrier, x.tracking) }}" target="_blank" rel="noopener">{{ x.tracking }}</a>{% else %}{{ x.tracking or '—' }}{% endif %}{% if x.tracking %}<span data-copy="{{ x.tracking }}"></span>{% endif %}</td>
          <td>{% if x.kind == 'repair' %}{% if x.closed %}<span class="muted">Closed</span>{% else %}<b>Not closed</b>{% endif %}{% endif %}</td></tr>
      {% else %}
        <tr><td colspan="7" class="muted">Nothing shipped in the last 14 days.</td></tr>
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
            recent = [dict(at=r['shipped_at'], kind='repair', code=r['inventory_code'] or r['rma'], url=f"/repairs/{r['id']}", customer=r['customer'],
                           item=' '.join(x for x in [r['manufacturer'], r['model']] if x), carrier=r['carrier'], tracking=r['tracking_number'],
                           closed=r['stage'] == 'Closed') for r in shipped]
            recent += [dict(at=s['shipped_at'], kind='stock', code=s['code'], url=f"/sales/{s['id']}", customer=s['customer'],
                            item=' '.join(x for x in [s['inventory_code'], s['product_raw']] if x), carrier=s['carrier'], tracking=s['tracking'],
                            closed=True) for s in sales_mod.recently_shipped(c)]
            recent += [dict(at=l['shipped_at'], kind='loaner', code=l['code'], url=f"/loaners/{l['id']}", customer=l['customer'],
                            item=' '.join(x for x in [l['inventory_code'], l['model']] if x), carrier=l['carrier'], tracking=l['tracking'],
                            closed=True) for l in loaners_mod.recently_shipped(c)]          # v1.38
            recent.sort(key=lambda x: str(x['at'] or ''), reverse=True)    # v1.37: one list for both
            ship_moves = {r['id']: 'Shipped' in allowed_moves(r) or is_admin() for r in outbound}
            outbound = [dict(r, can_ship=can('rma_edit') and ship_moves[r['id']]) for r in outbound]
        finally:
            c.close()
        return simple_page('Shipping queue', BODY, width=1150, tabs=TABS, tab=tab, outbound=outbound, shipped=shipped, inbound=inbound,
                           loaners=loaners, can=can, arrivals=arrivals, back=back, orders=orders, recent=recent, loans_out=loans_out, today=date.today().isoformat(),
                           carriers=CARRIERS)
