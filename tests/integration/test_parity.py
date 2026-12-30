"""The server and `buzz` give every shared case its outcome (#579).

tests/parity/cases.json lists inputs and what every part of Buzzdrop must
make of them; tests/js/parity.test.js and tests/js/dom/parity.test.js run
the same list against the browser. A rule changed in one part alone fails here or there. The passwords,
which the server never sees, are in tests/unit/test_cli_password_strength.py.
"""
import argparse
import json
from datetime import datetime
from pathlib import Path

import pytest

import app as app_module
import tokens
from conftest import CSRF_TOKEN, dropzone_payload, import_buzz

buzz = import_buzz()

PARITY = json.loads(
    (Path(__file__).parents[1] / 'parity' / 'cases.json').read_text(encoding='utf-8'))
NOW = datetime.fromisoformat(PARITY['now'].replace('Z', '+00:00'))
ACCEPTED = 'accepted'
REFUSED = 'refused'  # by the CLI, which has words and no codes


# The code a memo or a label over its limit is refused with.
TOO_LONG = {'memos': 'invalid_memo', 'labels': 'invalid_label'}


def cases_of(kind):
    """The cases of ``kind``, with those a memo and a label share."""
    if kind not in TOO_LONG:
        return PARITY[kind]

    def outcome(shared):
        return TOO_LONG[kind] if shared == 'too_long' else shared

    return [{**case, 'outcome': outcome(case['outcome']),
             'except': {part: outcome(other) for part, other in case.get('except', {}).items()}}
            for case in PARITY['texts']] + PARITY[kind]


def cases(kind):
    """The parameters of a test that runs each case of ``kind``, named by its note."""
    return pytest.mark.parametrize(
        'case', [pytest.param(case, id=case['note']) for case in cases_of(kind)])


def text_of(case, limit):
    """A memo's or a label's text, as long as the case says next to ``limit``."""
    if 'text' in case:
        return case['text']
    return (case.get('before', '') + case['fill'] * (limit + case['past_limit'])
            + case.get('after', ''))


def cli_outcome(case):
    outcome = case.get('except', {}).get('cli', case['outcome'])
    return ACCEPTED if outcome == ACCEPTED else REFUSED


def server_outcome(response):
    return ACCEPTED if response.status_code < 400 else response.get_json()['code']


@pytest.fixture
def signed_in(client):
    client.post('/login', data={
        'username': 'testuser', 'password': 'password', 'csrf_token': CSRF_TOKEN})
    with client.session_transaction() as session:
        session['csrf_token'] = CSRF_TOKEN
    return client


@pytest.fixture
def create_dropzone(signed_in, csrf_headers):
    def _create(**fields):
        return signed_in.post('/api/dropzones', json=dropzone_payload(**fields), headers=csrf_headers)
    return _create


def test_the_server_has_no_exceptions():
    """The server is what the clients are held to: an exception is a client's."""
    for kind in ('names', 'memos', 'labels', 'expiries'):
        for case in cases_of(kind):
            assert set(case.get('except', {})) <= {'browser', 'cli'}, case['note']


# --- The server ----------------------------------------------------------------

@cases('names')
def test_the_server_judges_the_extension_a_client_sends(
        app, monkeypatch, signed_in, key_release_upload, case):
    monkeypatch.setitem(app.config, 'ALLOWED_EXTENSIONS', set(PARITY['allowed_extensions']))
    *_, response = key_release_upload(filename=f"drop.{case['extension']}")
    assert server_outcome(response) == case['outcome']


@cases('memos')
def test_the_server_judges_a_drops_memo(signed_in, key_release_upload, case):
    # A multipart form sends each line break as CRLF.
    memo = text_of(case, app_module.MEMO_MAX_LENGTH).replace('\n', '\r\n')
    *_, response = key_release_upload(data={'private_note': memo})
    assert server_outcome(response) == case['outcome']


@cases('memos')
def test_the_server_judges_a_dropzones_memo(create_dropzone, case):
    response = create_dropzone(memo=text_of(case, app_module.MEMO_MAX_LENGTH))
    assert server_outcome(response) == case['outcome']


@cases('labels')
def test_the_server_judges_a_label(signed_in, csrf_headers, case):
    response = signed_in.post('/api/token', headers=csrf_headers, json={
        'label': text_of(case, tokens.TOKEN_LABEL_MAX_LENGTH)})
    assert server_outcome(response) == case['outcome']


@cases('expiries')
def test_the_server_judges_a_drops_expiry(clock, signed_in, key_release_upload, case):
    clock.now = NOW
    *_, response = key_release_upload(data={'expiry': case['raw']})
    assert server_outcome(response) == case['outcome']


@cases('expiries')
def test_the_server_judges_a_dropzones_expiry(clock, create_dropzone, case):
    clock.now = NOW
    assert server_outcome(create_dropzone(expiry=case['raw'])) == case['outcome']


# --- buzz ------------------------------------------------------------------------

class _WentAhead(Exception):
    """The CLI took the input: it went on to send it."""


def _go_ahead(*_args, **_kwargs):
    raise _WentAhead


def _outcome_of(run):
    """How `run`, a CLI command, ends: it goes ahead, or exits 1 with a reason."""
    try:
        run()
    except _WentAhead:
        return ACCEPTED
    except SystemExit as exit_:
        assert exit_.code == 1
        return REFUSED
    raise AssertionError('the command neither went ahead nor refused')


@cases('names')
def test_the_cli_judges_a_files_name(monkeypatch, capsys, tmp_path, case):
    path = tmp_path / case['name']
    path.write_bytes(b'x')
    monkeypatch.setattr('sys.argv', ['buzz', str(path)])
    monkeypatch.setattr(buzz, 'read_token_file', lambda **_kwargs: ('token', 'https://buzz.example'))
    monkeypatch.setattr(buzz, 'server_limits', lambda *_args: {
        'allowed_extensions': PARITY['allowed_extensions'],
        'max_request_bytes': app_module.app.config['MAX_CONTENT_LENGTH']})
    monkeypatch.setattr(buzz, 'upload_begin', _go_ahead)

    assert _outcome_of(buzz.main) == cli_outcome(case)


@cases('names')
def test_the_cli_reads_the_extension_the_browser_reads(case):
    assert buzz._sealed_file_name(case['name']) == f"drop.{case['extension']}"


@cases('memos')
def test_the_cli_judges_a_dropzones_memo(monkeypatch, capsys, case):
    memo = text_of(case, app_module.MEMO_MAX_LENGTH)
    monkeypatch.setattr(buzz, 'read_token_file', _go_ahead)

    assert _outcome_of(lambda: buzz.cmd_dropzone_create(argparse.Namespace(
        server=None, insecure=False, password=buzz.generate_passphrase(),
        notify=False, expiry=None, memo=memo))) == cli_outcome(case)


@cases('labels')
def test_the_cli_judges_a_label(monkeypatch, capsys, case):
    label = text_of(case, tokens.TOKEN_LABEL_MAX_LENGTH)
    monkeypatch.setattr('builtins.input', lambda prompt: label if 'label' in prompt else 'testuser')
    monkeypatch.setattr('getpass.getpass', lambda _prompt: 'password')
    monkeypatch.setattr(buzz._requests(), 'Session', _go_ahead)  # it would log in now

    assert _outcome_of(lambda: buzz.setup_token('https://buzz.example')) == cli_outcome(case)


@cases('expiries')
def test_the_cli_judges_an_expiry(case):
    try:
        buzz.expiry_argument(case['raw'], now=NOW)
        outcome = ACCEPTED
    except argparse.ArgumentTypeError:
        outcome = REFUSED
    assert outcome == cli_outcome(case)
