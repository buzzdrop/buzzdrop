#!/usr/bin/env python3
"""Checks a PR description's `Walked with /verify-by-hand` box.

The PR template's How to verify section carries the box; CLAUDE.md
§Pull requests says it is ticked only after a /verify-by-hand run, with
the run's result written after it. The CI job `verify-box`
(.github/workflows/verify-box.yml) runs this on the PR body:

    PR_BODY="$body" python3 .github/scripts/verify_box.py

Exit 0 and a notice when the box is ticked and has a result; exit 1 and
a GitHub error annotation otherwise.
"""
import os
import re
import sys

COMMENT = re.compile(r'<!--.*?-->', re.DOTALL)
# "- [x] Walked with `/verify-by-hand` …: <result>", backticks optional.
BOX = re.compile(
    r'^[ \t]*[-*][ \t]+\[(?P<mark>[ xX])\][ \t]+Walked with `?/verify-by-hand`?'
    r'(?P<rest>[^\n]*)$',
    re.MULTILINE,
)

MISSING = (
    "The PR description has no 'Walked with /verify-by-hand' box. "
    "Keep the How to verify section of .github/pull_request_template.md."
)
UNTICKED = (
    "The 'Walked with /verify-by-hand' box is not ticked. Run /verify-by-hand "
    "on this branch, then tick it and write the result (CLAUDE.md §Pull requests)."
)
NO_RESULT = (
    "The 'Walked with /verify-by-hand' box is ticked but says no result. "
    "Write it after the colon, e.g. '5 of 5 steps passed, before checked on main', "
    "or 'nothing to walk' when nothing is visible in the app."
)


def check(body):
    """(ok, message) for a PR body."""
    text = COMMENT.sub('', (body or '').replace('\r\n', '\n'))
    boxes = list(BOX.finditer(text))
    if not boxes:
        return False, MISSING
    box = boxes[0]
    if box.group('mark') == ' ':
        return False, UNTICKED
    # The result is what follows the first colon after the box's label.
    _, colon, result = box.group('rest').partition(':')
    if not colon or not result.strip():
        return False, NO_RESULT
    return True, f"Walked with /verify-by-hand: {result.strip()}"


def main():
    ok, message = check(os.environ.get('PR_BODY', ''))
    if ok:
        print(f"::notice title=Verified by hand::{message}")
        return 0
    print(f"::error title=Verified by hand::{message}")
    return 1


if __name__ == '__main__':
    sys.exit(main())
