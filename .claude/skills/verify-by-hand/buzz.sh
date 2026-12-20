#!/usr/bin/env bash
# Runs the `buzz` CLI from the copy serve-app.sh made, as a user would type
# it, with its own HOME: ~/.buzz_token is <state-dir>/home/.buzz_token, never
# the real one. Start serve-app.sh with the same state dir first.
#
#   .claude/skills/verify-by-hand/buzz.sh <state-dir> [buzz arguments…]
#
# The first run asks for server, username, password and token label on the
# terminal (getpass needs a real tty): do it with buzz-login.exp, or answer
# the prompts in a terminal.
set -euo pipefail

state="$(cd "${1:?usage: buzz.sh <state-dir> [args…]}" && pwd)"
shift
[[ -f "$state/venv-path" ]] || { echo "no $state/venv-path: start serve-app.sh with this state dir first" >&2; exit 1; }
venv="$(cat "$state/venv-path")"
mkdir -p "$state/home"

# The CLI's own dependencies: the app's venv while the copy's
# requirements-cli.txt matches that venv's checkout. When it differs, a
# venv next to the copy, built once per set of requirements (the marker
# file) and chosen on every run only while they still differ, so a copy
# whose requirements went back to the checkout's uses the app's venv again
# (the same rule serve-app.sh applies to requirements.txt).
python="$venv/bin/python"
if ! cmp -s "$state/app/requirements-cli.txt" "$(dirname "$venv")/requirements-cli.txt"; then
    if ! cmp -s "$state/app/requirements-cli.txt" "$state/cli-venv.requirements-cli.txt" 2>/dev/null; then
        echo "requirements-cli.txt differs: installing into $state/cli-venv" >&2
        "$venv/bin/python" -m venv --clear "$state/cli-venv"
        "$state/cli-venv/bin/pip" install -q -r "$state/app/requirements-cli.txt" >&2
        cp "$state/app/requirements-cli.txt" "$state/cli-venv.requirements-cli.txt"
    fi
    python="$state/cli-venv/bin/python"
fi

export HOME="$state/home"
exec "$python" "$state/app/cli/buzz" "$@"
