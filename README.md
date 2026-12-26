# WardBook

Staff manage customer profiles and tickets in a browser. Product and version have separate fields, and ticket status appears as steps. Live chat and support agents read records and open tickets through MCP.

## Start with Docker

Run `docker compose up --build -d` in the project folder. Wait a few seconds, then open http://localhost:8001. If port 8001 is busy, stop the service using it and try again.

**Real use requires HTTPS.** Use plain HTTP only on this computer or on a Docker network where you trust every container. Use HTTPS across any other network.

## First setup

Choose one command below. Enter a password when prompted. Your typing stays hidden. Use one line with at least one non-space character. Both commands finish silently on success.

- **Try the demo** with `docker compose exec wardbook wardbook demo`. It requires an empty database with no customers or staff. Sign in as `manager` for all teams. The nine team accounts are `pacs1`, `pacs2`, `pacs3`, `ris1`, `ris2`, `ris3`, `erp1`, `erp2` and `erp3`.
- **Create staff** with `docker compose exec wardbook wardbook add-staff sam RIS 3`. This creates the login `sam` for RIS in zone 3. Choose PACS, RIS or ERP and zone 1, 2 or 3, or replace `RIS 3` with `all` for all teams.

**With the default Compose project name, every copy on this computer shares the same Docker volume.** Adding staff leaves all ten demo accounts active with their shared password. Before real use, remove the demo with `docker compose down -v`. This deletes all data. Run the start command again and create staff in the empty database.

## Connect an app

Create one token per app. Never create tokens in a recorded terminal. Save it privately when it appears. Each command prints the token once and immediately revokes that app’s previous token.

```sh
docker compose exec wardbook wardbook new-token agents
docker compose exec wardbook wardbook new-token live-chat
```

Use Streamable HTTP and send the Bearer token in `Authorization` on every request.

- This computer — `http://localhost:8001/platform/mcp/v1/platform/sobject-mutations`
- Docker network `wardbook_default` — `http://wardbook:8001/platform/mcp/v1/platform/sobject-mutations`

See the [operating guide](docs/operating.md) for HTTPS, settings, app examples, limits, backups, restores and updates.

## Development

With uv and Python 3.14, run `uv run pytest` for tests and `uv run ruff check` for style. The [developer instructions](docs/operating.md#development) cover running without Docker and testing a live demo.
