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
| Unicode normalization | NFC before PBKDF2 (`pbkdf2Master`) | – | NFC before PBKDF2 (`_derive_master`), for drops and dropzones alike. `é` typed as one code point and as `e` + accent are the same password; held to the shared vectors in `tests/js/crypto.test.js` and `tests/unit/test_cli_crypto.py` | Fixed by #574 |
| Password in the one-click link | Percent-encoded (`buildOneClickLink`) | – | Percent-encoded (`build_one_click_link`) | Fixed by #547 |

### Files and names

| Rule | Browser | Server | CLI | Verdict |
|---|---|---|---|---|
| Type allowed (drop) | Refused when the file is chosen (`isAllowedFile`) | `/upload` checks the extension of `drop.<ext>` (`allowed_file`) | Refused before zipping, reading, encrypting or `/upload/begin`, using `GET /api/limits`; a server too old to answer it still refuses after the upload | Fixed by #569 |
| Type allowed (submission) | The respond page refuses it when the file is chosen | `/dropzone/<id>/submit` can't check: the file part is named `submission` and the name rides inside the ciphertext. A crafted request with any type is stored (_tried_) | – | **Intended**: the server never learns a submission's name. The allowlist is a courtesy to the requester, not a guard. A drop does show its extension to the server (`docs/how-it-works.md`) |
| Folders and `-z` | – | `zip` isn't in the default `ALLOWED_EXTENSIONS`, on purpose (`docs/dev/configuration.md`) | Sends `<name>.zip`. Refused before zipping when the server doesn't allow `.zip`, as any type is (#569); `--help` and the no-extension error say `-z` needs a server that does | **Intended**: `.zip` is opt-in on the server (#568) |
| Name with no real extension (`pdf`, `.pdf`, `README`) | The whole name counts as the extension: `pdf` and `.pdf` are sent as `drop.pdf`; `README` is refused unless `readme` is allowed | Sees only `drop.<ext>` | Refuses all three before anything is sent (_tried_), so the name never reaches the server as an extension (#465) | **Intended**. The browser sends such a name only when it is itself an allowed extension, so it shows the server nothing. The CLI refuses them all rather than treat a full name as an extension |
| Name that isn't valid UTF-8 | Can't happen (`File.name` is a string) | – | Refused before `/upload/begin` | Fixed by #552 |
| Longest name | 65,535 UTF-8 bytes in the envelope | – | 65,535 | Agree |

### Sizes

| Rule | Browser | Server | CLI | Verdict |
|---|---|---|---|---|
| Too large (drop) | The New drop page refuses before sending (#570), counting the memo and the email in the request | 413 `file_too_large` for the whole request | Refuses before reading, encrypting or `/upload/begin`, using `GET /api/limits` and the same conservative multipart room as the browser; a zip is measured after compression. A server too old to answer it still refuses after the upload | Fixed by #569 |
| Too large (submission) | The respond page refuses before sending (#541) | 413 | – | Agree |

### Memos

| Rule | Browser | Server | CLI | Verdict |
|---|---|---|---|---|
| Memo length (dropzone and drop) | Refused over 200 before anything is sent (`data-max-characters` on the field) | 400 `invalid_memo` over 200 (`MEMO_MAX_LENGTH`) | `buzz dropzone create --memo` refuses before anything is sent (`MEMO_MAX_LENGTH`, held to the server's by a test); no `--memo` for drops | Fixed by #571 |
| Counting | Code points (`countCharacters`, `static/js/lib/count-characters.js`), as for token labels; a line break is one | Code points; a line break is one, though a form sends it as CRLF (`_normalize_memo`) | Code points, a line break is one | Fixed by #571 |
| Spaces around it, for a memo and a token label | Dropped by `trim()`: also a byte order mark (U+FEFF), not a next-line character (U+0085) or U+001C–U+001F | Dropped by `strip()`: the reverse | As the server | **Intended**: no keyboard types these characters. With one at the end of a text of exactly the limit, the browser refuses what the server would take (U+0085), or sends the text without it (U+FEFF) |

### Expiry

| Rule | Browser | Server | CLI | Verdict |
|---|---|---|---|---|
| Must name a moment | Sends `toISOString()` of the local time | Refuses a time without a zone (`invalid_expiry`) | Refuses one without a zone or a time of day, and anything that isn't a valid time, before sending, each with its own message (#559) (_tried_) | Agree |
| Half-filled field | A `datetime-local` that isn't complete has the value `""` and `validity.badInput`; both forms refuse it with the `invalid_expiry` text and send nothing (`lib/format.js` `expiryOf`) | – | – | Agree since #573: a field the browser can't read is refused, never sent as no expiry |
| None given | An empty field is no expiry | An empty `expiry` is no expiry | Leave out `--expiry`; an empty one is refused | **Intended**: an empty `--expiry` is a slip, such as an unset variable in a script, and the drop would go out without the expiry asked for |
| Past the year 9999 in UTC | Left to the server, whose refusal has the same text | Refused (`invalid_expiry`, #526) | Refused before sending | **Intended**: such a date is a slip, and the refusal comes back at once |
| In the past | Refused, now included, with the `invalid_expiry` text; nothing is sent | Refuses a moment at or before now (`invalid_expiry`, `timestamps.parse_upcoming_expiry`), before the share is bound | Refuses one at or before now, before sending | Agree since #573: a drop or dropzone that expires before it is sent is born dead. The browser checks against its own clock, the server against its own, so a skewed clock may still be refused by the server |

### Notifications

| Rule | Browser | Server | CLI | Verdict |
|---|---|---|---|---|
| Drop: notify when opened | Checkbox, account email | `notify_on_open` | Not offered | **Intended** for now: the CLI has no drop options beyond `--expiry`. Add `--memo` and `--notify` to `buzz` if wanted |
| Dropzone: notify on submission | Checkbox; never sends an address | Only the account's own address (`notification_email_mismatch` otherwise) | `--notify`; never sends an address (`--email` is gone) | Fixed by #575 |
| Refusal text | The dropzone form has its own text for `notifications_unconfigured`, `account_email_missing`, `account_email_invalid`, `notification_email_mismatch` | The `error` names no kind of notification ("Notifications are not configured…"), so it fits a drop and a dropzone | Prints the server's `error` and `code` | Fixed by #575 |

### API tokens

| Rule | Browser | Server | CLI | Verdict |
|---|---|---|---|---|
| Label length | 64 code points, checked before sending | 64 code points (64 emoji accepted, _tried_) | 64 code points, checked before login | Agree since #572 |
| Label characters | Leaves them to the server; its text for `invalid_label` names the rule, except for lone surrogates, which are next to impossible to type or paste | Refuses control characters, line breaks, text-direction controls (`TOKEN_LABEL_REFUSED`) and lone surrogates (`invalid_label`). Allows the rest, such as the joiner in `👨‍💻` or a non-breaking space | The same rule (`label_refusal`), checked before login; a test compares the two for every code point | Fixed by #572. **Intended:** the browser doesn't check the characters itself. The server's refusal comes back at once and the label stays in the field, while in `buzz` it would come only after logging in |
| Label of only invisible characters | Leaves it to the server, which stores no label | No label (`TOKEN_LABEL_INVISIBLE`): the users page shows "—" | Keeps the default label, as Enter does; a test compares the two sets for every code point | **Intended:** no label in both, and `buzz` has a default to fall back on |

### Dropzones

| Rule | Browser | Server | CLI | Verdict |
|---|---|---|---|---|
| Deleting one that is already gone | Counts as deleted | 404 | Error, exit 1 | **Intended**. The browser deletes a row it listed, which another tab may have deleted. The CLI deletes an id typed by hand, where a 404 more likely means a typo |
| State in the list | Awaiting submission, Submission ready, Collected, Locked, Expired (`zoneState`) | `status` is only `active` or `expired`, plus the fields the state comes from | Prints the same five states, computed by the same rule (`_dropzone_state`) | Fixed by #576 |
| Locked zone | The collect page shows it as locked, with no password field | – | Checks `attempts_remaining` before asking for the password; a locked zone exits as locked | Fixed by #576 |
| Rate limit while collecting | "Too many tries in a short time" | `code: rate_limited` on its 429 | The same meaning | Fixed by #548 |
| 410 while collecting | Tells "already collected" from "can no longer be collected" (expired) | `released` or `expired` for the release; `collected`, `expired` or `claimed` (the collect ticket is missing or wrong, the submission still there) for the submission | One line per code: `released`, `expired`, `collected`, `claimed` | Fixed by #576 |
| Wrong password | "Incorrect password. 1 attempt remaining." (plural forms) | `attempts_remaining` | "incorrect password (1 attempt remaining)" | Fixed by #576 |

### Attempts and rate limits

| Rule | Browser | Server | CLI | Verdict |
|---|---|---|---|---|
| Drop: wrong password | Burns the drop after `KEY_RELEASE_MAX_ATTEMPTS` | Counts per drop | Can't open drops | – |
| Rate limits | "Too many tries in a short time" / "Too many requests" for `rate_limited` | 429 `rate_limited` | Prints `Server returned 429: … (rate_limited)` on uploads and dropzone calls; a collect's release says "too many tries in a short time" | Agree on meaning |

## Server answers that differ between similar routes

| What | Where | Verdict |
|---|---|---|
| Note text that isn't valid base64 | Both decode strictly (`b64decode(validate=True)`) and refuse it: `/upload` 400 `invalid_upload`, `/dropzone/<id>/submit` 400 `invalid_submission` | Fixed by #577 |
| Envelope magic | `/dropzone/<id>/submit` refuses a blob that isn't `BKD1`, `/upload` one that isn't `BKV3` or is shorter than `MIN_BLOB_LENGTH`, the shortest either client writes (400 `invalid_upload`) | Fixed by #577, #590 |
| No file | `/upload` answers 400 `invalid_upload` to the page's XHR and to a Bearer client; only a plain form post is redirected with a flash | Fixed by #577 |
| Refusals without a `code` | Each refusal of `/release`, `/download`, `/report_decryption` and the dropzone routes now carries a `code` (`docs/dev/share-protocol.md`). The uniform answers (#240: `/download`'s 403 `forbidden`, `/release`'s 404 `not_found`) keep one fixed body each. Both clients still read the status; the lock's 429 `locked` and the rate limit's `rate_limited` are told apart as before. The token list, a token's revoke and the drop list's status refresh got theirs last | Fixed by #577, #579 |
| Failure reports | `/report_decryption` records a failed decryption proven by the download ticket (`{"success": false, "ticket": …}`), and the browser sends one when a download was spent and didn't open; `buzz` doesn't open drops. `/dropzones/<id>/report` takes only a success, and neither client sends it a failure: the requester who would read it is the one who collected | Fixed by #578 |

## Wording

| What | Verdict |
|---|---|
| The browser maps every server `code` to its own text. The CLI prints `Server returned <status>: <error> (<code>)` for a JSON refusal, uploads included, unless it has words of its own (a 401, a protocol mismatch, token setup, a collect) | **Intended**: the CLI shows the server's English; the `code` is there for scripts. Fixed by #576 |
| The CLI prints `Drop link:`; `CONTEXT.md` says **drop link** (_share link_ is on its _Avoid_ list) | Fixed by #576 |
| `templates/_dropzones_strings.html` held the strings of the old in-list collect, which no script read | Fixed by #575 |
| `/upload`'s protocol refusals (`invalid_upload`, `share_unavailable`, `share_not_owned`, `upload_failed`, `protocol_mismatch`) have no text of their own on the New drop page, which says "Could not send the drop" | **Intended**: none of them is the user's doing |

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

Since #579, tests hold the three parts together. A change that makes them differ fails one of them.

1. **One list of cases.** `tests/parity/cases.json` holds inputs and the outcome every part must give: accepted, or refused with a `code`.

   | Cases | Server | CLI | Browser |
   |---|---|---|---|
   | Passwords (#546) | – | `tests/unit/test_cli_password_strength.py` | `tests/js/passphrase.test.js` |
   | Names and extensions, expiries | `tests/integration/test_parity.py` | the same file | `tests/js/parity.test.js` |
   | Memos (a drop's and a dropzone's), token labels | `tests/integration/test_parity.py` | the same file (`buzz` has no memo for a drop) | `tests/js/dom/parity.test.js` |

   A client that differs on purpose is named in the case's `except`, with the reason in its `note` and in a row above. The server never has an exception. A case never writes a limit down: it says how far past the limit it goes (`past_limit`), and each test takes the limit from the code.
2. **The server tells clients its limits.** The browser gets `ALLOWED_EXTENSIONS`, `MAX_CONTENT_LENGTH` and the memo and label limits from the template; the CLI gets the extensions and the size from `GET /api/limits` and refuses a disallowed type or too-large drop before it encrypts (#569). A server too old to answer the route leaves the CLI with the old upload-time refusal.
3. **Every refusal has a `code`, and every client has an answer for every code.** `tests/parity/refusals.json` lists, per route, each code with its status and the page's words for it, or why the page explains it generically; a route no page shows has the codes and statuses alone. `tests/unit/test_refusal_codes.py` reads the codes and their statuses out of the server's modules (`tests/refusal_scan.py`) and fails while the list lacks one or has another status, while a JSON refusal has no `code`, or when a refusal is written in a shape it can't read. `tests/js/dom/refusals.test.js` refuses each page with each code and fails while the page says anything but the words listed. `tests/unit/test_cli_refusals.py` has each `buzz` command, the token setup included, refused with each code: it prints the server's `error` and `code`, or words of its own.
4. **A row here per rule.** A PR that adds or changes a rule updates its row, as `wiki/features.md` is kept for features.

To add a rule: put its cases in `cases.json`, with both sides of its limit (`tests/CLAUDE.md` §Boundaries), and run them in all three parts. To add a refusal: give it a `code`, list the code in `refusals.json`, and write its words in the page's `templates/_*_strings.html`, or the reason it needs none.
