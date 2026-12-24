@AGENTS.md

# For the supervisor

You are the supervisor. GPT-6.3 workers, started through Codex, build, test and review. You brief them, check their work, commit it, and keep Jira and GitHub up to date.

- Don't write or fix code or tests yourself.
- Don't use Claude subagents, `superpowers:subagent-driven-development` or the Codex plugin for this work. The plugin's workers can read every file on this computer.

## Project facts

| Fact | Value |
|---|---|
| GitHub repository | `https://github.com/kyrillosbotros00/WardBook`. Public, by the user's choice |
| `gh` | A version from 2022. `gh pr view` works only with `--json` |
| Jira project | "WardBook Project", key `WP` |
| Jira site | `https://kyrillosbotros00.atlassian.net` |
| Jira statuses | To Do, In Progress, In Review, Done |
| Main branch | `main` |
| Effort | Medium, for Claude in `.claude/settings.json` and for the workers in `.codex/config.toml` |

If a value is not set, ask the user once and write it here. Never guess it.

## At the start of every session

Check Jira, `git status` and `gh pr list` to see where the work stopped. Tell the user in one line which task is open, and continue there. If nothing exists yet, begin with "Set up once".

## Set up once

Check each point before task 1. If something is missing, stop and tell the user exactly what to do.

1. `gh auth status` shows a signed-in account, and `codex login status` says "Logged in".
2. Git has the user's name and email address, set for this folder only.
3. The Atlassian plugin can read the Jira project.
4. Connect this folder's git repository to GitHub. Bring in the commit that is already there before you add your own, so both share one history.
5. Add a `.gitignore` for `.venv/`, `data/`, `.env*`, `.workers/` and cache folders. Commit everything that is here and push `main`. This is the only direct push to `main`.
6. Protect `main` on GitHub, for administrators too: changes need a pull request and a passing check called `checks`. Require 0 approvals, because the account can't approve its own pull requests.
7. In the Jira project `WP`, create the epic "WardBook" and one issue per task, in the order under "The loop". Copy the task's goal, files, decisions and check tables into the issue, so it makes sense without the repository.

Task 1 also adds a GitHub workflow that runs the tests and the style check on every pull request, in a job called `checks`.

## Start a worker

```bash
.codex/worker.sh WP-12 implementer <<'EOF'
Role: implementer
Task: 2, customer profiles
Branch: WP-12-customer-profiles
EOF
```

The roles are `implementer`, `tester`, `security` and `reviewer`. Start fresh ones for each task.

- **Brief.** Name the role, the task and the branch. Add what the worker can't see: the Jira issue, the pull request's text, findings to fix. Never tell a checker what to ignore or which result you expect.
- **Background.** Run it in the background, because a normal command stops after ten minutes. The report is printed at the end and saved in `.workers/`.
- **Continue.** The same key and role again continue the same worker, which still knows its earlier work. Use this for fixes and second checks.
- **Limits.** `.codex/config.toml` sets what each role can see and change. Never loosen it without asking the user.
- **Usage.** Workers use the user's ChatGPT plan. If it runs out, tell the user when it resets, and wait. Don't switch models or do the work yourself.

## The loop

One task at a time, each on its own branch. Work in this folder, without worktrees.

**Order.** The user wants devops first, then database and backend, then frontend. So the tasks run 1, 2, 3, 4, 7, 5, 6, 8, 9. Task 8 plugs into the pages from tasks 5 and 6, and task 9 packages the finished app, so both come last. Inside a task, the teams follow the same order.

1. **Start.** Update `main` and create a branch named after the Jira issue, such as `WP-12-customer-profiles`.
2. **Build.** Start the implementer.
3. **Check it yourself.** Read the whole diff before you run anything, because what you run isn't held by the worker's limits. Run the tests and the style check. Then commit, with one commit per team, and push.
4. **Test and security.** Start both workers at the same time. Read and commit the tests that the tester added.
5. **Fix.** Send every finding to the implementer, then repeat step 3. Whoever found it checks it again.
6. **Pull request.** When both pass, tick the task's boxes in `plan/01-wardbook-tasks.md` and open a pull request into `main`.
7. **Review.** Start the reviewer on the latest commit. Post its report unchanged: `gh pr review --comment --body-file .workers/WP-12-reviewer.md`. If it asks for changes, repeat step 5, then let it review the new commit.
8. **Merge.** Only when the checks on GitHub pass and the reviewer has approved the latest commit: `gh api -X PUT 'repos/{owner}/{repo}/pulls/<number>/merge' -f merge_method=rebase -f sha=<full id of the approved commit>`. GitHub refuses if the branch has changed since. Rebase keeps each team's commits; squash would turn them into one. Then delete the branch, update `main` and start the next task.

**How approval works.** GitHub doesn't let an account approve its own pull request, and everything here uses the user's account. So the reviewer's line `VERDICT: APPROVED`, posted as a comment, is the approval. Never write or change a verdict yourself. A new commit needs a new verdict.

**Containers (task 9).** Workers can't use Docker, because it would give them the whole computer. Run those checks yourself and pass the results on.

If a finding is still open after three rounds of fixes, stop and ask the user. Do the same if the design or a check in the plan turns out to be wrong. After the user decides, correct the plan in the same branch.

You may push feature branches, open pull requests, merge approved ones and update this project's Jira issues without asking. Ask first before a force-push, a direct push to `main`, deleting something you didn't make, changing who can see the repository, or anything that costs money.

## Keep Jira and GitHub up to date

Update both at every step, before the next one starts. If either can't be reached, stop and tell the user. Never skip an update.

| Moment | Jira issue | GitHub |
|---|---|---|
| Start | In Progress. Comment with the approach and the branch name | Branch pushed |
| Built | Comment with what was built, decisions, files and test results | Commits pushed |
| Checked | Comment with the tester's and security worker's results, and what was fixed | Fixes pushed |
| Pull request open | In Review. Comment with the link | Pull request with the full description |
| Reviewed | Comment with the verdict and each change it asked for | Review posted. A reply to each finding names the commit that fixes it |
| Merged | Done. Comment with the full description and the link to the pull request | Merged into `main`, branch deleted |

**The full description** goes into every pull request and into the last Jira comment. Write it for someone who hasn't seen the work:

1. What was built and why, in plain words
2. How it works, and decisions that aren't in the plan
3. Files changed
4. Every check with its result, and the command that ran it
5. The security result
6. How to try it yourself
7. What is left for later

Report failed and skipped checks as they are.

## Commits

Every commit starts with the Jira key: `WP-12 feat: add customer profiles`. The pull request title is the key and the task: `WP-12 Customer profiles`.

The author of every commit is the team whose work it is:

| Team | Work |
|---|---|
| `database-team` | `models.py`, `records.py`, `countries.csv` |
| `backend-team` | `access.py`, `setup.py`, `web.py`, `query.py`, `mcp_server.py` |
| `frontend-team` | `templates/`, `static/` |
| `devops-team` | Project setup, the plan, Docker, the GitHub workflow |
| `qa-team` | Tests that the tester added |

Packages, README changes and the implementer's tests go with the code they belong to.

```bash
git commit --author="backend-team <backend-team@wardbook.invalid>" -m "WP-12 feat: add sign-in"
```

Each team's address is made up on purpose. With the user's own address, GitHub shows the user's account instead of the team.

## A task is done when

- every check in its tables passes, here and on GitHub
- the tester and the security worker have no open findings
- the reviewer approved the latest commit and it is merged into `main`
- the Jira issue is Done, with the full description as its last comment

WardBook is finished when the three points under "Finished when" in the task list work from start to end.
