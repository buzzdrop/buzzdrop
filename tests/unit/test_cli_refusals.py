"""`buzz` has an answer for every `code` a route it calls refuses with (#579).

tests/parity/refusals.json lists the codes, and test_refusal_codes.py holds
that list to the server. Each command is refused with each of them: it prints
the server's `error` and `code`, or words of its own.
"""
import argparse
import json
from pathlib import Path

import pytest

from conftest import import_buzz

buzz = import_buzz()

ROUTES = json.loads(
    (Path(__file__).parents[1] / 'parity' / 'refusals.json').read_text(encoding='utf-8'))['routes']
SERVER = 'https://buzz.example'
ERROR = 'What the server says'
WS = 'ee' * buzz._WRAPPED_KEY_LEN
ZONE = {'salt': 'aa' * buzz._SALT_LEN, 'status': 'active', 'link_consumed_at': 'then',
        'submission': {'type': 'text', 'wk': WS}}


class _Answer:
    def __init__(self, status, body, text='', url=SERVER):
        self.status_code = status
        self.ok = status < 400
        self.text = text
        self.url = url
        self._body = body

    def json(self):
        return self._body


def _zone_command(run):
    """A `buzz dropzone` command, refused by the route whose path ends as given."""
    def refused(monkeypatch, route, refusal):
        method, rule = route.split(' ')
        path = rule.replace('<dropzone_id>', 'dz-1')

        def answer(asked_method, _server, _token, asked_path, **_kwargs):
            if (asked_method, asked_path) == (method, path):
                return refusal
            return _Answer(200, {'ws': WS} if asked_path.endswith('/release') else ZONE)
        monkeypatch.setattr(buzz, '_dropzone_request', answer)
        monkeypatch.setattr(buzz, 'read_token_file', lambda **_kwargs: ('token', SERVER))
        run(argparse.Namespace(
            server=None, insecure=False, password='maple-orbit-violin-cactus-ember-lagoon',
            notify=False, expiry=None, memo=None, dropzone_id='dz-1', output=None))
    return refused


def _upload(monkeypatch, _route, refusal):
    monkeypatch.setattr(buzz._requests().Session, 'send', lambda *_args, **_kwargs: refusal)
    buzz.upload(SERVER, 'token', 'a.txt', b'sealed', 'id', 'cc' * buzz._H_LEN, 'dd' * buzz._RECEIPT_LEN)


def _call(verb, call):
    def refused(monkeypatch, _route, refusal):
        monkeypatch.setattr(buzz._requests(), verb, lambda *_args, **_kwargs: refusal)
        call(SERVER, 'token')
    return refused


def _token_setup(monkeypatch, _route, refusal):
    """The first run, logged in and refused a token."""
    page = _Answer(200, None, text='<meta name="csrf-token" content="token">', url=f'{SERVER}/')

    class Session:
        def get(self, *_args, **_kwargs):
            return page

        def post(self, url, **_kwargs):
            return refusal if url.endswith('/api/token') else page

    monkeypatch.setattr(buzz._requests(), 'Session', Session)
    monkeypatch.setattr('builtins.input', lambda prompt: '' if 'label' in prompt else 'testuser')
    monkeypatch.setattr('getpass.getpass', lambda _prompt: 'password')
    buzz.setup_token(SERVER)


# The routes `buzz` calls, and what calls them.
CLI_CALLS = {
    'POST /api/token': _token_setup,
    'GET /api/limits': _call('get', buzz.server_limits),
    'POST /upload/begin': _call('post', buzz.upload_begin),
    'POST /upload': _upload,
    'POST /api/dropzones': _zone_command(buzz.cmd_dropzone_create),
    'GET /api/dropzones': _zone_command(buzz.cmd_dropzone_list),
    'GET /api/dropzones/<dropzone_id>': _zone_command(buzz.cmd_dropzone_collect),
    'POST /dropzones/<dropzone_id>/release': _zone_command(buzz.cmd_dropzone_collect),
    'GET /dropzones/<dropzone_id>/submission': _zone_command(buzz.cmd_dropzone_collect),
    'POST /dropzones/<dropzone_id>/delete': _zone_command(buzz.cmd_dropzone_delete),
}
# A Bearer client has no session, so it never gets these. The token setup,
# which logs in, does.
SESSION_CODES = {'csrf_failed', 'login_required'}

AUTHENTICATION_FAILED = 'authentication failed'
VERSIONS_DIFFER = 'the share protocol versions differ'
ZONE_NOT_FOUND = 'dropzone not found'
ZONE_EXPIRED = 'this dropzone has expired'


def _attempts_left(route):
    """The attempts the list has the route's refusal of a password leave."""
    return ROUTES[route]['codes']['incorrect_password']['fields']['attempts_remaining']


# What `buzz` says in words of its own; any other refusal is printed as it came.
CLI_WORDS = {
    'POST /api/token': {
        'admin_required': 'your account does not have permission to generate tokens',
        'csrf_failed': 'the server refused the token request (CSRF validation failed)',
    },
    'GET /api/limits': {'invalid_token': AUTHENTICATION_FAILED},
    'POST /upload/begin': {'invalid_token': AUTHENTICATION_FAILED, 'protocol_mismatch': VERSIONS_DIFFER},
    'POST /upload': {'invalid_token': AUTHENTICATION_FAILED, 'protocol_mismatch': VERSIONS_DIFFER},
    'GET /api/dropzones/<dropzone_id>': {'not_found': ZONE_NOT_FOUND},
    'POST /dropzones/<dropzone_id>/release': {
        'incorrect_password':
            f"incorrect password ({_attempts_left('POST /dropzones/<dropzone_id>/release')} attempts remaining)",
        'no_submission': 'no submission has arrived yet',
        'released': 'this dropzone was already released',
        'expired': ZONE_EXPIRED,
        'locked': 'this dropzone is locked',
        'rate_limited': 'too many tries in a short time',
    },
    'GET /dropzones/<dropzone_id>/submission': {
        'forbidden': 'dropzone is not released',
        'claimed': 'the server did not accept the collect ticket',
        'collected': 'this submission was already collected',
        'expired': ZONE_EXPIRED,
    },
    'POST /dropzones/<dropzone_id>/delete': {'not_found': ZONE_NOT_FOUND},
}


@pytest.mark.parametrize('route, code', [
    (route, code) for route in CLI_CALLS for code in ROUTES[route]['codes']
    if code not in SESSION_CODES or route == 'POST /api/token'])
def test_the_cli_has_an_answer_for_every_code(monkeypatch, capsys, route, code):
    listed = ROUTES[route]['codes'][code]
    refusal = _Answer(listed['status'], {'error': ERROR, 'code': code, **listed.get('fields', {})})

    with pytest.raises(SystemExit) as exit_:
        CLI_CALLS[route](monkeypatch, route, refusal)

    assert exit_.value.code == 1
    as_it_came = f"Server returned {listed['status']}: {ERROR} ({code})"
    assert CLI_WORDS.get(route, {}).get(code, as_it_came) in capsys.readouterr().err
