# CC Medical Inventory — test kit

These scripts live in the repo's `tests/` folder (since Dec 4, 2026; before that only in the Claude Project). GitHub runs them on every change (`.github/workflows/tests.yml`): a green ✓ on a commit means all suites passed, a red ✗ means one failed (open the run to see which). The Claude Project keeps a copy in `claude/tests/`; GitHub wins if they differ. A Claude session that changes the app runs them before delivering and ships changed tests in the same zip.

Nothing here is secret: the data is fake (`seed_demo.py`) and every account is random per run (`testkit.py`).

## Files

| File | What it does |
|---|---|
| `run_all.py` | Runs every suite below against a copy of the app. **Start here.** |
| `test105.py` | v1.05 repair tickets: stage rules per role, queues, work log, RMA numbers, warranty, resolutions |
| `test106.py` | v1.06 search (suggestions, single-match jump, results page) and Salesforce ID import/validation |
| `test107.py` | v1.07 core ticket updates, cost visibility per role, Pacific date display, convert to stock |
| `test109.py` | v1.09 home page, favorites/recent, view-as, technician limits, sortable columns, cost adjustments, Start/End time |
| `test110.py` | v1.10 location and manufacturer pick lists: the lists, tidying, receiving, transfers (Loan/Rental status, technician limits), repair tickets, product requests |
| `test110b.py` | v1.10 (part 2) manufacturers locked: refused on receiving, repair tickets and product forms; old values kept until changed |
| `test111.py` | v1.11 "Customer" wording on every page for every role, supplier field gone, old Salesforce CSV headers still work, README has no secret-file details |
| `test112.py` | v1.12 shared sidebar: same items per role on every page, highlight, counts and colours, inventory view picker, admin-only stock value (v1.24: Admin group ends with Error log; Needs Review count uses the review rules; v1.25: + New repair quote in Repairs; v1.27: Import data in Admin, Loaners goes to /loaners and counts open loans; v1.31: Owed cores and Vendor returns in the Shipping group, not for technicians; v1.32: Voided records in the Admin group; v1.34: Customer Repairs and Core Repairs again) |
| `test113.py` | v1.13 product↔stock linking, product list columns/filters, product stock page (groups, location/serial filters, sort, tech limits), details tab, admin edit page, stock requests (who can close) |
| `test114.py` | v1.14 app drop-downs on every page (no browser `list=`), live `/api/customers` lookup, receiving/new ticket/request forms keep what was typed on errors, picked product links directly, unknown model → Needs review and clears when the product is added |
| `test115.py` | v1.15 Product history (who/when, newest first, costs hidden from tech/shipping), Send to repair permissions and Return to stock (same item, costs added), Repair record removed, converted stock not flagged against its own core, same-unit customer repairs linked both ways, one Cost box |
| `test116.py` | v1.16 icon sidebar groups (Shipping group per role, alert dot, collapse), Shipping queue tabs and permissions, themes (saved per account, dark pages carry no light backgrounds, colour swap rules) |
| `test117.py` | v1.17 one Ticket update on repairs (status drop-down, permissions, single log entry), Shipped carrier/tracking (required, links, Recently shipped, who can correct), close with resolution, links on repair and core updates, customer timeline, unsaved warning, "/" search, dark-theme time warning |
| `test118.py` | v1.18 restore page: safety copy ticked by default, countdown markup, unticked without confirmation refused, safety download, skip with confirmation (no download, summary, still signed in). Nov 25, 2026: Admins can restore (accounts note shown), Sales can't, backup stays SuperAdmin-only, an Admin restoring a file with accounts leaves the site's accounts unchanged |
| `test119.py` | v1.19 Shipping closes a Shipped ticket (not Sales/Tech, not other stages), Recently shipped Not closed / Closed, invoice # after closing, + New Inventory first in the Inventory group and gone from Shipping |
| `test120.py` | v1.20 partner repairs: post-approval At Partner choices (Eval Complete grouped apart, still allowed), Shipping sends it back with required partner tracking (outbound untouched), Inbound tab and Shipping queue, arrival → In Repair inspection, Ready to Ship → In Repair, both trackings shown and corrected (logged; not by techs), first-trip choices |
| `test121.py` | v1.21 Shipped shown as Admin / Shipping, in both the Admin and Shipping queues, admin tile; logo assets served and in the sidebar |
| `test122.py` | v1.22 UI/UX markup and CSS: sidebar top order and left scroll bar, logo width, topbar text removed, sticky header CSS, customer list wrapper, copy targets on tickets/queue/stock/cores, flash messages marked for toasts on every template |
| `test123.py` | v1.23 eval report: plain eval summary, report form order and auto-fill, who can edit, Reports to write tile/queue, photo groups (types, max 4 each, captions, remove, login), print page (light, watermark, footer + page numbers, DRAFT, order, facts without cells, previous repairs, attention, quote only for Sales/Admin), Draft → Final → Sent, locking, Admin reopen |
| `test125.py` | v1.25 repair report like the office's Probe Repair Quotation: staff emails (asked once, Users page, validation), checklist rows / findings switch, send-to emails, quote fields Sales/Admin only (amount, total cost never printed, terms from the customer), print title, order and signature block without names, Sales edits drafts only, + New repair quote (who sees it, problems return the form, ticket at Eval Complete with its report, duplicate RMA, tech without price) |
| `test126.py` | v1.26 printed quotation: @page margin 0 (no browser header/footer room), no page numbers or footer text, repeating frame rows for page spacing, watermark above the bars; report form (Sales, Tech) and + New repair quote in the print's order |
| `test127.py` | v1.27 **Import data** and **loaners** (since v1.28 through the guided steps): builds fake look-alikes of the office's sheets (`make_fake_sheets.py`), checks how each tab is recognised, steps in order, column and location mapping, every kind of row (stock, other stock, cores on shelves, customers with "Do you mean", repairs and our items at vendors, loaners; v1.31: customer owed cores with the 15 day EM column counted as sent, cores owed to vendors, credited returns), old open records archived, the backup before the first import, the import log, a second import of the same sheets (the app wins, differences logged, customer names remembered, "no changes" flag), who can use it, and the loaner pages (loan out, return, edit, customer tab, stock item box, sidebar count) |
| `test128.py` | v1.28 **Import data redesign**: one start page for Excel or a database file (restore moved there; snapshot ticked, skipping needs the 5-second confirmation for both, also on the server), overview tiles and steps, a step's ✓ / ⚑ / ⚑ levels, fields matched to a sample, "looks right" before Next, two columns to one field refused, rows left out from All issues, nothing saved before Review & import, a failure part-way saves nothing (all or nothing), an upload imports once, no snapshot when skipped, restores listed with the uploads, permissions, rows in a scroll box with no padding (the floating-header fix) |
| `test129.py` | v1.29 **Email**: Admin → Email for Admins only (settings check, secret never shown, test email, Microsoft's errors explained, sending log), token reused, staging guard ([STAGING], staff addresses only) and live mode, Request this item emailing Sales + Admins and the requester on close (not when they close it themselves; a failed send never breaks the request), secret-expiry Home tile, the staff accounts file's email part and its report on the Users page. Microsoft is never contacted (a fake answers instead) |
| `test130.py` | v1.30 **Requests and repairs**: Request a product on the Product Database page (catalog product, typed name matched, unknown or changed-after-picking refused with the form kept, one unit, Admins emailed), no quantity anywhere; Customer repairs / Core repairs switch, `/repairs?type=core`, old `/cores` links, + New Report title; + New Repair Ticket's core choice by role, stock lookup (serial any capitals, CC code, no sold items, items in repair marked), core from a stock item (reason required, one open repair, item to Repair), new core (model, list location, make, no negative cost; Sales can't), customer repairs from the same form |
| `test131.py` | v1.31 **Owed cores and vendor returns**: who sees them (not technicians), Shipping group links and count; new owed core (customer from the list, repair by RP- or RMA, dates checked, form kept on a problem); reminders only with email set up, to the rep + Admins only, 15 / 30 days and final on the due date or day 45, each once, missed ones in one email, a failed send retried, hourly check from a page load; ticking by hand; edit log; Mark received with a core ticket (receiving rights, list location and make) or without; close / reopen with a reason; VO (vendor required, link to a CC-/CR- code, tracking required to ship, Open → Shipped → Closed); VR (credit memo required); every page opens with no errors |
| `test132.py` | v1.32 **Fixing mistakes**: edit a stock item (Shipping: serial / DOM / condition / notes only, list fields ignored by the server; Admin: manufacturer from the list, model linked to the catalog; reason required; each change in the Product history), void / un-void stock items, cores, repair tickets and customers (reason required, refused while on an open loan or with open repairs, hidden from lists, counts, search and the customer boxes, changes refused while voided, put back exactly), permanent delete (SuperAdmin only, voided only, typed code, refused while linked, own rows go too, delete log), Voided records page |
| `test133.py` | v1.33 **Sign-in security** (a fake Microsoft): two-step off without email; Admin and SuperAdmin get a 6-digit code (masked address, 5 tries, expiry, new code every 30 s, trusted browser for 30 days, another browser still asked), Admin with no email refused, Sales password only, `CCM_TWO_STEP=off`; reset by email (unknown or no-email accounts get the same message, link once, 3 an hour, password rules); Admin reset with three typed words, temporary password of random words, must change it first, Admin cannot reset Admins, nobody themselves, old typed-password reset gone |
| `test134.py` | v1.34 **Repair lists**: Customer Repairs and Core Repairs sidebar links (highlight, technicians see both, no switch); Customize on both lists (everything ticked at first, columns hidden with CSS, stage boxes hidden, saved per person and per list, back to the same queue, all boxes can go, the first column always shows, Show everything, cost column only for cost roles, unknown page refused) |
| `test135.py` | v1.35 **Reopen reason and expected arrivals**: reopening a closed ticket needs a reason on both routes (escaped into the work log, Admin only box); arrivals: technicians refused, Inbound tab with open loans and owed cores, purchase (vendor required, qty and manufacturer checked, lines kept on a problem, blank lines ignored, unit cost only for cost roles), Receive only with receiving rights, one row per unit, part and full receiving with codes linked, nothing left to receive, a problem on the receiving form keeps the arrival and ticks nothing, edit log, cancel with a reason, customer repair (customer required, used RMA refused, RP row filled, ticket created and linked) |
| `test136.py` | v1.36 **Selling stock**: Sale box only for Admin/Sales (Shipping sees the sale, technicians nothing; /sales Admin and Sales only); Reserved (customer, rep, hold until; expired pill in the stock list; loan out and a sale to someone else refused; listed on /sales); Record a sale (price required, $ and commas accepted, SL- code, item Sold archive, hold cleared, notes escaped); price and invoice # hidden from Shipping on the sale page, item page, history and edit lines; packing slip without prices; Outbound order with shelf, Sales can't mark shipped, tracking required, recently shipped; edit (Shipping refused); return (Shipping refused, shelf required, item Active on that shelf, second return refused); pick-up sale skips Outbound; cancel before shipping; Not for sale (reason required, sale refused, pill, can still be loaned, cleared); an item in repair can't be sold |
| `test124.py` | v1.24 **crash test**: builds the issues database (needs `make_issuesdemo.py` beside it), checks the /error page, error log, friendly 404/405 pages, unknown repair stages and every Needs Review rule, then opens every page as all 5 roles, ~40 junk URLs, and submits every kind of form with normal, empty and junk values. Any crash (a new error_log row, a 500 or a traceback) is a FAIL with the page and error. Takes ~3 minutes |
| `make_demo_sheets.py` | v1.28: small demo copies of the office's sheets for trying Import data by hand (20–40 rows each, made-up data, every kind of issue): `python make_demo_sheets.py <folder>` → `DEMO_*.xlsx` |
| `make_fake_sheets.py` | Writes the fake look-alike sheets used by test127 (same file names with FAKE_, tabs, columns and messiness as the real ones; every name and serial made up): `python make_fake_sheets.py <folder>` |
| `salesforce_demo_export.txt` | Fake Salesforce export (CSV text) used by `test106.py`; named `.txt` because the repo never stores `.csv` files |
| `testkit.py` | Random test accounts and password for every run; `python testkit.py <app folder> demo.db` adds three to a demo copy for the browser check |
| `screenshots.js` | Real-browser check (Playwright): screenshots of the main pages for SuperAdmin, Technician and Sales on a phone, plus live checks of the time total and ☆ Favorite button |
| `make_walkthrough.py` | Builds `walkthrough_inventory.db` (demo data + Walkthrough Demo Clinic + an old closed repair on serial WT-C16-0001) for the Staff Walkthrough doc |
| `make_bigdemo.py` | Builds `bigdemo_inventory.db` from a walkthrough database: `python make_bigdemo.py <app folder> walkthrough_inventory.db bigdemo_inventory.db`. Adds more fake customers, 6–10 stock items per status, 6 cores per stage, 6+ repair tickets per stage, eval reports (Draft/Final/Sent with photos), stock requests, and deliberate problems (missing cost/serial/location, model not in catalog, repeated serial). For testing busy lists and edge cases |
| `make_issuesdemo.py` | Builds `issues_inventory.db` from a walkthrough database: `python make_issuesdemo.py <app folder> walkthrough_inventory.db issues_inventory.db`. Writes 69 bad records straight into the database (messy data and records pointing at deleted ones), each marked `ISSUE:` in its notes; prints the checklist |
| `crawl.py` | `python crawl.py <app folder> <copy of a db>`: opens every page reachable from Home as SuperAdmin, Admin, Sales, Shipping and Technician and lists any server errors with the traceback. Use it on `issues_inventory.db` and `bigdemo_inventory.db` |
| `fmt.py` (project only) | Re-indents an HTML/Jinja template without changing what it renders (used in v1.04 to end the one-line HTML files). Needs `pip install jsbeautifier cssbeautifier` |

v1.04 (README/format) and v1.08 (rich text editor, red negative-cost fields) were checked in the browser only; `screenshots.js` and `test109.py` cover the pieces of them that still matter.

## Run the tests

```
pip install -r requirements.txt          # in the repo folder
python tests/run_all.py                  # or: python run_all.py <app folder>
```

Expected output:

```
PASS  test105.py   v1.05 repair tickets ...
PASS  test106.py   v1.06 search and Salesforce IDs
PASS  test107.py   v1.07 core ticket updates, Pacific dates
PASS  test109.py   v1.09 home, favorites, view-as, ...
All suites passed.
```

`run_all.py` never touches the folder you give it: it copies the app to a temp folder, builds demo data with `seed_demo.py`, gives each suite a fresh copy of that database, and deletes everything afterwards. Each suite can also be run alone: `python test109.py <app folder> <a copy of demo.db>` (test106 also takes `salesforce_demo_export.txt`).

How the suites work: they import `app.py` with `CCM_DB_PATH` pointing at the test database, create their test accounts through `testkit.py`, and drive the app with Flask's test client. Every POST sends `Origin: http://localhost`, because the app rejects form posts from other sites. Each prints `FAIL <reason>` lines and ends with `FAILS: <n>`.

**Test accounts are random every run (`testkit.py`, Dec 4, 2026).** The checks talk about people by role labels (`sgascoine` = SuperAdmin, `admin`, `sales`, `shipping`, `repair` = Technician, ...), but none of those is a real login. Each run gives every label a new random username (18 letters, numbers and `-_.~`) and one shared random password (24 letters, numbers and symbols), held only in memory and only in the throwaway database the run deletes. `testkit.install()` swaps labels for the random names on the way into the app and back on the way out, so the checks can still say `'sales'`. Nothing in this folder can be used to sign in to the live site.

In a new suite: after `import app as A, auth` add `import testkit as TK` and `TK.install(A, auth)`; use `TK.PASSWORD` as the password, `TK.conn()` instead of `A.conn()`, and call `TK.remap()` after creating the accounts. If a check inserts a username into the database inside other text (a note like `[sales]`), use `TK.USERS['sales']`.

## Browser check

1. Build demo data and add three random accounts to it (a demo copy only, never the live database):
   ```
   python seed_demo.py demo.db
   python tests/testkit.py . demo.db
   ```
   `testkit.py` prints four lines (`TEST_SA_USER`, `TEST_SALES_USER`, `TEST_TECH_USER`, `TEST_PASSWORD`) — paste them into this terminal (PowerShell on Windows); they last only until it closes.
2. In a second terminal: `$env:CCM_DB_PATH='demo.db'` (PowerShell) or `export CCM_DB_PATH=demo.db`, then `python app.py` (serves http://127.0.0.1:5000).
3. Back in the first terminal: `node screenshots.js http://127.0.0.1:5000 shots` — needs `npm install playwright` and `npx playwright install chromium`.
4. Look through the screenshots, especially the phone ones, and check both console lines say what's expected. Delete demo.db afterwards.

## When you change the app

- **A test now fails because the behaviour was changed on purpose** (example: v1.09 stopped technicians editing a ticket's serial, so test105's "tech can edit model" check was flipped): update the check and say so in the changelog in `claude/HANDOFF.md`.
- **New feature:** add a `test1XX.py` for that version (copy the top of `test109.py` for the setup), add it to `SUITES` in `run_all.py`, ship both in the version's zip (`tests/` folder) and save copies to the project.
- **Demo data changed:** rebuild `demo_inventory.db` with `seed_demo.py` and `walkthrough_inventory.db` with `make_walkthrough.py <app folder> walkthrough_inventory.db`, and deliver them with the update.
