# Client parity: browser, server and `buzz` CLI

ADR-0004 makes the browser, the server and the `buzz` CLI one product. This page lists the rules they share (validation, limits, defaults, outcomes), what each part does with them, and every place where they differ. A difference is either a **bug**, with its issue, or **intended**, with the reason. The CLI's terse English is fine. A difference in meaning isn't.

Audit: #545, on `main` at `981dd0d` (after #541, #547–#553). Each row was read in the code. A row marked _tried_ was also run against a local server (`flask run` and gunicorn, `MAX_CONTENT_LENGTH=1048576`), through the CLI and the API.

When a change touches a rule below, update its row in the same PR.

## Rules

### Passwords

| Rule | Browser | Server | CLI | Verdict |
|---|---|---|---|---|
| Strength | Refuses a missing or common password, or one under `MIN_ENTROPY_BITS` (45), for drops and dropzones (`assessPassword`) | Never sees the password | The same estimate (`assess_password`), for `-p` and a typed dropzone password, before anything is sent. `dropzone collect` doesn't judge the password, as the collect page doesn't. Both held to `tests/parity/cases.json`. The CLI splits graphemes as `Intl.Segmenter` does (UAX #29, Unicode 17), including the virama rule the `regex` package reads more loosely (`_graphemes`). One gap, intended: a few code points Unicode 17 leaves unassigned (U+0B53, U+0B54) are marks to `regex`, so the CLI counts one character fewer; fuzzing found it only refusing what the browser accepts, never the reverse. Browsers differ by ICU version too | Fixed by #546 |
| Generated passphrase | 6 EFF words | – | 6 EFF words, same list | Agree |
| Encoding before PBKDF2 | `TextEncoder` (UTF-8; a lone surrogate becomes U+FFFD) | – | `str.encode('utf-8')`. A password from argv with bytes that aren't UTF-8 (Linux) is refused before anything is sent, for drops and dropzones, as #552 does for names | Fixed by #546 |
| Unicode normalization | None | – | None | **Bug**: both hash the code points as typed, so `é` typed as one code point and as `e` + accent are different passwords. Decided: normalize to NFC in both clients before PBKDF2 (a change to the key derivation, so `docs/how-it-works.md` and its fingerprint follow) #574 |
| Password in the one-click link | Percent-encoded (`buildOneClickLink`) | – | Percent-encoded (`build_one_click_link`) | Fixed by #547 |

### Files and names

| Rule | Browser | Server | CLI | Verdict |
|---|---|---|---|---|
| Type allowed (drop) | Refused when the file is chosen (`isAllowedFile`) | `/upload` checks the extension of `drop.<ext>` (`allowed_file`) | Refused by the server after the whole file is encrypted and uploaded: the CLI doesn't know `ALLOWED_EXTENSIONS` | **Bug** #569: the CLI needs the server's limits before it uploads |
| Type allowed (submission) | The respond page refuses it when the file is chosen | `/dropzone/<id>/submit` can't check: the file part is named `submission` and the name rides inside the ciphertext. A crafted request with any type is stored (_tried_) | – | **Intended**: the server never learns a submission's name. The allowlist is a courtesy to the requester, not a guard. A drop does show its extension to the server (`docs/how-it-works.md`) |
| Folders and `-z` | – | `zip` isn't in the default `ALLOWED_EXTENSIONS` | Sends `<name>.zip`, and `--help` suggests `-z` for blocked extensions. A default server refuses both, after the upload (_tried_) | **Bug** #568 |
| Name with no real extension (`pdf`, `.pdf`, `README`) | The whole name counts as the extension: `pdf` and `.pdf` are sent as `drop.pdf`; `README` is refused unless `readme` is allowed | Sees only `drop.<ext>` | Refuses all three before anything is sent (_tried_), so the name never reaches the server as an extension (#465) | **Intended**. The browser sends such a name only when it is itself an allowed extension, so it shows the server nothing. The CLI can't know the allowlist, so it refuses them all |
| Name that isn't valid UTF-8 | Can't happen (`File.name` is a string) | – | Refused before `/upload/begin` | Fixed by #552 |
| Longest name | 65,535 UTF-8 bytes in the envelope | – | 65,535 | Agree |

### Sizes

| Rule | Browser | Server | CLI | Verdict |
|---|---|---|---|---|
| Too large (drop) | The New drop page leaves it to the server: the whole file is encrypted and sent first | 413 `file_too_large` for the whole request | Leaves it to the server. Under gunicorn the 413 comes as soon as the headers arrive, and the CLI prints `Server returned 413: File too large`, leaving the progress bar half drawn (_tried_). Not tried behind a proxy | **Bug** #570 for the browser: the New drop page has `max_content_length` and should refuse before sending, as the respond page does. CLI: #569 |
| Too large (submission) | The respond page refuses before sending (#541) | 413 | – | Agree |

### Memos

| Rule | Browser | Server | CLI | Verdict |
|---|---|---|---|---|
| Dropzone memo | `maxlength=200`, counted in UTF-16 units | Cut to 200 code points without saying so | Sent as given, no warning (_tried_: 250 characters stored as 200) | **Bug** #571: refuse an over-long memo (`invalid_memo`) instead of cutting it, and check it in the CLI |
| Drop memo | No limit on the field | No limit: a 5,000-character memo is stored (_tried_) | No `--memo` for drops | **Bug** #571: a drop's memo needs the dropzone memo's limit |
| Counting | UTF-16 units: 200 units hold 100 emoji | Code points: 200 emoji | – | Part of the memo bug: count the same way (code points) in both |

### Expiry

| Rule | Browser | Server | CLI | Verdict |
|---|---|---|---|---|
| Must name a moment | Sends `toISOString()` of the local time | Refuses a time without a zone (`invalid_expiry`) | Refuses one without a zone, before sending (_tried_) | Agree |
| Half-filled field | A `datetime-local` that isn't complete has the value `""`. Nothing reads `validity.badInput`, so the drop or dropzone goes out with no expiry and no warning. Read in the code; not tried in a browser (the pane wouldn't take typing into the field) | – | – | **Bug** (likely) #573: check `badInput` and refuse |
| In the past | Accepted | Accepted | Accepted (_tried_) | **Bug** #573. Decided: an expiry in the past is refused by all three (the server with `invalid_expiry`), since a drop or dropzone that expires before it is sent is born dead |

### Notifications

| Rule | Browser | Server | CLI | Verdict |
|---|---|---|---|---|
| Drop: notify when opened | Checkbox, account email | `notify_on_open` | Not offered | **Intended** for now: the CLI has no drop options beyond `--expiry`. Add `--memo` and `--notify` to `buzz` if wanted |
| Dropzone: notify on submission | Checkbox; never sends an address | Only the account's own address (`notification_email_mismatch` otherwise) | `--notify`, and `--email ADDR`, which can only repeat the account's address; `--help` says "default: account email" | **Bug** #575: drop `--email`, or say in its help that it must be the account's address |
| Refusal text | The dropzone form has no text for `notifications_unconfigured`, `account_email_missing`, `account_email_invalid`, `notification_email_mismatch`, so it says "Could not create the dropzone" | The `error` says "Open notifications…" for a submission notification too | Prints the server's `error` and `code` | **Bug** #575 |

### API tokens

| Rule | Browser | Server | CLI | Verdict |
|---|---|---|---|---|
| Label length | `maxlength=64` (UTF-16 units: 32 emoji) | 64 code points (64 emoji accepted, _tried_) | 64 code points, checked before login | Agree on 64; the browser counts UTF-16 units, as for memos |
| Label characters | Explains `invalid_label` as "at most 64 characters, on one line" | Refuses anything `str.isprintable()` refuses, which is more than control characters: a ZWJ emoji (`👨‍💻`) or a non-breaking space is refused with the text "label must not contain control characters" (_tried_) | Checks only the length, so a refused label fails after login, with the server's text | **Bug** #572: decide which characters a label may hold (allow format characters such as ZWJ), word the refusal for what it refuses, and check it in the CLI before logging in |

### Dropzones

| Rule | Browser | Server | CLI | Verdict |
|---|---|---|---|---|
| Deleting one that is already gone | Counts as deleted | 404 | Error, exit 1 | **Intended**. The browser deletes a row it listed, which another tab may have deleted. The CLI deletes an id typed by hand, where a 404 more likely means a typo |
| State in the list | Awaiting submission, Submission ready, Collected, Locked, Expired (`zoneState`) | `status` is only `active` or `expired`, plus the fields the state comes from | Prints `status` (`active`/`expired`) and two yes/no columns. A locked zone shows as `active` | **Bug** (low) #576: the CLI should show the same five states |
| Locked zone | The collect page shows it as locked, with no password field | – | Asks for the password, then reports the lock | **Bug** (low) #576 |
| Rate limit while collecting | "Too many tries in a short time" | `code: rate_limited` on its 429 | The same meaning | Fixed by #548 |
| 410 while collecting | Tells "already collected" from "can no longer be collected" (expired) | `expired`, `collected`, `claimed`, or no code for an already released zone | "already released or expired" for the release, "already collected (or expired)" for the submission | **Bug** (low) #576: one text per code, as in the browser |
| Wrong password | "Incorrect password. 1 attempt remaining." (plural forms) | `attempts_remaining` | "incorrect password (1 attempts remaining)" | **Bug** (wording) #576 |

### Attempts and rate limits

| Rule | Browser | Server | CLI | Verdict |
|---|---|---|---|---|
| Drop: wrong password | Burns the drop after `KEY_RELEASE_MAX_ATTEMPTS` | Counts per drop | Can't open drops | – |
| Rate limits | "Too many tries in a short time" / "Too many requests" for `rate_limited` | 429 `rate_limited` | Prints `Server returned 429: … (rate_limited)` on dropzone calls, `Server returned 429: …` on uploads | Agree on meaning |

## Server answers that differ between similar routes

| What | Where | Verdict |
|---|---|---|
| Note text that isn't valid base64 | `/upload` refuses it since #549 (`b64decode(validate=True)`). `/dropzone/<id>/submit` still decodes laxly: `…!!!` is accepted and stored (_tried_) | **Bug** #577: decode strictly in both |
| Envelope magic | `/dropzone/<id>/submit` refuses a blob that isn't `BKD1`. `/upload` stores one that isn't `BKV3` (_tried_), which no one can open | **Bug** (low) #577 |
| No file | `/upload` with no file part redirects (302) to the index page, even for a client that asked for JSON (_tried_) | **Bug** #577 |
| Refusals without a `code` | `/release` (400, 403, 404, 410 "already released", 429 lock), `/download` (403, 405, 410 "already downloaded"), `/report_decryption`, and the dropzone routes' 400, 403, 404, 410 "already released", 429 lock. Clients go by the status alone. | **Bug** (low) #577. The uniform answers (#240: `/download`'s 403, `/release`'s 404) must stay uniform, but one fixed `code` each reveals nothing |
| Failure reports | The browser's drop flow (`report(deps, null)`) and the CLI's dropzone collect send `{"success": false, "receipt": null}` when decryption fails. The server requires a valid receipt, so it always answers 400 (_tried_) and `decryption_success` is never `false`. The browser's dropzone flow sends no failure report | **Bug** #578: decide whether a failure is recorded. If not, stop sending it from both clients |

## Wording

| What | Verdict |
|---|---|
| The browser maps every server `code` to its own text. The CLI prints `Server returned <status>: <error>`, with `(<code>)` on dropzone calls only | **Intended**: the CLI shows the server's English. Add the `code` on upload errors too, for scripts (#576) |
| The CLI prints `Share link:`; `CONTEXT.md` says **drop link** (_share link_ is on its _Avoid_ list) | **Bug** (wording) #576 |
| `templates/_dropzones_strings.html` still holds the strings of the old in-list collect (`collecting`, `enterPassword`, `no_submission`, `release_failed`, `download_failed`, `collected`, `incorrect`, `attemptsRemaining`, …), which no script reads | **Bug** (cleanup) #575 |
| `/upload`'s protocol refusals (`invalid_upload`, `share_unavailable`, `share_not_owned`, `upload_failed`) have no text of their own on the New drop page, which says "Could not send the drop" | **Intended**: none of them is the user's doing |

## Offered by one client only

| What | Where | Verdict |
|---|---|---|
| Notes | Browser (#247) | Open issue |
| A drop's memo and open notification | Browser | See [Notifications](#notifications) and [Memos](#memos) |
| Opening a drop, listing and deleting drops, listing and revoking tokens | Browser | **Intended**: the CLI is the sender's and requester's tool |
| Collecting from a script (`buzz dropzone collect -o`) | CLI | **Intended** |

## Agree

PBKDF2 iterations (600,000), salt (16 bytes), IV (12), receipt (32), the 65,535-byte name limit, 6-word passphrases, the 64-character label limit, an expiry that names a moment.

## Keeping them in step

Tracked in #579.

1. **One list of cases.** `tests/parity/cases.json` holds inputs and the outcome every part must give (accepted, or refused with a `code`): passwords (#546: run by `tests/js/passphrase.test.js` and `tests/unit/test_cli_password_strength.py`), names and extensions, memos, labels, expiries. `pytest` runs it against the server (test client) and the CLI's functions, `vitest` against the browser's. A rule that changes in one part then fails the other two.
2. **The server tells clients its limits.** The browser gets `ALLOWED_EXTENSIONS`, `MAX_CONTENT_LENGTH` and the memo and label limits from the template; the CLI gets nothing, so it learns them after an upload. `/upload/begin` (or a small `/api/limits`) could return them, so the CLI refuses before it encrypts, as the browser does.
3. **Every refusal has a `code`, and every client has an answer for every code.** A test lists the codes `app.py` can return and fails while a code has no text in the browser's string table it reaches, unless it is marked as one the page explains generically. The CLI shows the code.
4. **A row here per rule.** A PR that adds or changes a rule updates its row, as `wiki/features.md` is kept for features.
