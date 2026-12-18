"""Per-person page settings (v1.34): which stage boxes and which columns show on the repair lists.

    Customer repairs (/repairs) and Core repairs (/cores, /repairs?type=core) each have a "Customize" box above the
    list: tick the stage boxes and the columns you want, Save. Saved on the person's account (table user_prefs), so it
    follows them to any computer; on the free plan it resets when the data is wiped. "Show everything" puts it back.

    In the templates:
        {{ page_prefs_style('repairs') }}     a <style> that hides the unticked columns (cells carry data-col="<key>")
        {% if stage_shown('repairs', s) %}    whether a stage box shows
        {{ customize_box('repairs', stages) }} the Customize box
    The first column (ticket / core code) always shows: it's the link to the record.
"""
import json
from pathlib import Path

from flask import abort, flash, g, redirect, request, render_template_string
from markupsafe import Markup

PAGES = {
    'repairs': {'label': 'Customer repairs', 'back': '/repairs',
                'columns': [('rma', 'RMA'), ('client', 'Customer'), ('rep', 'Sales rep'), ('equipment', 'Equipment'), ('serial', 'Serial'),
                            ('stage', 'Stage'), ('team', 'Whose turn'), ('assigned', 'Assigned'), ('received', 'Received'),
                            ('in_stage', 'In stage'), ('total', 'Total days'), ('loaner', 'Loaner')]},   # v1.38: Loaner
    'cores': {'label': 'Core repairs', 'back': '/repairs?type=core',
              'columns': [('product', 'Product'), ('serial', 'Serial'), ('location', 'Location'), ('status', 'Status'),
                          ('in_status', 'In status'), ('last', 'Last update'), ('hours', 'Hours'), ('cost', 'Total cost')]},
}
SCHEMA = """CREATE TABLE IF NOT EXISTS user_prefs (
 username TEXT NOT NULL, page TEXT NOT NULL, value TEXT NOT NULL, updated_at TEXT, PRIMARY KEY (username, page));"""


def ensure_prefs_schema(c):
    c.executescript(SCHEMA)


def register_prefs(app, conn, base_dir):
    box = (Path(base_dir) / 'prefs.html').read_text(encoding='utf-8')

    def load(page):
        """{'hide_cols': [...], 'hide_stages': [...]} for the signed-in person (cached for the request)."""
        cache = g.setdefault('_prefs', {})
        if page not in cache:
            data = {}
            if g.get('user') is not None:
                c = conn()
                try:
                    row = c.execute('SELECT value FROM user_prefs WHERE username=? AND page=?', (g.user['username'], page)).fetchone()
                finally:
                    c.close()
                try:
                    data = json.loads(row[0]) if row else {}
                except ValueError:
                    data = {}
            cache[page] = {'hide_cols': list(data.get('hide_cols') or []), 'hide_stages': list(data.get('hide_stages') or [])}
        return cache[page]

    def page_prefs_style(page):
        keys = {k for k, _ in PAGES[page]['columns']}
        hidden = [k for k in load(page)['hide_cols'] if k in keys]
        if not hidden:
            return ''
        rules = ', '.join(f'table.qtable [data-col="{k}"]' for k in hidden)
        return Markup(f'<style>{rules} {{ display: none; }}</style>')

    def stage_shown(page, stage):
        return stage not in load(page)['hide_stages']

    def customize_box(page, stages):
        p = load(page)
        cols = [(k, label) for k, label in PAGES[page]['columns'] if not (k == 'cost' and not can_cost())]
        return Markup(render_template_string(box, page=page, cols=cols, stages=list(stages), hide_cols=p['hide_cols'],
                                             hide_stages=p['hide_stages'], label=PAGES[page]['label']))

    def can_cost():
        from auth import can
        return can('view_cost')

    app.jinja_env.globals.update(page_prefs_style=page_prefs_style, stage_shown=stage_shown, customize_box=customize_box)

    @app.post('/prefs/<page>')
    def save_prefs(page):
        if page not in PAGES:
            abort(404)
        f = request.form
        keys = [k for k, _ in PAGES[page]['columns']]
        if f.get('reset'):
            value = {}
        else:
            shown_cols = set(f.getlist('col'))
            shown_stages = set(f.getlist('stage'))
            all_stages = [s for s in f.getlist('all_stage')][:40]
            value = {'hide_cols': [k for k in keys if k not in shown_cols],
                     'hide_stages': [s[:60] for s in all_stages if s not in shown_stages]}
            if page == 'cores' and not can_cost():
                value['hide_cols'] = [k for k in value['hide_cols'] if k != 'cost'] + [k for k in load(page)['hide_cols'] if k == 'cost']
        from datetime import datetime, timezone
        c = conn()
        try:
            c.execute('INSERT OR REPLACE INTO user_prefs(username, page, value, updated_at) VALUES (?,?,?,?)',
                      (g.user['username'], page, json.dumps(value), datetime.now(timezone.utc).isoformat(timespec='seconds')))
            c.commit()
        finally:
            c.close()
        flash('Showing everything again' if f.get('reset') else 'Layout saved')
        back = f.get('back') or PAGES[page]['back']
        return redirect(back if back.startswith('/') and not back.startswith('//') else PAGES[page]['back'])
