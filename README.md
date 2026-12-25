# WardBook

WardBook manages customer profiles and support tickets. Staff use the browser. Live chat and support agents connect through MCP.

A customer can have several branches. Each profile describes one branch and lists its installed products. Each branch can have one version per product. Leave the version blank when it is unknown.

WardBook records one optional concurrent user count per profile and does not enforce it. Enter a whole number from 1 to 1,000,000 using digits only (0–9), or leave it blank if unknown.

Sign-in opens your team’s tickets. The ticket’s product and the branch’s current zone determine the team. Filter by product, zone or status to see other teams. Each profile links to its branch’s tickets. Closing a ticket requires a resolution.

The query reader supports SOQL SELECT on Account, Asset and Case, with AND conditions, one ORDER BY and one LIMIT. Assets and tickets can include account fields such as `Account.Name`. Queries return `null` for an empty `ConcurrentUsers__c`.

Run the tests with `uv run pytest` and check style with `uv run ruff check`.

## Setup

Set `WARDBOOK_DATA` to a folder only you can use (default `data`). Keep real data outside the project folder. Staff and demo commands prompt for a hidden password.

- `uv run wardbook add-staff sam RIS 3` creates a login for one team. Replace `RIS 3` with `all` for all teams.
- `uv run wardbook new-token agents` replaces the app’s token and prints it once. Use `live-chat` for the other app.
- `uv run wardbook demo` loads seven branches and three tickets into a database without customers or staff. The ten demo accounts share one password and are not for real use.

Start with `uv run wardbook serve` and open http://localhost:8001. The server listens on all interfaces, so use a private network.

## Connect an app

Use Streamable HTTP at `http://localhost:8001/platform/mcp/v1/platform/sobject-mutations`. Send the token from `new-token` as a Bearer token on every request. Replacing it revokes the old token immediately.

- `soqlQuery` takes a SOQL `query` to read accounts, assets or tickets.
- `createSobjectRecord` takes `sobject-name` set to `Case` and a `body` containing ticket fields. Apps cannot update or delete records.

Find the branch with `SELECT Id FROM Account WHERE Name='Nile Crest Hospital' AND Site='Cairo'`. Use its returned `Id` in this Case body. Generate a unique escalation key for each ticket. If a create call ends without an answer because the server is busy or the connection breaks, send it again with the same escalation key. On retry, `DUPLICATE_VALUE` means the first call saved the ticket.

```json
{"AccountId":"<branch Id>","Product__c":"PACS","Subject":"Images missing","EscalationKey__c":"<unique key>"}
```

Requests allow 2 MiB. Queries allow 16,384 characters and return up to 2,000 records or 1 MiB of data, whichever comes first.
Character limits are 18 for `AccountId`, 80 each for supplied name and email, 255 each for subject, version, language, escalation reason and key, 32,000 for description and 131,072 for chat. Description and chat each allow 2,000 lines.

Set `WARDBOOK_HOSTS` before starting the server to replace the default MCP hosts (`localhost,127.0.0.1,wardbook`). Use comma-separated names without ports. Each name works on any port.
