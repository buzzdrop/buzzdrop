# CLAUDE.md

Buzzdrop is a one-time, self-destructing file-sharing Flask app.
- Files and text notes are encrypted in the browser.
- The server holds half the key and releases it exactly once.
- The ciphertext downloads once and is deleted.

## Working on issues

Never commit issue work to `main`. Before the first change, branch off an up-to-date `main` as `BD-<issue number>-<short-kebab-summary>` (e.g. `BD-188-note-success-page-wording` for #188) and commit there.

## Pull requests

- **Steps to reproduce.** When a change shows in the running app (a page, a flow, an error, the CLI or API output), the description has a `## How to verify` section, so that a reviewer can check it by hand. It is a numbered list:
  - how to start the app (`python app.py` or `docker-compose up`), with any env var the change needs;
  - which user to log in as and which page to open;
  - what to click or send;
  - what to expect, and what the behaviour was before the change.

  When nothing is visible in the app (docs, CI, tests only, an internal refactor), write one line saying so instead.
- **Verified by hand, every time.** Before opening a PR, run `/verify-by-hand` on its branch: it does the How to verify steps on the running app built from the branch, and checks each "before" against `main`. Then tick the template's `Walked with /verify-by-hand` box and write the result after it (`5 of 5 steps passed, before checked on main`). A step that fails is fixed before the PR is opened; a step that is unclear is reworded with the wording the run suggests. After a push that changes what a step checks, run it again and update the line. Never tick the box without a run behind it. When nothing is visible in the app, tick it with `nothing to walk`. CI's `verify-box` job (`.github/workflows/verify-box.yml`) fails a ready PR whose box is missing, unticked or has no result; drafts and Dependabot's PRs are skipped, and editing the description re-runs it.
- **Changelog.** When a change is visible to a user, a self-hoster, an API client or the CLI, the PR adds its line under `## Unreleased` in `CHANGELOG.md`; a breaking change says what to do. Otherwise label the PR `no-changelog`. CI's `changelog` job checks it. Rules and how a version is cut: `docs/dev/changelog.md`.
- **No secrets.** Never put real credentials, secrets or tokens in a PR description, a commit message or a GitHub comment. That covers values from `.env`, passwords, API tokens, `FLASK_SECRET_KEY`/`TOKEN_HASH_SECRET`, S3 or SMTP keys, session cookies, and the drop links and passwords of real drops. Test values are fine: the ones in `tests/e2e/e2e.env`, `tests/e2e/support.js`, the `conftest.py` users and the placeholders in `.env.example`. When the steps need a real secret, name the variable (e.g. `set S3_SECRET_KEY`) and leave out its value.

## Commands

```bash
python -m venv .venv && source .venv/bin/activate && pip install -r requirements-dev.txt
python app.py                      # local dev; or docker-compose build && docker-compose up
pytest -v                          # all Python tests; narrow with a path or ::test_name
pnpm typecheck                     # JSDoc + tsc --checkJs over browser JS and JS tests (no build step; jsconfig.json; CI job js-fast)
pnpm test                          # JS unit + DOM tests
pnpm fixtures                      # regenerate DOM fixtures + protocol contract
python translations/catalogs.py    # extract/update/compile gettext catalogs
```

CI fails while the DOM fixtures, the protocol contract, the catalogs or the compiled `static/css/app.css` (`pnpm build:css`) are stale, or while a Polish entry is missing or fuzzy. The pre-commit hook in `.githooks/` (enabled by `pnpm install`) runs the catalogs and then the fixtures for commits that touch `templates/`, `db/`, `translations/` or the root Python modules. E2E (Playwright against the Docker image): `tests/CLAUDE.md`.

## Where things live

Each pointer names when to read it. Folder-level `CLAUDE.md` files load on their own when you work in that folder.

- **`app.py`** holds the routes, security headers and the expiry sweep. It is helped by `auth/` (sign-in backends behind `AUTH_BACKEND`, decorators, the session — `auth/CLAUDE.md`), `tokens.py` (API tokens), `storage.py` (local/S3 blobs, `STORAGE_BACKEND`), `i18n.py` (language selection; translate through it, not `flask_babel`), `website.py` (links to the Website in the page's language), `timestamps.py`, `config.py`, `models.py` (`FileRepository`, the facade over `db/`'s `FileStore`) and `utils.py` (display timestamps, upload checks, client IP, orphan cleanup), `proxy.py` (the client IP and scheme behind a host's proxy). `migrate_db.py` is a one-off TinyDB → SQLite migration.
- **Share protocol**, i.e. the crypto, `/upload*`, `/view`, `/release`, `/download`, `/report_decryption`, expiry and the file lifecycle → `docs/dev/share-protocol.md`. The design rationale is in `docs/true-one-time.md` §6.
- **Database** (`files`, `api_tokens`, `file_keys`, adding a backend) → `db/CLAUDE.md`.
- **User-facing text**, i.e. any template or flash text, JS-written text, a JSON error the UI shows, or a new language → `docs/dev/i18n.md`.
- **Auth, CSRF, API tokens, SRI/import map/CSP**, whenever you add a route or a script → `docs/dev/security.md`.
- **Env vars, Docker, `.dockerignore`, Passenger, the published image and cutting a version** → `docs/dev/configuration.md`.
- **Browser JS** (`static/js/`: layers, import rules, text) → `static/js/CLAUDE.md`.
- **Tests** (fixtures, JS test spec, protocol fake, E2E) → `tests/CLAUDE.md`.
- **CLI** (`cli/buzz`) → `cli/CLAUDE.md`.

## Coding standards

- **No magic numbers.** A number that carries a meaning (a limit, a threshold, a ratio, a duration, a size, a score) gets a named constant, in Python, browser JS, the CLI and tests alike: `MIN_ENTROPY_BITS`, not `45`. The name says what the number is for, and a comment says why it has that value when that isn't obvious. Code that needs the same number imports the constant; where it can't, see `tests/CLAUDE.md` §Boundaries. A number that only does its plain job stays bare: `0` or `1` as an index or a step, `-1` from `indexOf`, example data in a test. When you change code that has a magic number, name it in the same change.
- **Every limit is tested, with its edge cases.** Code that adds or changes a limit comes with tests of both sides of its boundary, in the same PR, in Python, browser JS and the CLI alike. A limit is any value that behaviour turns on: a size, a length, a count, a time, a rate, a minimum or maximum. A limit on a value that comes from outside (a request, a file, the environment, the user) is also tested at every edge case that applies to it. Which edge cases, with examples: `tests/CLAUDE.md` §Boundaries.

## Invariants

- **Timestamps are UTC** (`timestamps.py`, #250). Write every stored time with `now_iso()`/`to_utc_iso()`: ISO 8601 with `+00:00`, always with microseconds, because the SQL text comparisons depend on it. Compare against `utcnow()`. Never use a naive `datetime.now()`.
  - `parse_timestamp` reads a value with no offset as UTC. Zoneless values from older versions are deliberately not migrated (a pre-production break, like BKV3).
  - The server renders its own text in UTC. The index page script (`features/shared-files`) shows local times with `Intl` from the `<field>_iso` twins. `DEFAULT_TIMEZONE` is used for notification emails only.
- **`BKV3` and `BKD1` are the only share formats.** BKV3 envelopes drops, BKD1 envelopes dropzone submissions (`docs/dev/share-protocol.md`). Legacy formats are rejected — a deliberate pre-production break, with no backward compatibility.
- **JSON responses stay English.** An error the web UI may show carries a stable `code` that the browser maps to its own text.
- **One product, one change** (ADR-0004). The server, the browser front end and the `buzz` CLI are one product with one version. A change to what they share (protocol, API routes and their answers, crypto, passphrase, limits, a behaviour both clients offer) updates all of them in the same PR; say in the PR which parts it touched and why any part needs nothing. Where they still differ, and why, is `docs/dev/client-parity.md`.
- **Protocol contract — keep in step.** When a response of `/upload/begin`, `/upload`, `/download`, `/release`, `/report_decryption` or the dropzone routes (`/api/dropzones*`, `/dropzone/<id>/submit`, `/dropzones/<id>/release|submission|report|delete`) changes (its status, its body or the condition that triggers it), the JS protocol fake must follow. The steps are in `tests/CLAUDE.md` §Protocol contract.
- **Explainer — keep in step.** `docs/how-it-works.md` is the technical account of the share flow. The reader-level explainer is a page on the Website (`WEBSITE_URL`), written from it; the App serves no explainer page.
  - A change to the upload/view/release/download/expiry flow, the crypto, what is stored or how long it is kept must update the doc in the same PR, and say whether a claim the Website's explainer makes has changed, in which case the PR links a `buzzdrop/website` issue. Otherwise the PR says the flow is unaffected.
  - `tests/unit/test_how_it_works_fingerprint.py` fails until someone has re-read the doc and pasted the new hash.
  - Details: `docs/dev/share-protocol.md` §Explainer.

## Agent skills

### Issue tracker

Issues are tracked in GitHub Issues for `buzzdrop/buzzdrop`, using the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

The default five-role vocabulary: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: the glossary is `CONTEXT.md` at the root, and ADRs go in `docs/adr/`. See `docs/agents/domain.md`.
