"""Random test accounts for every test run (Dec 4, 2026).

The test scripts talk about people by role labels ('sgascoine' = the SuperAdmin, 'admin', 'sales', 'shipping',
'repair' = the Technician, ...). None of those is a real login: each time a test runs, every label gets a brand-new
random username, and all the accounts share one random password made of letters, numbers and symbols. Nothing in
these files can be used to sign in to the live site, and the accounts only ever exist inside the throwaway copy of
the demo database that the run deletes afterwards.

How it works (so the test checks can keep using the labels):
  install(A, auth)   call right after `import app as A, auth`. Account creation, sign-ins and form posts swap a
                     label for its random username on the way in; page text and database reads swap the random
                     username back to the label on the way out.
  remap()            call after creating the accounts: demo-data rows that name a label (sales rep on a customer,
                     assigned tech, ...) are pointed at the random accounts, so "my customers" etc. still work.
  conn()             use instead of A.conn() in test code (same database, with the label swap).
  PASSWORD           this run's password; USERS[label] = this run's username.
"""
import re
import secrets
import sqlite3
import string

LABELS = ['sgascoine', 'admin', 'admin2', 'sales', 'sales2', 'shipping', 'repair', 'newtech']
# Usernames: letters, numbers and URL-safe symbols (no spaces, nothing that needs escaping in a link).
NAME_CHARS = string.ascii_letters + string.digits + '-_.~'
PASSWORD_SYMBOLS = '!@#$%^&*()-_=+[]{}:,.?'


def _random(n, alphabet):
    return ''.join(secrets.choice(alphabet) for _ in range(n))


def _password():
    while True:
        p = _random(24, string.ascii_letters + string.digits + PASSWORD_SYMBOLS)
        if (any(ch.islower() for ch in p) and any(ch.isupper() for ch in p) and any(ch.isdigit() for ch in p)
                and any(ch in PASSWORD_SYMBOLS for ch in p)):
            return p


PASSWORD = _password()
USERS = {}
while len(set(USERS.values())) < len(LABELS):
    USERS = {label: secrets.choice(string.ascii_letters) + _random(17, NAME_CHARS) for label in LABELS}
LABEL_OF = {v: k for k, v in USERS.items()}
# The fields in forms and links that carry a username (only these are swapped on the way in).
USER_FIELDS = {'username', 'technician', 'technician[]', 'assigned_to', 'rep', 'tech', 'account_owner'}
_OUT = re.compile('|'.join(re.escape(v) for v in sorted(USERS.values(), key=len, reverse=True)))
_SQL_LITERAL = re.compile(r"(=\s*)'(%s)'" % '|'.join(LABELS))
_A = None


def to_label(value):
    """Random usernames inside text (page HTML, database values) become their labels again."""
    if isinstance(value, bytes):
        return _OUT.sub(lambda m: LABEL_OF[m.group(0)], value.decode('utf-8', 'surrogateescape')).encode('utf-8', 'surrogateescape')
    if isinstance(value, str):
        return _OUT.sub(lambda m: LABEL_OF[m.group(0)], value)
    return value


def to_user(value):
    """A label becomes this run's username (anything else is left alone)."""
    if isinstance(value, str):
        return USERS.get(value, value)
    if isinstance(value, (list, tuple)) and all(isinstance(x, str) for x in value):
        return type(value)(USERS.get(x, x) for x in value)
    return value


# ---------------------------------------------------------------- database access with the swap
class Row(tuple):
    """A result row that works like sqlite3.Row (row[0], row['name'], dict(row), row.keys())."""
    def __new__(cls, values, keys):
        r = super().__new__(cls, values)
        r._keys = keys
        return r

    def keys(self):
        return list(self._keys)

    def __getitem__(self, k):
        if isinstance(k, str):
            return tuple.__getitem__(self, self._keys.index(k))
        return tuple.__getitem__(self, k)


class Cursor:
    def __init__(self, cur, connection):
        self._cur, self.connection = cur, connection

    def _row(self, r):
        if r is None:
            return None
        keys = [d[0] for d in self._cur.description]
        return Row([to_label(v) for v in r], keys)

    def fetchone(self):
        return self._row(self._cur.fetchone())

    def fetchall(self):
        return [self._row(r) for r in self._cur.fetchall()]

    def __iter__(self):
        for r in self._cur:
            yield self._row(r)

    def __getattr__(self, name):
        return getattr(self._cur, name)


class Conn:
    def __init__(self, c):
        self._c = c

    def execute(self, sql, params=()):
        sql = _SQL_LITERAL.sub(lambda m: m.group(1) + "'" + USERS[m.group(2)] + "'", sql)
        if isinstance(params, dict):
            params = {k: to_user(v) for k, v in params.items()}
        else:
            params = [to_user(v) for v in params]
        return Cursor(self._c.execute(sql, params), self)

    def __getattr__(self, name):
        return getattr(self._c, name)


def conn():
    return Conn(_A.conn())


# ---------------------------------------------------------------- set-up
def install(A, auth):
    """Swap labels for random usernames on the way in, and back on the way out, for this test process."""
    global _A
    _A = A
    real_create = auth.create_user

    def create_user(c, username, password, *args, **kwargs):
        c = c._c if isinstance(c, Conn) else c
        return real_create(c, to_user(username), password, *args, **kwargs)
    auth.create_user = create_user

    from werkzeug.test import TestResponse
    from flask.testing import FlaskClient
    if not getattr(TestResponse, '_testkit', False):
        real_get_data = TestResponse.get_data

        def get_data(self, *args, **kwargs):
            return to_label(real_get_data(self, *args, **kwargs))
        TestResponse.get_data = get_data
        TestResponse._testkit = True

        real_open = FlaskClient.open

        def open_(self, *args, **kwargs):
            if args and isinstance(args[0], str) and '?' in args[0]:
                path, query = args[0].split('?', 1)
                query = re.sub(r'(^|&)(%s)=([^&]*)' % '|'.join(re.escape(f) for f in USER_FIELDS),
                               lambda m: m.group(1) + m.group(2) + '=' + USERS.get(m.group(3), m.group(3)), query)
                args = (path + '?' + query,) + args[1:]
            data = kwargs.get('data')
            if isinstance(data, dict):
                kwargs['data'] = {k: (to_user(v) if k in USER_FIELDS else v) for k, v in data.items()}
            qs = kwargs.get('query_string')
            if isinstance(qs, dict):
                kwargs['query_string'] = {k: (to_user(v) if k in USER_FIELDS else v) for k, v in qs.items()}
            return real_open(self, *args, **kwargs)
        FlaskClient.open = open_


def remap():
    """Point demo-data rows that name a label (customer's sales rep, assigned tech, who did what) at this run's accounts."""
    c = _A.conn()
    try:
        tables = [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        for t in tables:
            cols = [r[1] for r in c.execute(f'PRAGMA table_info("{t}")')]
            for col in cols:
                for label, user in USERS.items():
                    c.execute(f'UPDATE "{t}" SET "{col}"=? WHERE "{col}"=?', (user, label))
        c.commit()
    finally:
        c.close()


# ---------------------------------------------------------------- accounts for the browser check
if __name__ == '__main__':
    # python testkit.py <app folder> <demo database>
    # Adds a random SuperAdmin, Sales and Technician account to a throwaway demo database and prints the lines
    # that hand them to screenshots.js. Use it only on a demo copy, never on the live database.
    import os
    import sys
    if len(sys.argv) != 3:
        print('Usage: python testkit.py <app folder> <demo database>')
        sys.exit(2)
    sys.path.insert(0, os.path.abspath(sys.argv[1]))
    os.environ['CCM_DB_PATH'] = os.path.abspath(sys.argv[2])
    os.environ['CCM_USERS_FILE'] = os.devnull
    import app as A
    import auth
    _A = A
    c = A.conn()
    for label, roles in (('sgascoine', 'SuperAdmin'), ('sales', 'Sales'), ('repair', 'Technician')):
        auth.create_user(c, USERS[label], PASSWORD, 'Browser check ' + roles, roles=roles)
    c.commit()
    c.close()
    remap()
    win = os.name == 'nt'
    for var, value in (('TEST_SA_USER', USERS['sgascoine']), ('TEST_SALES_USER', USERS['sales']),
                       ('TEST_TECH_USER', USERS['repair']), ('TEST_PASSWORD', PASSWORD)):
        print(f"$env:{var}='{value}'" if win else f"export {var}='{value}'")  # PowerShell on Windows
