# WardBook: design

Product 1 of 3. A mini Salesforce that exists only to serve the support agents.

**Status:** approved on 24 December 2026. Nothing is built. The task list is in [01-wardbook-tasks.md](01-wardbook-tasks.md).

## 1. What it does

1. Your support staff create **customer profiles** in a web page: customer name, branch name, country, products with their versions, and whether the service contract is still active.
2. The agents **read a profile** through MCP, so they search the manual of the right version.
3. The agents **open a ticket** through MCP when a human is needed. It goes to the support team for that product and zone, and staff move it from Open to In progress to Closed.

If a feature doesn't serve one of these three, it is not in WardBook.

**The name.** A ward book is the register a hospital ward keeps: who is here, what they have, what was done. WardBook keeps the same for customers. Other options: Chartroom, Caseload.

## 2. How it fits

```
 support staff            live chat sign-up        support agents
      | web pages                | MCP                   | MCP
      v                          v                       v
 +-- WardBook (one small app) ---------------------------------+
 |   5 pages                          2 MCP tools              |
 |        \                            /                       |
 |              same rules for both sides                      |
 |                         |                                   |
 |                 one database file                           |
 +-------------------------------------------------------------+
```

## 3. The customer profile and the ticket

Three objects, with Salesforce's own names. Names ending in `__c` are fields we add, which is also how Salesforce marks them.

### Customer profile

**Account: one branch of a customer**

| On the page | Field | Notes |
|---|---|---|
| Customer name | `Name` | Required |
| Branch name | `Site` | Required. A customer with a single site uses "Main". Salesforce labels this field "Account Site" |
| Country | `BillingCountry` | Required. Picked from a list, so it is always spelled the same |
| Zone | `Zone__c` | Worked out from the country. Nobody types it |
| Service contract | `ContractEndDate__c` | Required. The page shows **Active** up to and including this date, and **Expired** after it |
| | `ContractActive__c` | Yes or no, worked out from the date. This is what the agents read |
| Concurrent users | `ConcurrentUsers__c` | Optional. How many people can use the products at this branch at the same time. A whole number from 1 to 1,000,000, typed by staff. Empty means unknown. WardBook doesn't count users or limit them |

A customer with three branches has three profiles, because each branch can run different versions and can be in a different zone.

**Asset: a product at that branch**

| On the page | Field | Notes |
|---|---|---|
| | `AccountId` | The branch it belongs to |
| Product | `Product__c` | PACS, RIS or ERP |
| Version | `Version__c` | For example 5.0.3.1123 or 5.0. **It decides which manual the agents search.** Empty means unknown, and the agents ask the person |

### Zones and teams

Each product has its own technical support team in each zone. That makes nine teams, such as "PACS · Zone 2".

| Zone | Covers |
|---|---|
| Zone 1 | North, Central and South America, and the Caribbean |
| Zone 2 | Africa, Europe and the Levant |
| Zone 3 | The GCC, the rest of Asia, Australia and the Pacific |

**From country to zone.** We use the UN's country list, which gives each country a region:

- Americas is Zone 1. Africa and Europe are Zone 2. Asia and Oceania are Zone 3.
- The UN counts the Levant as Asia, so six countries are moved to Zone 2 by hand: Cyprus, Israel, Jordan, Lebanon, Palestine and Syria.
- Kosovo (Zone 2) and Taiwan (Zone 3) are not on the UN list, so we add them.
- Türkiye and Iraq are in Zone 3, because the UN counts both as Asia. Moving one means changing one line in the country list.

I ran this rule over the whole UN list (248 entries) on 24 December 2026. Every entry gets exactly one zone except Antarctica, which we leave out. All six GCC countries land in Zone 3.

**From ticket to team.** WardBook puts each ticket in the list of one team: the ticket's product plus the branch's zone. The agents never choose a team. Correcting a wrong country on the profile moves its tickets to the right zone.

**Which product.** The agents settle this before they open a ticket. Each person works with one product, and if it is unclear which product has the problem, the agents ask the person. WardBook only stores the answer.

**Staff accounts.** Each has a username, a password and a team. A manager can have all teams. Anyone can look at another team's tickets by changing the filters.

### The same names in the live chat sign-up

The live chat sign-up has the same two fields, customer name and branch name. It reads them from WardBook, so a person can only choose a customer and branch that exist here. The person also picks the one product they work with, from the products that branch has. The live chat then keeps the profile's `Id`, so correcting a name later doesn't break anyone's account.

In real use only the hospital's own IT creates these accounts. Our sign-up page stands in for that step.

WardBook stores no people. The live chat keeps its own users.

### Ticket

**Case**

| On the page | Field | Notes |
|---|---|---|
| Ticket number | `CaseNumber` | Automatic |
| **Status** | `Status` | **Open**, **In progress** or **Closed**. A new ticket is Open |
| Customer and branch | `AccountId` | Required. Link to the profile |
| Written by | `SuppliedName`, `SuppliedEmail` | From the person's live chat account |
| Product and version | `Product__c`, `ProductVersion__c` | Set by the agents and not changed here. The product is required. The version is the one on that day, because the branch may upgrade later |
| **Team** | | The product plus the branch's zone, for example PACS · Zone 2. Worked out, never typed |
| Title | `Subject` | Required |
| Summary | `Description` | Written by the AI. The engineer reads this first |
| Chat | `Transcript__c` | Patient data masked. If the AI can't write a summary, this is what the engineer gets |
| Type | `Type` | Question or Problem. An engineer can correct it |
| | `OriginalType__c` | What the agents decided, never edited. Comparing it with `Type` shows how often the classifier is wrong |
| Why a ticket | `EscalationReason__c` | `not_grounded`, `recursion_limit`, `llm_unavailable` and so on. The agents own this list |
| | `EscalationKey__c` | Unique per escalation, so a retry can't create a second ticket |
| Language | `Language__c` | For example `ar`. Lets you check quality per language |
| Resolution | `Resolution__c` | How it was solved. Later feeds the agents' test questions |

The agents fill in everything on a ticket except the number, the status and the resolution. Every record also gets an `Id` and a `CreatedDate`.

### Six rules

1. Customer name and branch name together are unique. Capital letters and extra spaces make no difference.
2. A branch has each product once, so the agents always get one clear version.
3. A version is 2 to 4 numbers with dots, or empty.
4. The country comes from the list, and every country has exactly one zone.
5. The same `EscalationKey__c` is never saved twice.
6. Closing a ticket needs a resolution. A closed ticket can be reopened by changing its status.

## 4. The pages

| Page | What staff do there |
|---|---|
| Sign in | Username and password |
| Customers | Search by customer, branch or country, or add a new profile |
| Customer profile | Edit the names, the country, the contract, the concurrent users, the products and versions. See the branch's tickets |
| Tickets | Opens on your own team's tickets. Filter by product, zone and status to see any other team's |
| Ticket | Read the summary and chat, change the status, correct the type, write the resolution |

### The look

WardBook stands in for Salesforce in a demo, so its pages look similar to Salesforce. The owner approved this look on 26 December 2026.

- **Frame:** a white top bar with WardBook's own mark and the staff account, a row of tabs, a blue band, and white cards on light grey.
- **Record header:** each record opens with its icon, its name and its most important fields side by side.
- **One label for each fact.** A small label stands above its value. Two facts never share a line: Version is its own field under Product, and the same goes for country and zone, contract status and end date, name and email, product team and zone, customer and branch.
- **Status path:** Open, In progress and Closed are three arrow-shaped steps. Staff choose a step and save the ticket.
- **Products:** PACS is violet, RIS is teal and ERP is amber, each with its own icon. The name is always written next to it.
- **WardBook's own character:** thin contour lines in the blue band, like the outlines in a medical scan. Everything else stays quiet.
- **Not copied:** Salesforce's logo, icons and font. WardBook has its own mark and icons, and uses the computer's own fonts.

```
 [W] WardBook                                        (M) manager  Sign out
 Support   Tickets  [Customers]
 ==========================================================================
 | [icon] Customer                                       [Edit customer] |
 |        Nile Crest Hospital                                            |
 | Branch   Country   Zone     Contract status   Contract end date   Concurrent users |
 | Cairo    Egypt     Zone 2   Active            31 Dec 2027         120              |

 | Products                        [Add product] |  | Tickets             |
 | | Product          | | Product          |     |  | CT studies not ...  |
 | | PACS             | | RIS              |     |  | Ticket number       |
 | | Version          | | Version          |     |  | 00001042            |
 | | 5.0.3.1123       | | 5.1.0.96         |     |  | Status              |
 | | Edit version     | | Edit version     |     |  | In progress         |
 | | Remove           | | Remove           |     |  |                     |
```

```
 | Tickets                                                                |
 | Product [PACS v]     Zone [Zone 2 v]     Status [All v]  [Filter tickets] |
 | Ticket number  Title                    Customer     Branch  Product  Zone    Status      |
 | 00001042       CT studies not arriving  Nile Crest   Cairo   PACS     Zone 2  In progress |
```

```
 | [icon] Ticket 00001042                                                 |
 |        CT studies not arriving                                         |
 | Customer   Branch   Product   Version      Zone                        |

 |  Open  >  In progress  >  Closed                        [Save ticket]  |

 | Summary                                |  | Update ticket             |
 | Chat                                   |  |   Type, Resolution        |
 | Details: product, version, product     |  |   [Save ticket]           |
 |   team, zone, language, name, email,   |  | Customer: name, branch,   |
 |   type, original type, why a ticket,   |  |   country, contract       |
 |   escalation key, resolution           |  |   status, end date        |
```

Arabic text is shown right to left. An empty version shows as "unknown".

## 5. The MCP server

Same address path, tool names and inputs as Salesforce's own **SObject Mutations** server, which can read and write records but never delete them.

- **Address:** `/platform/mcp/v1/platform/sobject-mutations`
- **Access:** one secret token for each connected app, the agents and the live chat. Created at setup and stored only as a hash.
- **Allowed with a token:** read the three objects, create a Case. Nothing can change a customer, or a ticket's status or team, from outside.

| Tool | Input | Gives back | Used to |
|---|---|---|---|
| `soqlQuery` | `query` | Matching records | Read customers, branches, versions, contracts, tickets |
| `createSobjectRecord` | `sobject-name`, `body` | The new record's id | Open a ticket |

**The query format.** Salesforce's read tool takes one line of text that says which records you want. The format is called SOQL and looks like SQL. WardBook reads that line with ordinary code. There is no AI model in WardBook, and the lines themselves are fixed in the agents' code.

WardBook understands only the part of SOQL that section 6 needs: choose fields, one object, conditions joined with AND (`=`, `!=`, `<`, `>`, `<=`, `>=`), one sort, one limit. Text matches ignore upper and lower case, as in Salesforce. A product or a ticket can also show its customer's fields, such as `Account.Name`. Anything else returns an error that names the unsupported part.

**Errors** use Salesforce's format: a code, a message and the fields. We need five codes: `MALFORMED_QUERY`, `INVALID_FIELD`, `REQUIRED_FIELD_MISSING`, `DUPLICATE_VALUE`, `INSUFFICIENT_ACCESS_OR_READONLY`.

### Same as Salesforce, and where it is simpler

| | WardBook | Real Salesforce |
|---|---|---|
| Object and tool names, tool inputs | Same | Same |
| Tools | 2 | 6 on this server |
| Sending tickets to teams | Built in: product plus zone | Queues and assignment rules that an admin sets up |
| Sign-in | One token per app | A person signs in through the browser. No machine login exists |
| Shape of the answers | Salesforce's REST format | Its MCP page describes the outputs only in words, so check this first if you switch |

To move to real Salesforce later: change the address, add the browser sign-in, and create our `__c` fields, the three ticket statuses and the nine team queues there. The tool calls and queries stay.

## 6. How the other two products use it

| Moment | Call | If WardBook fails |
|---|---|---|
| Someone signs up in the live chat | `soqlQuery`: customer names, branch names, and the products that branch has | Sign-up is not possible until WardBook is back |
| A chat starts | `soqlQuery` twice: the branch and its contract, then its products and versions. Remembered for the whole chat | Ask the person for the version and continue |
| A human is needed | `createSobjectRecord` for a Case, then `soqlQuery` for its number so the chat can show it | Retry up to 3 times with the same key. `DUPLICATE_VALUE` means the ticket is already there |
| Quality check, on a schedule | `soqlQuery` on tickets: `Type` against `OriginalType__c`, and resolutions of closed ones | Try again at the next run |

Four rules for the agents' side:

1. Fixed steps make these calls. The language model never chooses the customer, the version or the team, and never writes a query.
2. The customer and branch always come from the signed-in person.
3. Names are escaped before they go into a query, because a name can contain an apostrophe.
4. Patient data is masked before anything is sent to WardBook.

## 7. How it is built

One small Python app, one container, one database file.

| Part | Choice | Why |
|---|---|---|
| App and pages | Python 3.14, FastAPI 0.168, Jinja2 3.1 | Pages come from the server, so there is no separate frontend |
| MCP | Official `mcp` library 2.4 | Speaks the current MCP version (July 2026) and the older one |
| Database | SQLite with SQLAlchemy 2.1 | No database server to run |
| Query reader | lark 1.3 | Reads the text of a query by a few fixed grammar rules. Not an AI model |
| Passwords | argon2-cffi 25.1 | |
| Tools | uv, pytest, ruff | |

```
wardbook/
  README.md
  Dockerfile, compose.yaml
  src/wardbook/
    models        the three objects and the staff accounts
    records       create, update and the six rules, used by pages and MCP
    countries     the country list, with a zone for each
    access        staff passwords and app tokens
    query         reads the text of a query
    mcp_server    the two tools and the token check
    web           the five pages
    setup         staff accounts with their team, app tokens, demo data
    templates/, static/
  tests/
```

**Notes for the builder**, all seen in a throwaway test on 24 December 2026:

- The input name `sobject-name` has a hyphen. The `mcp` library supports this with a field alias.
- A small token check of our own stands in front of the MCP app. The library's own check is made for OAuth.
- The library answers only to localhost until other host names are listed. Without that, the agents' container is refused.
- The main app has to start the MCP part itself. A plugged-in app doesn't start on its own.
- Declare the full type of a tool's result, or clients receive text only and no structured data.

## 8. Demo customers

Invented hospitals. Each profile tests a different path in the agents.

| Customer | Branch | Country | Zone | Products and versions | Contract | Concurrent users | Path it tests |
|---|---|---|---|---|---|---|---|
| Nile Crest Hospital | Cairo | Egypt | 2 | PACS 5.0.3.1123, RIS 5.1.0.96 | Active | 120 | Normal answer, in Arabic |
| Nile Crest Hospital | Dubai | United Arab Emirates | 3 | PACS 4.2.7.880, RIS 4.1.2.310 | Active | 45 | Same customer in another zone, older versions, upgrade question |
| Clinique Beaulac | Main | France | 2 | RIS 5.1.0.96 | Active | 30 | French |
| Cedarfall General | Main | United States | 1 | PACS, RIS and ERP | Active | 80 | All three experts |
| Harborlight Clinic | Beirut | Lebanon | 2 | PACS, version empty | Active | unknown | A Levant country. The agents must ask for the version |
| Acacia Plains Hospital | Main | Kenya | 2 | PACS 3.8.9.200 | Active | 12 | No manual for this version, so a ticket |
| Old Quay Radiology | Perth | Australia | 3 | PACS 5.0.1.900 | **Expired** | 15 | Contract no longer active |

The versions are placeholders until we know which manuals you have.

Three demo tickets come with them, each with a different status and for a different team, so the ticket pages and filters can be checked before the agents exist. There is also one demo staff account per team, and one with all teams.

## 9. Build order

Each step ends with something you can check before the next one starts.

| Step | We build | Done when |
|---|---|---|
| 1 | The three objects, the six rules, the country list, the demo data | Each rule has a passing test, every country has one zone, and the seven profiles and three tickets load |
| 2 | The five pages | You create a profile with a country, a contract and two products. Each demo ticket opens in its own team's list, and you move one from Open to In progress to Closed |
| 3 | The MCP server | A real MCP client lists the customer and branch names, reads a version and opens a ticket, which appears in the right team's list. A wrong token is refused. The same ticket sent three times gives one ticket |
| 4 | Container and README | It starts with one command, and step 3's check passes against it |

The detailed tasks for each step are in [01-wardbook-tasks.md](01-wardbook-tasks.md).

## 10. Choices I made for you

| Choice | Instead of | Why |
|---|---|---|
| Staff enter the contract's end date | An Active switch set by hand | Nobody has to remember to switch it off |
| One number of concurrent users per branch | One per product | The owner asked for one number per profile, on 25 December 2026 |
| One contract date per branch | One per customer, or one per product | It sits with the rest of the profile. For a customer-wide contract, enter the same date on each branch |
| Copy Salesforce's tool names | Our own tool names, or a free Salesforce org | Our own names would tie the agents to WardBook. A real org would not be your own product |
| 2 tools | All 11 Salesforce tools | Nothing needs more yet. Others can be added later under the same names |
| Read Salesforce-style queries | A simple "get profile" tool of our own | It is how Salesforce's own server reads data. The simple tool is less to build, but the agents' reads would have to be rewritten for real Salesforce |
| One token per app | Salesforce's browser sign-in | Far less to build |
| SQLite | PostgreSQL | One file is enough for this size |
| Product and zone decide the team | Salesforce's queues and assignment rules | Nothing to set up, and correcting a country moves its tickets |
| "Sent to a team" means it appears in that team's list | An email to the team | Far less to build. Email can be added later |
| The UN's country list | A list of our own | Ready made, and it fits your zones with one exception, the Levant |

## 11. Left out on purpose

Add these only when the agents or the live chat need them: records for people, addresses and phone numbers, opening tickets by hand, moving a ticket to another team by hand, deleting profiles, ticket comments, priorities, ticket owners, email alerts, staff roles, reports, import and export, change history.

Old tickets for training the classifier are not stored here either. The agents' plan will load them from a file.

## Sources

- [SObject Mutations server](https://developer.salesforce.com/docs/platform/hosted-mcp-servers/references/reference/sobject-mutations.html)
- [Salesforce MCP security rules](https://developer.salesforce.com/docs/platform/hosted-mcp-servers/guide/security-best-practices.html)
- [Account](https://developer.salesforce.com/docs/platform/object-reference/references/standard-objects/object-account.html), [Case](https://developer.salesforce.com/docs/platform/object-reference/references/standard-objects/object-case.html) and [Asset](https://developer.salesforce.com/docs/platform/object-reference/references/standard-objects/object-asset.html) fields
- [UN country list](https://unstats.un.org/unsd/methodology/m49/overview/)
- [MCP changes, July 2026](https://modelcontextprotocol.io/specification/2026-07-28/changelog)
