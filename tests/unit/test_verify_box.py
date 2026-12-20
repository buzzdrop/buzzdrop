"""The CI job `verify-box`: a PR body's `Walked with /verify-by-hand` box."""
import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / '.github' / 'scripts' / 'verify_box.py'
_spec = importlib.util.spec_from_file_location('verify_box', SCRIPT)
verify_box = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(verify_box)

TEMPLATE = (Path(__file__).resolve().parents[2] / '.github' / 'pull_request_template.md').read_text()


def body(box_line):
    return f"Closes #1.\n\n## How to verify\n\n1. Open /drops.\n\n{box_line}\n\n## Changelog\n\nNone\n"


@pytest.mark.parametrize('line', [
    '- [x] Walked with `/verify-by-hand` on the running app built from this branch: 5 of 5 steps passed.',
    '- [X] Walked with `/verify-by-hand` on the running app built from this branch: nothing to walk',
    '* [x] Walked with /verify-by-hand on the running app: 4 of 5 passed, step 3 needs real SMTP',
    '  - [x] Walked with `/verify-by-hand`: x',
])
def test_a_ticked_box_with_a_result_passes(line):
    ok, message = verify_box.check(body(line))
    assert ok, message


def test_the_template_as_it_comes_fails_unticked():
    assert verify_box.check(TEMPLATE) == (False, verify_box.UNTICKED)


def test_the_template_ticked_with_only_its_comment_fails_for_no_result():
    ticked = TEMPLATE.replace('- [ ] Walked with', '- [x] Walked with')
    assert verify_box.check(ticked) == (False, verify_box.NO_RESULT)


def test_the_template_ticked_with_a_result_passes():
    ticked = TEMPLATE.replace('- [ ] Walked with', '- [x] Walked with')
    ticked = ticked.replace('this branch: <!--', 'this branch: 3 of 3 steps passed <!--')
    ok, message = verify_box.check(ticked)
    assert ok, message
    assert message.endswith('3 of 3 steps passed')


@pytest.mark.parametrize('line, expected', [
    ('- [ ] Walked with `/verify-by-hand` on the running app: 5 of 5 steps passed', 'UNTICKED'),
    ('- [x] Walked with `/verify-by-hand` on the running app:', 'NO_RESULT'),
    ('- [x] Walked with `/verify-by-hand` on the running app:    ', 'NO_RESULT'),
    ('- [x] Walked with `/verify-by-hand` on the running app', 'NO_RESULT'),
    ('- [x] Walked with `/verify-by-hand`: <!-- the result -->', 'NO_RESULT'),
    ('Walked with /verify-by-hand: 5 of 5 passed', 'MISSING'),
    ('- [x] Checked by hand: 5 of 5 passed', 'MISSING'),
])
def test_a_box_unticked_empty_or_missing_fails(line, expected):
    assert verify_box.check(body(line)) == (False, getattr(verify_box, expected))


def test_a_box_hidden_in_a_comment_does_not_count():
    hidden = '<!-- - [x] Walked with `/verify-by-hand`: 5 of 5 passed -->'
    assert verify_box.check(body(hidden)) == (False, verify_box.MISSING)


@pytest.mark.parametrize('empty', [None, '', '\n'])
def test_an_empty_body_fails(empty):
    assert verify_box.check(empty) == (False, verify_box.MISSING)


def test_windows_line_endings_are_read():
    line = '- [x] Walked with `/verify-by-hand`: 2 of 2 steps passed'
    ok, _ = verify_box.check(body(line).replace('\n', '\r\n'))
    assert ok


def test_main_prints_an_annotation_and_exits_by_the_box(monkeypatch, capsys):
    monkeypatch.setenv('PR_BODY', body('- [ ] Walked with `/verify-by-hand`: '))
    assert verify_box.main() == 1
    assert capsys.readouterr().out.startswith('::error title=Verified by hand::')
    monkeypatch.setenv('PR_BODY', body('- [x] Walked with `/verify-by-hand`: 1 of 1 passed'))
    assert verify_box.main() == 0
    assert capsys.readouterr().out.startswith('::notice title=Verified by hand::')
