# WardBook: task list

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build WardBook, the small customer and ticket app that the live chat and the support agents reach through MCP.

**Architecture:** One Python app with one SQLite file. The staff pages and the MCP server save through the same module, so the six rules live in one place. Zone, team and contract status are worked out when they are read and never stored.

**Tech Stack:** Python 3.14, FastAPI, Jinja2, SQLAlchemy with SQLite, the official `mcp` library, lark, argon2-cffi, uv, pytest, ruff.

**Spec:** [01-wardbook-design.md](01-wardbook-design.md), approved on 24 December 2026. Read it first. Fields, rules, pages and demo customers are defined there and not repeated here.

**Status:** ready for your review. Nothing is built. This file has no code: tests are described in words, with exact values.

## The eleven tasks

| # | Task | When it is done, you can |
|---|---|---|
| 1 | Project and country list | Look up any country's zone |
| 2 | Customer profiles | Save a profile that follows the rules |
| 3 | Tickets | Save a ticket and see which team it belongs to |
| 4 | Staff accounts, tokens, demo data | Fill an empty WardBook with one command |
| 5 | Sign-in and customer pages | Create a customer in the browser |
| 6 | Ticket pages | Work through your team's tickets in the browser |
| 7 | Query reader | Ask for records the way Salesforce does |
| 8 | MCP server | Connect a real MCP client |
| 9 | Container and README | Start everything with one command |
| 10 | Concurrent users | Record how many people can use the products at a branch at the same time |
| 11 | Modern look | Work in pages that look similar to Salesforce, with every fact in its own field |

In the design's build order, tasks 1 to 4 are step 1, tasks 5 and 6 are step 2, tasks 7 and 8 are step 3, and task 9 is step 4. The owner added task 10 on 25 December 2026. It is built before task 9, so the container includes it. The owner added task 11 on 26 December 2026.

## Global Constraints

- The project folder is `RAG_Agent_Support/wardbook`. It is its own git repository, so private files next to it can't be committed by accident. Commits stay on this computer.
- Only `uv`: `uv add` for packages, `uv run` for everything else.
- FastAPI 0.168, `mcp` 2.4, SQLAlchemy 2.1, lark 1.3, Jinja2 3.1, argon2-cffi 25.1. Three small helpers are added: uvicorn (runs the app), python-multipart (reads forms) and itsdangerous (signs the sign-in cookie).
- Tables and columns are spelled exactly like the objects and fields in the design's section 3, so nothing has to be translated.
- Only `records.py` saves customers and tickets.
- Short files and functions with a one-line docstring. Catch an error only where a person or an agent needs a clear message.
- All dates and times are UTC.
- A task is finished when `uv run pytest` and `uv run ruff check` both pass.

## Files

| File | Job | Task |
|---|---|---|
| `src/wardbook/countries.csv` | Every country with its zone | 1 |
| `src/wardbook/models.py` | The tables, and opening the database file | 1 to 4 |
| `src/wardbook/records.py` | The six rules, and all saving | 2, 3 |
| `src/wardbook/access.py` | Staff passwords and app tokens | 4 |
| `src/wardbook/setup.py` | The `wardbook` command and the demo data | 4, 5 |
| `src/wardbook/web.py`, `templates/`, `static/style.css` | The five pages | 5, 6, 11 |
| `src/wardbook/query.py` | Reads the text of a query | 7 |
| `src/wardbook/mcp_server.py` | The two tools and the token check | 8 |
| `Dockerfile`, `compose.yaml`, `README.md`, `docs/operating.md` | Starting it anywhere | 9 |

## Review Focus

Five things that will happen in real use and that the design doesn't mention. Each has a test in the task shown.

1. **Names with an apostrophe, accents or Arabic letters**, such as "École St. John's". They can be saved, searched and read through MCP (tasks 2, 5, 7).
2. **The same ticket arriving twice at the same moment.** One ticket is saved, and the other call is told it is a duplicate (task 3).
3. **A version typed as "v5.0" or in Arabic digits.** It is refused with a message that shows the right form (task 2).
4. **Ticket text that contains HTML or a script.** It is shown as plain text and never runs (task 6).
5. **The agents calling WardBook by its container name.** The call is accepted. The MCP library refuses it by default (task 8).

## Already proven

Throwaway tests on this computer, 24 December 2026:

- All packages work together on Python 3.14. A Python environment and the database also work on the project's drive.
- The pages and the MCP server run in one app, with our own token check and Salesforce's input names.
- Twelve copies of one ticket sent at once gave one saved ticket and eleven refusals.
- The query rules understood six typical queries and refused seven unsupported ones.
- The recipe for the country list gives 249 countries, each once and with exactly one zone.

---

## Task 1: Project and country list

**Files:** create the project, `models.py`, `countries.csv`, `tests/test_countries.py`.

**Later tasks use:**

| Name | Takes | Gives back |
|---|---|---|
| `Country` table | | `Name`, and `Zone` as "Zone 1", "Zone 2" or "Zone 3" |
| `open_database` | The database file, and optionally another country file | A way to open database sessions. It creates missing tables and brings the country table up to date with the file |

**How the country list is made** (once, by a throwaway script that is not kept):

1. Take the countries and regions from the UN list. Leave out Antarctica, and add Kosovo and Taiwan.
2. Give each its zone by the rule in the design's section 3.
3. Use short everyday names from Unicode's English list, through the `babel` package: "United States", "Syria". Set "Palestine" by hand.
4. Sort by name and ignore accents, so "Åland Islands" is listed under A.

**Tests**

| Check | Expect |
|---|---|
| Count | 249 countries: 57 in Zone 1, 118 in Zone 2, 74 in Zone 3. No name twice |
| United States, Brazil | Zone 1 |
| Egypt, France, Kenya, Lebanon, Syria, Kosovo | Zone 2 |
| Saudi Arabia, United Arab Emirates, Australia, Taiwan, Türkiye, Iraq | Zone 3 |
| Move Iraq to Zone 2 in a copy of the list and open the same database again | Iraq is Zone 2 |

- [x] Create the project with `uv init --package` on Python 3.14 and add the packages
- [x] Write the tests and see them fail
- [x] Make the country list, the `Country` table and `open_database`
- [x] See the tests pass, then commit "feat: project and country list"

## Task 2: Customer profiles

**Files:** extend `models.py`, create `records.py` and `tests/test_profiles.py`.

**Later tasks use:**

| Name | Takes | Gives back |
|---|---|---|
| `Account`, `Asset` tables | | The design's fields. An account also gives its assets |
| `save_account` | Session, the fields, and the account when changing one | The saved account |
| `add_asset` | Session, account, product, version | The new asset |
| `change_version` | Session, asset, version | The changed asset |
| `remove_asset` | Session, asset | Nothing |
| `RecordError` | | An error with `code`, `message` and `fields`. The codes are the design's |

**Decisions**

- `Id` is 18 random letters and digits. Nothing may read a meaning into it.
- Spaces around names are removed, and double spaces become one. A hidden column holds both names without capitals, and the database itself refuses a second row with the same value.
- A version may use only the digits 0 to 9. The usual "any digit" pattern also accepts Arabic digits, so it can't be used.

**Tests**

| Do | Expect |
|---|---|
| Save Nile Crest Hospital, Cairo, Egypt | Zone 2 |
| Contract ending yesterday, today, tomorrow | Expired, Active, Active |
| Leave out the name, branch, country or end date | `REQUIRED_FIELD_MISSING`, naming the field |
| Country "Atlantis" | `INVALID_FIELD` on `BillingCountry` |
| Save "nile  crest HOSPITAL " with " cairo" as well | `DUPLICATE_VALUE` |
| Save "École St. John's", then "ÉCOLE ST. JOHN'S", same branch | Saved, then `DUPLICATE_VALUE` |
| Save Nile Crest Hospital, Dubai | Saved: another branch |
| Add PACS to a branch that has PACS | `DUPLICATE_VALUE` |
| Add the product "LIS" | `INVALID_FIELD` |
| Versions "5.0", " 5.0.3 ", "5.0.3.1123", empty | Saved without the spaces. Empty means no value |
| Versions "5", "v5.0", "5.0.", "5.0.3.1.2", "٥.٠" | `INVALID_FIELD`: "A version looks like 5.0 or 5.0.3.1123" |

- [x] Write the tests and see them fail
- [x] Build the two tables and the functions
- [x] See the tests pass, then commit "feat: customer profiles"

## Task 3: Tickets

**Files:** extend `models.py` and `records.py`, create `tests/test_tickets.py`.

**Later tasks use:**

| Name | Takes | Gives back |
|---|---|---|
| `Case` table | | The design's fields, its account, and its team as text, for example "PACS · Zone 2" |
| `create_case` | Session, the fields by their design names | The new ticket |
| `update_case` | Session, ticket, status, type, resolution | The changed ticket |
| `list_cases` | Session, and optionally product, zone, status | Tickets, newest first |

**When each error is used**

| Code | When |
|---|---|
| `REQUIRED_FIELD_MISSING` | `AccountId`, `Product__c` or `Subject` is missing or empty, or a ticket is closed without a resolution |
| `INVALID_FIELD` | The field doesn't exist, the `AccountId` doesn't exist, or the value is not in its list |
| `INSUFFICIENT_ACCESS_OR_READONLY` | A new ticket tries to set `Id`, `CaseNumber`, `CreatedDate`, `Status` or `Resolution__c` |
| `DUPLICATE_VALUE` | The `EscalationKey__c` is already used |

**Tests**

| Do | Expect |
|---|---|
| Create two tickets in an empty WardBook | 00001001 and 00001002, both Open |
| Create a ticket with every field the agents fill in, with an Arabic chat | Every value comes back unchanged, including `Transcript__c`, `ProductVersion__c`, `Language__c` and `EscalationReason__c` |
| PACS ticket for Cairo, RIS for Dubai, ERP for a branch in the United States | "PACS · Zone 2", "RIS · Zone 3", "ERP · Zone 1" |
| Change that Cairo branch's country to Kuwait | Its ticket is now in "PACS · Zone 3" |
| Upgrade the branch to another version | The old ticket keeps its old version |
| Send the same ticket three times | One ticket, then `DUPLICATE_VALUE` twice |
| Send the same ticket 12 times at once | One ticket and 11 `DUPLICATE_VALUE` |
| Create two tickets without a key | Both saved |
| Create a ticket for a product the branch doesn't have | Saved, because a ticket must never be lost |
| Each case in the error table | The code shown there, naming the field |
| Close without a resolution | Refused, and the status stays the same |
| Reopen a closed ticket | Saved, and the resolution text stays |
| Change the type from Problem to Question | `OriginalType__c` is still Problem |

- [x] Write the tests and see them fail
- [x] Build the table and the three functions
- [x] See the tests pass, then commit "feat: tickets and teams"

## Task 4: Staff accounts, tokens and demo data

**Files:** extend `models.py`, create `access.py`, `setup.py` and `tests/test_setup.py`.

**Later tasks use:**

| Name | Takes | Gives back |
|---|---|---|
| `Staff` table | | `username`, and a product and zone, or all teams |
| `check_password` | Session, username, password | The staff account, or nothing |
| `check_token` | Session, token | The app's name, or nothing |
| `load_demo` | Session, one password | Nothing |

**The `wardbook` command**

| Command | What it does |
|---|---|
| `wardbook add-staff` | Asks for a password and creates an account for one team or for all teams |
| `wardbook new-token` | For `agents` or `live-chat`. Shows a new token once and replaces the old one |
| `wardbook demo` | Loads the demo data. Asks for one password for all its staff accounts |

The database lives in the folder named by the setting `WARDBOOK_DATA`, which is `data` by default and is never committed.

**Demo data the design leaves open**

- Cedarfall General runs PACS 5.0.2.640, RIS 5.0.1.77 and ERP 4.3.1.205.
- Active contracts end one year after loading. The expired one ended 30 days before.
- Ten staff accounts: `pacs1` to `pacs3`, `ris1` to `ris3` and `erp1` to `erp3`, where the number is the zone, and `manager` with all teams.
- Three tickets, in this order:

| Status | Customer | Team | Title | Also shows |
|---|---|---|---|---|
| Open | Harborlight Clinic, Beirut | PACS · Zone 2 | Viewer closes by itself | A chat in Arabic, an unknown version |
| In progress | Nile Crest Hospital, Dubai | RIS · Zone 3 | Worklist shows yesterday's patients | A chat in English |
| Closed | Cedarfall General, Main | ERP · Zone 1 | Invoice export stops at page 2 | A resolution |

**Tests**

| Do | Expect |
|---|---|
| Load the demo | 7 profiles, 10 staff accounts, and the 3 tickets with these teams and statuses |
| Load it again | Refused with "WardBook already has customers", and nothing changes |
| Add a staff account for RIS, Zone 3, with the command | It passes the password check, and its team is RIS, Zone 3 |
| Add the same username again | Refused with a clear message |
| Right password, wrong password, unknown username | Account, nothing, nothing |
| The new token, a made-up token | App name, nothing |
| Make a second token for the same app | Only the second one works |
| Look for the password and the token in the database file | Neither is there, only their hashes |

- [x] Write the tests and see them fail
- [x] Build `access.py`, the two tables, the command and the demo data
- [x] See the tests pass, then commit "feat: staff accounts, tokens and demo data"

## Task 5: Sign-in and customer pages

**Files:** create `web.py`, the templates, `static/style.css` and `tests/test_customer_pages.py`. Extend `setup.py`.

**Later tasks use:** `create_app`, which takes the data folder and gives back the whole app, and the signed-in staff account, which every page can read.

**Addresses:** `/sign-in`, `/sign-out`, `/customers` with a search box, `/customers/new`, and `/customers/` followed by the profile's `Id`.

**Decisions**

- `wardbook serve` starts the app on port 8001.
- The pages work without JavaScript and load nothing from the internet.
- Every change is sent as a form. Scripts can't read the sign-in cookie, and other websites can't use it to send a form (HttpOnly, SameSite=Lax). It lasts 12 hours, and a restart signs everyone out.
- When a rule refuses a change, the page shows the rule's message and keeps what was typed.
- Each text sets its own direction, so Arabic reads right to left.

**Tests**

| Do | Expect |
|---|---|
| Open any page without signing in | Sent to `/sign-in` |
| Sign in with a wrong password, then with an unknown username | The same message both times |
| Create "École St. John's", Main, France, contract ending next year | The profile shows "France (Zone 2)" and Active |
| Open Old Quay Radiology | Expired |
| Create a customer and branch that already exist | The message, with the typed values still there |
| Add PACS 5.0.3.1123, add RIS without a version, change one, remove one | Each change shows. The empty version reads "unknown" |
| Look at "Add product" on a branch with PACS | Offers only RIS and ERP |
| Search "nile", "CAIRO", "egypt", "john's", "ÉCOLE" and an Arabic name | Each finds its customers |

- [x] Write the tests and see them fail
- [x] Build the app, the three pages, the style sheet and `wardbook serve`
- [x] See the tests pass
- [x] Load the demo, open the pages in a browser, wide and narrow, and fix what looks wrong
- [x] Commit "feat: sign-in and customer pages"

## Task 6: Ticket pages

**Files:** extend `web.py` and the templates, create `tests/test_ticket_pages.py`.

**Addresses:** `/tickets` with product, zone and status filters, and `/tickets/` followed by the ticket number.

**Decisions**

- Tickets becomes the first page after sign-in.
- Without a filter, the list shows the person's own team. "All" is a choice of its own, so it can't be confused with "no filter".
- The chat keeps its line breaks, and each line sets its own direction.

**Tests**, on the demo data

| Do | Expect |
|---|---|
| Sign in as `pacs2`, `ris3`, `erp1` | Each sees exactly its own ticket |
| Sign in as `ris1` | "No tickets for this team" |
| Sign in as `manager` | All three tickets |
| As `pacs2`, choose RIS, Zone 3, In progress | The Dubai ticket |
| Look at the list, the ticket and the customer profile | The status shows on all three |
| Move a ticket from Open to In progress to Closed with a resolution | Saved and shown each time |
| Close without a resolution | The rule's message, and the status stays the same |
| Open the Beirut ticket | Every row of the design's ticket table is there. The version reads "unknown" |
| Look at the ticket's form | It can change status, type and resolution. The product is plain text |
| Open a ticket whose summary and chat contain a script tag | The tag shows as text |
| Open a ticket number that doesn't exist | "Not found" |

- [x] Write the tests and see them fail
- [x] Build the two pages, and add the tickets to the customer profile
- [x] See the tests pass
- [x] Check both pages in a browser with the Arabic ticket, wide and narrow
- [x] Commit "feat: ticket pages"

## Task 7: Query reader

**Files:** create `query.py` and `tests/test_query.py`.

**Later tasks use:** `run_query`, which takes a session and the text of a query and gives back Salesforce's answer: `totalSize`, `done` (always true) and `records`. Each record starts with `attributes`, which holds its `type`, followed by the fields that were asked for. It raises `RecordError` when it refuses.

**Decisions**

- Only the design's fields can be read, plus `Id` and `CreatedDate`. Staff accounts, tokens and the hidden name column can't.
- Dates look like 2027-12-31 and times like 2026-12-24T09:30:00.000+0000. An empty field is null.
- The database ignores capitals only for English letters, so WardBook adds its own comparison that also covers letters like é.
- `!=` also finds records where the field is empty.
- Values are handed to the database separately, so text inside quotes can never act as a command.

**Tests**, on the demo data

| Ask for | Expect |
|---|---|
| `Id`, `Name`, `Site` of all accounts, sorted by name | 7 records, Acacia Plains Hospital first |
| `Zone__c` and `ContractActive__c` of Old Quay Radiology | Zone 3, false |
| `Product__c` and `Version__c` of the Dubai branch | PACS 4.2.7.880 and RIS 4.1.2.310 |
| The same for a branch without products | `totalSize` 0 and an empty list |
| `CaseNumber` by `EscalationKey__c` | That one ticket |
| `Type`, `OriginalType__c`, `Account.Name` of tickets that are Closed and created since yesterday | The Cedarfall ticket |
| An account by the name "ÉCOLE ST. JOHN'S" with its apostrophe escaped, and one by an Arabic name | Each found |
| A field that doesn't exist, the hidden name column, a date field compared with a word | `INVALID_FIELD`, naming the field |
| The objects `Staff` and `Contact` | `MALFORMED_QUERY`, naming the object |
| OR, LIKE, IN, COUNT, a query inside a query, DELETE, empty text | `MALFORMED_QUERY`, naming the part it can't use |

- [x] Write the tests and see them fail
- [x] Build the query rules and `run_query`
- [x] See the tests pass, then commit "feat: query reader"

## Task 8: MCP server

**Files:** create `mcp_server.py` and `tests/test_mcp.py`, extend `web.py`.

**The other two products use only this:** the address `/platform/mcp/v1/platform/sobject-mutations` and its two tools.

**Decisions**

- A small token check of our own stands in front of the MCP app and asks the database on every call, so a new token works at once. The library's own check is made for OAuth.
- The library answers only to localhost by default. The setting `WARDBOOK_HOSTS` lists the names it answers to: `localhost`, `127.0.0.1` and `wardbook`, on any port.
- The main app starts the MCP part when it starts. A plugged-in app doesn't start itself.
- An error is a tool result marked as an error. Its text is Salesforce's list in JSON, with `errorCode`, `message` and `fields`.
- `createSobjectRecord` accepts only `Case`.

**Tests**, with a real server on a free port, the demo data and the library's own client

| Do | Expect |
|---|---|
| List the tools | Exactly `soqlQuery` with `query`, and `createSobjectRecord` with `sobject-name` and `body` |
| Read the customer names, then one branch's versions | The demo values |
| Open a PACS ticket for Nile Crest Hospital, Cairo | An `id`, `success` true and an empty `errors` list. A query by its key gives the number. `pacs2` sees it on the tickets page and `ris3` doesn't |
| Send that ticket twice more | `DUPLICATE_VALUE` both times, and still one ticket |
| Create an `Account`, or set `Status` on a new ticket | `INSUFFICIENT_ACCESS_OR_READONLY` |
| Call without a token, then with a wrong one | Refused with 401 |
| Call it as `wardbook:8001`, then as `other.example` | Accepted, then refused |

With an address, a token and the demo password in the settings `WARDBOOK_URL`, `WARDBOOK_TOKEN` and `WARDBOOK_PASSWORD`, the same tests run against that address instead. Task 9 needs this.

- [x] Write the tests and see them fail
- [x] Build the two tools and the token check, and plug them into the app
- [x] See the tests pass, then commit "feat: MCP server"

## Task 9: Container and README

**Files:** create `Dockerfile`, `compose.yaml`, `.dockerignore`, `docs/operating.md`. Write `README.md`.

**Decisions**

- Built from the official uv image for Python 3.14, `ghcr.io/astral-sh/uv:python3.14-trixie-slim`, with the exact locked versions and without the test tools. It runs as a normal user, not as root.
- The service is called `wardbook`, the name the other two products will use. It listens on port 8001.
- The database sits on a named volume, so it survives restarts and updates.
- The README fits on one page: what WardBook is, how to start it, the first setup, the MCP address, how to run the tests, and that real use needs HTTPS in front. The details for running it, such as backup and HTTPS, are in `docs/operating.md`.

**Checks**

| Do | Expect |
|---|---|
| `docker compose up --build` | The sign-in page opens on port 8001 |
| Load the demo and make a token inside the container | Both work as in task 4 |
| Run task 8's tests against the container | All pass |
| Add a customer, stop the container, start it again | The customer is still there |
| Call the MCP address from a second container, by the name `wardbook` | Accepted |
| Copy the project to an empty folder and follow the README | It works without extra steps |

- [x] Write the files
- [x] Run every check in the table
- [x] Commit "feat: container and README"

## Task 10: Concurrent users

Built before task 9.

**Files:** extend `models.py`, `records.py`, `web.py`, `query.py`, `setup.py`, `customer_form.html`, `profile.html` and their tests.

**Decisions**

- `ConcurrentUsers__c` on `Account` is optional and holds one number for each profile. The page calls it "Concurrent users", and shows "unknown" when it is empty.
- Only the digits 0 to 9 count, as for versions. Spaces around the number are removed.
- A database from before this task gets the new column when WardBook opens it. The records in it stay as they are.
- `soqlQuery` reads and compares it as a number. Apps still can't change a profile.
- The demo customers have the numbers in the design's section 8.

**Tests**

| Do | Expect |
|---|---|
| Add a customer with 25 concurrent users | The profile shows 25, also after a restart |
| Add a customer and leave the field empty | Saved. The profile shows "unknown" |
| Edit a profile from 25 to 40, then empty the field | The profile shows 40, then "unknown" |
| Enter 0, -5, 2.5, "many", "٢٥" or 1000001 | `INVALID_FIELD` on `ConcurrentUsers__c`: "Enter a whole number from 1 to 1,000,000." The typed value stays in the form, and the saved number doesn't change |
| Enter 1, then 1000000 | Both saved |
| Two people edit the same profile, and the first one changes this number | The second save is refused, as for the other fields |
| Query `ConcurrentUsers__c` of the Cairo and the Beirut branch | 120 and null |
| Query the accounts with `ConcurrentUsers__c > 30` | Cairo, Dubai and Cedarfall |
| Query `ConcurrentUsers__c = 'many'` | `INVALID_FIELD`, and the message shows how to write a number |
| Open a database that was made before this task, twice | It opens, every record is still there, and the field is empty |
| Look at the form and the profile at 390 and 1280 pixels wide | The field fits and can be read |

- [x] Write the tests and see them fail
- [x] Add the field to the table, the rules, the pages, the query reader and the demo data
- [x] See the tests pass, then commit "feat: concurrent users"

## Task 11: Modern look

**Files:** change `templates/`, `static/style.css` and the page tests. `web.py` only passes on values that a page needs. Nothing changes in the database, the rules, the MCP server or the addresses.

**Decisions**

- The look is the one in the design's section 4, on every page: sign-in, customers, profile, customer form, tickets, ticket and the error pages.
- No JavaScript, no new package, nothing from the internet, and the same Content-Security-Policy. Icons and the contour lines are SVG inside the page.
- The status path is still the three radio buttons of the ticket form. Both "Save ticket" buttons send the same form.
- Products are still added on the profile, after the customer is saved.
- The chat is open when a ticket opens. Staff can close it.
- After Back, a form that changes a record shows the saved values, not an old draft. Otherwise an old draft could replace a newer change without a warning.

**Tests**

| Do | Expect |
|---|---|
| Open a profile with PACS and RIS | Each product has a field "Product" and, under it, a field "Version" |
| Open the Beirut profile and its ticket | The Version field shows "unknown" |
| Open the Cairo profile | Branch, Country, Zone, Contract status, Contract end date and Concurrent users are separate fields |
| Open the Dubai ticket | Customer, Branch, Country, Contract status, Contract end date, Product, Version, Product team, Zone, Name, Email and Language are separate fields |
| Open both lists | Every column holds one fact and has a heading. On a narrow page, each fact shows its label |
| Move a ticket from Open to In progress to Closed with the path, once with each "Save ticket" button | Saved each time. The path marks the current step and the finished ones, also without color |
| Close without a resolution, and save after another person changed the ticket | The same messages as before, and what was typed is still there |
| Look at every page at 390 and 1280 pixels wide, with the Arabic ticket and very long names | Nothing is cut off, overlaps or scrolls sideways. Arabic runs from right to left |
| Use every page with only the keyboard | Everything can be reached, and the focus is always visible, on the path too |
| Measure the contrast | At least 4.5 to 1 for text, and 3 to 1 for the edges of controls and for the focus mark |
| Turn JavaScript off, and watch the network and the console | Everything works. Only WardBook's own address is called, and the browser refuses nothing |
| Leave a ticket, a customer or a version unsaved, change it in a second tab, press Back in the first tab and save | The change from the second tab stays |
| Open both lists with very long names and titles, and with a customer whose country is no longer in the list | The short columns stay readable. The record is shown with the zone "unknown" |
| Run all earlier tests | They pass. A test changes only where it checks the old arrangement, and never gets weaker |

- [x] Write the tests and see them fail
- [x] Change the pages and the style sheet
- [x] See the tests pass, and look at every page, wide and narrow
- [x] Commit "feat: modern look"

---

## Finished when

WardBook starts with one command, and these three work from start to end:

1. A staff member creates a customer with a branch, country, contract and two products.
2. An MCP client reads that branch's version.
3. The same client opens a ticket, the right team finds it in its list, and a staff member moves it from Open to In progress to Closed.
