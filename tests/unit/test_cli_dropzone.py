"""`buzz dropzone collect` refuses key data of the wrong size (docs/adr/0001)."""
import argparse
import importlib.util

import pytest

from conftest import import_buzz

pytestmark = pytest.mark.skipif(
    importlib.util.find_spec('cryptography') is None,
    reason='cryptography is not installed')

SALT = 'aa' * 16   # 16 bytes
WK = 'ee' * 60     # iv(12) + key(32) + tag(16)
WS = 'bb' * 60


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
    buzz = import_buzz()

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
    ('salt', 'aa' * 15, 'malformed dropzone data'),
    ('salt', 'aa' * 17, 'malformed dropzone data'),
    ('wk', 'ee' * 59, 'malformed dropzone data'),
    ('wk', 'ee' * 61, 'malformed dropzone data'),
    ('ws', 'bb' * 59, 'malformed release response'),
    ('ws', 'bb' * 61, 'malformed release response'),
])
def test_key_data_a_byte_off_is_refused(monkeypatch, capsys, field, value, message):
    with pytest.raises(SystemExit):
        _collect(monkeypatch, **{field: value})

    assert message in capsys.readouterr().err
