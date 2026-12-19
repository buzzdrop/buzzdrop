# cli/buzz

A standalone Python script. It needs `cryptography`, `requests` and `regex` (`requirements-cli.txt`) and reads `~/.buzz_token` as JSON `{"token": "...", "server": "https://..."}`.

```bash
buzz file.pdf                  # generates 6-word passphrase
buzz file.pdf -p 'my long passphrase'   # refused if the web app would refuse it
buzz file.pdf --expiry 2025-12-31T23:59+01:00
```

On first run it logs in and requests its own token. It asks for the token's label, which names it on the users page (#368); Enter keeps `buzz CLI on <hostname>`, cut to the server's 64-character limit (`TOKEN_LABEL_MAX_LENGTH`, kept in step with `tokens.py`); a longer typed label stops setup before it logs in.

A drop's `-p` and a new dropzone's password pass the browser's strength gate before anything is sent: `assess_password` is `assessPassword` (`static/js/lib/passphrase.js`) in Python, and `tests/parity/cases.json` holds both to the same verdicts (#546). A change to one changes the other in the same PR. `regex` gives it the browser's graphemes (`Intl.Segmenter`) and accents (`\p{Diacritic}`), but for a virama after a letter it can't join, where the CLI judges stricter (`docs/dev/client-parity.md`).

Where the CLI and the browser differ (a check, a limit, a text), and whether that is intended, is `docs/dev/client-parity.md`. A change that makes them differ, or makes them agree, updates its row.

It encrypts with the same `BKV3` format as the browser and runs the same two-phase upload (`/upload/begin` → `/upload`; see `docs/dev/share-protocol.md`), with Bearer token auth. It aborts if `/upload/begin` answers 404, i.e. the server doesn't speak the key-release protocol.

Its crypto, upload and passphrase functions are part of the `docs/how-it-works.md` fingerprint; the exact list is the `'cli/buzz'` entry of `FUNCTIONS` in `tests/unit/test_how_it_works_fingerprint.py`.

The CLI is released with the app, one version for both (ADR-0004). A version tag builds the binary with `VERSION` stamped (`buzz --version`; `dev` from source) and attaches it to the version's GitHub Release (`.github/workflows/release-cli.yml`). A pull request that touches `cli/` builds and smoke-tests it without releasing. `VERSION = 'dev'` must stay one line of exactly that form: the workflow replaces it.
