# Changelog and versions

`CHANGELOG.md` says, per version, what changed for the people who run or use Buzzdrop. It is written while the work is done, one PR at a time, so cutting a version only renames a section. The GitHub Release notes are that section, verbatim.

## Who reads it

Self-hosters deciding whether to move to a new version, users and API or CLI clients. Write for them: what they will see or must do, not how the code changed.

## When a PR adds an entry

A PR adds its line under `## Unreleased` when it changes anything a user, a self-hoster, an API client or the `buzz` CLI sees:

- a page, a flow, a text, an email, an error;
- an env var, a default, startup behaviour, the image, a dependency a self-hoster can notice;
- an HTTP route, status, JSON body or `code`;
- the CLI's commands, flags or output;
- what is stored or how long it is kept.

No entry: tests, CI, docs for contributors, refactors with no visible effect, ADRs. Such a PR gets the `no-changelog` label. Dependabot's PRs carry `dependencies` and need none; the version's dependency line is written when it is cut (see below).

The CI job `changelog` fails a PR that touches the shipped code (`app.py` and the other root modules, `auth/`, `db/`, `templates/`, `static/`, `translations/`, `cli/`, `Dockerfile`, `gunicorn.conf.py`, `requirements.txt`, `requirements-cli.txt`, `render.yaml`) and doesn't touch `CHANGELOG.md`, unless the PR has one of those labels.

## How to write an entry

- Under one of these headings, in this order: **Breaking changes**, **Changed**, **Added**, **Fixed**, **Security**. Add the heading if `Unreleased` lacks it. `Breaking changes` is always present; it says `None.` until something breaks.
- One bullet per change, starting with a bold sentence that says what is now true, then the details. End with the issue or PR number: `(#481)`.
- **A breaking change says what to do**: which variable to fix, which client to update, which route now answers differently.
- Use the glossary's words (`CONTEXT.md`): *drop*, *dropzone*, *version* (never "release" for what a self-hoster runs).
- Nothing private: no SaaS hosts, no Clerk, no secrets.

A change is **breaking** when an instance or a client that works on the previous version can stop working without a change on its side: a refused start, a removed or renamed variable, a changed default, a route that answers differently, a refused client version, a format no longer read.

## Which number

SemVer, with an exception while Buzzdrop is on `0.x` (#494):

| The version holds | From 1.0.0 | On `0.x` |
|---|---|---|
| a breaking change | major | minor (`0.3.0`) |
| anything under **Changed** or **Added**, nothing breaking | minor | minor (`0.3.0`) |
| only **Fixed**, **Security** and dependency updates | patch | patch (`0.2.1`) |

A patch never breaks and never adds: a self-hoster can take it without reading further. On `0.x` a minor may break, and its **Breaking changes** section says whether it does.

## Cutting a version

1. **Check `Unreleased`** against what was merged since the last tag: `git log --first-parent --oneline v<last>..origin/main`. Every PR without `no-changelog`/`dependencies` should have its line; add any that are missing.
2. **Pick the number** (§Which number): on `0.x`, minor if `Breaking changes`, `Changed` or `Added` lists anything, patch otherwise.
3. **Open a PR** that renames `## Unreleased` to `## X.Y.Z — YYYY-MM-DD`, puts the line `The image is ghcr.io/buzzdrop/buzzdrop:X.Y.Z (amd64, arm64).` first in it, adds a last line `Dependency updates: …` from the `dependencies` PRs, and starts a new empty `## Unreleased` with `### Breaking changes` / `None.` above it.
4. **After it merges**, on an up-to-date `main` whose CI is green, tag and push: `git tag vX.Y.Z && git push origin vX.Y.Z`. CI publishes `X.Y.Z`, `X.Y` and `latest` (`docs/dev/configuration.md` §Cutting a version).
5. **CI does the rest** once the tag's checks pass (ADR-0004): it publishes the image, builds `buzz` stamped with the version, and creates the GitHub Release "Buzzdrop X.Y.Z" with the version's section as its notes and `buzz` and `buzz.sha256` attached. Nothing is published by hand. If the tag's CI fails, fix `main`, delete the tag (`git push origin :vX.Y.Z`) and tag again.

## When to cut a version

Self-hosters and the Try it button (`latest`) only get what is in a version. Cut one:

- soon after a **security** fix or a **breaking** change has merged, so it isn't buried among later work;
- otherwise when `Unreleased` holds user-visible entries and a week has passed since the last version.
