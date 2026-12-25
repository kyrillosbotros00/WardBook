# WardBook

Staff manage customer profiles and tickets in a browser. Live chat and support agents read records and open tickets through MCP.

## Start with Docker

Run `docker compose up --build -d` in the project folder. Open http://localhost:8001.

## First setup

Choose one. Enter a nonblank, single-line password at the hidden prompt. **Success prints nothing.**

- **Demo** — `docker compose exec wardbook wardbook demo` needs an empty database (no customers or staff). Sign in as `manager`. All ten accounts share your password. Never use them for real work.
- **Staff** — `docker compose exec wardbook wardbook add-staff sam RIS 3` creates `sam`. Choose PACS, RIS or ERP and zone 1–3, or replace `RIS 3` with `all` for all teams.

Save each token privately. It prints once. Reissuing immediately revokes that app’s previous token.

```sh
docker compose exec wardbook wardbook new-token agents
docker compose exec wardbook wardbook new-token live-chat
```

Keep one profile per branch. Leave unknown versions or counts blank. Concurrent users (1–1,000,000, digits 0–9) is informational. Product and current branch zone determine the team. Closing a ticket requires a resolution.

## Connect an app

Use Streamable HTTP. Send a Bearer token in `Authorization` on every request.

- Local — `http://localhost:8001/platform/mcp/v1/platform/sobject-mutations`
- On `wardbook_default` — `http://wardbook:8001/platform/mcp/v1/platform/sobject-mutations`

Pass this `query` to `soqlQuery`. Use the demo branch’s `Id` as `AccountId`.

```sql
SELECT Id FROM Account WHERE Name='Nile Crest Hospital' AND Site='Cairo'
```

Mask patient data. For `createSobjectRecord`, set `sobject-name` to `Case`. Give each escalation a unique key in `body`.

```json
{"AccountId":"<branch Id>","Product__c":"PACS","Subject":"Images missing","EscalationKey__c":"<unique key>"}
```

**No reply? Retry up to three times with the same key.** On retry, `DUPLICATE_VALUE` means the ticket exists. Apps cannot update or delete records.

- SOQL SELECT supports Account, Asset and Case, AND conditions, one ORDER BY and one LIMIT. Assets and cases can include `Account.Name`. Unknown `ConcurrentUsers__c` returns `null`.
- Queries allow 16,384 characters. Results must fit 2,000 records and 1 MiB. Requests allow 2 MiB. Uploads over 30 seconds get HTTP 408.
- Subject and key allow 255 characters each, description 32,000 and chat 131,072. Description and chat each allow 2,000 lines.

## Back up, restore and update

Backups contain **all customer data**. Keep them private and outside the project. This overwrites the previous backup.

```sh
docker compose stop &&
(umask 077 && docker compose run --rm -T wardbook tar -cf - -C /data . > "$HOME/wardbook-backup.tar")
docker compose start
```

Restore only into a **new, empty volume** with WardBook stopped.

```sh
docker compose run --rm -T wardbook tar -xf - -C /data < "$HOME/wardbook-backup.tar" &&
docker compose up -d
```

To update, replace the project files and run `docker compose up --build -d`. Updates and `docker compose down` keep `wardbook_data`. **`docker compose down -v` deletes it.**

## HTTPS for real use

Keep port 8001 on loopback. Have the HTTPS proxy preserve `Host` and set `X-Forwarded-Proto` to `https` for secure cookies and forms. Exclude request bodies and `Authorization` from logs.

For a local proxy using 127.0.0.1:8001, trust Docker’s gateway.

```sh
docker network inspect wardbook_default --format '{{(index .IPAM.Config 0).Gateway}}'
```

For a container proxy, use its IP on `wardbook_default`. Recheck after recreating either network or proxy container.

Set these in `.env` beside `compose.yaml`, then run `docker compose up -d`.

- Set `FORWARDED_ALLOW_IPS` to that address only (default `127.0.0.1`). Never use `*`.
- `WARDBOOK_HOSTS` replaces `localhost,127.0.0.1,wardbook`. Include the public MCP hostname and any names still needed, comma-separated without ports. Empty values prevent startup.

## Develop without Docker

Use uv and Python 3.14 on a private network. `uv run wardbook serve` listens on all interfaces. Set `WARDBOOK_DATA` to a private folder (default `data`). For setup, replace `docker compose exec wardbook` with `uv run`. Run `uv run pytest` and `uv run ruff check`.
