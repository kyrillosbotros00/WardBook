#!/usr/bin/env bash
# Starts one GPT-6.3 worker:  .codex/worker.sh WP-12 implementer < brief
# Roles: implementer, tester, security, reviewer. Their limits are in config.toml.
# The same key and role again continue the same worker. Its report is .workers/WP-12-implementer.md
set -euo pipefail
cd -P "$(dirname "$0")/.."

role=$2 name=.workers/$1-$2
trust="projects={\"$PWD\"={trust_level=\"trusted\"}}"
mkdir -p .workers

# Stop if the limits don't hold, for example after a Codex update.
if codex sandbox -c "$trust" -P "$role" -- test -r ~/.codex/auth.json 2>/dev/null; then
  echo "The limits are off: this worker could read private files." >&2
  exit 1
fi

session=$(grep -m1 -o '"thread_id":"[^"]*' "$name.jsonl" 2>/dev/null | cut -d'"' -f4 || true)
codex exec --ignore-user-config -c "$trust" -c "default_permissions=\"$role\"" --json -o "$name.md" \
  ${session:+resume "$session"} - >> "$name.jsonl" || { tail -n 1 "$name.jsonl"; exit 1; }
cat "$name.md"
