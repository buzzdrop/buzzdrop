"""Tests of verify_box.py, the CI job `verify-box`'s check of a PR body.

CI tooling, not app code: it lives beside the script and runs in the
verify-box workflow, not in the app's pytest suite, whose Docker test
image holds only the allowlisted app folders (.dockerignore). Stdlib
only, so the runner needs nothing installed:

    python3 -m unittest discover -s .github/scripts -p 'test_*.py'
"""
import io
import os
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import verify_box

TEMPLATE = (Path(__file__).resolve().parents[1] / 'pull_request_template.md').read_text()


def body(box_line):
    return f"Closes #1.\n\n## How to verify\n\n1. Open /drops.\n\n{box_line}\n\n## Changelog\n\nNone\n"


class VerifyBoxTest(unittest.TestCase):
    def test_a_ticked_box_with_a_result_passes(self):
        for line in [
            '- [x] Walked with `/verify-by-hand` on the running app built from this branch: 5 of 5 steps passed.',
            '- [X] Walked with `/verify-by-hand` on the running app built from this branch: nothing to walk',
            '* [x] Walked with /verify-by-hand on the running app: 4 of 5 passed, step 3 needs real SMTP',
            '  - [x] Walked with `/verify-by-hand`: x',
        ]:
            with self.subTest(line=line):
                ok, message = verify_box.check(body(line))
                self.assertTrue(ok, message)

    def test_the_template_as_it_comes_fails_unticked(self):
        self.assertEqual(verify_box.check(TEMPLATE), (False, verify_box.UNTICKED))

    def test_the_template_ticked_with_only_its_comment_fails_for_no_result(self):
        ticked = TEMPLATE.replace('- [ ] Walked with', '- [x] Walked with')
        self.assertEqual(verify_box.check(ticked), (False, verify_box.NO_RESULT))

    def test_the_template_ticked_with_a_result_passes(self):
        ticked = TEMPLATE.replace('- [ ] Walked with', '- [x] Walked with')
        ticked = ticked.replace('this branch: <!--', 'this branch: 3 of 3 steps passed <!--')
        ok, message = verify_box.check(ticked)
        self.assertTrue(ok, message)
        self.assertTrue(message.endswith('3 of 3 steps passed'))

    def test_a_box_unticked_empty_or_missing_fails(self):
        for line, expected in [
            ('- [ ] Walked with `/verify-by-hand` on the running app: 5 of 5 steps passed', verify_box.UNTICKED),
            ('- [x] Walked with `/verify-by-hand` on the running app:', verify_box.NO_RESULT),
            ('- [x] Walked with `/verify-by-hand` on the running app:    ', verify_box.NO_RESULT),
            ('- [x] Walked with `/verify-by-hand` on the running app', verify_box.NO_RESULT),
            ('- [x] Walked with `/verify-by-hand`: <!-- the result -->', verify_box.NO_RESULT),
            ('Walked with /verify-by-hand: 5 of 5 passed', verify_box.MISSING),
            ('- [x] Checked by hand: 5 of 5 passed', verify_box.MISSING),
        ]:
            with self.subTest(line=line):
                self.assertEqual(verify_box.check(body(line)), (False, expected))

    def test_a_box_hidden_in_a_comment_does_not_count(self):
        hidden = '<!-- - [x] Walked with `/verify-by-hand`: 5 of 5 passed -->'
        self.assertEqual(verify_box.check(body(hidden)), (False, verify_box.MISSING))

    def test_an_empty_body_fails(self):
        for empty in [None, '', '\n']:
            with self.subTest(body=empty):
                self.assertEqual(verify_box.check(empty), (False, verify_box.MISSING))

    def test_windows_line_endings_are_read(self):
        line = '- [x] Walked with `/verify-by-hand`: 2 of 2 steps passed'
        ok, _ = verify_box.check(body(line).replace('\n', '\r\n'))
        self.assertTrue(ok)

    def test_main_prints_an_annotation_and_exits_by_the_box(self):
        for line, code, prefix in [
            ('- [ ] Walked with `/verify-by-hand`: ', 1, '::error title=Verified by hand::'),
            ('- [x] Walked with `/verify-by-hand`: 1 of 1 passed', 0, '::notice title=Verified by hand::'),
        ]:
            with self.subTest(line=line), mock.patch.dict(os.environ, {'PR_BODY': body(line)}):
                out = io.StringIO()
                with redirect_stdout(out):
                    self.assertEqual(verify_box.main(), code)
                self.assertTrue(out.getvalue().startswith(prefix))


if __name__ == '__main__':
    unittest.main()
