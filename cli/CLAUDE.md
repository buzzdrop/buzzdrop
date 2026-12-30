# cli/buzz

A standalone Python script. It needs `cryptography`, `requests` and `regex` (`requirements-cli.txt`) and reads `~/.buzz_token` as JSON `{"token": "...", "server": "https://..."}`.

```bash
buzz file.pdf                  # generates 6-word passphrase
buzz file.pdf -p 'my long passphrase'   # refused if the web app would refuse it
buzz file.pdf --expiry 2030-12-31T23:59+01:00
```

On first run it logs in and requests its own token. It asks for the token's label, which names it on the users page (#368); Enter, or a label of only invisible characters (`TOKEN_LABEL_INVISIBLE`, also kept in step), keeps `buzz CLI on <hostname>`, cut to the server's 64-character limit (`TOKEN_LABEL_MAX_LENGTH`, kept in step with `tokens.py`); a label the server would refuse, too long or with a character it doesn't take (`label_refusal`, held to `normalize_token_label` by the tests), stops setup before it logs in.

A drop's `-p` and a new dropzone's password pass the browser's strength gate before anything is sent: `assess_password` is `assessPassword` (`static/js/lib/passphrase.js`) in Python, and `tests/parity/cases.json` holds both to the same verdicts (#546). A change to one changes the other in the same PR. `regex` gives it the browser's graphemes (`Intl.Segmenter`, with `_graphemes` correcting its virama rule) and accents (`\p{Diacritic}`); where they still differ is `docs/dev/client-parity.md`.

Where the CLI and the browser differ (a check, a limit, a text), and whether that is intended, is `docs/dev/client-parity.md`. A change that makes them differ, or makes them agree, updates its row.

It encrypts with the same `BKV3` format as the browser and runs the same two-phase upload (`/upload/begin` → `/upload`; see `docs/dev/share-protocol.md`), with Bearer token auth. Before that it asks `GET /api/limits` for the server's extension and whole-request limits and refuses a disallowed type before zipping or reading, and a too-large drop before encrypting or minting a share (a zip's size is known only after compression, #569); a 404 means an older server and keeps the old upload-time refusal. It aborts if `/upload/begin` answers 404, i.e. the server doesn't speak the key-release protocol.

Its crypto, upload and passphrase functions are part of the `docs/how-it-works.md` fingerprint; the exact list is the `'cli/buzz'` entry of `FUNCTIONS` in `tests/unit/test_how_it_works_fingerprint.py`.

The CLI is released with the app, one version for both (ADR-0004). A version tag builds the binary with `VERSION` stamped (`buzz --version`; `dev` from source) and attaches it to the version's GitHub Release (`.github/workflows/release-cli.yml`). A pull request that touches `cli/` builds and smoke-tests it without releasing. `VERSION = 'dev'` must stay one line of exactly that form: the workflow replaces it.

## Protocol version (#346)

`PROTOCOL_VERSION` is the share-format version buzz declares on `/upload/begin` and `/upload`; the server answers with the version it speaks (`SHARE_PROTOCOL_VERSION` in `app.py`) and refuses a missing or mismatched declaration with `protocol_mismatch`, so an outdated buzz fails fast before any ciphertext is produced. When the share format changes — including subtler breaks like a receipt-layout or key-derivation-label change that leaves the envelope bytes looking the same — bump both constants in the same release. `SHARE_PROTOCOL_VERSION` and `PROTOCOL_VERSION` are both fingerprinted (`MODULE_ASSIGNMENTS`), so a bump forces a re-read of `docs/how-it-works.md`.

The handshake guards honest clients: the server checks only that a blob starts with the `BKV3` magic and is at least `MIN_BLOB_LENGTH` bytes long (`app.py`, #577, #590), never the crypto, so a patched binary can still declare `BKV3` and send a blob no current client can read. That gains an attacker nothing — the drop is dead on arrival — but the declaration is not a cryptographic lock.

`release-cli.yml` doesn't read `PROTOCOL_VERSION`, but it doesn't need to: the binary ships stamped with the app's version, and a protocol bump is a change to both sides in one release (ADR-0004), so the version a user downloads always matches the server that version runs.
