"""`buzz` refuses the passwords the browser refuses, before anything is sent (#546).

The browser's estimate is `assessPassword` in static/js/lib/passphrase.js;
the CLI's is `assess_password`. Both are held to one list of passwords and
verdicts, tests/parity/cases.json, which tests/js/passphrase.test.js runs
against the browser.
"""
import argparse
import json
import os
import re

import pytest

from conftest import import_buzz

buzz = import_buzz()

ROOT = os.path.join(os.path.dirname(__file__), '..', '..')
PASSPHRASE_JS = os.path.join(ROOT, 'static', 'js', 'lib', 'passphrase.js')

with open(os.path.join(ROOT, 'tests', 'parity', 'cases.json'), encoding='utf-8') as _cases:
    PARITY = json.load(_cases)
PARITY_PASSWORDS = PARITY['passwords']

# A password from argv whose bytes aren't UTF-8 (Linux), as Python decodes it.
NOT_UTF8 = os.fsdecode(b'caf\xe9-correct-horse-battery-staple')
# One password of each verdict, from tests/parity/cases.json: a common one,
# and the two either side of MIN_ENTROPY_BITS.
COMMON = 'P4ssw0rd!'
WEAK = max((c for c in PARITY_PASSWORDS if c['strength'] == 'weak'), key=lambda c: c['bits'])['password']
FAIR = min((c for c in PARITY_PASSWORDS if c['strength'] == 'fair'), key=lambda c: c['bits'])['password']


def _js_source():
    with open(PASSPHRASE_JS, encoding='utf-8') as source:
        return source.read()


@pytest.mark.parametrize('case', PARITY_PASSWORDS, ids=[case['note'] for case in PARITY_PASSWORDS])
def test_the_cli_gives_every_shared_password_the_browsers_verdict(case):
    result = buzz.assess_password(case['password'])

    assert result['strength'] == case['strength']
    assert abs(result['bits'] - case['bits']) <= PARITY['bits_tolerance']
    assert result['blocked'] == (case['strength'] in ('common', 'weak'))


NUMBERS = (
    'MIN_PASSPHRASE_WORDS', 'MAX_PASSPHRASE_WORDS', 'MIN_ENTROPY_BITS', 'STRONG_ENTROPY_BITS',
    'COMMON_PASSWORD_BITS', 'REPETITIVE_MAX_BITS', 'SEQUENTIAL_MAX_BITS', 'MIN_DISTINCT_CHARACTERS',
    'MAX_SEQUENTIAL_FRACTION', 'MIN_TAIL_DIGITS', 'DIGIT_TAIL_PENALTY_BITS', 'LOWERCASE_POOL_SIZE',
    'UPPERCASE_POOL_SIZE', 'DIGIT_POOL_SIZE', 'SYMBOL_POOL_SIZE', 'NON_ASCII_POOL_SIZE',
    'SIMPLE_PASSWORD_LENGTH', 'SIMPLE_PASSWORD_CREDIT',
)


@pytest.mark.parametrize('name', NUMBERS)
def test_the_cli_estimates_with_the_browsers_numbers(name):
    in_js = re.search(rf'^export const {name} = ([\d.]+);', _js_source(), re.MULTILINE)
    assert in_js, f'passphrase.js no longer writes {name} as a number: update this test to read it'
    assert getattr(buzz, name) == float(in_js.group(1))


def test_the_cli_and_the_browser_build_the_simple_pool_alike():
    assert 'export const SIMPLE_POOL_MAX_SIZE = LOWERCASE_POOL_SIZE + DIGIT_POOL_SIZE;' in _js_source()
    assert buzz.SIMPLE_POOL_MAX_SIZE == buzz.LOWERCASE_POOL_SIZE + buzz.DIGIT_POOL_SIZE


def test_the_cli_blocks_the_browsers_common_passwords():
    block = re.search(r'const COMMON_PASSWORDS = new Set\(\[(.*?)\]\);', _js_source(), re.DOTALL)
    assert block, 'passphrase.js no longer writes COMMON_PASSWORDS as a Set of strings'
    assert buzz.COMMON_PASSWORDS == set(re.findall(r"'([^']*)'", block.group(1)))


def test_the_cli_reads_leet_as_the_browser_does():
    block = re.search(r'const LEET_MAP = \{(.*?)\};', _js_source(), re.DOTALL)
    assert block, 'passphrase.js no longer writes LEET_MAP as an object of strings'
    assert buzz.LEET_MAP == dict(re.findall(r"'([^']*)': '([^']*)'", block.group(1)))


def test_the_cli_walks_the_browsers_keyboard_rows():
    block = re.search(r'const KEYBOARD_ROWS = \[(.*?)\];', _js_source(), re.DOTALL)
    assert block, 'passphrase.js no longer writes KEYBOARD_ROWS as a list of strings'
    assert list(buzz.KEYBOARD_ROWS) == re.findall(r"'([^']*)'", block.group(1))


def test_a_generated_passphrase_passes_the_gate():
    for _ in range(10):
        assert buzz.gate_refusal(buzz.generate_passphrase(), buzz.DROP_ADVICE) is None


# --- What the CLI says when it refuses ---------------------------------------

def test_a_missing_password_is_refused_as_missing():
    refusal = buzz.gate_refusal('', buzz.DROP_ADVICE)

    assert 'empty' in refusal
    assert buzz.DROP_ADVICE in refusal


def test_a_common_password_is_refused_as_common():
    refusal = buzz.gate_refusal(COMMON, buzz.DROPZONE_ADVICE)

    assert 'common' in refusal
    assert buzz.DROPZONE_ADVICE in refusal


def test_a_weak_password_is_refused_with_the_floor_it_falls_short_of():
    refusal = buzz.gate_refusal(WEAK, buzz.DROP_ADVICE)

    assert 'too weak' in refusal
    assert f'under {buzz.MIN_ENTROPY_BITS} bits' in refusal
    assert buzz.DROP_ADVICE in refusal


@pytest.mark.parametrize('weaker, weak', [
    ('aaaaaaaaaa', WEAK),               # 20 bits and 44.87
    ('9274051836', 'qmxkwtzbnph'),      # 26.58 and 41.36
])
def test_a_refusal_shows_nothing_measured_from_the_password(weaker, weak):
    """stderr ends up in logs: it may say that a password is too weak, never
    how weak, since its bits tell a reader how long it is and what it is made of."""
    assert buzz.assess_password(weaker)['bits'] != buzz.assess_password(weak)['bits']
    assert buzz.gate_refusal(weaker, buzz.DROP_ADVICE) == buzz.gate_refusal(weak, buzz.DROP_ADVICE)


@pytest.mark.parametrize('password', [FAIR, 'qmxkwtzbnphvrjdy', 'abacus-abdomen-abide-ability'])
def test_a_fair_or_strong_password_is_accepted(password):
    assert buzz.gate_refusal(password, buzz.DROP_ADVICE) is None


def test_a_password_that_is_not_utf8_is_refused_before_it_reaches_the_key_derivation():
    refusal = buzz.gate_refusal(NOT_UTF8, buzz.DROP_ADVICE)

    assert 'not valid UTF-8' in refusal


def test_the_advice_for_a_drop_is_a_generated_passphrase_and_for_a_dropzone_a_longer_one():
    assert '-p' in buzz.DROP_ADVICE and 'generated' in buzz.DROP_ADVICE
    assert 'longer passphrase' in buzz.DROPZONE_ADVICE


# --- buzz <file> -p ------------------------------------------------------------

class _Sent(Exception):
    """The CLI reached for the server: its token, or a request."""


def _sent(*_args, **_kwargs):
    raise _Sent


def _stderr_unless(stop, capsys, run):
    """Call `run`: None if it raised `stop`, else what it printed to stderr as it exited 1."""
    try:
        run()
    except stop:
        return None
    except SystemExit as exit_:
        assert exit_.code == 1
    return capsys.readouterr().err


# Each refused password, and the words that say why.
REFUSED = [('', 'empty'), (COMMON, 'common'), (WEAK, 'too weak')]


def _send_drop(monkeypatch, capsys, tmp_path, *password_args):
    """Run `buzz report.pdf <password_args>`; what it printed to stderr, or None if it reached for the server."""
    path = tmp_path / 'report.pdf'
    path.write_bytes(b'%PDF')

    monkeypatch.setattr('sys.argv', ['buzz', str(path), *password_args])
    monkeypatch.setattr(buzz, 'read_token_file', _sent)
    monkeypatch.setattr(buzz, 'upload_begin', _sent)
    return _stderr_unless(_Sent, capsys, buzz.main)


@pytest.mark.parametrize('password, why', [*REFUSED, (NOT_UTF8, 'not valid UTF-8')])
def test_a_drop_with_a_refused_password_stops_before_anything_is_sent(
        monkeypatch, capsys, tmp_path, password, why):
    err = _send_drop(monkeypatch, capsys, tmp_path, '-p', password)

    assert err is not None, 'the CLI reached for the server'
    assert why in err
    if password != NOT_UTF8:  # no stronger password would help it
        assert buzz.DROP_ADVICE in err


@pytest.mark.parametrize('password_args', [('-p', FAIR), ()])
def test_a_drop_with_a_fair_or_generated_password_goes_ahead(monkeypatch, capsys, tmp_path, password_args):
    assert _send_drop(monkeypatch, capsys, tmp_path, *password_args) is None


# --- buzz dropzone create / collect -------------------------------------------

def _create(monkeypatch, capsys, password=None, typed=()):
    """Run `buzz dropzone create`; what it printed to stderr, or None if it reached for the server."""
    answers = iter(typed)
    monkeypatch.setattr('getpass.getpass', lambda _prompt='': next(answers))
    monkeypatch.setattr(buzz, 'read_token_file', _sent)
    monkeypatch.setattr(buzz, '_dropzone_request', _sent)
    return _stderr_unless(_Sent, capsys, lambda: buzz.cmd_dropzone_create(argparse.Namespace(
        server=None, insecure=False, password=password,
        email=None, notify=False, expiry=None, memo=None)))


@pytest.mark.parametrize('password, why', [*REFUSED, (NOT_UTF8, 'not valid UTF-8')])
def test_a_dropzone_with_a_refused_password_from_p_is_not_created(monkeypatch, capsys, password, why):
    err = _create(monkeypatch, capsys, password=password)

    assert err is not None, 'the CLI reached for the server'
    assert why in err
    if password != NOT_UTF8:
        assert buzz.DROPZONE_ADVICE in err


@pytest.mark.parametrize('typed, why', REFUSED)
def test_a_dropzone_with_a_refused_typed_password_is_not_created(monkeypatch, capsys, typed, why):
    err = _create(monkeypatch, capsys, typed=[typed, typed])

    assert err is not None, 'the CLI reached for the server'
    assert why in err


def test_a_weak_typed_password_is_refused_before_it_is_confirmed(monkeypatch, capsys):
    # Only one answer: asking for the confirmation would run out of them.
    assert 'too weak' in _create(monkeypatch, capsys, typed=[WEAK])


@pytest.mark.parametrize('kwargs', [
    {'password': FAIR},
    {'typed': [FAIR, FAIR]},
])
def test_a_dropzone_with_a_fair_password_is_created(monkeypatch, capsys, kwargs):
    assert _create(monkeypatch, capsys, **kwargs) is None


class _Released(Exception):
    """The CLI asked the server for the wrapped key."""


def _collect(monkeypatch, capsys, password):
    """Run `buzz dropzone collect -p <password>`; stderr, or None if it asked for the wrapped key."""
    def answer(method, server, token, path, **_kwargs):
        if path.endswith('/release'):
            raise _Released

        class _Zone:
            ok = True
            status_code = 200

            def json(self):
                return {'salt': 'aa' * buzz._SALT_LEN, 'status': 'active',
                        'submission': {'wk': 'ee' * buzz._WRAPPED_KEY_LEN, 'type': 'file'}}
        return _Zone()

    monkeypatch.setattr(buzz, '_dropzone_request', answer)
    monkeypatch.setattr(buzz, 'read_token_file', lambda **_kwargs: ('token', 'https://buzz.example'))
    return _stderr_unless(_Released, capsys, lambda: buzz.cmd_dropzone_collect(argparse.Namespace(
        server=None, insecure=False, dropzone_id='dz-1', password=password, output=None)))


def test_collect_does_not_judge_the_password_chosen_earlier(monkeypatch, capsys):
    assert _collect(monkeypatch, capsys, COMMON) is None


def test_collect_refuses_a_password_that_is_not_utf8_before_the_release(monkeypatch, capsys):
    err = _collect(monkeypatch, capsys, NOT_UTF8)

    assert err is not None, 'the CLI asked for the wrapped key'
    assert 'not valid UTF-8' in err


def test_collect_refuses_an_empty_p_and_says_to_leave_it_out(monkeypatch, capsys):
    err = _collect(monkeypatch, capsys, '')

    assert err is not None, 'the CLI asked for the wrapped key'
    assert 'empty' in err
    assert buzz.COLLECT_ADVICE in err


def test_a_missing_file_is_reported_before_a_refused_password(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr('sys.argv', ['buzz', str(tmp_path / 'missing.pdf'), '-p', WEAK])
    monkeypatch.setattr(buzz, 'read_token_file', _sent)

    err = _stderr_unless(_Sent, capsys, buzz.main)

    assert err is not None, 'the CLI reached for the server'
    assert 'not found' in err
    assert 'password' not in err
