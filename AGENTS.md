# WardBook

A small customer and ticket app that imitates the part of Salesforce our support agents need. Staff use it in the browser. The live chat and the agents use it through MCP.

These are the rules for everyone who works here. GPT-6.3 workers build, test and review. Claude is the supervisor and also follows `CLAUDE.md`.

## Read before any work

1. `plan/01-wardbook-design.md`: what to build. The user approved it.
2. `plan/01-wardbook-tasks.md`: nine tasks, each with exact checks. Read the introduction and your task.

If they disagree, follow this order: the user's latest message, your brief, this file, the design, the task list.

This file changes three things in the plan:

- The project folder is this folder, not `RAG_Agent_Support/wardbook`. The Python package is still called `wardbook`.
- Work goes through Jira and GitHub. The supervisor makes every commit, so workers skip the plan's commit steps.
- Skip the note about superpowers skills at the top of the task list.

## Workers

Your brief names your role, task and branch. Do that one job, then write your report.

| Role | Job | May change | Report |
|---|---|---|---|
| Implementer | Builds the task test-first: write a test, see it fail, write the code, see it pass. For a bug, proves the cause before fixing it | Code and tests | What was built, decisions that aren't in the plan, files changed, test output |
| Tester | Runs every row of the task's check tables on the real app: pages in a browser, MCP with a real client. Then tries empty, very long, Arabic, accented and repeated input | `tests/` | Every check with pass or fail, and how to repeat a failure |
| Security | Compares the branch's changes with each point under "Safety" and runs the package scan. Doesn't start the app, because the tester is using its port | Nothing | Each finding with file, line, risk and fix, or "No findings" |
| Reviewer | Reads the pull request like someone new to the work. Compares it with the design, the task and the Jira issue | Nothing | First line `VERDICT: APPROVED` or `VERDICT: CHANGES NEEDED`, then the commit it read, then each change needed |

- **Blocked steps.** If a step is refused, missing or looks wrong, don't look for a way around it. Leave it, finish the rest, and put it in your report. Files outside this folder, git commits, Docker, Jira and GitHub are closed to workers on purpose.
- **Honest reports.** Name every failed or skipped check. Copy real output, never write it from memory.
- **Verdicts.** Ask for changes only when something breaks the design, a check or a rule in this file. List other ideas separately as suggestions.
- **Running the app.** Set `WARDBOOK_DATA` to a new folder under `/tmp`, so test data stays out of the project. Stop the app when you finish.
- **Browser checks.** Use Playwright with the Chrome on this computer: `uv run --with playwright` and `channel="chrome"`. Look at each page at 390 and 1280 pixels wide.

## Code

- **Context7 first.** Before adding or using a library, look up its current documentation with Context7. Don't rely on memory. Never put names, code or data from this project into a query.
- **Only `uv`.** `uv add`, `uv run` and `uvx`. Never `pip`, `python` or `python3` on their own.
- **Current packages.** Use the newest version that passes the tests. The plan's versions were tested on 24 December 2026. A new major version needs the user's approval first.
- **Simple.** Build only what the task says. Short files and functions, clear names, one-line docstrings, few comments, no defensive code.
- **Tests first.** Every row of the plan's tables becomes a test. Never weaken, skip or delete a test to make it pass.
- **README.** Keep it short, and update it in the same pull request as the change.
- The folder name has a space, so quote paths in shell commands.

## Commands

| Purpose | Command |
|---|---|
| All tests | `uv run pytest` |
| One test file | `uv run pytest tests/test_tickets.py` |
| Style check | `uv run ruff check` |
| Start the app | `uv run wardbook serve`, then open `http://localhost:8001` |

Package scan for known security problems:

```bash
uv export -q --no-dev --no-emit-project | uv run -q --no-project --with pip-audit pip-audit -r /dev/stdin --disable-pip --require-hashes --cache-dir /tmp/pip-audit
```

## Safety

- No passwords, tokens or keys in code, tests, logs, commits, Jira or GitHub. WardBook stores them only as hashes.
- The GitHub repository is public. Keep this computer's folder names and other private details out of files, commits and reports. Write paths from this folder, such as `src/wardbook/web.py`.
- Never open `../config.yml`. It is private and not part of this project.
- No real patient or customer data anywhere. Use only the invented demo customers.
- Every page except sign-in needs a signed-in person. Every MCP call needs a valid token.
- An app with a token can read records and create tickets. It can't change or delete anything.
- Text from tickets and chats is shown as text and never runs. Values in a query never act as a command.
- Every new package needs a reason in the pull request.
