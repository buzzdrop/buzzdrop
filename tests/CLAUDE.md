# tests

- `unit/`: utilities, database functions, SRI hash generation
- `integration/`: routes, workflows, SRI HTML attributes
- `contract/`: the backend contract every `db` engine must pass
- `js/`: browser-JS tests
- `e2e/`: Playwright journeys

## Fixtures and clocks

`conftest.py` gives each test session a temporary upload directory and database file, and truncates the tables per test function. The test users are `testuser:password:false` and `adminuser:adminpass:true`, set as environment variables in fixtures.

The clocks are pinned away from UTC and Warsaw, so a naive or wrong-zone timestamp fails a test:
- `America/New_York` for pytest (conftest), the DOM tests (`vitest.config.js`) and the E2E server (`tests/e2e/e2e.env`);
- `Asia/Tokyo` for the E2E browser (`playwright.config.js`).

Write test times with `timestamps.utcnow()`.

## Skipped tests

CI runs `pytest --fail-on-skip` (`conftest.py`), so a skipped test fails there. A test that needs a package gets it from `requirements-dev.in`, which includes the runtime's and the CLI's locks.

## Boundaries

When behaviour turns on a specific value (a time, a length, a size, a count, a minimum or maximum), test at that value's boundaries, in every tier: the last value on one side and the first on the other, one smallest unit apart. A value well inside or well past the limit doesn't count, since it passes with the limit off by one or missing.

- A password that hides itself after `REVEAL_MS`: still shown at `REVEAL_MS - 1`, hidden 1 ms later (`js/dom/success.test.js`).
- A drop that expires at a given moment: the `clock` fixture (`conftest.py`) stops the app's clock, and `TICK` is its smallest step. The link works at `clock.iso(TICK)` and is gone at `clock.iso()`.
- At most 255 characters: 255 accepted, 256 refused. A range needs both ends: for 1 to 10, test 0, 1, 10 and 11.

**Then go through the edge cases.** Both sides of the boundary can pass while the limit is wrong for an unusual value: a name cut at 65,535 bytes was tested on both sides, but only with one-byte letters, so never with a cut in the middle of a letter (#543). A limit on a value that comes from outside (a request, a file, the environment, the user) is tested at every one of these that applies to it. A limit on a value only our own code sets, such as a read chunk or a timeout we hand a library, needs both sides of its boundary and no more:

- **Empty, zero, one, negative, missing.**
- **Text:** multi-byte letters, emoji, combining marks, and a cut in the middle of a letter; characters against bytes.
- **Numbers:** not a number, a fraction, infinity, larger than the type holds.
- **Times:** the exact moment, time zones, a leap day, the first and last year accepted.
- **Lists:** no items, one, exactly a full page or batch, one more.
- **Repeated or simultaneous actions at the limit:** the last attempt, a second click, two requests at once.
- **Limits that work together**, such as a name and a file that share one request.
- **The same limit in two places** (browser and server, CLI and server): both tested, and they agree.

No such limit and no edge case that applies to it is left out, in new code or changed code. When something else enforces the limit (`requests`, the browser), test that we hand it the right value and what we do when it strikes.

In JS, a name whose cut falls inside a two-byte letter, since `MAX_NAME_BYTES` is odd (`js/dropzone.test.js`):

```js
const name = 'ż'.repeat(Math.ceil(MAX_NAME_BYTES / 2));
```

In Python, the last moment UTC can name and the first it can't, one microsecond apart, written in a zone behind UTC:

```python
@pytest.mark.parametrize('raw, accepted', [
    ('9999-12-31T18:59:59.999999-05:00', True),
    ('9999-12-31T19:00:00-05:00', False),
])
```

**A test never keeps its own copy of a limit.** It imports the one the code uses, with `+ 1` or `- 1` for the other side (`TOKEN_LABEL_MAX_LENGTH + 1`). The import is the reference to the real value: it can't go stale the way a copy, or a comment saying where a copy came from, can.

- **The code has a bare number:** give it a name there first (`MAX_STATUS_IDS` in `app.py`), and use the name in both places.
- **The code has a constant it doesn't export:** export it (a feature's through its `index.js`, as `COPIED_FLASH_MS`).
- **The limit is in a template:** pass it in from a constant (`MEMO_MAX_LENGTH`), or have the test read it off the page (`timeoutOf` in `js/support/pages/toasts.js`).
- **The limit is configuration:** read it from the config, or set one in the test. Never test the value itself, since whoever runs the server chooses it. Test the range `Config.validate()` allows, and a default only when we promise it.

Don't give an imported constant another name in the test.

**The value itself gets one test, and only where changing it by accident would do harm:** it breaks a format (`SALT_LENGTH` in `js/dropzone-crypto.test.js`), weakens security (`MIN_ENTROPY_BITS`, `MIN_SECRET_LENGTH`) or puts two copies out of step (the CLI's label limit and the server's). Put it in the test file of the module that owns the value, one test per value, with the number in its name. It is the only place that writes the number down, so that changing it takes a second, deliberate edit. When a change either way does harm (a format, two copies, the token hash's iterations), the test pins the value exactly. When only one way does (a shorter salt, a lower entropy floor), it holds that side, `>= 16`, so raising the value needs no second edit and lowering it still does. Tuning, such as how long "Copied!" shows, needs none.

Prove a boundary test before you commit it: move the limit in the code by one unit, see the test fail, and put it back. When the limit in the code turns out to be wrong, open an issue for it rather than pinning the wrong value.

## Shared cases (`parity/`)

`docs/dev/client-parity.md` §Keeping them in step says what holds the browser, the server and `buzz` together.

- `parity/cases.json`: inputs all three must judge alike. A change to a rule on passwords, names, memos, token labels or expiries changes its cases, and then every part that fails.
- `parity/refusals.json`: every `code` a route refuses with, and what the page says. `refusal_scan.py` reads them out of the server's source, and fails on a refusal in a shape it doesn't know: write it as the others are, or teach the scan, with a case in `unit/test_refusal_scan.py`. A new `code` or a changed status fails `unit/test_refusal_codes.py` until it is listed, then `js/dom/refusals.test.js` until the page has words for it, and `unit/test_cli_refusals.py` holds `buzz` to it.

## Browser-JS tests (`js/`)

**`docs/frontend-test-strategy.md` is the locked spec.** It covers layers, runners, the page-script refactor, DOM fixtures, the protocol fake, the scenario catalogue, page drivers, accessibility-first queries, E2E and CI. Read it before adding or changing any JS test or test harness.

DOM and JS-integration tests drive each page through its driver in `tests/js/support/pages/`. They query only by role, label or text (Testing Library), never by id or class. The one exception is the page strings (`page-strings-json`, read by `refusals.js`): a JSON island has no role, label or visible text.

## Mutation testing

`pnpm test:mutation` (StrykerJS, #312) mutates browser JS and checks that some unit, DOM or JS-integration test fails for each mutant. It writes `reports/mutation/index.html` (the surviving mutants) and prints the score. E2E and Python are out. Nothing runs it automatically and nothing gates on the score: run it when you change a module it covers, and read the survivors.

```bash
pnpm test:mutation                                     # the security modules (SECURITY_MODULES in shared.js): minutes
pnpm test:mutation 'static/js/features/composer/**'    # the globs given
pnpm test:mutation --all                               # all that coverage measures: about two hours on a 10-core laptop
```

Stryker takes one test runner per run, so `tests/js/mutation/run.js` runs two and merges them (spec §2):
1. `dom.config.js`: the Vitest tiers, with per-test coverage. `TZ` reaches the tests through the process (`pinClock` in `shared.js`), because Vitest's `env` doesn't move the clock in Stryker's worker threads.
2. `unit.config.js`: the command runner reruns `unit-tier.js` (the `tests/js/*.test.js` files that import from `static/js`) for each mutant, on only the mutants step 1 missed. A unit test that only reads files is left out, since under Stryker the source holds every mutant at once.
3. The merge (`report.js`, tested in `tests/js/mutation-report.test.js`): a mutant is detected when either tier detects it.

A timeout counts as detected. When a loaded machine slows the runs, timeouts pile up and the score rises, so a score well above the last one with many timeouts is the machine, not the tests. Many survivors are `StringLiteral` mutants in text and constants, which no behaviour test should pin; look at the changed conditions and arithmetic first.

## Protocol contract

The JS protocol fake (`tests/js/support/protocol-fake.js`) is held to responses recorded from `app.py`, but only for requests that a scenario sends. A new server response that nothing exercises passes every check silently. So when a response of one of the routes named in root `CLAUDE.md`, *Protocol contract — keep in step*, changes:

1. Add or adjust a scenario in `tests/fixtures/protocol_scenarios.py`.
2. Run `pnpm fixtures`.
3. Update the fake and its `EMITS` table until `pnpm test:dom` passes.

Remove a scenario only together with the server behaviour it records. A new route that the browser calls in the upload/view flow is added to the fake the same way.

## E2E (`e2e/`)

Playwright runs on the host against the app image (spec §7–§9 of `docs/frontend-test-strategy.md`). The config's `webServer` starts one container per run, using the profile in `tests/e2e/e2e.env` on `127.0.0.1:5055` (`E2E_PORT`), and stops it afterwards. `E2E_IMAGE` picks another tag. With `E2E_BASE_URL` set, the config starts nothing and uses the App already running there: that is how CI runs it, in the Playwright image, whose version must match `@playwright/test` (`tests/js/ci.test.js`).

```bash
docker build -t buzzdrop-e2e .                         # again after any app-code change
pnpm exec playwright install chromium firefox webkit   # once
pnpm exec playwright test
```

Every spec imports `test` from `tests/e2e/fixtures.js`, never from `@playwright/test`. Its always-on guard fails a test whose share password reaches any request or cookie, or that leaves anything in localStorage or sessionStorage. So draw every password from the `sharePassword` fixture.

Animations are off (`reducedMotion: 'reduce'`) because they move elements under clicks.
