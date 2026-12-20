#!/usr/bin/env bash
# Serves the App from a copy of its code, with its own database, uploads and
# users, so a PR's "How to verify" steps can be walked by hand. Run it in the
# background; stop it by killing the process.
#
#   .claude/skills/verify-by-hand/serve-app.sh <state-dir> <port> [ref]
#
# The code is the checkout this script lives in, or REPO=<path> (another
# worktree). Without ref: its working tree as it is, uncommitted and
# untracked files included (git ls-files -co --exclude-standard), so .env,
# buzzdrop.db, uploads/ and node_modules/ stay behind. With ref (main,
# origin/BD-…, a tag): that commit, by git archive. No checkout is switched.
#
# Users (test values, env auth backend):
#   demo       / demo-login-password        regular user
#   demo-admin / demo-admin-login-password  admin
#
# Every default below can be overridden from the caller's environment:
#   ALLOWED_EXTENSIONS=txt serve-app.sh …
# Any other variable the change needs (KEY_RELEASE_MAX_ATTEMPTS,
# MAX_CONTENT_LENGTH…) passes straight through. Nothing is read from .env.
set -euo pipefail

repo="$(cd "${REPO:-$(dirname "$0")/../../..}" && git rev-parse --show-toplevel)"
state="${1:?usage: serve-app.sh <state-dir> <port> [ref]}"
port="${2:?port}"
ref="${3:-}"

mkdir -p "$state"
state="$(cd "$state" && pwd)"
rm -rf "$state/app" "$state/buzzdrop.db"* "$state/uploads"
mkdir -p "$state/app" "$state/uploads"

if [[ -n "$ref" ]]; then
    GIT_CONFIG_GLOBAL=/dev/null git -C "$repo" archive "$ref" | tar -x -C "$state/app"
    what="$ref"
else
    (cd "$repo" && git ls-files -co --exclude-standard -z \
        | while IFS= read -r -d '' f; do [[ -e "$f" ]] && printf '%s\0' "$f"; done \
        | tar --null -T - -cf -) | tar -x -C "$state/app"
    what="working tree of $repo ($(git -C "$repo" rev-parse --abbrev-ref HEAD) @ $(git -C "$repo" rev-parse --short HEAD), uncommitted changes included)"
fi

# Python: this checkout's .venv, else the main checkout's (a worktree has
# none). When the copy's requirements differ from that venv's checkout,
# build a venv for them in the state dir instead (kept between runs).
main_checkout="$(dirname "$(git -C "$repo" rev-parse --path-format=absolute --git-common-dir)")"
venv=""
for candidate in "$repo/.venv" "$main_checkout/.venv"; do
    if [[ -x "$candidate/bin/python" ]]; then venv="$candidate"; break; fi
done
[[ -n "$venv" ]] || { echo "no .venv in $repo or $main_checkout: create one (CLAUDE.md §Commands)" >&2; exit 1; }
if ! cmp -s "$state/app/requirements.txt" "$(dirname "$venv")/requirements.txt"; then
    if ! cmp -s "$state/app/requirements.txt" "$state/venv.requirements.txt" 2>/dev/null; then
        echo "requirements.txt differs from $(dirname "$venv"): installing into $state/venv"
        "$venv/bin/python" -m venv --clear "$state/venv"
        "$state/venv/bin/pip" install -q -r "$state/app/requirements.txt"
        cp "$state/app/requirements.txt" "$state/venv.requirements.txt"
    fi
    venv="$state/venv"
fi
# buzz.sh runs the CLI with the same Python.
echo "$venv" > "$state/venv-path"

cd "$state/app"
export FLASK_ENV="${FLASK_ENV:-testing}"
export AUTH_BACKEND="${AUTH_BACKEND:-env}"
export FLASK_USER_1="${FLASK_USER_1:-demo:demo-login-password:false}"
export FLASK_USER_2="${FLASK_USER_2:-demo-admin:demo-admin-login-password:true}"
export FLASK_SECRET_KEY="${FLASK_SECRET_KEY:-verify-by-hand-not-a-secret-0123456789}"
export STORAGE_BACKEND="${STORAGE_BACKEND:-local}"
export DATABASE_URL="${DATABASE_URL:-sqlite:///$state/buzzdrop.db}"
export UPLOAD_FOLDER="${UPLOAD_FOLDER:-$state/uploads}"
export ALLOWED_EXTENSIONS="${ALLOWED_EXTENSIONS:-txt,pdf,png,jpg,jpeg,gif,doc,docx,xls,xlsx,mp4,zip}"
export EXPIRY_SWEEP_INTERVAL_SECONDS="${EXPIRY_SWEEP_INTERVAL_SECONDS:-0}"
# No mail leaves the machine. SMTP_PORT keeps its default (an empty value stops the app).
export SMTP_HOST="${SMTP_HOST:-}" SMTP_USERNAME="${SMTP_USERNAME:-}" SMTP_PASSWORD="${SMTP_PASSWORD:-}" SMTP_FROM_EMAIL="${SMTP_FROM_EMAIL:-}"
export DEFAULT_LANGUAGE="${DEFAULT_LANGUAGE:-en}" LANGUAGES="${LANGUAGES:-en,pl}"

echo "App: $what"
echo "     http://127.0.0.1:$port  (state: $state)"
exec "$venv/bin/flask" --app app run --host 127.0.0.1 --port "$port"
