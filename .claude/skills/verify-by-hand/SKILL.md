---
name: verify-by-hand
description: >-
  Walk a PR's "How to verify" steps the way a reviewer would, on the real thing built from the code: start the App from the working tree (or a PR's branch), click through it in the browser, type the `buzz` CLI in a terminal, send the API calls, and report each step as passed or failed, with what the behaviour was before. Not E2E tests. Use when the user asks to verify, check by hand, walk through or try out a change or a PR, and before opening a PR whose description has a How to verify section.
argument-hint: "[PR number | branch | worktree path]  (default: the change in the current checkout)"
---

# Verify by hand

A PR that changes what a user sees has a `## How to verify` section: numbered steps a reviewer follows by hand (`CLAUDE.md` §Pull requests). This skill is that reviewer. It runs the product as a person would meet it: the App in a browser, the `buzz` CLI in a terminal, the API with curl, all built from the code under review. It never runs `pytest`, `pnpm test` or Playwright suites in place of a step: those are CI's job, and a step is checked only by doing it.

**Requires** on the machine: the checkout's `.venv` (`CLAUDE.md` §Commands), `git`, `curl` and `gh`; `expect` for `buzz-login.exp`; `sqlite3` and `lsof` for the checks below; Docker only for steps that say `docker-compose up`. macOS ships all but `gh` and Docker; on Debian or Ubuntu, `apt install expect sqlite3 lsof`.

Helpers in this folder (`$V` below is its absolute path):

| Script | Does |
|---|---|
| `serve-app.sh <state> <port> [ref]` | the App from a copy of the code, own DB, uploads and users, no mail |
| `buzz.sh <state> [args…]` | the CLI from the same copy, with its own `HOME` (never the real `~/.buzz_token`) |
| `buzz-login.exp <state> <url>` | the CLI's first-run login on a real tty, writes the sandbox token; runs `buzz dropzone list`, so it makes no drop |

`serve-app.sh` serves the checkout it lives in, or `REPO=<path>` (another worktree). Without `ref` it copies the **working tree as it is**, uncommitted and untracked files included, minus what git ignores (`.env`, `buzzdrop.db`, `uploads/`, `node_modules/`). With `ref` it exports that commit by `git archive`. No checkout is ever switched, so it works from any worktree and never disturbs other work in progress.

Users (test values, `env` backend): `demo` / `demo-login-password`, and the admin `demo-admin` / `demo-admin-login-password`.

## 1. What to verify

- **The change.** `$ARGUMENTS` is a PR number, a branch, or a worktree path; none → the current checkout and its branch. For a PR: `gh pr view <n> --json number,title,body,headRefName,baseRefName,url`. If its branch is checked out in some worktree (`git worktree list`), serve that tree with `REPO=<path>`; otherwise `git fetch origin <head>` and serve `origin/<head>` as the ref.
- **The steps.** The `## How to verify` section of the PR body. No PR yet → the draft description in the conversation; no draft → write the steps from the diff (`git diff <base>...` plus uncommitted changes) and the issue it closes, in the shape `CLAUDE.md` §Pull requests asks for, and say they are yours.
- If the section says nothing is visible, check the diff agrees (no `templates/`, `static/`, routes, CLI output). If it does, report that and stop.
- List the steps back with which part each one touches: **App** (browser), **CLI** (terminal), **API** (HTTP). Note what each step claims for *after* and for *before*.

## 2. Start the real thing

State goes in the scratchpad: `S=<scratchpad>/verify-<n or branch>`. Run every server with `run_in_background`, then wait until it answers (`curl -sf -o /dev/null http://127.0.0.1:<port>/login`) before the first step. Ports: 5081 for the change, 5082 for before (`lsof -i :<port>` if busy: pick the next).

```bash
V=<absolute path of this folder>
$V/serve-app.sh $S/after 5081                   # the change
$V/serve-app.sh $S/before 5082 origin/main      # the "before" claim
```

- **Settings a step names** (`KEY_RELEASE_MAX_ATTEMPTS=3`, `ALLOWED_EXTENSIONS=txt`, `LANGUAGES=en`…): put them before the script, e.g. `ALLOWED_EXTENSIONS=txt $V/serve-app.sh …`. A step that names a secret (`set S3_SECRET_KEY`) without a value: use a local stand-in if one exists (`STORAGE_BACKEND=local`), otherwise mark the step **needs a person** and go on.
- **Docker.** If the steps say `docker-compose up`, or the change touches `Dockerfile`, `docker-compose*.yml`, `.dockerignore` or what `docs/dev/configuration.md` describes, build and run the image instead, with its own project name and port: `docker compose -p verify-<n> up --build`, with a copy of `.env.example` filled with the test users above. Take it down (`docker compose -p verify-<n> down -v`) when done.

Run the "before" server whenever a step says what the behaviour was, so that claim is checked too, not taken on trust.

## 3. Walk the steps

Do each step exactly as written, as a reviewer who reads only the PR. Do not fix a vague step in your head: if you had to guess, note it.

- **Browser**: a browser you can drive (in the Claude desktop app, the built-in browser pane). Open `http://127.0.0.1:<port>`, sign in through `/login` like a person, click and type in the page. Read results from the page's text; take a screenshot for anything about look or layout. Never reach the outcome by running script in the page or by calling routes with curl when the step says to click: page script is only for reading state (console errors, a cookie, a DOM value).
  - **Phone**: emulate a 375×812 phone, reload, repeat the step, and go back to desktop size when done. Do this when the step names a width, or the change touches layout or CSS.
  - **Language**: the App picks it from the browser's `Accept-Language` until the language control sets a cookie. When the steps quote English text and the App opens in another language, switch with the language control in the header, as a reviewer would.
  - **Polish**: switch with the same control. Check new Polish text against `translations/pl/GLOSSARY.md`.
  - **Files to upload**: make them in `$S/files/` (a `.txt`, a small PDF, one over the limit when a limit is the point) and upload them through the page. Downloads: check name and content.
  - **The recipient's side** of a drop or dropzone: a second tab with no sign-in, as the person who got the link.
- **CLI**: one command at a time, as typed, against the copy in `$S/after`:
  ```bash
  $V/buzz-login.exp $S/after http://127.0.0.1:5081      # first run: login, sandbox token
  $V/buzz.sh $S/after $S/files/report.pdf               # buzz report.pdf
  $V/buzz.sh $S/after dropzone create --memo "Tax papers" -p "maple orbit violin cactus ember lagoon"   # subcommands as typed
  ```
  Pass `-p` where a step leaves a password to a prompt, unless the step is about the prompt itself: a password prompt needs a tty, which a plain command has none of.
  Run from `$S/after/app` when a step names a repo file (`python cli/buzz README.md …` → `cd $S/after/app && $V/buzz.sh $S/after README.md …`); the step's `pip install -r requirements-cli.txt` is done by `buzz.sh` when that file changed. Check stdout, stderr and the exit code (`echo $?`). Then follow what it printed: open the drop link in the browser and take the drop as the recipient. When the step is about interactive prompts (setup, a password prompt), run it where a person can watch and answer (a terminal tab), or with `expect`. The real `~/.buzz_token` is never read or written.
- **API**: `curl` against the local server with a token from the CLI sandbox (`$S/after/home/.buzz_token`) or one made on the users page. Show the status and body.
- **Server side** when a step names it: the server's log (the background task's output), the sandbox DB (`sqlite3 $S/after/buzzdrop.db`), `$S/after/uploads/`. Mail never leaves: a step that needs mail is **needs a person**.

After each step record: what you did, what you saw (quoted text, status, exit code, screenshot), and the verdict:
- ✅ **passed**: saw what the step says to expect;
- ❌ **failed**: saw something else (quote both);
- ⚠️ **unclear**: the step could be read two ways, misses a setting, a user, a page, or its "before" was wrong; give the wording that would have worked. A step that only works with a setting the default App lacks (a `.md` upload, which `ALLOWED_EXTENSIONS` refuses by default) is unclear too;
- ⏸ **needs a person**: real mail, real S3, a secret, another device.

Then the same step on the "before" server, if the step makes a claim about before: confirm the old behaviour, or flag the claim.

Also look beyond the steps once, briefly, as a reviewer would: errors in the browser console, a traceback in the server log, a broken layout at phone width, an untranslated string in Polish. Report these separately as **seen along the way**; they are not step failures.

## 4. Report

In the conversation:

1. One line: what was verified (PR or branch, commit, uncommitted changes or not) and the verdict, e.g. *5 of 6 steps passed, 1 unclear*.
2. A table: step · verdict · what was seen (after) · before.
3. Screenshots that prove a visual step, shown to the user.
4. **Suggested wording** for every ⚠️ step, ready to paste into the PR's How to verify.
5. **Seen along the way**, if anything.

**The PR's checkbox.** The template's How to verify section has a box, `Walked with /verify-by-hand …`, ticked only after a run (`CLAUDE.md` §Pull requests):
- **Your own change, before its PR is opened**: once every step passed (fix a failed step and reword an unclear one first, then run again), write the PR body with the box ticked and the result after it: `- [x] Walked with /verify-by-hand on the running app built from this branch: 5 of 5 steps passed, before checked on main.` A step marked needs a person goes in that line too (`4 of 5 passed, step 3 needs real SMTP`).
- **Your own PR, already open**, after a push that changes what a step checks: run again and update the box and its line with `gh pr edit`.
- **Someone else's PR**: tick nothing; the report is for the user.

Then, only on the user's yes: comment the report on the PR (`gh pr comment <n>`), or edit the PR's How to verify section with the suggested wording (`gh pr edit <n> --body-file …`). Never put drop links, drop passwords or tokens from the run into a comment, even though they are test values: write `<link>` instead.

## 5. Clean up

Stop every server you started, by its task id (and `docker compose -p verify-<n> down -v`), reset the browser's size, and close the tabs you opened. Leave `$S` in the scratchpad for a second look; say where it is.
