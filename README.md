# CC Medical Inventory

Internal web app for tracking CC Medical's ultrasound equipment: stock, cores, customer repairs, customers and the product catalog. Built with Python (Flask) and one SQLite database file.

**Status: sandbox.** This repo (`ccmedicalhs/ccmed-inv-sandbox`, forked from `bvcarli2/ccmedical-inventory`) runs on Render's free plan with fake demo data. Real data waits until we move to a paid plan (see the last section).

## What's in the app

The **home page** (click **CC Medical** at the top left of any page) has a big search bar, quick links, counts of what's waiting on you, your **Favorites** (☆ Favorite at the top right of any page) and the records you opened recently.

**The sidebar** (with the CC Medical logo at the top since v1.21) is the same on every page, in the same order, with the current page highlighted. Each group has an icon:

- **Home** (house)
- **Inventory** (box): **+ New Inventory** (receiving; Admins and Shipping), then Inventory, which opens Active stock, with a drop-down to switch to Sold or All. **Loaners**, **Rental**, **Pending** and **Needs Review** show how many items each holds; Pending turns yellow and Needs Review red when they have any.
- **Repairs** (wrench): **+ New Report** (v1.25 as + New repair quote; Admins, Sales, Technicians), **+ New Repair Ticket** (v1.30), **Customer Repairs** (count: open tickets) and **Core Repairs** (count: open cores). v1.30 joined the two lists into one Repairs page; v1.34 splits them again.
- **Reference** (file cabinet): Customers, Product Database.
- **Shipping** (truck): the **Shipping queue**: repairs ready to ship (with a count), repairs returning from a partner (Inbound), items out on loan or rental, and placeholders for stock orders and expected arrivals until the Shipping rework. **Owed cores** and **Vendor returns** (v1.31; not technicians): the count on Owed cores is open ones, red when any is past due.
- **Admin** (gear, Admins only): Users, Admin Mode, Error log (v1.24), Email (v1.29), Import data (v1.27).
- **Account** (person): who you're signed in as, Change password, Email (v1.25), View as, Sign out.

**Top of the sidebar (v1.22):** the logo spans the menu's width; under it, *Inventory Workspace* and the « collapse button. When the menu is taller than the window, its thin scroll bar is on the left edge so it never covers anything.

**Collapsing it (since v1.16):** on a wide screen the « button at the top folds the sidebar into a thin rail of icons; click or hover an icon to open its links beside it. Your browser remembers the choice. On narrower windows and phones the sidebar is a bar of icons across the top; tap one to open its links under the bar. A red dot on the Inventory icon means items need review (yellow: pending).

**Themes (since v1.16):** Light, Dark (blue/black) and OLED (true black, dark blue) are picked in the **Home** page header. The choice is saved to your account, so it follows you to any computer. `theme.py` applies it to every page.

Links a role can't use aren't shown (technicians don't see Loaners or Rental). The total recorded cost of stock (active, and out on loan or rental) is on the **home page for Admins and SuperAdmins** only.

| Area | What it tracks | ID format |
|---|---|---|
| Stock (CC) | Units we own: shelf location, cost, status | `CC-MMDDYY-###` |
| Cores (CR) | Broken units we're fixing to sell, worked through ticket updates; converts to stock when ready | `CR-MMDDYY-###` |
| Customer repairs (RP) | Repair tickets for customer units, run like a helpdesk: 14 stages, team queues, work log | `RP-MMDDYY-###` + RMA # |
| Customers | Customer accounts, contacts, activity log, repair history | `CL-00001` |
| Product Database | Master list of systems, probes and parts | — |
| Users | Staff logins and roles | username |

Every page needs a staff login. Serial numbers are **not** unique keys: a matching serial anywhere shows an alert but never blocks saving, because different manufacturers can share serials.

## Files

| File | What it does |
|---|---|
| `app.py` | Main app: stock list (`/inventory`), receiving, backup/restore, spreadsheet import |
| `home.py`, `home.html` | Home page: search, work tiles, favorites and recent pages |
| `choices.py` | The pick lists: inventory locations and manufacturers (both locked). Edit the lists here to add or rename one |
| `theme.py` | Light / Dark / OLED: the palettes and the colour swap applied to every page for the signed-in person's theme |
| `shipping.py` | The Shipping queue page (a first version until the Shipping rework) |
| `ccmed-logo.svg`, `ccmed-mark.svg` | The company logo (sidebar) and its "C" mark (collapsed sidebar, phones), served at `/assets/` |
| `reports.py`, `report.html` | The Eval report tab on a repair ticket, its printable page (logo watermark, page footer, Print / Save as PDF), photos, Draft / Final / Sent |
| `review.py` | The Needs Review rules (v1.24): which stock items need a person to look at them, and why |
| `errors.py` | What staff see when something goes wrong (v1.24): the /error page, friendly "not found" pages, the Admin error log |
| `history.py` | The stock item's Product history (newest first) and Send to repair |
| `mail.py` | **Email** (v1.29): sending through Microsoft 365, Admin → Email (settings check, test email, sending log), stock request emails |
| `importer.py`, `imports.html` | Admin → **Import data** (v1.27; guided v1.28): the old Excel sheets step by step (nothing saved until the last step), database restore, the import log |
| `loaners.py`, `loaners.html` | **Loaners** (v1.27): loan records, the Loaners list, Loan out and Return |
| `inbound.py`, `inbound.html` | **Expected arrivals** (v1.35): Shipping → Inbound, receiving through + New Inventory |
| `loaners.py` (v1.38 part) | Loaner box on repair tickets, loaners through Shipping → Outbound (`register_ticket_loaners`) |
| `sales.py`, `sales.html` | **Selling stock** (v1.36): Reserved / Not for sale, sales (SL-), Sales page, stock orders in Shipping → Outbound, packing slips, returns |
| `prefs.py`, `prefs.html` | **Customize** on the repair lists (v1.34): each person's stage boxes and columns, saved on their account |
| `signin.py` | **Sign-in security** (v1.33): two-step sign-in for Admins and SuperAdmins (code by email), password reset by email, Admin password reset with a typed confirmation phrase |
| `fixes.py`, `fixes.html` | **Fixing mistakes** (v1.32): edit a stock item after receiving, void / un-void records, permanent delete, Voided records page |
| `owed.py`, `owed.html` | **Owed cores** and **Vendor returns** (v1.31): owed core records with staff reminder emails, cores owed to vendors, returns to vendors for credit |
| `costs.py` | Cost adjustments (Admins): corrects a cost or quoted price with a required reason, keeps the history |
| `cores.py` | Core repairs: ticket updates, statuses, costs, converting to stock |
| `formatting.py` | Pacific-time dates ("Oct 30, 2026"), safe display of rich text notes, work hours, sortable column headers |
| `page_tools.html` | Added to every page: rich text editor, red warning on negative costs, Start/End time totals, the ☆ Favorite button, and the drop-down lists (customers, locations, manufacturers, models) |
| `trix.js`, `trix.css` | Trix rich text editor (open source, MIT licence, by 37signals), served by the app itself |
| `repairs.py` | Customer repair tickets: the stages, who can move each one, queues, work log |
| `search.py` | Search across customers, tickets, stock and cores |
| `sidebar.html` | The one sidebar used on every page: icon groups, counts, highlighting, collapse to icons, top bar on phones |
| `search_box.html` | The search box shown at the top of every sidebar |
| `salesforce.py` | Linking customers to their Salesforce Account IDs (CSV import) |
| `auth.py` | Logins, roles and permissions (`PERMISSIONS`), the Users page, loading staff accounts |
| `clients.py` | Customers pages (their HTML is inside this file) |
| `products.html` | Product Database screens: product list with open requests, a product's stock and details, the admin edit page |
| `product_database.py` | Product Database pages (their HTML is inside this file) |
| `dashboard.html` | Stock list and single-item page |
| `inventory_entry.html` | + New Inventory receiving form |
| `repairs.html` | Repair queue, new ticket and ticket pages |
| `cores.html` | Core list and core page (ticket updates) |
| `seed_demo.py` | Builds `demo_inventory.db` with fake test data |
| `wsgi.py` | Starting point Render uses to launch the app |
| `requirements.txt` | Python packages: Flask, openpyxl, gunicorn, tzdata (time zones), nh3 (cleans rich text) |
| `render.yaml` | **Not used yet.** Settings for the future paid Render plan |
| `.gitignore` | Keeps the database, secrets and spreadsheets out of GitHub |
| `tests/` | The automatic tests (see *Automatic tests* below). Not part of the running site |
| `.github/workflows/tests.yml` | Tells GitHub to run the tests on every change |

## Staff roles

Each account has one or more roles. The full rules are in `PERMISSIONS` in `auth.py` and are checked on the server for every action.

- **SuperAdmin**: everything, plus Admin accounts and database backups. Restoring a file that contains accounts replaces the accounts too.
- **Admin**: all inventory, customers, catalog and settings, linking customers to Salesforce, restoring the database (data only; accounts are kept). Manages Sales, Shipping and Technician accounts.
- Admins and SuperAdmins also run **Import data** (v1.27).
- Admins, SuperAdmins, Sales and Shipping see and edit **Owed cores** and **Vendor returns** (v1.31); technicians don't.
- Fixing mistakes (v1.32): Admins, SuperAdmins and Shipping edit a stock item's typed details (serial, DOM, condition, notes); only Admins and SuperAdmins change its list fields (manufacturer, model) and void or un-void records; only SuperAdmins delete permanently.
- **Sales**: customers, repair tickets, repair pricing and approvals, inventory lookups and purchase costs; writes repair reports while they're drafts and fills in the quote (v1.25).
- **Shipping**: receiving, shelf moves, repair tickets, shipping repairs back (Ready to Ship to Shipped) and closing them once shipped.
- **Technician**: repair evaluation and repair work, ticket updates on repairs and cores (can enter parts costs but not see amounts), shelf moves, opening their own repair tickets (assigned to themselves). Can read the Product Database, Active and All lists, but has no Sold, Loaners or Rental lists; a single record still opens from search results or a serial alert. On a repair ticket a technician edits eval findings, location, assignment and updates; serial, model, part number, manufacturer, customer and RMA corrections are for Shipping, Sales or Admin. No costs or prices.

**View as (SuperAdmin):** the *View as…* menu at the bottom of the sidebar shows the app exactly as an Admin, Sales, Shipping or Technician account would see it. A yellow box shows while it's on; *Back to SuperAdmin* switches back.

There is always at least one active SuperAdmin, and nobody can change their own access.

**Loans (v1.27):** SuperAdmins, Admins, Sales and Shipping lend stock items out, edit loans and mark them returned; technicians don't see loans.

## Loaners (since v1.27)

Every loan is a record (LN-00001): the customer, the sales rep, the estimate number, the stock item and its serial, the day it went out, an optional due date, the day it came back, and notes, with a log of every change.

- **Loaners** in the sidebar (Inventory group) lists the loans: Open first, longest out at the top, with how many days each has been out; a loan past its due date is in red. Tabs for Returned, Archived and All, and a search box (customer, serial, model, estimate # or LN-). The sidebar count is the number of open loans.
- **Lending an item:** open the stock item and use **Loan out** (customer, rep, estimate #, due date, notes). The item moves to the Loan location and shows as On loan.
- **Getting it back:** open the loan and use **Mark returned**, picking the shelf it goes back to. The item is Active on that shelf again, and the move shows in its Product history.
- A customer's page has a **Loaners** tab, and a stock item's page shows its open loan and earlier ones.
- Loans brought in from the old Loaners sheet keep the sheet's details; a loan that was still open after more than 6 months comes in as **Archived**.

## Owed cores and vendor returns (since v1.31)

Three trackers that replace the old owed-cores and returns sheets, in the sidebar's Shipping group. Each works like Loaners: a list with status tabs and a search, and a record page with its details, the next step, an Edit box and a log of every change.

- **Owed cores** (OC-00001): a customer owes us a core, e.g. after an exchange. Customer, item, serial, optional repair ticket (RP- code or RMA), PO #, RMA #, the day it was owed and an optional due date. Add one with **+ New owed core** at the top of the list. Open ones are listed first, owed longest at the top; past the due date is in red.
- **Reminder emails, staff only:** the customer's sales rep and the Admins get an email 15 days and 30 days after the day it was owed, and a final one on the due date (or 45 days after it was owed when there's no due date). Each goes once. Nothing is ever emailed to the customer. The list shows when each was sent (like the old 15 day / 30 day / Final EM columns), and they can be ticked by hand on the record (unticking one sends it again when due). Emails need Admin → Email set up. The check runs at most once an hour when someone uses the site, so on the free plan (which sleeps) reminders can be late; on the paid plan they're on time.
- **Mark received** when the core arrives; Admins and Shipping can open a core repair ticket (Needs Repair) for it at the same time. **Close without the core** needs a reason (e.g. the customer paid for it). Either can be reopened with a reason.
- **Vendor returns** has two tabs. **Cores owed to vendors** (VO-00001): we owe a vendor our old core; Open → **Mark shipped** (tracking # required) → Closed. **Returns to vendors** (VR-00001): parts or probes sent back for credit; Open → Mark shipped → **Mark credited** (credit memo # required) or Close without credit. Either can link to one of our stock items or cores by its CC- or CR- code.
- Records brought in from the old sheets keep the sheet's details; one still open after more than 6 months comes in as **Archived**.

## Signing in, passwords and two-step sign-in (since v1.33)

- **Two-step sign-in for Admins and SuperAdmins:** after the password, the app emails a 6-digit code to the account's email; type it to finish signing in. A code works for 10 minutes and 5 tries; **Send a new code** works every 30 seconds. Tick **Don't ask again on this browser for 30 days** on your own computer (changing your password ends it). Other roles sign in with their password only.
- An Admin or SuperAdmin account **needs an email address** (Users page, or the 5th part of its line in the staff accounts file), or it can't sign in.
- Two-step sign-in is on whenever email is set up (Admin → Email); the Users page says whether it's on. In an emergency (email broken and nobody can sign in), set `CCM_TWO_STEP=off` in Render → Environment; remove it again afterwards.
- **Forgot your password?** on the sign-in page: type your username or work email and the app emails a link to choose a new password (works once, for 30 minutes; at most 3 an hour). It needs email set up and an email on the account; otherwise ask an Admin.
- **Admin reset** (Users page → **Reset password**): type the three random words shown to confirm; the app makes a temporary password of random words and shows it once. Give it to the person; they must choose their own password when they next sign in. Admins reset Sales, Shipping and Technician accounts; SuperAdmins reset anyone; nobody resets their own here (use Change password).

## Loaners on repair tickets (since v1.38)

- **+ New Repair Ticket** has a **Customer needs a loaner** tick. The ticket's **Loaner** box shows it (yellow while none is picked)
  and has the same switch, so it can be set or cleared later.
- **Loan out a stock item** in the Loaner box (Admin, Sales, Shipping): pick a CC- item in stock (items marked *Not for sale*,
  e.g. kept as loaners, are listed first; reserved items and items in repair aren't offered), optional due date and notes.
  It becomes a loan record (LN-) for the ticket's customer, linked to the ticket, and the item is On loan.
- The loaner waits in **Shipping → Outbound → Loaners to ship** (with its shelf) until Shipping enters the carrier and tracking
  and clicks **Shipped**; the loan and the ticket's work log both get the line.
- When the repaired unit has shipped back and the loaner is still out, the ticket's Loaner box turns red ("get the loaner back")
  and the **Loaner** column on Customer Repairs shows **get it back** (the column can be hidden with Customize). Mark the loaner
  returned on its LN- page as before.

## Also in v1.38

- The sales rep gets an email when their sale ships (staff only).
- Receiving a stock item for a product with an open stock request ticks off the oldest request (the requester gets the usual email).
- Expected arrivals past their date are red on Shipping → Inbound, with an **Arrivals overdue** tile on Home.

## Selling stock (since v1.36; Sales page since v1.37)

- **For sale:** every item in stock (Active) is for sale. Exceptions show as a second pill in the stock list:
  **Reserved** (held for a customer, with a rep and an optional "hold until" date; expired holds are marked) and
  **Not for sale** (with a reason: loaner, demo, parts...). A reserved item can't be sold to anyone else or loaned out;
  a Not for sale item can't be sold but can still be loaned.
- **Sales page** (sidebar, Inventory group; Admin and Sales) holds everything, in three panels:
  - **Record a sale:** pick the item (type its CC- code, model or serial; only items for sale are offered), customer,
    price, sale date, invoice # (can be added later), customer PO, rep, ship to (blank = the customer's shipping address),
    and **Ship it** or **Customer picks it up**. The item becomes Sold and the sale gets a code (SL-00001).
  - **Reserve or mark Not for sale:** pick the item, then the customer (and rep, hold-until date) or the reason.
  - **Record a return:** pick the sold item (only items in a sale that isn't returned are offered), the reason and the
    shelf it goes back to. An unshipped sale is cancelled the same way. The item is in stock again; the sale is kept, marked Returned.
  - Below: the sales list (**My sales** or **Everyone**; Sales see their own by default), and every Reserved / Not for sale
    item with a **Clear** button.
- The item's page only shows a read-only **Sale** line (sold as / reserved for / Not for sale) once there is one.
- Prices and invoice numbers are only shown to Admin and Sales.
- **Shipping → Outbound:** stock orders and customer repairs ready to ship each have a quick **Shipped** form (carrier +
  tracking). For a repair it posts the ticket update and moves the ticket to Shipped. Stock orders also have the
  **Packing slip** (never shows a price). Pick-up sales skip this step. One **Recently shipped** list covers both.
- Every step shows in the item's Product history.

## Expected arrivals (since v1.35)

**Shipping queue → Inbound** lists what's on its way to the office, so receiving is a confirmation instead of typing everything again.

- **+ New expected arrival** (Admins, Sales, Shipping): a **Purchase (PO)** from a vendor (PO #, one line per model: CC stock or CR core, manufacturer, model, quantity, unit cost for cost roles) or a **Customer repair** a customer is shipping in (customer, RMA or the next one on receiving, model, serial). Add the expected date, carrier and tracking if known. Each gets a code like `EA-00001`.
- **Receive** (Admins, Shipping) on the arrival opens **+ New Inventory** with one row per unit still expected, filled in. Add serials and shelves, remove rows that didn't come, and save. The arrival shows **Part received** until everything is in, then **Received**, with links to the new codes. A customer repair becomes its repair ticket.
- **Cancel** needs a reason. Edits (PO, dates, tracking) are logged.
- **Also coming back** on the same tab: open loans, open owed cores and cores at a vendor (received on their own pages), plus repairs returning from a partner.

**Reopening a closed repair ticket** (Admins) needs a reason since v1.35; it goes in the work log ("Reopened. Reason: …").

## Fixing mistakes (since v1.32)

Each stock item, core, repair ticket and customer page has a **Fix a mistake** box (only for the roles below).

- **Edit a stock item after receiving:** Admins, SuperAdmins and Shipping correct what was typed at receiving: serial, DOM, condition and notes. Manufacturer and model come from the lists, so only Admins and SuperAdmins can change those (Shipping sees them greyed out). A reason is always required, and every change shows in the item's **Product history** ("Serial changed: A → B by …, Reason: …"). Location still changes through Transfer, cost through Adjust cost.
- **Void** (Admins, SuperAdmins), for a record entered by mistake: a reason is required. The record keeps its data and still opens by link, with a red **Voided** banner, but it drops out of lists, counts and search, can't be picked (a voided customer isn't in the customer boxes), and nothing on it can be changed. Voiding is refused while the record is in use: a customer with open repairs, open loans, open owed cores or open stock requests; a stock item on an open loan or in repair. **Un-void** (with a reason) puts it back exactly as it was.
- **Delete permanently** (SuperAdmins only): only a voided record, after typing its code (e.g. `CC-120126-004`); refused while other records point at it (a loan, a core, a repair ticket, a report…). Its own moves, log lines and contacts go with it. A copy is kept in the delete log.
- **Admin → Voided records** lists everything voided (open one to un-void it) and the delete log.

## Import data (since v1.27; guided import since v1.28)

**Admin → Import data** (Admins and SuperAdmins) is the one place to bring data in: the old **Excel sheets**, or a whole **database file** (.db: a backup from this site, or `demo_inventory.db`). Restore database moved here from Admin Mode in v1.28.

**Start:** pick Excel sheets or Database file, choose the file(s), and leave **Take a safety snapshot first** ticked. Unticking it asks "Skip the safety snapshot?", and **Yes, skip it** unlocks after 5 seconds (fine for demo data, never for real data). A database restore then works as before: the file is checked and replaces all current data; accounts are kept (when an Admin restores, always).

**Excel sheets: a guided import. Nothing is saved until the last step.**

1. **Overview.** Each tab is matched to what it holds, from the file name and its columns: ultrasound stock, other (non-ultrasound) stock, cores on shelves, customer repairs at vendors, our items at vendors, loaners, customer owed cores, cores owed to vendors, returns to vendors (v1.31). Change the match, or leave a tab out. Summary tabs (Count, Analysis) are left out. On the owed-cores tab, anything in the 15 day / 30 day / Final EM columns counts as that reminder already sent, so the app won't send it again. Tiles show the rows that are **✓ ready**, the **⚑ check** ones (yellow: "Do you mean …?", a missing cost, an old record), the **⚑ problems** (red: left out unless fixed) and tabs with **no changes** (yellow: every row is already in the app; is it the latest file?).
2. **One step per tab**, in a set order (stock → cores on shelves → customers → repairs at vendors → our items at vendors → loaners) so later sheets link to what earlier ones bring in:
   - **Issues** at the top, each with its choice: **Import it** or **Leave this row out**. Red problems are left out (fix them in the sheet and upload again, or add them by hand later).
   - **Fields and a sample:** each sheet column and the field it fills, with the first rows of the sheet underneath, plus what each location value means (SOLD, LOANER, PENDING, a shelf, or keep as typed). Tick **The fields and samples look right** to go on. Column choices are remembered for the next import.
   - **Every row**, filterable by ✓ / ⚑ / ⚑: New, Archive (closed, or open for more than 6 months), Link (added to a record already here), Already here, Problem or Left out, with the reason.
3. **Customers:** every customer name in the sheets once. The same name written differently is one customer; for a close name the app asks **"Do you mean …?"** (Yes is ticked only for near-identical spellings). A name that's only a number is created with a note to check. Answers are remembered for the next import.
4. **All issues:** every ⚑ across all tabs in one list, with the same choices.
5. **Review & import:** what each tab will add, link, archive or leave out. **Take snapshot and import** takes the snapshot (if it was left on), then imports every tab at once. If anything fails, nothing is saved. The snapshot can be downloaded from the upload's page; to undo an import, restore it under Import data → Database file. There's no undo button.

**Importing again:** the app wins. A row that's already in the app is never changed; where the sheet and the app disagree (a different shelf, say), the difference is listed in the **Import log** (Differences). The manufacturer is worked out from the model when a sheet doesn't have one, serial numbers are pulled out of barcode text, and vendor names spelled different ways become one.

## Needs Review (since v1.24)

Every stock item is checked against these rules, at start-up (so also after a restore) and after every saved form. An item that breaks any of them is listed under **Needs Review** (it keeps its own status, so a loaned item still shows under Loaners too), its page has a red box saying why, and the list's Review Flags column shows the reasons. Fix the problem and it leaves the list by itself.

- **Status or location:** no status or one that isn't a stock status; no location, or one that isn't on the list (old ones like R1, B1/R2); status and location disagree (On loan but on a shelf); a sold item that still has a shelf location.
- **Missing information:** no serial; no manufacturer (items from the old spreadsheet take it from their catalog product), one that isn't on the list, or one spelled differently from the list; no model; model not in the Product Database, or its catalog product was deleted or retired.
- **Cost:** missing, $0.00 or negative (high costs are left alone).
- **Same serial twice:** the same serial (ignoring spaces and capitals) on more than one unsold stock item from the same manufacturer.

Pending items keep their own Pending list and aren't checked. Items whose status is "Needs review" are listed as before.

## When something goes wrong (since v1.24)

- If a page crashes, you land on **Something went wrong** with a reference code like `ERR-1129-1623-3178`, links back, and nothing technical on screen. Send the code with what you clicked. Admins see every crash under **Admin → Error log** (who, when, which page, and the details); the same entries are in Render's Logs.
- A missing page or record ("Repair ticket not found") or a link opened the wrong way shows a normal page with the sidebar instead of bare text.
- A repair ticket at a stage the app doesn't know (an old import or a typo) still opens, with a red **Unknown stage** note. It sits in the Admin queue, and only an Admin can move it, with Status update → *Admin: any stage*.

## Repair tickets

Each customer repair is a ticket with one owner at each stage, like an IT helpdesk. The stage tells you whose turn it is, and each team has its own queue.

| Stage | Whose turn | Next |
|---|---|---|
| Received | Repair team | In Evaluation, or At Partner |
| In Evaluation | Repair team | Eval Complete, or Unrepairable |
| Eval Complete | Sales (adds pricing) | Awaiting Approval (warranty tickets go straight to Approved) |
| Awaiting Approval | Sales (on hold) | Approved, or Declined |
| Approved | Repair team | In Repair, or At Partner |
| In Repair | Repair team | Repair Complete, Waiting on Parts, or Unrepairable |
| Waiting on Parts | Repair team (on hold) | In Repair |
| Repair Complete | Sales | Ready to Ship |
| Ready to Ship | Shipping | Shipped, or In Repair (send to a tech for inspection) |
| Shipped | Admin / Shipping (either can close it; Admin adds the invoice #) | Closed |
| Closed | — | Admin can reopen |
| At Partner | Sales (on hold) | Eval Complete, Returning from Partner, Shipped, or Ready to Ship |
| Returning from Partner | Shipping | Ready to Ship, or In Repair (inspection) |
| Declined | Sales | Ready to Ship (returned free) |
| Unrepairable | Sales | Closed (exchanged), or Ready to Ship |

- **One Ticket update box (since v1.17, like the core page):** day worked on, Start and End time (the Total in hours fills in by itself, e.g. 1.75 hrs), the update in rich text, parts cost, additional cost, an optional link (a OneDrive report, photos), and a **Status update** drop-down that moves the ticket on. Everything is optional, but something has to be filled in. The ticket shows the total time logged.
- **Moving a ticket:** the Status update drop-down lists only the stages your role can move it to (it's the team whose turn it is); Admins also get "Admin: any stage", including reopening a closed ticket. Every move, update and edit goes in the ticket's work log with who and when; an update that also changes the stage is one entry.
- **Shipping a repair:** choosing **Shipped** asks for the carrier (UPS, FedEx, USPS, DHL, Freight, Courier, Customer pickup, Hand delivered, Other) and the tracking number (not needed for pickup or hand delivery). Both are saved on the ticket with a link to the carrier's tracking page, and listed under **Recently shipped** on the Shipping queue for 14 days. Shipping, Sales and Admins can correct them under Ticket details.
- **Partner (outsourced) repairs (since v1.20):** before approval, At Partner → **Eval Complete** brings the partner's evaluation back to Sales to quote. After approval the drop-down offers the ways back instead: **Returning from Partner** (coming back to the office; asks for the partner's carrier and tracking number) or **Shipped** (the partner ships straight to the customer). Sales or Shipping can make those moves. A second evaluation is still possible under "Additional eval / re-quote". Returning tickets are listed on the Shipping queue's **Inbound** tab; when one arrives Shipping moves it to Ready to Ship, or to In Repair if a tech should inspect it first (Ready to Ship can also go to In Repair for an inspection).
- **Repair partner (v1.27):** Ticket details has a **Repair partner** section with the partner (vendor) and our PO to them, for tickets At Partner (and any ticket brought in from the old outsourced-repairs sheet). Shipping, Sales and Admins can change them; changes are logged.
- **Tracking at a glance:** a ticket with tracking shows it under the guide text, with links, and an **Edit tracking** link that jumps to the fields in Ticket details (corrections are saved with Save details and logged).
- **Repair report (Eval report tab; laid out like the office's Probe Repair Quotation since v1.25):** in the order of the office spreadsheet:
  - **Customer** (company, address, contact, email from the customer record; repair number = RMA; **P.O. #**, blank prints "N/A"; date) and **Part information** (part number, description from the Product Database, serial, manufacturer), all filled in by themselves.
  - **Report type:** **Inspection checklist** (Pass / Fail and a findings note for Physical condition, Membrane/Lens, Cable/Strain Relief, Connector, Airscan, plus up to 4 extra rows) or **Findings write-up** (one box, for systems, parts or anything the checklist doesn't fit). Switching keeps what was typed.
  - **Reported problem** (starts from the intake notes) with up to 4 customer-supplied photos; up to 4 photos of testing. Photos print on page 2 with earlier repairs on the same serial.
  - **Service options** (one free-text box, was "Recommendation") and **Estimated ship date**.
  - **Signed quote goes back to:** tick **Use my email** (your account's email) and/or type email addresses separated by `;`. They print as "Please sign and email to: …". Shared addresses (repair@, sales@, admin@) keep people's names off the quote.
  - **Quote** (Sales and Admins only): **Include the quote**, **Quote amount** (the ticket's quoted price; prints as Cost estimate), **Total cost** (our cost, never printed; the ticket's parts + additional costs are shown as a guide), **Terms** (from the customer's payment terms) and QuickBooks estimate #. Technicians never see this box or prices.
  - Technicians, Sales and Admins write it (Sales while it's a draft); everyone else can read and print it.
- **+ New Report (v1.25, renamed from + New repair quote in v1.30):** in the sidebar's Repairs group. One form with the customer and equipment plus the whole report: it opens the repair ticket (moved to Eval Complete, the reported problem saved as its intake notes) and writes its report, then opens the report so you can add photos and print. A problem (an unknown customer, a used RMA) brings the form back with everything typed.
- **Your email (v1.25):** the first time you sign in you're asked for a work email (a shared one is fine); skip it if you like. Change it any time from **Email** under your name in the sidebar; Admins can also set it on the Users page.
- **Printing the report:** **Preview & print / PDF** opens a letter-size page titled **Probe Repair Quotation** (System / Part for those catalog types) with the quote, or **… Repair Evaluation** without it: CC Medical logo and watermark, purple section bars like the office sheet, the signature block ("Your signature below authorizes CC Medical to proceed with the repair", Approved by / Date) when the quote is included, CC Medical's address at the bottom. Since v1.26 the page has no margin of its own, so the browser adds no header or footer (page title, date and time, web address, "1 of 2"); the watermark shows through the purple bars; and the report form is in the same order as the printout (photos last, they print on page 2). Choose **Save as PDF** in the print window. It always prints light, whatever your theme. Sales and Admins can also print with or without the quote from the print page.
- **Draft, Final, Sent:** a report is a **Draft** (DRAFT shows on the print) until Sales or an Admin clicks **Mark final**; **Sent to customer** records who sent it and when. Each step goes in the work log. A final report is locked for technicians; Admins can still edit it or **Reopen as draft**. The Eval report tab and the queue show the report's status.
- **Reports to write:** technicians and Admins have a Home tile and a queue tab listing tickets In Evaluation or Eval Complete without a final report.
- **Eval summary:** the Ticket details box that used to be Eval findings is now a short plain-text **Eval summary** for Sales (one or two lines). A new report's Findings start from it.
- **Closing:** choosing **Closed** shows the resolution picker ("Work it out for me" by default). Since v1.19 **Shipping can close a Shipped ticket** as well as Admins, since they handle the last step; Recently shipped on the Shipping queue marks tickets that aren't closed yet. Admins can still add the invoice number after a ticket is closed.
- **The queue** can be sorted by any column (click the header; click again to reverse). It opens longest-in-stage first and has a Received date column.
- **On hold** stages don't turn yellow or red.
- **RMA numbers** are created automatically (RMA-10001, ...) if left blank; the field can also hold a partner's RMA.
- **Closed tickets** record a resolution: Repaired, Warranty, Declined, Exchanged, or Returned unrepaired.
- **My tickets** shows repairs assigned to you plus repairs for customers you own as sales rep. The Sales rep and Assigned tech filters show anyone else's.
- Databases from before v1.05 are upgraded automatically: Open Repairs becomes Received, Evaled becomes Eval Complete, QC becomes In Repair, Completed becomes Closed.

## + New Repair Ticket (since v1.30)

One form for both kinds of repair; pick **Customer repair** or **Core repair** at the top.

- **Customer repair:** the customer's unit (customer, RMA, equipment, received date, tech, intake notes), as before. Every role can open one.
- **Core repair, one of our stock items** (Admin, Sales, Shipping): type a serial, CC- code or model and pick the item; the product, make and serial come from its record. Say what's wrong. It's the same as **Send to repair** on the item's page: a core ticket linked to the item, the item moves to the Repair location, and its repair costs are added when it's returned to stock. Sold items aren't offered, and an item already in repair is greyed out.
- **Core repair, a new core** (Admin, Shipping: the people who receive): a unit bought broken that isn't in stock yet: manufacturer, model, serial, location, purchase cost, notes. It starts in Needs Repair, like a CR row on + New Inventory.
- **Customer Repairs** and **Core Repairs** are separate sidebar links again (v1.34); core repairs are at `/repairs?type=core`, and old `/cores` links still work.
- **Customize** (v1.34, both lists): tick which stage boxes and which columns show, then **Save layout**; **Show everything** puts it back. It's saved on your account, so it follows you to any computer (on the free plan it resets when the data is wiped). The first column (the ticket or core code) always shows.

## Core repairs

A core is worked like a ticket. Technicians post **ticket updates**: the day worked on (today by default), optional Start and End times (Total in hours is worked out for you), the update itself in a rich text box (bold, numbered and bulleted lists), parts cost, additional cost, and a status change. Updates are signed with the technician's name automatically; Admins can post on a technician's behalf.

| Status | Meaning |
|---|---|
| Needs Repair | Waiting for a technician |
| In Repair | Being worked on |
| Waiting on Parts | On hold until parts arrive (doesn't age) |
| On Hold | Paused for another reason, including cores we can't fix right now (doesn't age) |
| Ready for Stock | Fixed and tested; the update that sets it is the QC sign-off |
| Converted to Stock | An Admin converted it into a CC stock item carrying the full cost |
| At Vendor | Out at a repair vendor (doesn't age). The core page's **At vendor** box holds the vendor, our PO and the vendor's RMA (v1.27) |
| Archived | Brought in from the old sheets as history: closed on the sheet, or still open after more than 6 months (v1.27). Can't be changed |
| Returned to Stock | A stock item that was sent to repair is back on a shelf (same item and ID), with the repair costs added to its cost |

**Sending stock to repair (since v1.15):** on a stock item's page, Admin, Sales and Shipping can **Send to repair** with a short reason. That opens a core repair ticket linked to the item and moves the item to the Repair location (its status doesn't change; the page shows "In repair" with a link). Technicians work it like any core. At Ready for Stock an Admin clicks **Return to stock** and picks the shelf: the same item goes back with the repair costs added to its cost. One open repair per item at a time. Customer units come in as customer repair tickets as before.

## Product history

Every stock item's page has a **Product history**, newest first, under a "Now" line (status, location, and any open repair):
received (who, when, shelf; or the core it came from), every core ticket update, conversion, shelf moves (who and why), sends to repair and returns, cost changes (only for roles that see costs), old repair records from before v1.15, and customer repair tickets with the same serial **and** the same product, which are most likely this unit coming back from a customer. Those tickets also link back to the stock item. A record with only the same serial (a different product) stays a yellow warning, because serials repeat across manufacturers. The core a stock item was converted from is shown as **Came from**, not as a duplicate serial.

The core list can be sorted by any column and shows hours logged. Technicians can enter costs but never see amounts or totals; the cost summary is for Sales, Admin and SuperAdmin. Cores in the old QC status become In Repair automatically.

## Drop-down lists, locations and manufacturers

Every customer, location, manufacturer and model field is a type-to-search drop-down drawn by the app (since v1.14), so it looks and works the same in every browser and on phones. It opens when you click or type, ignores capitals and spaces, shows 8 rows and then scrolls. Arrow keys move, Enter picks (it doesn't save the form), Esc closes. The browser's own autofill is switched off on these fields. The location and manufacturer lists live in `choices.py`.

- **Customers** are looked up live, so a customer added in another tab shows up without refreshing. Each row shows the name, the sales rep and the CL- number. Leaving the box with exactly one match fills it in (it flashes green). With no match the box turns red ("No customer by that name") and the save button greys out; with several it asks you to pick one. People who can add customers see **+ Add new customer** at the bottom of the list (opens in a new tab). The server checks the customer again when you save.
- **Model / Product** suggests products from the Product Database (name, manufacturer, type), narrowed to the manufacturer you picked. Picking one fills in a blank manufacturer and ties the stock item straight to that product. You can still type a model that isn't in the catalog: on + New Inventory a yellow note warns it won't appear on a product page, and a stock (CC) item saved that way goes to **Needs review** (Loan/Rental items keep their status but get the same review note). Once the product is added to the Product Database, the item links to it and leaves Needs review by itself.
- **Nothing typed is lost:** if + New Inventory, a new repair ticket or Request this item finds a problem when you save, the form comes back with everything you entered and a message saying what to fix (on + New Inventory the item is outlined in red).

- **Locations** must come from the list: A1–A4, B1–B4, C1–C4, T1, UG, 2D, Loan, Rental, Repair, ACER, LEN, INT, PBO, F3, F4, F5 (the core shelves, v1.27). Anything else turns the field red and greys out the save button, and the server refuses it too. Typing in lower case is fine (`a1` is saved as `A1`).
- **Loan and Rental** also set a stock item's status (On loan / Rental); moving it to any other location makes it Active again. They're only offered for stock (CC) items, and technicians can't move items to or from them. Cores and repair tickets use the other locations.
- **Repair** is a single location for now; it can be split into racks later by adding them to the list.
- **Manufacturers** are a fixed list too (since v1.11): GE, Philips, Canon/Toshiba, SonoSite, BK, Siemens/Acuson, Samsung, and since v1.27 Stryker, Olympus, Ventec and BD (the non-ultrasound equipment). Common variants ("Cannon", "Toshiba", "Acuson", "Fujifilm SonoSite") are saved with the list's spelling; any other make is refused, so a wrong manufacturer can't end up on a record. To receive a make that isn't listed, add it to `MANUFACTURERS` in `choices.py` first. The field can still be left blank.
- Records saved before v1.10/v1.11 keep their old location or manufacturer until someone changes that field.

## Notes and costs

- **Rich text:** every note and description box (ticket updates, repair intake notes, eval findings, customer notes and activity, product descriptions and requests) is a rich text editor. Ctrl+B / Ctrl+I work, and numbered or bulleted lists continue when you press Enter. Notes are stored as HTML and cleaned of anything unsafe every time they're shown. Older plain-text notes still display normally.
- **Adjusting a cost (Admin, SuperAdmin):** a stock item's cost, a core's purchase cost, the parts or additional cost on one core update, and a repair's quoted price can each be corrected on the record's page. A reason is required; the old and new amounts, who and when are kept with the cost. On a stock item it's one **Cost** box: the current cost, every change, and (for Admins) the Adjust form. Sales sees the box without the form; technicians and Shipping don't see it. A converted core is adjusted through its stock item.
- **Sorting:** the stock list, repair queue and core list sort by clicking a column header.
- **Unsaved changes:** ticket updates (repairs and cores), + New Inventory and the new repair ticket form ask before you leave the page with something typed in them.
- **Long tables (v1.22):** on wide screens the inventory, repair queue, core, product and customer lists scroll inside the page so the column headers stay in view; the row under the mouse is highlighted.
- **Copy buttons (v1.22):** a small copy icon next to ticket / item / core IDs, RMA numbers, serial numbers and tracking numbers copies them for an email, QuickBooks or a carrier site (in tables the icon shows when you point at the cell).
- **Messages (v1.22):** confirmations like "Saved" or "Update posted" pop up in the top right corner and fade after a few seconds (point at one to keep it). Warnings and problems stay until you close them with ×.
- **Search shortcut:** press **/** on any page to jump to the search box.
- **Costs:** a negative or non-numeric cost turns the field red with a warning and greys out the form's submit button until it's fixed. The server also refuses negative costs.

## Dates

Every date is shown in Pacific time as **Oct 30, 2026**; work logs and updates add the time (**Oct 30, 2026 · 2:15 PM**). Dates are stored in UTC.

## Product Database and stock requests

- **Product list**: every model with how many are **Available**, **On loan / rental** and **Sold**, filtered by search, manufacturer, type and "in stock only". The review status column is for Admins.
- **A product's page** opens on **Stock**: the units we have, in three groups (Available, On loan / rental, Sold), each narrowed by location or serial and sorted by location, serial or newest. **Details** holds the manufacturer description, specs, OEM part numbers, compatibility and history. Admins use **Edit product** for all changes. Technicians only see what's available.
- **Linking units to products**: each stock item is tied to its catalog product when its model matches the product's name (e.g. "GE C1-6-D REFURB" → GE C1-6-D). This happens on start-up, when items are received and when the catalog changes. The + New Inventory model box suggests catalog models, and each item's page links its product.
- **Request this item** (on a product's page) asks for one unit (no quantity since v1.30), with an optional customer and note. **Request a product** (v1.30) at the top of the Product Database page does the same from the list: pick the product, add a note if you like, Send request. Requests are listed at the top of the Product Database page until someone ticks **Done**: an Admin, the person who asked, or the customer's sales rep. Recently closed requests can be shown again. Since v1.29 a new request is **emailed** to Admins (Sales too until v1.30), and the person who asked gets an email when it's ticked off (see *Email*). (Closing automatically when a unit is received is planned.)
- **Product types:** Ultrasound systems, Ultrasound probes, Parts / accessories, and since v1.27 **Patient monitoring / Other** (the non-ultrasound equipment).
- **Suggest a new product** is for adding models or OEM part numbers to the catalog; Admins approve these in Admin Mode.

## Email (since v1.29)

The app sends email from one Microsoft 365 shared mailbox, through Microsoft Graph. The Microsoft side is set up once by a 365 admin (shared mailbox, app registration, send permission limited to that mailbox); the app's settings are Render environment variables (below).

- **Admin → Email** (Admins, SuperAdmins): which settings are set (the `client secret` is never shown), when the secret expires, **Send a test email** (if it fails, Microsoft's reason is shown with a plain-language hint), who gets notification emails, and a **sending log** of everything sent, failed or skipped.
- **What's emailed so far:** stock requests (to Admin and SuperAdmin accounts with an email; since v1.30 not Sales) and its closing (to the person who asked). Emails are sent in the background, so a slow or failed send never holds up or breaks the page.
- **Staging guard:** unless `CCM_MAIL_MODE` is `live`, every subject starts with `[STAGING]` and email only goes to addresses that belong to active staff accounts, so a demo customer can never be emailed. The sandbox stays in staging mode.
- **Staff emails** come from each account (Users page, or Email in the account menu).
- **Secret expiry:** with `CCM_MAIL_SECRET_EXPIRES` set, Admins get a red Home tile 30 days before the secret runs out. Make a new `client secret` in Entra and update Render before then, or email stops.

## Search

The box at the top of every sidebar searches customers (name, CL- number, Salesforce ID, phone, email), repair tickets (ticket, RMA, serial, customer, model), stock and cores. Serials match with or without spaces.

- **Suggestions** appear as you type; use the arrow keys and Enter, or click one.
- **Enter** with nothing highlighted runs the full search. If only one record matches, or one matches exactly (a full ticket number, serial or CL- number), it opens that record directly with a note saying so.
- **Several matches** (for example "San Diego") open a results page grouped into customers, repair tickets, stock and cores. "See all results" at the bottom of the suggestions always shows that page.
- Technicians don't see customers in search, matching their other permissions.

## Customers and Salesforce

Salesforce stays the system for customers, contacts and tasks; this app owns inventory and repairs. Each customer keeps its own CL- number and also stores its **Salesforce Account ID** (15 or 18 letters and digits, starting with 001). The ID must be unique per customer.

- **One at a time:** Customers → open a customer → Edit → *Salesforce account ID*.
- **In bulk (Admins):** Customers → **Link to Salesforce** (also in Product Database → Admin Mode). Upload a Salesforce report exported as CSV with **Account Name** and **Account ID** columns. The preview shows which customers will be linked, which are already linked, IDs that would change, names with no match, and bad rows. Nothing is saved until you click *Link selected customers*. Each link is recorded in the customer's history.
- **Open in Salesforce:** set `CCM_SALESFORCE_URL` (for example `https://yourcompany.lightning.force.com`) and each linked customer page gets an *Open in Salesforce* link.
- Keep real customer lists off the free sandbox. The demo data has fake IDs (`001DM…`), and `tests/salesforce_demo_export.txt` is a fake export (CSV text) for testing the import.

## How the live site works (Render free plan)

GitHub is the master copy of the code. Render rebuilds the site automatically every time a change is committed to `main`.

### Updating the site

1. On GitHub, open the repo and choose **Add file → Upload files**.
2. Drag in the changed files (they replace the old ones) and commit to `main`.
3. In Render, watch the deploy log until it shows gunicorn "Listening" (a few minutes).
4. On GitHub, check the commit's mark: a green ✓ means every test passed, a red ✗ means one failed (click it to see which).

### Automatic tests

Every change on GitHub runs the full test kit in `tests/` (GitHub Actions, about 5–10 minutes). The tests build fake demo data, make throwaway accounts with random names and passwords, click through every page as every role and try to break each form; nothing touches the live site. To run them on your own computer: `python tests/run_all.py` from the repo folder. Details are in `tests/README.md`.

### Render settings

The service was created with **New → Web Service** (not Blueprint, because `render.yaml` asks for a paid plan).

| Setting | Value |
|---|---|
| Instance type | Free |
| Build command | `pip install -r requirements.txt` |
| Start command | `gunicorn wsgi:application --workers 1 --threads 4 --timeout 120` |
| Health check path | `/healthz` |
| Environment variables | `PYTHON_VERSION` = `3.12.7`, `CCM_SECRET` = a long random string |

Leave `CCM_DB_PATH` unset on the free plan.

### Free plan limits: data gets wiped

The free plan has no permanent disk. After about 15 idle minutes the site sleeps, and the database is erased on wake-up and on every deploy.

- **Demo data** must be re-uploaded: sign in as SuperAdmin or Admin, go to **Import data → Database file** and upload `demo_inventory.db`.
- **Favorites, recent pages and cost adjustments** are in the database too, so they reset with it.

Never enter real customer or inventory data while on the free plan.

## Demo data

```
python seed_demo.py
```

This builds `demo_inventory.db`: 67 stock items, 8 cores, 21 repair tickets (every stage and path), 11 customers, 28 products a loan record for each item on loan (v1.27), and 3 owed cores and 4 vendor returns (v1.31; every reminder on them already marked sent, so restoring the demo data emails no one), all fake. It has no user accounts, so restoring it keeps the current logins.

## Run it on your own computer (Windows)

1. Install Python 3.10 or newer from python.org (tick "Add Python to PATH").
2. Open Command Prompt in this folder and install the requirements:
   ```
   pip install -r requirements.txt
   ```
3. Create your first account (a SuperAdmin; it asks for a password of 10+ characters):
   ```
   python app.py create-admin yourname
   ```
4. Start the app, then open http://127.0.0.1:5000:
   ```
   python app.py
   ```

To import an existing inventory spreadsheet (sheet named "Location"):

```
python app.py import "C:\path\to\inventory.xlsx"
```

## Backups

A SuperAdmin can download the whole database from **Product Database → Admin Mode → Download database backup**. SuperAdmins and Admins replace it under **Import data → Database file** (v1.28; it was `/admin/restore`); when an Admin restores, the site's current user accounts are always kept and any accounts in the file are ignored. A safety snapshot of the current data is downloaded first; that's ticked by default. For demo data you can untick it: a second "Skip the safety snapshot?" step appears, and its **Yes, skip it** button unlocks after 5 seconds. Without the snapshot you land on Home with a summary of what was restored (for example "69 stock items, 22 repair tickets, 8 cores"). Restores are listed with the Excel uploads under Recent imports and restores.

## Optional settings (environment variables)

| Variable | What it does |
|---|---|
| `CCM_SECRET` | Key that signs login sessions. Set it on Render so logins survive restarts |
| `CCM_DB_PATH` | Where the database file lives (default: `inventory.db` next to `app.py`) |
| `CCM_INITIAL_ADMIN_USER` / `CCM_INITIAL_ADMIN_PASSWORD` | Creates a first SuperAdmin when the site has no users |
| `CCM_SALESFORCE_URL` | Your Salesforce address, e.g. `https://yourcompany.lightning.force.com`; adds *Open in Salesforce* links on customer pages |
| `CCM_MAIL_TENANT_ID`, `CCM_MAIL_CLIENT_ID`, `CCM_MAIL_CLIENT_SECRET`, `CCM_MAIL_FROM` | Email through Microsoft 365 (v1.29): the `Directory (tenant) ID`, `Application (client) ID`, `client secret` and the shared mailbox address. All four are needed; set them in Render only |
| `CCM_MAIL_SECRET_EXPIRES` | The `client secret`'s expiry date (`YYYY-MM-DD`), so Admins are warned 30 days ahead |
| `CCM_MAIL_MODE` | `staging` (default: `[STAGING]` subjects, staff addresses only) or `live` (the real site) |
| `CCM_TWO_STEP` | `off` turns two-step sign-in off for everyone (v1.33; emergency use only) |
| `CCM_SECURE_COOKIES` | `1` (default) sends login cookies only over HTTPS. `python app.py` turns this off for local use |

## What stays off GitHub

The repo is public, so `.gitignore` keeps out the database (`*.db`), the secret key, the staff accounts file, all spreadsheets (`.xlsx`, `.xls`, `.csv`) and the pre-import snapshots (`backups/`). Email settings live only in Render.

## Later: moving to a paid plan

Before real data goes in, the site moves to a paid Render plan with a permanent disk. `render.yaml` already describes that setup (Starter plan, 1 GB disk at `/var/data`, database at `/var/data/inventory.db`). At that point:

1. Create the service from **New → Blueprint** using `render.yaml`, or add a disk to the existing service and set `CCM_DB_PATH=/var/data/inventory.db`.
2. Restore the real data under **Import data → Database file**.
3. Optionally add a custom domain through Cloudflare: a CNAME record pointing to the `onrender.com` address, set to DNS only until Render verifies it.
