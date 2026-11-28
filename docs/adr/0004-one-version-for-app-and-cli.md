# ADR-0004: Buzzdrop is one product: one change, one version

- Status: accepted
- Date: 2026-11-28
- Decided in [One version for the app and the CLI](https://github.com/buzzdrop/buzzdrop/issues/486). Supersedes the CLI part of [ADR-0002](0002-published-image-versioning.md) ("The CLI keeps its own `cli-*` tags and is not versioned with the app").

Buzzdrop is one product: the server (Python), the web front end (browser JS, templates) and the `buzz` CLI. They speak one protocol, and a change in one part usually needs the others: a refused login, a new route or a new field changes the server, the page that calls it and the CLI that calls it.

So:

- **One change, every part.** A change that touches what the parts share (the share or dropzone protocol, an API route, its status or JSON, the crypto, the passphrase, a limit, a user-facing behaviour both clients offer) changes the server, the front end and the CLI together, in the same pull request. No part ships a half: the CLI is not left behind the browser, nor the browser behind the CLI.
- **One version, one tag.** A `vX.Y.Z` tag releases the whole product, the image and the CLI, from the same commit, after the same checks. There are no separate versions for any part.

## What a version tag does

On `vX.Y.Z`, once CI's checks pass:

1. The image is published as `X.Y.Z`, `X.Y` and `latest` (ADR-0002, unchanged).
2. `buzz` is built with `VERSION = 'X.Y.Z'` (`buzz --version`), checksummed (`buzz.sha256`) and given a build-provenance attestation.
3. The GitHub Release `vX.Y.Z` is created, titled "Buzzdrop X.Y.Z". Its notes are the version's `CHANGELOG.md` section, and `buzz` and `buzz.sha256` are attached. It is the Latest Release.

The workflow fails before building if `CHANGELOG.md` has no section for the version.

## Consequences

- `releases/latest/download/buzz` is always the newest version's CLI, and `releases/download/vX.Y.Z/buzz` pins one. The version's notes cover both the server and the CLI, so one `CHANGELOG.md` describes the product.
- A push to `main` no longer publishes a CLI. A pull request that touches the CLI still builds and smoke-tests the binary, so a broken build shows before a version is cut. Between versions, the CLI from source (`cli/buzz`) says `buzz dev`.
- The `cli-*` Releases published before this decision stay as they are, for history. No new ones are made.
- Compatibility between a server and an older or newer CLI is not promised beyond the changelog: a change that needs a newer CLI is a breaking change and says so.
