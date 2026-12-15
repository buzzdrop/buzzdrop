"""`buzz dropzone collect` refuses key data of the wrong size (docs/adr/0001)."""
import argparse
import importlib.util

import pytest

from conftest import import_buzz

pytestmark = pytest.mark.skipif(
    importlib.util.find_spec('cryptography') is None,
    reason='cryptography is not installed')

buzz = import_buzz()

SALT = 'aa' * buzz._SALT_LEN
WK = 'ee' * buzz._WRAPPED_KEY_LEN
WS = 'bb' * buzz._WRAPPED_KEY_LEN


class _Answer:
    ok = True
    status_code = 200

    def __init__(self, body):
        self.body = body

    def json(self):
        return self.body


class _ReachedTheBlob(Exception):
    """Every check on the server's key data passed."""


def _collect(monkeypatch, salt=SALT, wk=WK, ws=WS):
    """Run the command against a server that answers with this key data."""
    def answer(method, server, token, path, **_kwargs):
        if path.endswith('/release'):
            return _Answer({'ws': ws})
        if path.endswith('/submission'):
            raise _ReachedTheBlob
        return _Answer({'salt': salt, 'status': 'active',
                        'submission': {'wk': wk, 'type': 'file'}})

    monkeypatch.setattr(buzz, '_dropzone_request', answer)
    monkeypatch.setattr(buzz, 'read_token_file',
                        lambda **_kwargs: ('token', 'https://buzz.example'))
    buzz.cmd_dropzone_collect(argparse.Namespace(
        server=None, insecure=False, dropzone_id='dz-1', password='pw', output=None))


def test_key_data_of_the_right_size_goes_on_to_the_blob(monkeypatch):
    with pytest.raises(_ReachedTheBlob):
        _collect(monkeypatch)


@pytest.mark.parametrize('field, value, message', [
    ('salt', 'aa' * (buzz._SALT_LEN - 1), 'malformed dropzone data'),
    ('salt', 'aa' * (buzz._SALT_LEN + 1), 'malformed dropzone data'),
    ('wk', 'ee' * (buzz._WRAPPED_KEY_LEN - 1), 'malformed dropzone data'),
    ('wk', 'ee' * (buzz._WRAPPED_KEY_LEN + 1), 'malformed dropzone data'),
    ('ws', 'bb' * (buzz._WRAPPED_KEY_LEN - 1), 'malformed release response'),
    ('ws', 'bb' * (buzz._WRAPPED_KEY_LEN + 1), 'malformed release response'),
])
def test_key_data_a_byte_off_is_refused(monkeypatch, capsys, field, value, message):
    with pytest.raises(SystemExit):
        _collect(monkeypatch, **{field: value})

    assert message in capsys.readouterr().err
