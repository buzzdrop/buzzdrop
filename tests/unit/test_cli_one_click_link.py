"""`buzz` prints a one-click link whose fragment the page decodes back to the password.

The page reads the fragment with `decodeURIComponent`
(`readFragmentPassword` in `static/js/lib/one-click-link.js`), so the CLI
percent-encodes the password as UTF-8, as `buildOneClickLink` does (#547).
"""
import re
from urllib.parse import unquote

import pytest

from conftest import import_buzz

buzz = import_buzz()

SHARE = 'https://buzz.example/view/file-1'


# decodeURIComponent throws on a % not followed by two hex digits, where
# urllib's unquote leaves it be, so the stand-in checks that first.
_VALID_PERCENT_ENCODING = re.compile(r'(?:[^%]|%[0-9A-Fa-f]{2})*')


def _page_reads(link):
    """The password the page takes from the link's fragment, as decodeURIComponent would.

    None where the page reads none: the encoding is invalid.
    """
    fragment = link.split('#', 1)[1]
    if not _VALID_PERCENT_ENCODING.fullmatch(fragment):
        return None
    try:
        return unquote(fragment, encoding='utf-8', errors='strict')
    except UnicodeDecodeError:
        return None


@pytest.mark.parametrize('link, password', [
    (SHARE + '#kX9!mQ2%zR7&wT', None),             # the issue's first case
    (SHARE + '#kX9!mQ2%41zR7&wT', 'kX9!mQ2AzR7&wT'),  # and its second
    (SHARE + '#%E2%9C', None),                     # a letter cut short
])
def test_the_stand_in_reads_a_raw_password_as_the_page_did(link, password):
    assert _page_reads(link) == password


@pytest.mark.parametrize('password', [
    'kX9!mQ2%zR7&wT',    # a bare % is invalid percent-encoding
    'kX9!mQ2%41zR7&wT',  # %41 would decode to A
    'two words',         # chat apps cut a link at a space
    'a#b',               # a second # would start nothing, but must survive
    'a&b=c',
    'zażółć gęślą jaźń',
    '密码🔑',
    'e\u0301',           # a combining mark
    'plain-words-only',
])
def test_the_page_reads_back_the_same_password(password):
    link = buzz.build_one_click_link(SHARE, password)

    assert link.startswith(SHARE + '#')
    assert _page_reads(link) == password


def test_a_chat_app_finds_no_space_or_second_hash_to_cut_the_link_at():
    link = buzz.build_one_click_link(SHARE, 'a b#c')

    assert ' ' not in link
    assert link.count('#') == 1


def test_a_fragment_already_on_the_share_link_is_replaced():
    assert buzz.build_one_click_link(SHARE + '#old', 'new') == SHARE + '#new'


def _run_main(monkeypatch, capsys, tmp_path, *args):
    """Run `buzz a.txt *args` against a stubbed server; return what it printed."""
    source = tmp_path / 'a.txt'
    source.write_bytes(b'hello')
    monkeypatch.setattr('sys.argv', ['buzz', str(source), *args])
    monkeypatch.setattr(buzz, 'read_token_file', lambda **_k: ('token', 'https://buzz.example'))
    monkeypatch.setattr(buzz, 'server_limits', lambda *_a, **_k: None)
    monkeypatch.setattr(buzz, 'upload_begin', lambda *_a, **_k: {'file_id': 'file-1', 'h': b'h' * 32})
    monkeypatch.setattr(buzz, 'encrypt_file', lambda *_a, **_k: (b'x', 'v', 'r'))
    monkeypatch.setattr(buzz, 'upload', lambda *_a, **_k: {'file_id': 'file-1', 'share_link': SHARE})
    buzz.main()
    return capsys.readouterr().out


def _printed(out, label):
    return next(line.split(': ', 1)[1].strip() for line in out.splitlines()
                if line.startswith(label + ':'))


def test_main_prints_a_link_the_page_reads_the_given_password_from(monkeypatch, capsys, tmp_path):
    password = 'kX9!mQ2%41zR7&wT'

    out = _run_main(monkeypatch, capsys, tmp_path, '-p', password)

    assert _page_reads(_printed(out, 'One-click link')) == password


def test_main_shows_a_generated_password_as_it_is(monkeypatch, capsys, tmp_path):
    password = 'odd%41 passphrase'
    monkeypatch.setattr(buzz, 'generate_passphrase', lambda: password)

    out = _run_main(monkeypatch, capsys, tmp_path)

    assert _printed(out, 'Password') == password
    assert _page_reads(_printed(out, 'One-click link')) == password
