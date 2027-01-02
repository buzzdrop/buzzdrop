# Frontend test strategy

The locked test strategy for Buzzdrop's browser JS (`static/js/`). The code itself is layered into `lib/`, `features/` and `pages/` ([#251](https://github.com/buzzdrop/buzzdrop/issues/251); the rules are in `static/js/CLAUDE.md`, enforced by `tests/js/architecture.test.js`); paths below are relative to `static/js/`. Every tooling, layering, fixture, test-profile and CI decision is here, so the harnesses and tests can be built without re-deciding anything. Each section states the decision as it stands now and links to the ticket that holds its reasoning. Charted on the map [Wayfinder: frontend & JS test strategy](https://github.com/buzzdrop/buzzdrop/issues/154).

## 1. Layers

Each behaviour is tested **once**, at the **lowest layer that can show it**. One that turns on a specific value is tested on both sides of it, with the value named: `tests/CLAUDE.md` §Boundaries.

| Layer | What it tests | Runner | Environment |
|---|---|---|---|
| **Unit** | Pure modules on their own | `node --test` | Node |
| **DOM** | One page module against its real markup, crypto stubbed, network on the protocol fake | Vitest | happy-dom |
| **JS integration** | Page modules + real `lib/crypto.js` against the protocol fake | Vitest | happy-dom |
| **E2E** | What needs a real browser *and* the real server | Playwright | Chromium, Firefox, WebKit against the Buzzdrop Docker image |

"Integration" means the JS-integration layer and nothing else. The Python suite (`tests/`) is not changed by this strategy, except for the generators and CI steps named below.

## 2. Runners and tooling

From [Choose the runner and DOM environment for DOM + JS-integration tests](https://github.com/buzzdrop/buzzdrop/issues/155).

- **Unit:** keep `node --test` for `tests/js/*.test.js`. These files don't run under Vitest.
- **DOM + integration:** Vitest with happy-dom, pinned at **>= 20.8.9** (security advisories). Vitest's `include` covers only `tests/js/dom/**` and `tests/js/integration/**`. Its `env` pins `TZ=America/New_York`, so the viewer's zone is neither UTC nor Warsaw (#250); the pure-module unit tests pass a zone explicitly instead.
- **jsdom is rejected.** It puts byte arrays in two realms, so `TextEncoder`/`subtle` output fails `instanceof Uint8Array`, which breaks `lib/crypto.js`. It also has no navigation, and `new Response(blob)` throws.
- Real 600k-iteration PBKDF2 runs in happy-dom at acceptable cost. Tests don't stub the KDF.
- **Node 26** via a committed `.nvmrc`.
- **`package.json` scripts:** `test:unit` (today's `test:js`, renamed), `test:dom` (`vitest run --coverage`), `test` (both), `fixtures` (regenerates the DOM fixtures and the protocol contract), `typecheck` (`tsc -p jsconfig.json`).
- **Type checking** (from [#203](https://github.com/buzzdrop/buzzdrop/issues/203)): `tsc --checkJs` under `strict` checks `static/js/` and `tests/js/` from their JSDoc, with no build step and no `.ts` files (`noEmit`; the browser loads the same `.js`). Config: root `jsconfig.json`; devDeps `typescript` and `@types/node`. Its `include` is all of `static/js/**/*.js` and `tests/js/**/*.js`. No `@ts-ignore`/`@ts-nocheck`; an `@ts-expect-error` carries a one-line reason.
- **Typed DOM tests:** page modules are typed against lib.dom, happy-dom's window against its own classes. The page drivers (§7a) open each page through `browserView(window)` from `tests/js/support/dom-fixture.js`, the one bridge between the two.
- **Testing Library** (from [#235](https://github.com/buzzdrop/buzzdrop/issues/235)): devDeps `@testing-library/dom` (queries), `@testing-library/jest-dom` (matchers such as `toBeDisabled`, `toBeVisible`, `toHaveAccessibleName`) and `@testing-library/user-event` (typing, clicking, keys, file upload), plus `dom-accessibility-api` for the accessible names a driver lists. `tests/js/support/setup.js` is Vitest's `setupFiles` entry: it registers the jest-dom matchers and, after each test, restores timers and mocks and closes every page a driver opened. Queries go through the driver's page, never Testing Library's own `screen`, which is bound to the global document rather than to a fixture's window.
- **happy-dom and visibility:** happy-dom ignores CSS inside `@layer`, which is all Tailwind v4 emits, and has no built-in style for `[hidden]`. Testing Library and jest-dom do check the `hidden` attribute themselves, and inline `style="display: none"` is honoured. So page scripts show and hide with the `hidden` attribute (Tailwind's preflight hides `[hidden]` with `!important` in the browser) or inline `display`, never by toggling the `.hidden` class. One exception: elements that overlap in a shared grid cell so the cell keeps the taller one's height (the index page's File and Text note panels) hide with inline `visibility: hidden`, which keeps their space. Testing Library and jest-dom honour it too, and it removes the element from the tab order and the accessibility tree. A test that has to see an element appear or disappear depends on this.
- **Coverage** is reported, not gated.
- **Mutation testing** ([#312](https://github.com/buzzdrop/buzzdrop/issues/312)): `pnpm test:mutation` runs StrykerJS (devDeps `@stryker-mutator/core`, `@stryker-mutator/vitest-runner`, `@stryker-mutator/api` for the config types, and `mutation-testing-elements`, `mutation-testing-metrics` and `mutation-testing-report-schema` for the merged report, its score and its types) and checks that some unit, DOM or JS-integration test fails for each mutant. By default it mutates the security modules of `static/js/lib` (crypto, envelopes, KDF, passphrase, one-click link, hex), in minutes; `--all` mutates what coverage measures, with the same exclusions, in about two hours. E2E and Python are out. Stryker takes one test runner per run, so the tiers are mutated in two runs and merged (`tests/js/mutation/run.js`; how to run it is in `tests/CLAUDE.md`):
  - **DOM + integration** first: the Vitest runner, with per-test coverage.
  - **Unit** next, on only the mutants the DOM tiers missed: the command runner reruns the `node --test` files that import a module from `static/js` for each one, with no coverage to skip mutants. The unit tests stay on `node --test`. `architecture` and `js-literals` are left out, because they parse the source, which holds every mutant at once under Stryker's mutant switching.
  - **Merged:** a mutant is detected when either tier detects it. The score (Stryker's own, from `mutation-testing-metrics`) is reported, not gated: the first full run scored 83.5%, with most survivors string literals no behaviour test should pin, and a floor would reward tests that pin them.

## 3. Testability refactor of page scripts

From [What shape should the testability refactor of page scripts take?](https://github.com/buzzdrop/buzzdrop/issues/158). Production JS may be refactored to make it testable, as long as behaviour doesn't change.

- **Split:** each page gets a side-effect-free module (`pages/<page>/<page>-page.js` for `index`, `view`, `success`, `confirm-download`, `login` and `users`, and `base` for `base.html`) exporting `init<Page>(root, deps)` and `browserDeps()`. Each page's `pages/<page>/entry.js` is only `init<Page>(document, browserDeps())`. Template `<script>` tags, SRI attributes and JSON config blocks stay as they are. **Tests import the page module, never the entry.**
- **State lives in the `init` closure** (e.g. `uploadInProgress`, `activeShareMode`, parsed config, CSRF token). Every `init()` is a fresh page, and no `vi.resetModules()` is needed.
- **Dependencies (`deps`):**

  | Passed in | Why |
  |---|---|
  | `fetch`, `XMLHttpRequest` | Network-level seams, so the protocol fake sees real URLs, headers and bodies. The XHR class also supplies `upload.onprogress`, which happy-dom never fires. |
  | `navigate(url)` | An effect the tests observe. A failed upload is said inline, under the send button (#325), not with `alert()`. |
  | `crypto` (`ShareCrypto` from `lib/crypto.js`: `seal`, `open`, `receiptHash`) | Integration tests pass the real one. DOM tests may stub it. |

  **Not passed in:** the DOM (it comes in as `root`), `history`, `clipboard`, and reads of `location`. happy-dom models these, and tests assert on them directly.
- **The success and confirm-download scripts become ES modules** (`type="module"` in their templates).
- **Template-guaranteed elements** are looked up with `required(parent, selector, tag)` / `requiredClosest(element, selector, tag)` from `lib/required.js`: a missing element or wrong tag throws a named error, and the tag gives the element's type with no cast. Elements a template may really lack keep a plain null check. This is page code only; tests and drivers find elements by role, label or text (§7b).
- **Upload `FormData`:** built in one place, `createShare` in `features/share-protocol/`, for files and notes alike.

### Pure-module extraction

From [Which page-script logic is extracted into pure, unit-tested modules?](https://github.com/buzzdrop/buzzdrop/issues/167).

**Rule:** extract logic only when it is duplicated across pages, or when it has an edge-case table that a DOM test would handle clumsily. Everything else stays in the module whose behaviour it is, a feature's or a page's (`static/js/CLAUDE.md`, *Where a new module goes*). This rule also applies to future page logic.

| Module | Exports | Unit cases |
|---|---|---|
| `lib/one-click-link.js` | `readFragmentPassword(hash) → string \| null`, `takeFragmentPassword(window)`, `buildOneClickLink(shareUrl, password)` | `""`, `#`, `#abc`, `#%E2%9C%93`, `#a%20b`, malformed `#%ZZ` → `null`; encode↔decode round trip |
| `lib/file-extensions.js` | `isAllowedFile(name, allowedExtensions)` | No dot, trailing dot, dotfile, double extension, uppercase. **Pins current behaviour** (`README` → `readme`). |
| `features/list-table/rows.js` | `getTablePage`, `buildTableUrl`, `parseSort`, `compareRows(sort, lang)` | Paging, search and status filter; sort by name, status or address, or by instant; rows without the value last |
| `features/shared-files/shared-files.js` | `rowSearchText(searchBase, file, label)` | Null IP |
| `features/dropzone-list/dropzone-list.js` | `zoneState(zone)` | One case per state |
| `lib/format.js` | `relativeTime`, `fullTime`, `clockTime` (#289), `showTime` (#506), `localInstant`, with the number helpers | Relative-time rounding and calendar days in the viewer's zone, per language |

The fragment scrub lives in `takeFragmentPassword(window)`, so every page that reads a one-click password scrubs it the same way (#251 reversed the earlier "an effect, so it stays in each page"). The strength-meter mapping stays in `features/password-gate/` and is DOM-tested through the index page, since `assessPassword` is already unit-tested. Tests live at `tests/js/<name>.test.js`.

## 4. DOM fixtures

From [How are DOM fixtures rendered from the real Jinja templates?](https://github.com/buzzdrop/buzzdrop/issues/157). Fixtures are rendered from the real templates and are never copied by hand.

- **Generator:** `tests/fixtures/render_dom_fixtures.py` requests the **real routes** through `test_client` (`GET /`, `POST /view/<id>/confirm`, the upload → success path, …). It seeds the database with fixed IDs and timestamps and logs in as the conftest test users. It saves the full response HTML, including `base.html` (nav, flashes, `<meta name="csrf-token">`).
- **Output:** `tests/js/fixtures/html/<template>--<state>.html`, committed. `pnpm fixtures` regenerates them (and the protocol contract, §6), and the pre-commit hook in `.githooks/` does it automatically for commits that touch `templates/`, `db/`, a root `*.py`, `.env.example`, `babel.cfg`, `translations/` or anything under `tests/fixtures/` (the generators and the protocol scenarios).
- **Determinism:** fixed users, seed IDs, timestamps and session CSRF token; expiry dates far in the past or future, so nothing rendered depends on the current time (no `freezegun` needed). The drop list's relative times are computed in the browser from the page's injected clock (`IndexDeps.now`), which the index driver fixes at its `NOW`. The developer's `.env` is ignored. The generator fails if two renders differ. Only values that can't be controlled at the source are rewritten afterwards (e.g. `sha384-…` → `sha384-FIXTURE`).
- **Stripped:** `<script src>` tags and the import map, which was added by [#166](https://github.com/buzzdrop/buzzdrop/issues/166) (tests import or `init()` the module themselves; `test_sri_in_templates.py` keeps covering script references). **Kept:** the JSON config blocks (`allowed-extensions-json`, `upload-endpoints-json`, `view-config-json`).
- **States** (fixture names in brackets):
  - `index` (signed in only; a visitor is redirected to sign in): no files (`empty`); files in each status: active, downloaded, expired, with a memo, shared with them, and one dropzone awaiting its submission (`files`; the dropzone since #320); admin (`admin`); user with `configured_notification_email` (`notification-email`)
  - `view`: file, text
  - `confirm_download`: file, text
  - `success`: file, text
  - `users`: admin, with two existing tokens, one used and one never used (`admin`)
  - `respond`: the responder's page for a live zone (`open`)
  - `collect`: the requester's page for a live zone (`open`) and for one locked by wrong passwords (`locked`)
  - `login`: untouched (`default`) and after a wrong username or password, its error in the form (`refused`, #474)

  Flash-message variants are added only when a DOM test needs one.
- **Languages** ([#268](https://github.com/buzzdrop/buzzdrop/issues/268)): every fixture above is English (the generator pins `DEFAULT_LANGUAGE=en`, and nothing sends `Accept-Language`), and the ~140 text queries stay English. Each translated page also gets **one Polish fixture**, `<template>--<state>.pl`, requested with `Accept-Language: pl` and drift-checked like the rest: so far `login--default.pl` (the English `login--default` too, since the login page has a script, #359) and `error--gone.pl` (the "drop is gone" page; #284), `success--file.pl` and `success--text.pl` ([#286](https://github.com/buzzdrop/buzzdrop/issues/286)), and `index--empty.pl` (the composer; [#288](https://github.com/buzzdrop/buzzdrop/issues/288)), `index--files.pl` (the drop list; [#289](https://github.com/buzzdrop/buzzdrop/issues/289)), `confirm_download--file.pl`, `confirm_download--text.pl`, `view--file.pl` and `view--text.pl` (the recipient's pages; [#290](https://github.com/buzzdrop/buzzdrop/issues/290)), `users--admin.pl` (the users page; [#292](https://github.com/buzzdrop/buzzdrop/issues/292)), and `respond--open.pl` and `collect--open.pl` (the dropzone pages; [#342](https://github.com/buzzdrop/buzzdrop/issues/342)).
- **Page strings** ([#265](https://github.com/buzzdrop/buzzdrop/issues/265)): the words a page script writes come from the page's `page-strings-json` island (`templates/_page_strings.html`, filled from each feature's or page's `_<name>_strings.html`), which the fixtures keep like the other JSON blocks, in the fixture's language. A DOM test therefore sees the server's words, and a page whose template lacks a string fails, because the reader (`lib/strings.js`) throws on an unknown key.

## 5. Protocol fake

From [What does the JS-integration layer's protocol fake look like?](https://github.com/buzzdrop/buzzdrop/issues/159), amended by [How is the protocol fake kept honest against the real server?](https://github.com/buzzdrop/buzzdrop/issues/168).

**One stateful, hand-written fake that enforces what the server enforces and answers the way the server answers.** No library.

- **Shape:** `makeProtocolFake(opts)` → `{ handle, fetch, XMLHttpRequest, state, log, failNext, seedShare, seedDropzone }`.
  - **`handle(request) → { status, headers, body }`** is the raw core that holds all protocol logic.
  - **`fetch` and the XHR class** are thin adapters that add browser behaviour: following a 302 (`redirected: true`, final URL) and firing `upload.onprogress`.
- **State** is what the server would hold: the pending share (H, owner, bound V), the stored blob, `downloaded`, `released_at`, the download-ticket digest the release stores, `attempts`, `receipt_hash`, `decryption_success`.
- **One instance spans upload → view**, which gives a browser-only round trip. `seedShare({ password, plaintext })` builds a valid share directly for view-only tests. `seedDropzone({ id, memo, createdAt })` holds a dropzone a fixture rendered, so the page can list and delete it (not collect it: its secrets are placeholders).
- **Routes:** the drop flow's five — `/upload/begin`, `/upload`, `/download/<id>`, `/release/<id>`, `/report_decryption/<id>` — plus the dropzone flow's seven — `POST`/`GET /api/dropzones`, `GET /api/dropzones/<id>`, `POST /dropzone/<id>/submit`, `POST /dropzones/<id>/release`, `GET /dropzones/<id>/submission`, `POST /dropzones/<id>/report`, `POST /dropzones/<id>/delete`. **Any other request throws.** The shared-files status poll and `/api/token` are answered by their page drivers (§7a); `/delete` is a native form POST, which the page harness records and stops.
- **Enforces:**
  - the CSRF header on `/upload/begin` and `/upload`
  - owner and `file_id` binding
  - the format of `file_id`, `key_verifier` and `receipt_hash`
  - the V match on release
  - one-time release, then a one-time download that needs the ticket derived from the released H (`X-Download-Ticket`)
  - the receipt of a success and the spent ticket of a failure on `/report_decryption`

  A failed check returns **the server's own status and body**. It never throws.

  **Deliberately stricter than the server** where the page never takes the other path, so a page change that would take it fails loudly: CSRF only via the `X-CSRF-Token` header (no form/JSON field, no `Authorization` exemption), a `/upload` without `X-Requested-With` or a multipart body throws instead of getting the server's HTML redirect, an account email counts as valid only in plain address characters. **Not enforced:** the file-extension allow-list on `/upload` (the page checks it before sending; DOM-tested). The header of `protocol-fake.js` lists it.
- **Options** mirror the server config: `maxAttempts`, `burnOnLockout`, `downloadTtlSeconds`, `owner` (the logged-in account; `state.user` switches it mid-test), plus the session's `csrfToken` (defaults to the DOM fixtures' token), `notificationsConfigured` (SMTP set up) and `accountEmails` (who may ask for an open or submission notification); the contract test takes all of these from the recording. The last two seed `state.notificationsConfigured` and `state.accountEmails`, which a test may change after the page is rendered.
- **Failures produced by state:**
  - wrong V → 403 + `attempts_remaining`
  - second release → 410
  - exhausted attempts → 429 (burn off) or 404 (burn on)
  - other owner → 403 on `/upload`
  - re-finish → 409
  - download before any release → 403
  - download of a released share without the winner's ticket → 410 (claimed)
  - download after the download window (`downloadTtlSeconds`, from `KEY_RELEASE_DOWNLOAD_TTL_SECONDS`) → 410 (expired)
  - download twice → 410 (302 to `/` for a request without `X-Requested-With`)
- **Injected failures:** `failNext(route, { status, body } | 'network')` is one-shot. For 413 and rate-limit 429 the body defaults to the **recorded** one (see §6). 500, malformed JSON and network errors are hand-specified.
- **Request log:** every request is recorded (method, URL, headers, body). The security invariants assert on it.
- **Source of truth:** `app.py`, not `CLAUDE.md`.
- **Module:** shared test support, e.g. `tests/js/support/protocol-fake.js`.

## 6. Protocol contract (keeping the fake honest)

From [How is the protocol fake kept honest against the real server?](https://github.com/buzzdrop/buzzdrop/issues/168).

**A contract recorded from `app.py` and replayed against the fake's raw core.** Nobody types expected responses by hand.

- **Scenarios:** written once in `tests/fixtures/protocol_scenarios.py`.
  - A scenario is a named request sequence run from a **fresh server**, with optional config overrides (`KEY_RELEASE_MAX_ATTEMPTS`, `KEY_RELEASE_BURN_ON_LOCKOUT`, `MAX_CONTENT_LENGTH`, rate limits).
  - A later step refers to an earlier response with `{"$ref": "<step>.<field>"}` in its URL or body.
  - The server never checks crypto, so `key_verifier`, `receipt_hash` and `v` are fixed 64-hex dummies.
  - The expired case is an upload with a past `expiry`.
- **Generator:** `tests/fixtures/record_protocol_contract.py` replays every scenario through `test_client`, logged in as the conftest test user, with `follow_redirects=False`.
  - It writes `tests/js/fixtures/protocol-contract.json`, which holds **requests and responses**, with random values normalised to `<uuid>` / `<hex64>`.
  - It fails if any step raises, or if two runs differ.
- **What must match:**
  - JSON responses: status plus the **exact JSON body**.
  - `/download`: status, `Content-Type` and `Location`, plus the body bytes on success.
  - `Cache-Control: no-store` on `/release`.
  - No other headers are compared.
- **Coverage:** every response the fake produces from state, plus the recorded 413 and rate-limit 429. **Completeness rule:** the fake declares what it can emit in a table (`EMITS`), as `(route, status, source)` with source `state` or `injected`, so a lockout 429 and a rate-limit 429 are separate entries. The contract test fails on any entry that no scenario covers, and on any replayed response missing from the table.
- **Contract test:** `tests/js/integration/protocol-contract.test.js` replays each scenario against `handle()` and compares raw responses. One adapter test checks that `fetch` follows the 302.
- **Workflow:** after changing a protocol response in `app.py`, run `pnpm fixtures`. `js-fast` stays red until the fake matches.

## 7. Scenario catalogue

From [Which behaviours and journeys must each layer cover?](https://github.com/buzzdrop/buzzdrop/issues/161), amended by [Which page-script logic is extracted into pure, unit-tested modules?](https://github.com/buzzdrop/buzzdrop/issues/167). Each scenario gets one test.

**Granularity.** A test earns its place by catching a mistake that would weaken security or break a journey; the mutation table below names those mistakes. File and note run as separate cases only where their code differs: they share `createShare`, so the error paths run once, in file mode. Which message the UI shows for which status is a DOM concern, not an integration one.

### Unit (`node --test`)
- Existing: `crypto`, `passphrase`, `shared-files` (the crypto fixtures are byte-identical to `tests/unit/test_cli_crypto.py`).
- New: `one-click-link.test.js`, `file-extensions.test.js`, `hex.test.js`, `architecture.test.js` (the layer rules, #251); `shared-files.test.js` gains the search-text cases and `list-table.test.js` the `compareRows` ones (§3).
- `bkp.test.js` (#455): the payload round trip with a name either side of one length byte (255, 256) and of the cap (65535, 65536); a short, mis-headed or truncated-name plaintext is rejected.
- `passphrase.test.js` (#519): each limit of the strength estimate from both sides: weak/fair and fair/strong, 3/4 and 12/13 words, 11/12 characters, the caps for few different characters, repetition and sequences, and the digits at the end; the length, the different characters and the sequences again with emoji, flags, skin tones, emoji joined by ZWJ and accents both precomposed and as combining marks, each one character; accents stacked on a letter that leave it the same character, and hide no repetition, no digits at the end and no common password; vowel signs on one consonant, each a character of its own; the same score for an accent in NFC and NFD; and half an emoji cut off (#553).
- `list-table.test.js` (#519): a page exactly full and one row over; a page number outside the table.
- The dropzone ones (#519): `dropzone-crypto.test.js` takes a salt, a wrapped key and an envelope of the right length and refuses them a byte off; in `dropzone.test.js` a submit answered 299 lands and 300 is refused; in `dropzone-list.test.js` a zone is locked with no attempt left, not with one.
- `parity.test.js` (#579): the names and expiries of `tests/parity/cases.json`, which `tests/integration/test_parity.py` runs against the server and `buzz`.
- `required.test.js`: the element lookups (§3) return the match, and throw on a missing element, a wrong tag or a windowless document.
- `strings.test.js` (#286): the page-strings reader throws on an unknown key, a section or plural read as a string, and a placeholder without a value; `%(name)s` fill and `%%`; the plural helper picks the CLDR form with `Intl.PluralRules` (`pl`: 1, 2, 5, 12, 22, 25, and a fraction), falling back to `other`.
- `format.test.js` (#286, #289): `lib/format.js` numbers and whole percentages per language (`en`, `pl`, `de`), and the drop list's relative, full and clock times; each change of unit a millisecond or a day apart (#519).
- `password-toggle.test.js` (#477): a reveal from code outlasts the auto-hide of an earlier click, which no page combines; the rest of the toggle is DOM-tested through the index and success pages.
- `js-literals.test.js` (#268, #286): see §7c.

### DOM (Vitest + happy-dom, against the template fixtures)
- **Index page (`pages/index/`):**
  - A password left in the address by a redirect is scrubbed, with no history entry.
  - Tab switching, including arrow/Home/End keys and ARIA state.
  - Strength meter (`role="meter"`): one scenario per level (weak/fair/strong, its `aria-valuetext`, `aria-valuenow` and the bar's fill); empty → hidden; 99 just under the bits that round to 90, capped at 100 past them. The meter carries the fill as `--strength-fill` for the bar's width; jest-dom's `toHaveStyle` can't check a custom property, so the driver reads it (`strengthBarFill()`).
  - The generate-passphrase button.
  - The password's Show/Hide and Copy: both disabled while the field is empty; Show reveals and Hide masks, through one toggle named "Show password" that is pressed (`aria-pressed`) while the password is shown (#326), and it stays shown until Hide; a generated passphrase is shown; Copy flashes "Copied!", or "Failed" when the clipboard is blocked or missing, and its status region announces it.
  - Missing input refused inline, with no dialog and no request: an empty note, a missing password, no file chosen.
  - A refused upload said under the send button (`role="alert"`, the button's description), with no dialog; pressing send clears it, before any upload starts and on a retry that succeeds (#325).
  - Open notifications: an account without an email has the box disabled and is told why; with one, the account email shows once the box is ticked.
  - Dropzone: a disallowed extension shows the error and no chip; the selected-file chip; the error regions.
  - Copy-to-clipboard status.
  - New dropzone (the Collect half, #342): the password gate, as on the composer but with its own controls: a weak or missing password refused inline with nothing sealed or sent; rated as it is typed, and re-typing clears the refusal; Show/Hide; a strong and a generated password accepted, the generated one left shown; the request link, its secret in the fragment, handed out through Copy, which works without a Clipboard API and leaves its outcome on screen, a failure included; the expiry, memo and notification sent as chosen; the button disabled until the server answers, and working again after a refusal; the composer's password untouched. Each create refusal's wording: session ended or stale (`login_required`, `csrf_failed`), the rate limit, a server failure, no answer at all, and material the server won't store (`invalid_dropzone`).
  - Delete confirmation via `data-confirm-message`, asked in the page's own dialog (`templates/_confirm_dialog.html`, `features/confirm-dialog/`, shared with the users page's Revoke, #320): Cancel stops the delete, Delete lets it through; the same for a dropzone's Delete, which then takes the zone off the list, as it does one already deleted elsewhere (404), while a refused or unanswered delete keeps it and says why (#522). Drivers answer it with `answerConfirmation()` from `page.js`, never by stubbing `window.confirm`.
  - Shared files: search, status filter, sort (newest upload first by default; the column headers and the Sort menu agree), pagination and their URL sync, Back included; a delete sends them along; the page controls hidden while everything fits on one page, and shown from one drop more. Each status's label; a note titled by its memo, or by its time; plain words for a missing expiry, opening or address; times relative to the driver's fixed clock, with the full timestamp in the title. Copy link offered only on an active drop. Status refresh updates the row (status, opened time, address, Copy link withdrawn) and its search text (one row, answered by the driver).
  - Dropzones: each row's state and times; search and status filter with their own URL parameters; a new dropzone listed first, by the memo that was sent; Collect, once a submission is in, leads to its collect page; deleting the last one shows the empty list.
- **View page (`pages/view/`):** the plaintext view for text notes, the copy-text button, the error messages (including those for 410, 429 and 404 from `/release`), the field filled from a well-formed fragment, Enter in the field decrypting without navigating, Decrypt enabled at once with no request sent before the password is proven (the ciphertext downloads only after a winning release), the attempts warning (and the field's description of it) going after the first try, the status line as a live region.
- **Success page (`pages/success/`):** copy link, password and one-click link (with "Failed" when the clipboard is blocked or missing, while Copy link, which copies by selection, still works without a Clipboard API), password visibility toggle, the fields filled from a well-formed fragment and the one-click link shown with its fragment masked.
- **Confirm page (`pages/confirm-download/`):** the fragment password carried across the confirm POST (one well-formed case).
- **Login page (`pages/login/`):** a stray fragment scrubbed from the address without a history entry (#359); a refused sign-in's message read with both fields, which are marked invalid, and no error before anything is sent (#474).
- **Parity (`tests/js/dom/parity.test.js`, `tests/js/dom/refusals.test.js`, #579):** the memos and token labels of `tests/parity/cases.json`, and each page refused with every code of `tests/parity/refusals.json` (`docs/dev/client-parity.md` §Keeping them in step). They check only which words a page shows; what it does next stays in the page's own tests.
- **Polish smoke tests (`tests/js/dom/polish.test.js`, #268):** one per Polish fixture: `<html lang="pl">`, the key template strings in Polish, a one-letter word joined to the next by a non-breaking space; as pages with scripts are translated, also the strings the script writes from the page's JSON island, `Intl` dates and one plural with a *few* and a *many* case, where the page has them. The success page (#286) checks its file and note wording, and that Show/Hide, Copy's flash and the clipboard status (copied and blocked) are Polish; it has no dates or counts. The language menu (#287) is named in Polish with Polski checked, and the drop-is-gone page has none. The flash toasts (#473) name their region and close button in Polish. The composer (#288) checks its headings, the size chip, the memo's hint, the expiry's time-zone hint (New York, named by `Intl` in Polish), the strength meter and refusal with a Polish-formatted number, the send button per tab, an inline refusal, and a server refusal under the send button; the driver (`support/pages/upload.js`) takes `language` and names its controls in it. The drop list (#289) checks its heading, count, status labels, "No expiry" and "Not yet", the sort menu and the delete confirmation; relative times from `Intl` ("wczoraj", "przedwczoraj") with the full time in the title; the page and summary lines, with a *many* (6) and a *few* (4) count; and a refreshed status. The recipient's pages (#290) check the confirm page's heading, warning and Proceed button for a file and a note, and the one-click hint its script writes; the view page's heading, prompt, attempts warning and Decrypt button, the one-click hint for a file, the progress bar's step names, the decrypted and downloaded statuses, the attempts left with a *many* (5), a *few* (2) and a *one* (1) count, and the locked and already-opened messages. The confirm and view drivers (`support/pages/confirm.js`, `support/pages/view.js`) take `language`. The users page (#292) checks its headings, a token count with a *few* case (2), the token table's headers and Revoke buttons, "no tokens", the table's `Intl` times and "Never", a new token's expiry line and its copy feedback, the refusal messages (a known code and the generic one), and the question Revoke asks, answered with the dialog's Polish Cancel (#320); its driver (`support/pages/users.js`) takes `language`. The dropzone pages (#342) check the respond page's heading, the status once a submission lands and a server refusal, and the collect page's heading, attempts warning and Collect button, the attempts left with a *many* (5), a *few* (2) and a *one* (1) count, and the locked and session-expired messages; the respond and collect drivers take `language`.
- **Users page (`pages/users/`, admin):** the token table's times in the viewer's zone ("Never" for an unused token); Generate shows the token and its expiry, in the viewer's zone, and re-enables the button; a server error shows its message, an unknown code or no answer at all the generic one; the request carries the CSRF header; Copy shows "Copied!"; Revoke asks first, naming the token's user and creation time in the viewer's zone, and declining leaves the form unsent (#320).
- **Respond page (`pages/respond/`, #342):** a note and a file land, the page closes behind them and the fragment is scrubbed without a history entry; the link's secret is never sent or stored; one XHR multipart POST, with its upload percentages; a double press sends one submission; a missing secret, or one a character short or long, shuts the page; each composer refusal, with nothing sent; the longest file and the longest note that fit in a request under the size cap go out, one byte more doesn't; each server refusal's wording (the `refusals` table, an unknown code and a non-JSON answer falling back to the generic one, 429, no answer at all), with the note kept for a retry; a file that can't be read; a browser that can't encrypt.
- **Collect page (`pages/collect/`, #342):** a note shown and a file saved, the receipt reported; Enter stays on the page; the password never sent, the release carrying the CSRF token and the blob fetch the ticket; the progress bar's steps; the attempts warning (and the field's description of it) going after the first try; the countdown of wrong passwords and the lock at the last; the page rendered locked, with no password step; an unsupported zone; a file the browser can't save, which leaves no earlier try's message behind; `failureOutcome`'s branches, each checked for its wording and for whether the form reopens.
- **Flash toasts (`features/toasts/`, started by `pages/base/`, #473):** the flash in a labelled region outside `<main>`, a success as `status` and an error as `alert`, with a close button; a success closes after 6 s and an error after 10 s; the pointer, focus inside and a hidden tab each pause the countdown, which resumes from where it stopped and holds until every pause has ended; the close button and Escape close it at once; closing moves focus to the next toast's close button, or to `<main>` after the last one.
- **Language menu (`features/language-menu/`, started by `pages/base/`, #287, #476):** closed at first, the button named for the current language; a click opens it with every language listed by its native name, the current one checked (`menuitemradio`) and focused; picking one posts `lang` with `next` set to this page; the arrows wrap and Home/End go to the ends; ArrowDown/ArrowUp on the button open it at the first/last item; Escape closes it with focus back on the button; Tab or a click elsewhere closes it. Enter on the `<summary>` button is pressed in E2E, as happy-dom doesn't activate a summary. Its absence on the recipient's pages is checked by pytest (`tests/integration/test_language_menu.py`).

### JS integration (page modules + real `lib/crypto.js` + protocol fake)
- **Two-phase upload, for file and for note:** begin → encrypt under H → upload with `file_id`, verifier and `receipt_hash` → progress updates → redirect to success.
- **Share options sent on upload, for file and for note:** expiry, memo, notify-on-open, notification email. Asserted on the request bodies.
- **Upload error paths, file mode only:** begin fails → the retry runs a fresh begin; upload fails → the retry finishes the newly issued share, not the stale one; 413 shows its message and the UI unlocks.
- **View:** release → ticketed download of the blob → decrypt → report the receipt, plus one upload → view round trip on one fake instance. 403 with `attempts_remaining`. The other `/release` statuses only pick a message and are DOM-tested.
- **Share protocol (`features/share-protocol/`) on its own:** a successful open runs PBKDF2 once; a large note uploads and arrives whole, and so does one whose sealed blob is empty, a byte short of a base64 chunk (`BASE64_CHUNK_BYTES`), exactly one, a byte over, or exactly two; a server share a byte short or long is a refused handshake; an `/upload` answered 299 is a success and 300 a refusal.

### E2E journeys (Playwright, against the app container)
1. File: upload → success → share link → confirm → decrypt → downloaded bytes equal the original.
2. Text note round trip, with the plaintext shown on the page; the password is submitted with Enter.
3. A second visit to a consumed link fails (the page says the drop is gone, the download is gone, release returns 410).
4. One wrong password burns the file under the default profile; a later correct password fails.
5. A one-click `#password` link decrypts without typing, and the fragment is gone from the URL afterwards.
6. The uploader deletes the file from the index list, and the link is dead. The confirmation dialog opens with Cancel focused, and Esc declines it first (#320): happy-dom does not close a dialog on Esc.
7. Login → upload → logout (session and CSRF over real HTTP).
8. The header stays one row at 375px and 320px, logged out, logged in and logged in as the admin, whose header is the widest (logo, Manage Users, language button, Logout; #299), with no sideways scroll (#232), the language button included (#287).
9. The language menu (#287): Tab, Enter and the arrows pick Polski, Space opens it too, and the choice holds on the next page; Escape gives focus back to the button; with JavaScript off the menu still switches the language.
10. Polish (#294, §7c): under a `pl-PL` browser, a note makes its round trip with the Polish UI checked at each step, the recipient's confirm and view pages have no language menu, and a switch to English in the menu holds across pages.
11. API token (#299): the admin labels a token and generates it on `/users` against the real `POST /api/token` and reads it from the page; an upload with it as `Authorization: Bearer` succeeds (through Playwright's `request` fixture, with no session cookie, as the CLI sends it), and once the admin has revoked it on `/users`, after the table and the revoke question have named it by its label (#368), the same upload is refused (401). Each browser gives its token to its own user (`tokenHolder`), as the three run it at once against one database.
12. Font (#510): in English and in Polish the page loads Inter from the App's own `static/fonts/`, only the files it preloads, and asks no other host for anything.

Hard-to-produce failures (410 edge cases, 429) are mocked per test with `page.route()`. There is no separate mocked-server E2E mode.

**Always-on invariant fixture.** Every E2E test, in every browser, runs under a Playwright fixture that intercepts all requests and fails if the test's password appears in any URL, header or body, and that fails after the test if `localStorage` or `sessionStorage` holds anything. Journeys added later inherit it.

### Security invariants
| Invariant | Layer |
|---|---|
| The password never reaches the server: no request body, header or URL contains it | Integration (request log) + every E2E test (always-on fixture) |
| Weak passwords are refused before any request is sent | Integration |
| Password fragments are scrubbed from the URL and history on every page (index, view, success, confirm) | DOM |
| The CSRF token is sent on every session-authed mutation | Integration |
| H is never persisted client-side (localStorage/sessionStorage) | Integration + every E2E test (always-on fixture) |
| Web Crypto is only available in a secure context | E2E (happy-dom doesn't model `isSecureContext`) |

### Mutation table
Each row is a small mistake and the layer that must catch it. A test that owns a row is checked by making that mistake in the code and watching the test fail; record the result in the PR. A test may move between layers as long as its rows are still caught. Issues point to the rows they own. These rows are mistakes of meaning, made by hand. `pnpm test:mutation` (§2) makes Stryker's small mechanical ones (a flipped condition, a dropped call), which doesn't replace them.

| # | Mutation | Must be caught by |
|---|---|---|
| 1 | Password added to the upload body | Integration + E2E (always-on fixture) |
| 2 | Password sent to `/release` instead of V | Integration (view) + E2E (always-on fixture) |
| 3 | H written to localStorage/sessionStorage | Integration + E2E (always-on fixture) |
| 4 | Weak-password check removed | Integration |
| 5 | A cached begin response reused on retry | Integration |
| 6 | CSRF header dropped from a session-authed mutation | Integration |
| 7 | Share options dropped from the note upload | Integration |
| 8 | Password fragment not scrubbed from the URL/history | DOM |
| 9 | UI left locked after an upload error | Integration (413 case) |
| 10 | Progress display removed | Integration |
| 11 | Key derivation or envelope diverges between browser and CLI | Unit (byte-identical BKV3 fixtures) |
| 12 | Server releases H twice, or skips the lockout | Python (`tests/integration/test_key_release.py`) |

## 7a. Page drivers

From [Frontend tests: drive pages through user-behaviour helpers instead of setup details](https://github.com/buzzdrop/buzzdrop/issues/235).

**Tests say what the user does; one driver per page says how.** A DOM or JS-integration test never loads a fixture, calls `init<Page>()`, stubs `fetch` or crypto, builds an event, or looks an element up by selector. It opens the page through its driver, acts through the driver's verbs, and asserts on what the user can perceive.

- **Where:** `tests/js/support/pages/`, one module per page, on a shared core:

  | Module | Opens | Verbs (examples) |
  |---|---|---|
  | `page.js` | the core: a fixture in its own happy-dom window, Testing Library queries bound to it, a user-event session | `openPage`, `screen`, `waitUntil`, `typeable`, `answerConfirmation` |
  | `upload.js` | `openUploadPage(options)` (index, logged in) | `switchToNote`, `writeNote`, `selectFile`, `dropFile`, `enterPassword`, `generatePassword`, `showPassword`, `hidePassword`, `copyPassword`, `setSendOptions`, `send`, `sendFile`, `sendNote`, `press`, `searchShares`, `sortSharesBy`, `nextSharesPage`, `copyShareLink`, `deleteShare`, `enterDropzonePassword`, `setDropzoneOptions`, `pasteMemo`, `createDropzone`, `copyRequestLink`, `collectDropzone`, `deleteDropzone`, `dropzoneShown` |
  | `success.js` | `openSuccessPage(options)` (`type: 'file' \| 'message'`, `language: 'en' \| 'pl'`) | `copyShareLink`, `copyOneClickLink`, `copyPassword`, `revealPassword`, `hidePassword` |
  | `confirm.js` | `openConfirmPage(options)` | `proceedToView` |
  | `view.js` | `openShare(options)` | `decryptWithPassword`, `decryptWithEnter`, `copyMessage`, `finishDownload` |
  | `users.js` | `openUsersPage(options)` | `generateToken`, `pasteTokenLabel`, `startGeneratingToken`, `finishTokenRequest`, `copyToken`, `revokeToken` |
  | `respond.js` | `openRespondPage(options)` (`link`, `server`, `encryption`, `maxBytes`, `language`) | `selectFile`, `writeNote`, `submit`, `submitFile`, `submitNote`, `doubleSubmitFile`, `submitUnreadableFile` |
  | `collect.js` | `openCollectPage(options)` (`submission`, `zone`, `sealed`, `server`, `maxAttempts`, `language`) | `collectWith`, `collectWithEnter`, `pressCollect`, `copyNote` |
  | `refusals.js` | through the drivers above, the page that calls a route (`PAGES`) | `whatThePageSays(refusal)`; `wordsAt()` reads the page strings, a JSON island found by its id, since it has no role or label |
  | `login.js` | `openLoginPage(options)` (the login page, its fragment-scrubbing script started; `path` sets the address, `refused` opens the page a wrong username or password gets) | none; `language()`, `title()`, `url()` and `historyLength()` |
  | `script-free.js` | `openGonePage(options)` (a page with no script, in `language: 'pl'`) | none; `language()` and `title()` read `<html lang>` and the tab title |
  | `language-menu.js` | `openLanguageMenuPage(options)` (the header menu on the login page) | `openMenu`, `openMenuWithKey`, `press`, `pickLanguage`, `clickElsewhere` |
| `toasts.js` | `openToastsPage(options)` (the flash toasts on the page a sign-in lands on; `flashed`, `tabHidden`, `language`), on fake timers | `wait`, `pointAt`, `pointAway`, `close`, `tabToClose`, `press`, `leaveTab`, `returnToTab`; `countdown()` reads the ring (aria-hidden) |

- **Naming rule:** verbs are what a user does, in the app's own words ("share", "decrypt", "proceed", "Copy one-click link"), not what the code does. Options describe the user's situation in app terms, and the driver turns them into fixtures, fixture edits, protocol-fake state and crypto stubs: `openShare({ type: 'message', link: 'one-click', maxAttempts: 3, server: 'claimed', download: 'in-progress', share: 'unsupported-format' })`, `openUploadPage({ account: 'with-email', sharesPerPage: 2, clipboard: 'blocked' })`, `enterPassword({ strength: 'weak' })`, `share({ server: 'too-large' })`. No test spells out an HTTP status or body.
- **Server situations come from the protocol fake** (§5–§6). The view and upload drivers put the page in front of a fake in both layers; a situation is produced by the fake's own state where it can be (a wrong password, a share someone already claimed or burned, a lockout) and by `failNext` otherwise (500, network, 413, rate limits). Drivers add no hand-written responses for the five protocol routes. Routes outside the fake (the shared-files status poll, `/api/token`) are answered by their driver.
- **One driver, two layers.** A driver takes `crypto: 'stub' | 'real'`: DOM tests run the stub (`tests/js/support/stub-crypto.js`: no PBKDF2, but a verifier the fake can check and a receipt matching the share's `receipt_hash`), JS-integration tests run the real `lib/crypto.js`. An integration test can hand one fake from the upload driver to `openShare({ uploaded: { backend, fileId } })` for a browser-only round trip. The dropzone drivers `respond.js` and `collect.js` run the stub only, until a JS-integration test needs those pages with the real `lib/dropzone-crypto.js`.
- **What a driver returns:** verbs, plus the outcomes a test can't see on screen: `url()`, `historyLength()`, `clipboardText()`, `formsSubmitted()` (submissions the page let through, which would navigate), `storage()`, `reportsSent()`, `requestsSent()`, `navigatedTo()`, `sharesIssued()`, `progressShown()`, `savedFile()`, and the fake itself (`backend`) for checks on server state. It hands out **no element handles**: everything on screen is asserted through Testing Library (§7b).
- **Lifecycle:** each `open…` call is a fresh page; `screen` queries the page opened last; the setup file closes them all after each test.
- Drivers are JSDoc-typed and pass `pnpm typecheck`.

## 7b. Querying through accessibility

From [#235](https://github.com/buzzdrop/buzzdrop/issues/235). Tests and drivers find elements the way a user or a screen reader does, and assert what that user perceives.

- **Query order:** role first (`getByRole('button', { name: 'Decrypt and view' })`, `getByRole('tab', { name: 'Note' })`, `getByRole('status')`, `getByRole('region', { name: 'Decrypted text' })`, `getByRole('article', { name })` for a share row), label next (`getByLabelText('Password')`), text last, and only for plain prose with no role (`getByText('Page 1 of 2')`). **Never** by `#id`, `data-testid`, class or `querySelector`; `within(element)` scopes a query to a row or card.
- **Assertions on perceivable state:** `toBeDisabled`/`toBeEnabled`, `toBeVisible`, `toHaveFocus`, `toHaveValue`, `toHaveTextContent`, `toHaveAccessibleName`, `toHaveAccessibleDescription`, `toHaveAttribute('aria-…')`. **Not** `.disabled`, `.style.display`, `.classList`, `.hidden` or `.textContent` on elements found by id. Role queries leave out hidden elements, so "no longer shown" is `queryByRole(…)` returning null, or `not.toBeVisible()` for text.
- **When a query can't find something, fix the page, not the test.** #235 gave the pages the semantics the tests (and users) rely on: live regions with a role (the view page's `status`, the named `Clipboard` status on index, success and users, with copies on the view page announced through its status line, `alert` for the token error), a `meter` for password strength and one `progressbar` (`templates/_progress_bar.html`) for uploads and for each step of opening a share, its step in `aria-valuetext`, named regions for the decrypted note, the walkthrough, the drop list and each token card, named share rows, real `<button>`s for copying a share link, stable names for copy buttons (`Copy link`, `Copy password`, `Copy one-click link`, `Copy token`), a stable name with `aria-pressed` for the `Show password` toggles (#326), errors tied to their fields with `aria-describedby`, and `aria-current="step"` on the walkthrough. Page scripts may keep looking elements up by id internally; this is about what the page exposes.
- **Visual-only state** (a badge's colour, which icon a toggle shows) has nothing to perceive beyond its text or name, and is asserted through those.
- **E2E** uses Playwright's equivalents (`getByRole`, `getByLabel`, `getByText`), never `page.locator('#…')` or a class, and the recipient's steps go through the verbs in `tests/e2e/support.js` (`proceedToView`, `decryptWithPassword`, `decryptWithEnter`, `decryptFile`, `decryptMessage`, `oneClickLink`).

## 7c. Languages

From [How do tests and CI work under i18n?](https://github.com/buzzdrop/buzzdrop/issues/268). Existing tests stay English (§4); these checks catch text left untranslated.

- **Catalog checks** (pytest, `tests/unit/test_translations.py`): `.pot` drift, `.po` sync, stale `.mo`, strict completeness (untranslated or fuzzy fails), no obsolete entries, placeholder and inline-tag parity.
- **Pseudo-locale check** (same file): a test-only locale `xx`, built in memory at test time and never committed or enableable, wraps every translation in markers. Each page on its `CONVERTED_PAGES` list is rendered in it, and words outside the markers fail. It reads the visible text, the `aria-label`, `title`, `placeholder` and `alt` attributes, the `data-*` attributes that become text (`data-confirm-message` and `data-confirm-action`, the confirmation dialog's question and button; `data-label`, the label a copy button is sized to), and every string in the `page-strings-json` island, plural forms included, so a bare literal in a `_<name>_strings.html` dict fails too (#369); an island string's `%(name)s` placeholders are not words. Allowed are brand names, user data, numbers, links the server renders and text inside a `translate="no"` element (the language menu's names and code, each in its own language, #287). The list grows with each i18n issue: the login, error and "drop is gone" pages (#284), the success page for a file and a note (#286), the confirm and view pages for a file and a note (#290), the users page, alone, with each of its flashes, and where it sends someone who may not see it (#292).
- **JS-literal check** (`tests/js/js-literals.test.js`, `node --test`): JS holds no user-facing text (#265). For each module on its opt-in `CONVERTED_MODULES` list, it parses the source (acorn) and fails on a string or template literal with words written straight into `textContent`, `innerText`/`innerHTML`, `title`, `placeholder`, `alt`, an `aria…` property or attribute (`setAttribute`), or `alert()`, including through `?:`, `||`, `&&`, `??` and `+`. A literal reaching the write through a variable or a function argument is not seen. Its own cases pin what it catches and lets through. The list grows with each i18n issue: `lib/strings.js`, `lib/format.js`, `features/clipboard-feedback/` and `pages/success/` (#286), `features/language-menu/` (#287), `features/shared-files/` (#289), `features/list-table/` and `features/dropzone-list/` (#506), `pages/confirm-download/` and `pages/view/` (#290), `pages/users/` (#292), `features/confirm-dialog/` (#320).
- **Polish E2E** (`tests/e2e/polish.spec.js`, all three browsers, journey 10 in §7):
  1. The browser locale is `pl-PL`, so `Accept-Language` negotiation is exercised.
  2. A text note makes the full round trip (send, open, decrypt) with the Polish UI checked.
  3. Switching to English in the menu (`POST /language`) persists across pages.
  4. The switcher is absent from the recipient's pages (confirm and view).

## 8. E2E harness and test profile

From [Pin down E2E harness facts: Playwright against the Buzzdrop Docker image](https://github.com/buzzdrop/buzzdrop/issues/156) and [Define the E2E test profile for the app container](https://github.com/buzzdrop/buzzdrop/issues/160).

- **Topology:** Playwright and its browsers run on the host or runner. They can't run in the Alpine image. The app runs from the Buzzdrop image and is reached at `http://localhost:<E2E_PORT>`, which is a secure context, so `crypto.subtle` works without TLS. Don't use Docker service-name origins: Chromium's headless shell ignores `--unsafely-treat-insecure-origin-as-secure`.
- **`webServer`** owns the container:
  - Command: `docker run --rm --init --env-file tests/e2e/e2e.env -p 127.0.0.1:${E2E_PORT:-5055}:5000 ${E2E_IMAGE:-buzzdrop-e2e}`
  - `url: /login`
  - `gracefulShutdown: { signal: 'SIGTERM' }`
  - `stdout`/`stderr: 'pipe'`

  Both `--init` and graceful shutdown are required, or the container outlives the run.
- **Host port 5055** (`E2E_PORT`), because 5000 is taken by the macOS AirPlay Receiver. `baseURL` is derived from it, unless `E2E_BASE_URL` names an App that is already running; then no `webServer` is started (CI, §9).
- **Profile `tests/e2e/e2e.env` (committed):** sets every variable the run relies on explicitly.

  | Variable | Value | Why |
  |---|---|---|
  | `FLASK_ENV` | `testing` | HTTP cookies; limiter on with relaxed limits (all E2E traffic comes from one IP) |
  | `FLASK_USER_1` | `e2e:<password>:false` | The regular user the journeys log in as (`USER` in `support.js`) |
  | `FLASK_USER_2` | `e2e-admin:<password>:true` | The admin, for the admin header and the users page (`ADMIN` in `support.js`; #299) |
  | `FLASK_USER_3`–`_5` | `e2e-token-<browser>:<password>:false` | Journey 11's token holders, one per browser project (`tokenHolder`, keyed by the project names in `playwright.config.js`); nobody logs in as them |
  | `FLASK_SECRET_KEY` | fixed dummy | Deterministic; silences the temporary-key warning |
  | `STORAGE_BACKEND` | `local` | No mounts; state disappears with `--rm` |
  | `DATABASE_URL` | `sqlite:////tmp/e2e/buzzdrop.db` | |
  | `UPLOAD_FOLDER` | `/tmp/e2e/uploads` | |
  | `EXPIRY_SWEEP_INTERVAL_SECONDS` | `0` | No background sweeps; expiry is checked when a link is opened |
  | `TZ` | `America/New_York` | A server clock that is neither UTC, nor Warsaw, nor the browser's zone, so a time stored or compared in the host's zone fails a journey ([#250](https://github.com/luprzybyl/buzzdrop/issues/250)); the image carries `tzdata` |
  | `SMTP_*` | empty | No notification mail |

  Lockout keeps its defaults (`KEY_RELEASE_MAX_ATTEMPTS=1`, burn on), so journey 4 tests it for real.
- **`.dockerignore`:** at least `.env`, `buzzdrop.db*`, `uploads/`, `node_modules/`, `.venv/`, `__pycache__/`; the file itself is the full list ([#163](https://github.com/buzzdrop/buzzdrop/issues/163)). Without it, `COPY . .` bakes a developer's `.env` and DB into the image, and `load_dotenv` fills in anything the profile leaves unset.
- **Isolation:** one fresh container per `playwright test` run, shared by all browser projects and workers. **No test-only reset or seed hooks.** Each test uploads under a unique filename and finds its own row.
- **Downloads:** `page.waitForEvent('download')` + `download.path()` captures the Blob save byte-exact. PBKDF2 costs about 40–90 ms per derivation, which is negligible.
- **Config:** projects Chromium, Firefox and WebKit; `retries: 0`; `trace: 'retain-on-failure'`, `screenshot: 'only-on-failure'`, `video: 'off'`; `reducedMotion: 'reduce'`, because animations moved elements under clicks and lost some of them (the app collapses every animation under `prefers-reduced-motion`); `timezoneId: 'Asia/Tokyo'`, a viewer zone far from the server's `TZ`, so a time shown or sent in the wrong zone fails a journey (#250).
- **Browser matrix:** every journey runs in all three browsers. After the first failure in Firefox or WebKit that has no real bug behind it, Chromium keeps every journey and the other two run only journeys 1, 2 and 5.

## 9. CI

From [Lay out the two-tier JS CI](https://github.com/buzzdrop/buzzdrop/issues/162) and [How is the protocol fake kept honest against the real server?](https://github.com/buzzdrop/buzzdrop/issues/168).

All gating CI lives in `ci.yml`. **`build-test.yml` is deleted** (it duplicated the Docker pytest run on a different Python). The triggers stay as they are: push to `main` and PRs to `main`. There are **no path filters**. A `concurrency` group with `cancel-in-progress` applies to PR runs.

| Job | Needs | Does |
|---|---|---|
| `js-fast` | — | `pnpm/action-setup` (`packageManager`) → `setup-node` (`.nvmrc`, `cache: pnpm`) → `pnpm install --frozen-lockfile` → `pnpm typecheck` → `pnpm test:unit` → `pnpm test:dom` → `pnpm build:css` + `git diff --exit-code static/css/app.css` |
| `build` | — | plant decoy `.env`/DB/upload files → `docker build --target runtime` and `--target test` (#386) → fail if a decoy is in either image (`.dockerignore`, #163) → check `runtime` runs as uid 10001 and refuses to start without secrets → `docker save` → upload the images as an artifact |
| `pytest` | `build` | `docker load` → pytest in the image, where a skipped test fails the run (`--fail-on-skip`) → `db.json` migration smoke test → **DOM-fixture drift check** → **protocol-contract drift check** |
| `e2e` | `build` | `docker load` → `pnpm/action-setup` + `setup-node` + `pnpm install --frozen-lockfile` → start the `runtime` image on the runner (`--init`, `e2e.env`, `127.0.0.1:5055`) → `node_modules/.bin/playwright test` inside `mcr.microsoft.com/playwright:v<version>-noble` with `--network host` and `E2E_BASE_URL` (browsers and OS packages come with the image: no apt, no browser download; `tests/js/ci.test.js` keeps the tag equal to the installed `@playwright/test`) → stop the App |

- **Drift checks:** mount the workspace into the image, run the generators (`render_dom_fixtures.py`, `record_protocol_contract.py`), then `git diff --exit-code tests/js/fixtures/` on the runner.
- **E2E failure artifacts:** `playwright-report/` and `test-results/` are uploaded `if: failure()` and kept for 7 days.
- **Cleanup:** drop the unused `docker:dind` service and the dead `/tmp/.buildx-cache` step.
- **Merge gating:** `js-fast`, `pytest` and `e2e` are required status checks on `main` (a repo setting).
- **Mutation testing** (§2, [#312](https://github.com/buzzdrop/buzzdrop/issues/312)) is not in CI. It is a tool run by hand when a sensitive module changes: a full run takes hours, a loaded runner inflates the score (a timeout counts as detected), and the journeys it can't see are already held by E2E.

## 10. Out of scope

- Visual regression, accessibility audits, performance and load testing.
- Changes to the Python test suite beyond what this strategy names.
- CLI ↔ browser cross-client E2E: format interop is proven by the shared byte-identical BKV3 fixtures.
- E2E of the admin token UI: the users page is covered in the DOM layer (§7), and nothing in it needs a real browser plus server.
- SRI for ES modules imported by entry scripts. It was fixed outside this strategy by the import map in `base.html` ([SRI does not cover ES modules imported by entry scripts](https://github.com/buzzdrop/buzzdrop/issues/166)), and the DOM fixtures strip that map.
- The `/release` 404-vs-403 mismatch. It was fixed outside this strategy ([Burned share: /release returns 404, CLAUDE.md says 403, view.js shows a generic error](https://github.com/buzzdrop/buzzdrop/issues/169)): 404 is the intended answer for a missing or burned share, `docs/dev/share-protocol.md` §Routes now says so, and `view.js` shows a message for it. The fake and contract follow whatever `app.py` returns.
