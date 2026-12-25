# WardBook

WardBook manages customer profiles and support tickets. Staff use the browser. MCP access for live chat and support agents is planned.

A customer can have several branches. Each profile describes one branch and lists its installed products. Each branch can have one version per product. Leave the version blank when it is unknown.

Sign-in opens your team’s tickets. The ticket’s product and the branch’s current zone determine the team. Filter by product, zone or status to see other teams. Each profile links to its branch’s tickets. Closing a ticket requires a resolution.

The query reader supports SOQL SELECT on Account, Asset and Case, with AND conditions, one ORDER BY and one LIMIT. Assets and tickets can include account fields such as `Account.Name`.

Run the tests with `uv run pytest` and check style with `uv run ruff check`.

## Setup

Set `WARDBOOK_DATA` to a folder only you can use (default `data`). Keep real data outside the project folder. Staff and demo commands prompt for a hidden password.

- `uv run wardbook add-staff sam RIS 3` creates a login for one team. Replace `RIS 3` with `all` for all teams.
- `uv run wardbook new-token agents` replaces the app’s token and prints it once. Use `live-chat` for the other app.
- `uv run wardbook demo` loads seven branches and three tickets into a database without customers or staff. The ten demo accounts share one password and are not for real use.

Start with `uv run wardbook serve` and open http://localhost:8001. The server listens on all interfaces, so use a private network.
