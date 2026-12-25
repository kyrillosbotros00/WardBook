# Operating WardBook

Follow the [first setup](../README.md#first-setup) before connecting an app.

## Profiles and tickets

Create one profile per branch. Leave unknown product versions and concurrent user counts blank. For concurrent users, enter a whole number from 1 to 1,000,000 using digits 0–9. WardBook records the count without enforcing it. The product and the branch’s current zone determine the ticket’s team. Closing a ticket requires a resolution.

## Connect an app

Use plain HTTP only on this computer or within a trusted Docker network. Use HTTPS across any other network. To join from another Compose project, start WardBook first, declare `wardbook_default` as an external network in that project and add it to the calling service’s networks.

```yaml
services:
  client:
    networks: [default, wardbook_default]
networks:
  wardbook_default:
    external: true
```

Pass this `query` to `soqlQuery` to find the Cairo demo branch. Use the returned `Id` as `AccountId`.

```sql
SELECT Id FROM Account WHERE Name='Nile Crest Hospital' AND Site='Cairo'
```

Mask patient data before sending it. To open a ticket, call `createSobjectRecord` with `sobject-name` set to `Case`. In this example `body`, replace the branch ID and generate a unique key for each escalation.

```json
{"AccountId":"<branch Id>","Product__c":"PACS","Subject":"Images missing","EscalationKey__c":"<unique key>"}
```

**If no reply arrives, retry up to three times with the same key.** On retry, `DUPLICATE_VALUE` means the ticket already exists. Apps cannot update or delete records.

- SOQL SELECT supports Account, Asset and Case, conditions joined by AND, one ORDER BY and one LIMIT. Assets and cases can include `Account.Name`. Unknown `ConcurrentUsers__c` returns `null`.
- Queries allow 16,384 characters. Results must fit within 2,000 records and 1 MiB. Requests allow 2 MiB. Uploads taking over 30 seconds get HTTP 408.
- The subject and escalation key allow 255 characters each. The description allows 32,000 characters and the chat allows 131,072. Each of the latter two fields allows 2,000 lines.

## Back up

If a command reports an error, stop there unless the instructions say how to proceed. Use one terminal in the project folder. You need `tar` and `mktemp` on this computer. Backups contain all customer data, password hashes and token hashes. Keep them private on encrypted storage outside the project.

The `docker run` commands in both sections use `--log-driver none` to keep backups and tokens out of Docker’s logs. If you use another Compose project name, replace both the default volume name `wardbook_data` and the default image name `wardbook-wardbook`. If the volume name doesn’t exist, Docker creates an empty volume and backup step 3 reports an error.

1. Stop WardBook with `docker compose stop`.
2. Create a private file in your home folder, then write the backup to it. Run each line separately.

   ```sh
   file=$(umask 077; mktemp "$HOME/wardbook-$(date +%Y%m%d-%H%M%S)-XXXXXX.tar")
   printf '%s\n' "$file"
   docker run --rm --log-driver none -v wardbook_data:/data wardbook-wardbook tar -cf - -C /data . > "$file"
   ```

3. Run `tar -tvf "$file" ./wardbook.db`. The listing must show `./wardbook.db` with a size greater than zero and no errors. A zero-byte file means the backup failed. This check confirms only that the database exists and contains data. It cannot verify the contents.
4. Run `docker compose start` and open http://localhost:8001. If the page doesn’t load after a few seconds, free port 8001 if another program uses it, then run `docker compose up -d --force-recreate` to recreate the container without losing data. If the page still doesn’t load, check `docker compose logs`.

If step 2 or 3 fails, discard the failed backup. Delete the new file if one was created, still do step 4, then try again.

## Restore

If a command reports an error, stop there unless the instructions say how to proceed. Use one terminal in the project folder. You need `tar` on this computer.

1. Set `file` to the full path of the backup. Replace the example filename below. Continue only if the listing shows `./wardbook.db` with a size greater than zero and no errors. If the size is zero, do not use the archive or delete the current volume.

   ```sh
   file="$HOME/wardbook-20261225-120000-ABC123.tar"
   tar -tvf "$file" ./wardbook.db
   ```

2. **`docker compose down -v` deletes the current data.** If you need that data, back it up first and repeat step 1 to select the original archive again. Then run `docker compose down -v`.
3. Extract into the new, empty volume with `docker compose run --rm -T wardbook tar -xf - -C /data < "$file"`. If extraction fails, the volume may contain only part of the data. Do not start WardBook. Verify a good archive in step 1 and repeat step 2 to remove the partial volume.
4. Restoring brings back old staff accounts and makes old app tokens valid again. **Before starting WardBook**, issue a new token for every app whose token you replaced after the backup. Run the corresponding command for each affected app and save the new token privately.

   ```sh
   docker run --rm --log-driver none -v wardbook_data:/data wardbook-wardbook wardbook new-token agents
   docker run --rm --log-driver none -v wardbook_data:/data wardbook-wardbook wardbook new-token live-chat
   ```

5. Run `docker compose up -d`, sign in and check the customers. Give each affected app its new token.

## Update

Back up before every update. Replace the project files and run `docker compose up --build -d`. Updates and `docker compose down` keep the `wardbook_data` volume.

To update the build tools, replace the uv image tag and multi-platform index digest in `Dockerfile`, pin `uv_build` in `pyproject.toml` to the image’s uv version and run `uv lock --check` and `uv build --wheel`.

## HTTPS and settings

Keep port 8001 on loopback. Use an HTTPS proxy for real use. Preserve the original `Host` and overwrite incoming forwarded headers with the proxy’s own values, including `X-Forwarded-Proto: https`, so secure cookies and forms work. Keep request bodies, `Authorization`, `Cookie` and `Set-Cookie` out of proxy logs.

Prefer a proxy container. Trust only its address on `wardbook_default`. For a proxy on this computer connecting to 127.0.0.1:8001, find the Docker gateway with this command.

```sh
docker network inspect wardbook_default --format '{{(index .IPAM.Config 0).Gateway}}'
```

**Trusting the gateway lets any local program that can reach 127.0.0.1:8001 set trusted forwarded headers.** Recheck the address after recreating the network or proxy container.

Set these variables in `.env` beside `compose.yaml`, then run `docker compose up -d`.

- Set `FORWARDED_ALLOW_IPS` to the proxy address or gateway selected above. It defaults to `127.0.0.1`. Never use `*`.
- `WARDBOOK_HOSTS` replaces the MCP defaults `localhost,127.0.0.1,wardbook`. Include the public proxy hostname and all names still needed, separated by commas without ports. An empty value prevents startup.

## Development

With uv and Python 3.14, set `WARDBOOK_DATA` to a private directory (default `data`). For setup without Docker, replace `docker compose exec wardbook` in the README with `uv run`. Start with `uv run wardbook serve`. It listens on all interfaces. Restrict plain HTTP to this computer or a trusted Docker network and use HTTPS across any other network.

Run `uv run pytest` and `uv run ruff check` locally. To test a running server, use a **freshly loaded demo database** with no extra customers. The tests create tickets. Export `WARDBOOK_URL` as `http://localhost:8001` for a local server. Supply `WARDBOOK_TOKEN` (app token) and `WARDBOOK_PASSWORD` (demo password) through your private environment. Run `uv run pytest tests/test_mcp.py`. Tests that require server internals are skipped. Unset all three variables afterwards.
