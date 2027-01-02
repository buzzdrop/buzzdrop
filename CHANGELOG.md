# Changelog

What changed in each Buzzdrop version, newest first. A version is the image a self-hoster runs, `ghcr.io/buzzdrop/buzzdrop:<version>` ([ADR-0002](docs/adr/0002-published-image-versioning.md)). On `0.x` a minor version brings features and may break things, and a patch only fixes: read **Breaking changes** before crossing a minor.

Every pull request that changes what a user, a self-hoster, an API client or the `buzz` CLI sees adds its line under **Unreleased**. The rules, and how a version is cut from this file, are in [`docs/dev/changelog.md`](docs/dev/changelog.md).

## Unreleased

### Breaking changes

None.

### Changed

- **A refused sign-in says why in the login form, and the message stays until the next try** (#474). A wrong username or password, or too many tries, showed as a notification in the corner that closed on its own after 10 seconds. A screen reader now reads the message with both fields. Changing the language clears it.

## 0.5.0 — 2026-12-30

The image is ghcr.io/buzzdrop/buzzdrop:0.5.0 (amd64, arm64).

### Breaking changes

- **Uploads must declare the share-protocol version** (#346). `POST /upload/begin` and `POST /upload` now answer 400 `protocol_mismatch` when the `protocol` form field is missing or names a version the server doesn't speak — today `BKV3`. The refusal's body names the version spoken. The browser and `buzz` declare it themselves; a hand-rolled API client or a `buzz` binary from before this version must send `protocol=BKV3` (a current `buzz` tells you to download the latest release).
- **A password is normalized to Unicode NFC before the key is derived, in the web app and in `buzz`** (#574). An accented letter can be typed as one character or as a letter and a combining accent (macOS file names and some keyboards give the second); until now these were different passwords, so a drop or dropzone could fail to open on another machine. Now they are the same password. A drop or dropzone made before this change with a password in the second form no longer opens: send the drop again, or make a new dropzone. Buzzdrop is not yet in production, so the old derivation is not kept alongside.
- **`buzz dropzone create` no longer takes `--email`** (#575). The server sends a submission notification only to your account's email, so the option could only repeat that address. Remove `--email ADDR` from your scripts; `--notify` alone does the same.
- **The API's `error` for a refused notification no longer says "Open notifications"** (#575). `POST /api/dropzones` and `POST /upload` share these refusals, and "Open notifications…" was wrong for a dropzone: the `error` now reads, for example, "Notifications are not configured on this server". The `code`s are unchanged. If a script matches on the `error` text, match on the `code` instead.
- **A new API token lasts at most 365 days** (#526). `POST /api/token` answers 400 `invalid_expiry_days` when `expires_in_days` is higher. If a script asks for more, lower it to 365 or less and create a new token before the old one expires. Existing tokens keep their expiry, and the default stays 30 days.
- **An expiry that has already come is refused** (#573). `POST /upload` and `POST /api/dropzones` answer 400 `invalid_expiry` when `expiry` is now or earlier, before the key share is bound, so the same share can be sent again with a later one. Such a drop or dropzone was gone before anyone could open it. The New drop and New dropzone forms say "Choose a valid expiry time." and send nothing, as they now do for a half-filled expiry field, which until now went out as no expiry at all. `buzz --expiry` says the moment has already come and sends nothing. If a script sends a past expiry, send a moment ahead, or none.
- **A setting in seconds can be at most one year, and `SMTP_PORT` at most 65535** (#550). `PERMANENT_SESSION_LIFETIME`, `SMTP_TIMEOUT_SECONDS`, `KEY_SHARE_PENDING_TTL_SECONDS`, `KEY_RELEASE_DOWNLOAD_TTL_SECONDS`, `DROPZONE_COLLECT_TTL_SECONDS` and `EXPIRY_SWEEP_INTERVAL_SECONDS` above 31536000, or `KEY_SHARE_PENDING_TTL_SECONDS` below 1, now stop the app at startup with a message naming the setting. Until now a huge value stopped the startup sweep with an `OverflowError`, a port above 65535 failed the first email, and a negative pending TTL swept away the shares of drops still being sent. If the app no longer starts, set the named value within range.
- **`POST /upload` answers JSON to every API client, and a few refusals read differently** (#577). A request with a Bearer token now gets a JSON error with a `code` for every refusal (no file, an expiry, a file type, a share that isn't yours…), where it got a 302 to the index page unless it also sent `X-Requested-With`. `/release`'s 410 now says `Already released` instead of `Key already released`, and `/report_decryption`'s 404 says `Not found` instead of `File not found`, as the dropzone routes do. If a script follows the redirect or compares the error text, have it read the status and the `code` instead.
- **`buzz` refuses the weak passwords the web app refuses** (#546). `buzz <file> -p` and `buzz dropzone create` now refuse an empty password, a common one or one estimated under 45 bits, before anything is sent, and say which. Until now the CLI encrypted under any password, an empty one included. A script that passes a weak `-p` now fails: leave out `-p` for a drop to get a generated 6-word passphrase, or pass a longer passphrase. `buzz dropzone collect` still takes the zone's password as it is, but an empty `-p ''` is now refused where it used to fall through to the prompt: leave out `-p` to type it. The CLI needs the `regex` package when run from source (`requirements-cli.txt`); the released binary includes it.
- **`buzz <file>` prints `Drop link:` where it printed `Share link:`** (#576). It is the web app's word for the link. If a script looks for `Share link:` in the output, change it to `Drop link:`.
- **`buzz dropzone list` shows the same five states as the web app** (#576): awaiting, ready, collected, locked and expired. Until now STATUS said only `active` or `expired`, so a locked dropzone showed as `active`. If a script matches on `active`, match on the new states instead.
- **A decryption report takes a failure only with the download ticket, and a dropzone takes none** (#578). `POST /report_decryption/<id>` with `"success": false` needs `"ticket": "<the download ticket>"`, and answers 400 `invalid_request` to one sent with a `receipt`. `POST /dropzones/<id>/report` answers 400 `invalid_request` to `"success": false`. If a script reports failures, send the ticket for a drop and nothing for a dropzone. Reporting a success is unchanged.

### Changed

- **Pages look the same on every device: the App now serves its own font, Inter** (#510). Until now only people with Inter installed saw it, and everyone else got their system's font. The files are part of the image and come from your instance, never from another host.

### Added

- **`GET /api/limits` tells API clients the server's limits, and `buzz` checks them before encrypting** (#569). The answer carries the allowed extensions, the whole-request byte cap, and the memo and token-label lengths. `buzz` now refuses a file type the server won't take before zipping or reading it, and a file too large to fit after encryption and multipart overhead before encrypting or minting a key share (a zip's size is known only after compression); against a server too old to answer the route it keeps the old behaviour and learns from `/upload`.
- **Buzzdrop shows its logo in new-tab tiles and home-screen shortcuts** (#534). Pages declared only a tiny favicon, so tile-style start pages (such as Speed Dial) showed a plain letter. The App now ships an SVG icon, a touch icon, 192/512 px icons and a web manifest.

### Fixed

- **`buzz dropzone collect` says a dropzone is locked or its submission already collected before it asks for the password** (#576). Until now it asked first.
- **`buzz dropzone collect` says exactly why it was refused** (#576). A dropzone already released, one that expired, a submission already collected and a collect ticket the server didn't accept each have their own message, where one line covered several. "1 attempts remaining" is now "1 attempt remaining".
- **`buzz` says an `--expiry` it can't read is not a valid time** (#559). A time that doesn't exist, such as `2027-02-29T12:00Z`, or text that isn't a time was refused as missing its time zone. Only a time without a zone gets that message now, and a date with a zone but no time of day, such as `2030-12-31Z`, is told it needs one.
- **`buzz <file>` names the server when the connection fails as the upload begins** (#559): `could not connect to <server>`, where it printed the network library's own error. When TLS or a proxy is what failed, every `buzz` command now says so after the server's name.
- **`buzz` prints the server's `code` when an upload or the first-run token setup is refused** (#576), for example `Server returned 400: File type not allowed (type_not_allowed)`, as it already did for dropzones.
- **A memo can be at most 200 characters, on a drop and on a dropzone alike, in the web app, the API and `buzz`** (#571). The server used to cut a dropzone's memo to 200 characters without saying so, its field stopped at 100 emoji, and a drop's memo had no limit. Now a longer memo is refused: the New drop and New dropzone forms and `buzz dropzone create --memo` say so before anything is sent, and `POST /upload` (`private_note`) and `POST /api/dropzones` (`memo`) answer 400 `invalid_memo`. An emoji or a line break counts as one character; an emoji joined from several counts each part. Memos already stored keep their full text.
- **`buzz` no longer suggests `-z` as a way around a blocked extension** (#568). A server allows `.zip` only when it opts in, so on a default one the advice led nowhere. `buzz --help`, and the error for a file with no extension, now say that `-z` needs a server that allows `.zip`. `zip` stays out of the default `ALLOWED_EXTENSIONS`; to accept folders and `-z`, add it there.
- **The New dropzone form says why it can't notify you of a submission** (#575): the server can't send email, your account has no email, or its email isn't valid. Until now it said only "Could not create the dropzone".
- **The server answers alike on similar routes** (#577). `POST /upload` refuses a file or note that isn't a `BKV3` envelope (400 `invalid_upload`), which no one could ever have opened, and answers JSON 400 `invalid_upload` to an API client that sends no file, instead of redirecting to the index page. `POST /dropzone/<id>/submit` refuses a note that isn't valid base64, as `/upload` does. Every refusal of `/release`, `/download`, `/report_decryption` and the dropzone routes now carries a `code` (`invalid_request`, `incorrect_password`, `locked`, `released`, `downloaded`, `forbidden`, `not_found`, `invalid_receipt`, `method_not_allowed`), so an API client no longer has to go by the status alone. These routes all check the request body before the drop or dropzone it names, so a malformed request is a 400 `invalid_request` whether or not the id exists. An invalid or expired API token's 401 now carries `invalid_token`.
- **`POST /upload` refuses a file or note too short to be opened** (#590). It answers 400 `invalid_upload` (`Not a BKV3 envelope`) to an encrypted file or note shorter than 90 bytes, the shortest the browser can open, and the same `file_id` can be used to send the drop again. Until now a blob that held only the `BKV3` magic and a salt, with no ciphertext, was stored and its link sent, though no one could ever open it. The browser and `buzz` never write a shorter one.
- **The New drop page refuses a file or note too large for the server before sending it** (#570). Until now it encrypted and uploaded the whole drop first, and only then said it was too large. It now says "That file is too large for this server." (or "That note…") at once, as the respond page does, counting the room the memo takes in the request.
- **The Copy button next to a new drop's password is no longer cut off on a narrow phone** (#510). In Polish it ran past the edge of a 375 px screen; the buttons now wrap.
- **Logging out while a page is still loading no longer leaves you logged in** (#520). A script or a background request that finished just after the logout could bring the session back, with no "Logged out successfully" message. A session now lasts `PERMANENT_SESSION_LIFETIME` (8 hours by default) from the last page you opened; background requests no longer extend it.
- **A dropzone that can't be deleted now says why** (#522): the server can't be reached, the page is from an earlier session, or something else went wrong. Until now only an expired session had a message, and otherwise the row just stayed. A dropzone already deleted, for example in another tab, leaves the list.
- **Copy request link says when the copy failed, and works over plain HTTP** (#522). Until now a blocked copy did nothing visible, and the link, which is shown only once, could be lost.
- **An expiry outside the years 1 to 9999 is refused instead of failing with a server error** (#526). `POST /upload` and `POST /api/dropzones` answer 400 `invalid_expiry`. `buzz --expiry` says the time is out of range and sends nothing.
- **A note over about 375 kB is no longer refused as too large** (#527). Notes now follow `MAX_CONTENT_LENGTH` (100 MB by default), like files. Encryption and encoding add a third, so the longest note is about three quarters of it, and the dropzone page refuses a longer one before sending it. The server holds a note in memory while it arrives, about three times `MAX_CONTENT_LENGTH` for the longest one, and a request crafted to waste memory can take about eight times: if yours is short of memory, lower it.
- **`buzz` refuses a password that isn't valid UTF-8, and sends nothing** (#546). Linux passes such bytes in `-p`; a drop ended in a traceback after it had been started on the server, and `buzz dropzone create` and `collect` in one too.
- **`buzz` refuses a file or folder whose name isn't valid UTF-8, and sends nothing** (#552). Linux allows such names. A name like that, on the file, the folder or anything in it, ended in a traceback after the drop had already been started on the server. `buzz` now says which name to change.
- **`buzz .` sends the folder under its own name** (#567). `buzz .`, `buzz ..` and `buzz dir/.` sent the ZIP as `..zip` or `...zip`; it is now named after the folder, as `photos.zip`.
- **`buzz dropzone collect` says when a submission is lost** (#552). A timeout or a broken connection while a submission was being collected ended in a traceback, and a download cut off without an error ended in "decryption failed". Both now say the submission is lost, since it can be collected only once.
- **A strong password is no longer refused as a keyboard sequence it doesn't contain** (#528). `q`, `a`, `z` or `0` before an unrelated character, as in `qz` or `a7`, counted as a step along a keyboard row, so a password with a few of these could be called weak. The mistake only made the check too strict: no weak password got through.
- **`buzz`'s one-click link now works for any password given with `-p`** (#547). The CLI put the password into the link as it was, so for one with `%` in it the page found no password, or a wrong one, which by default locks the drop; one with a space gave a link that chat apps cut short. The link now encodes the password, as the browser's does. Generated passphrases were never affected.
- **Malformed API requests are refused instead of failing with a server error** (#549). These used to answer 500 `server_error`:
  - `POST /api/tokens/<id>/revoke` with an id above 2⁶³−1 now answers 404, like any id no token has.
  - `POST /api/dropzones` with a memo holding a lone surrogate (`"\ud800"` in the JSON) now answers 400 `invalid_dropzone`.
  - A CSRF token that is not an ASCII string, such as `"ż"` or `1` in a JSON body, now answers 403 `csrf_failed`.
  - `POST /api/token` with a body that is not a JSON object, or a `username` that is not a string, now answers 400 `invalid_request`.
  - `POST /upload` with a note whose `note_text` is not strict base64 now answers 400 `invalid_upload`. Until now `"!!"` was even accepted and stored as an empty note. Base64 broken across lines is refused too; send it on one line, as the browser and `buzz` do.

  The browser and `buzz` never send any of these.
- **`buzz dropzone collect` no longer calls a dropzone locked when it only hit the rate limit** (#548). Too many tries in a short time (`DROPZONE_RELEASE_RATE_LIMIT`) were reported as a lockout, so you could give up on a submission that a minute later would have been collected. The CLI now says to wait a minute and try again, as the browser does; the lockout after too many wrong passwords keeps its message.
- **The dropzone page refuses a file just under the size limit before sending it** (#541). `MAX_CONTENT_LENGTH` covers the whole request, which is slightly larger than the file. Until now such a file was sent in full and only then refused as too large.
- **A size just under a unit no longer reads wrong** (#551). With `MAX_CONTENT_LENGTH` under about 51 KB, the upload page said the limit was "0 MB"; a limit under 1 MB now reads in KB. `buzz` printed a size just under 1 MB as "1024.0 KB", and likewise just under 1 GB and 1 TB; it now reads "1.0 MB".
- **The strength meter counts an emoji or an accented letter as one character** (#553). It counted UTF-16 units, so an emoji counted twice, and so did an accent typed as a separate mark. Six emoji typed one after another, such as 😀😁😂😃😄😅, could read as strong; they now read as weak. An accented letter now scores the same whether the keyboard sends it as one character or as a letter and a mark, and stacking accents on a letter doesn't make it a different character, nor hide a repeated part, digits at the end or a common password. A vowel sign, as in कि, still makes a letter of its own. Flags and emoji in different skin tones each count as different characters.
- **A token label can hold any emoji, and a refused one says why** (#572). `POST /api/token` refused every character Python calls unprintable, such as the joiner inside 👨‍💻 or a non-breaking space, and called them all control characters. It now refuses only control characters, line breaks, text-direction controls and text that isn't valid Unicode, and its `error` says so. The users page takes 64 emoji, where it stopped at 32, and says what a label can't hold. `buzz` checks a label by the same rule before it logs in, not after.
- **A token label made only of invisible characters counts as no label** (#572). On Manage Users such a token had an empty space for its label, and the question before revoking it named nothing. The page now shows "—" and the question gives the time the token was created, also for tokens you already have. `POST /api/token` still accepts such a label and stores none, `GET /api/tokens` answers `null` for it, and `buzz` uses its default label instead.
- **The sender learns when a drop couldn't be decrypted** (#578). When a drop arrives damaged, or its download breaks off, the list shows "Reported as failed" and the notification, if the sender asked for one, says to send the drop again. Until now every failure report was refused, so the list only said "Opened" and no email came. The API answers 403 `invalid_ticket` unless the reported ticket downloaded the drop. The hash of the used ticket is kept in the drop's record until the drop is deleted.
- **A download that broke off says so** (#578). The page used to say "check the connection and try again", though a drop downloads only once; it now says that the drop can no longer be opened and to ask the sender for it again. It says the same when the server, or a proxy before it, fails the download, where it used to say "The server refused to open this drop".
- **Every JSON refusal has a `code`** (#579). `GET /api/tokens` (`admin_required`, `unknown_user`), `POST /api/tokens/<id>/revoke` (`not_found`, `admin_required`, `csrf_failed`) and `GET /api/user/files/status` (`too_many_ids`) answered with an `error` alone. The `error` texts and the statuses are unchanged.
- **The collect page no longer blames the password for another refusal** (#579). When the server refuses to hand over a submission because its dropzone isn't released (`forbidden`), the page says that the server refused. It used to say that the password was wrong and ask for it again.
- **A failed dropzone collection is no longer reported** (#578). `buzz dropzone collect` sent a report the server always refused; it says on your screen that the submission is lost, as before.

Dependency updates: gunicorn 27.0.1, babel 2.19.0, boto3 1.45.8; in `buzz`, cryptography 51.0.1.

## 0.4.0 — 2026-12-12

The image is ghcr.io/buzzdrop/buzzdrop:0.4.0 (amd64, arm64).

### Breaking changes

None.

### Changed

- **The drop list and the dropzone list are tables made for managing them** (#506). One line per item with its status, times and address in columns, 25 to a page instead of 5. Click a column header to sort by it, and filter by status. Deleting a drop, and Back and Forward, keep to the search, filter, order and page in the address. The dropzone list now has search, sort, filter and pages too, and lists the newest dropzone first. On a phone each item shows its name on up to two lines, the latest thing that happened to it, and its status next to the actions. The signed-in page drops its decorative background, and the Send / Collect switch is smaller.
- **The delete dialog says what it deletes** (#506): the drop's or dropzone's name, status and time, in full.

### Fixed

- **The Polish hint about a lost request link no longer assumes the reader is a man** (#498). It is now said once under the dropzone list, not on every dropzone. The Polish error for a submission that can't be decrypted uses an en dash, like the rest of the Polish text.

## 0.3.0 — 2026-11-30

The image is ghcr.io/buzzdrop/buzzdrop:0.3.0 (amd64, arm64).

### Breaking changes

None.

### Changed

- **The signed-in page splits creating from the lists** (#491). Send and Collect each switch between making something and its list, which counts every item and has its own address: `/drops/new`, `/drops`, `/dropzones/new` and `/dropzones`. On a phone the lists are no longer below a long form. `/` opens the new-drop view and old `/?mode=collect` links open the new-dropzone view. After a send, the success page offers to send another drop or to see it in the drop list.
- **The `buzz` CLI is released with the server, one version for both** (#486). Each version's GitHub Release carries the `buzz` binary and `buzz.sha256`, and `releases/latest/download/buzz` gives the newest version's CLI. Separate `cli-*` Releases are no longer made; the existing ones stay.

### Added

- **`buzz --version`** says which version a binary belongs to (#486).

## 0.2.0 — 2026-11-28

The image is ghcr.io/buzzdrop/buzzdrop:0.2.0 (amd64, arm64).

### Breaking changes

- **A misconfigured instance now refuses to start instead of guessing.** Read the error and fix the variable it names (#466):
  - A boolean variable set to a value Buzzdrop doesn't recognise (anything other than `1`/`true`/`yes`/`on` or `0`/`false`/`no`/`off`, any case) stops the start. 0.1.1 read such a value as off, so `SESSION_COOKIE_SECURE=enabled` switched secure cookies off.
  - An unknown `FLASK_ENV` (e.g. `prod`) stops the start. 0.1.1 fell back to the development configuration.
  - Each entry in `LANGUAGES` must be a valid locale.
- **Signing in through `POST /login` needs the page's CSRF token** (#466). Scripts that post the login form directly must first read the token from the login page. Use the `buzz` CLI from `cli-20261120101434-2b019b2` or later. Older CLI versions can't set up a token on first run against this version. API tokens (`Authorization: Bearer`) are unaffected.
- **Fetch routes answer an expired or missing session with `401 {"code": "login_required"}`** instead of redirecting to the login page (#434). This covers `/upload/begin`, `/upload`, `POST /api/token`, `/api/user/files/status`, `/api/dropzones*` and the dropzone release, submission and delete routes. Only requests without a Bearer token or a session are affected.
- **An `Authorization` header other than Bearer no longer skips the CSRF check** (#466).
- **`HEAD /download/<id>` answers 405** (#466). A HEAD request used to burn the one-time download ticket.

### Changed

- **The server no longer stores file names** (#440). Uploads send only the extension, and the drop list titles a file by its memo or by its time. The notification email no longer names the file. Existing drops keep their stored names until they are deleted or expire, but the names are no longer shown.
- **Dead links and missing drops use plainer wording** (#482). "There's no drop at this link" replaces "This drop is gone". A sender's own opened or expired drop, and a requester's own collected or expired dropzone, now say which it is.
- **Polish copy without hive metaphors** (#483): „Zaloguj się", „Plik gotowy", „Notatka gotowa", and more.
- **Messages appear as toasts that close by themselves** (#475).
- **Error pages are themed**, including 429 and other HTTP errors, and carry the footer with the source-code link (#448). A request with a JSON body gets JSON errors.
- **The dropzone password gets a strength check** when a dropzone is created (#438).
- **The open-notification email names the drop by its memo** (#470).

### Added

- **API token labels**, e.g. "laptop CLI", set at Generate token or as `label` in `POST /api/token`. Revoke names the token by its label (#461). The database gains the `api_tokens.label` column on start, with no manual step.
- **`TRUSTED_PROXY_IPS`**, optional: honour forwarded client-IP headers only from these peers (#466). If left empty, the behaviour stays the same and a warning is logged at start. Guidance is in `docs/dev/edge-hardening.md`.
- **`python cleanup_orphans.py`** (`--dry-run`) deletes stored blobs that no drop or submission references, locally or on S3 (#466).

### Security

- Login timing no longer reveals which usernames exist (#466).
- The image's base and Python dependencies are pinned by digest and hash. CI actions are pinned by SHA (#466).
- The `buzz` CLI release ships `buzz.sha256` and a build-provenance attestation (#466).

### Fixed

- The `buzz` CLI sets up its token on first run again (#436).
- The success page is never empty and is never shown for a dead drop (#311).
- A decryption the recipient reported as failed shows "Reported as failed", not "Locked" (#466).

Dependency updates: gunicorn 27.0.0, boto3 1.44.1.

## 0.1.1 — 2026-11-08

The image is ghcr.io/buzzdrop/buzzdrop:0.1.1 (amd64, arm64).

### Breaking changes

None.

### Changed

- An ephemeral instance now tells visitors it keeps no data across restarts, on every page and on the dead-link page. It is switched on by `EPHEMERAL_INSTANCE=true`, which the Render Try it button sets.
- Try it deploys on Render now run in Frankfurt.
- The README links to the Try it page.

## 0.1.0 — 2026-11-07

First published version. The image is ghcr.io/buzzdrop/buzzdrop:0.1.0 (amd64, arm64).

### Breaking changes

None (first version).
