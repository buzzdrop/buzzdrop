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

# The CLI's own dependencies changed in this copy: install them next to it.
if ! cmp -s "$state/app/requirements-cli.txt" "$(dirname "$venv")/requirements-cli.txt" \
   && ! cmp -s "$state/app/requirements-cli.txt" "$state/cli-venv.requirements-cli.txt" 2>/dev/null; then
    echo "requirements-cli.txt differs: installing into $state/cli-venv" >&2
    "$venv/bin/python" -m venv --clear "$state/cli-venv"
    "$state/cli-venv/bin/pip" install -q -r "$state/app/requirements-cli.txt" >&2
    cp "$state/app/requirements-cli.txt" "$state/cli-venv.requirements-cli.txt"
fi
python="$venv/bin/python"
[[ -f "$state/cli-venv.requirements-cli.txt" ]] && python="$state/cli-venv/bin/python"

export HOME="$state/home"
exec "$python" "$state/app/cli/buzz" "$@"
