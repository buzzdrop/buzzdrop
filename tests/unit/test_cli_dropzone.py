"""`buzz dropzone collect` refuses key data of the wrong size (docs/adr/0001)."""
import argparse
import importlib.util
import re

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


class _NotJson(_Answer):
    """A body that isn't JSON, such as a proxy's HTML error page."""

    def __init__(self):
        super().__init__(None)

    def json(self):
        raise ValueError('not JSON')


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


@pytest.mark.parametrize('field, message', [
    ('salt', 'malformed dropzone data'), ('wk', 'malformed dropzone data'),
    ('ws', 'malformed release response'),
])
@pytest.mark.parametrize('value', ['', None, 'zz', 'aaa'])
def test_key_data_that_is_missing_or_not_hex_is_refused(monkeypatch, capsys, field, message, value):
    with pytest.raises(SystemExit):
        _collect(monkeypatch, **{field: value})

    assert message in capsys.readouterr().err


class _Blob(_Answer):
    """A submission's answer, its body handed out in chunks as requests does."""

    def __init__(self, blob, content_length):
        super().__init__({})
        self.blob = blob
        self.headers = {} if content_length is None else {'Content-Length': str(content_length)}
        self.chunk_sizes = []

    def iter_content(self, chunk_size):
        for start in range(0, len(self.blob), chunk_size):
            chunk = self.blob[start:start + chunk_size]
            self.chunk_sizes.append(len(chunk))
            yield chunk


NAME = 'a.bin'
ENVELOPE_BYTES = (buzz._MIN_SUBMISSION_LEN + len(buzz.PLAINTEXT_MAGIC) + buzz._RECEIPT_LEN
                  + buzz._NAME_LEN_BYTES + len(NAME))


def _record_reports(monkeypatch):
    """The ``(url, body)`` of each decryption report the CLI sends."""
    requests = pytest.importorskip('requests')
    reports = []
    monkeypatch.setattr(requests, 'post', lambda url, **kwargs: reports.append((url, kwargs['json'])))
    return reports


@pytest.mark.parametrize('says_its_length', [True, False])
@pytest.mark.parametrize('size, chunks', [
    (0, [ENVELOPE_BYTES]),
    (1, [ENVELOPE_BYTES + 1]),
    (buzz.DOWNLOAD_CHUNK_SIZE - ENVELOPE_BYTES, [buzz.DOWNLOAD_CHUNK_SIZE]),
    (buzz.DOWNLOAD_CHUNK_SIZE - ENVELOPE_BYTES + 1, [buzz.DOWNLOAD_CHUNK_SIZE, 1]),
])
def test_a_submission_is_saved_whole_whatever_its_chunks(
        monkeypatch, tmp_path, size, chunks, says_its_length):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    data = b'x' * size
    password_zone = buzz.create_dropzone_secrets('pw')
    key, iv = b'k' * buzz._DZ_SECRET_LEN, b'i' * buzz._IV_LEN
    plaintext = (buzz.PLAINTEXT_MAGIC + b'r' * buzz._RECEIPT_LEN
                 + len(NAME).to_bytes(buzz._NAME_LEN_BYTES, 'big') + NAME.encode() + data)
    blob = b'BKD1' + iv + AESGCM(key).encrypt(iv, plaintext, None)
    answer = _Blob(blob, len(blob) if says_its_length else None)

    def respond(method, server, token, path, **_kwargs):
        if path.endswith('/release'):
            return _Answer({'ws': password_zone['ws']})
        if path.endswith('/submission'):
            return answer
        return _Answer({'salt': password_zone['salt'], 'status': 'active', 'submission': {
            'wk': (iv + AESGCM(password_zone['s']).encrypt(iv, key, None)).hex(), 'type': 'file'}})

    monkeypatch.setattr(buzz, '_dropzone_request', respond)
    reports = _record_reports(monkeypatch)
    monkeypatch.setattr(buzz, 'read_token_file', lambda **_kwargs: ('token', 'https://buzz.example'))
    buzz.cmd_dropzone_collect(argparse.Namespace(
        server=None, insecure=False, dropzone_id='dz-1', password='pw', output=str(tmp_path)))

    assert answer.chunk_sizes == chunks
    assert (tmp_path / NAME).read_bytes() == data
    assert reports == [('https://buzz.example/dropzones/dz-1/report',
                        {'success': True, 'receipt': (b'r' * buzz._RECEIPT_LEN).hex()})]


# "1 attempts" was #559; #576 gives the singular its own form, as the
# browser's "Incorrect password. 1 attempt remaining." does.
@pytest.mark.parametrize('remaining, words', [
    (1, r'incorrect password \(1 attempt remaining\)'),
    (0, r'incorrect password \(0 attempts remaining\)'),
    (2, r'incorrect password \(2 attempts remaining\)'),
    (None, r'incorrect password\.'),
])
def test_a_wrong_password_says_how_many_attempts_are_left(monkeypatch, capsys, remaining, words):
    def respond(method, server, token, path, **_kwargs):
        if path.endswith('/release'):
            refusal = _Answer({} if remaining is None else {'attempts_remaining': remaining})
            refusal.ok, refusal.status_code = False, 403
            return refusal
        return _Answer({'salt': SALT, 'status': 'active', 'submission': {'wk': WK, 'type': 'file'}})

    monkeypatch.setattr(buzz, '_dropzone_request', respond)
    monkeypatch.setattr(buzz, 'read_token_file', lambda **_kwargs: ('token', 'https://buzz.example'))
    with pytest.raises(SystemExit):
        buzz.cmd_dropzone_collect(argparse.Namespace(
            server=None, insecure=False, dropzone_id='dz-1', password='pw', output=None))

    assert re.search(words, capsys.readouterr().err)


# The server answers the release with 429 for two reasons (#548): its rate
# limit, which carries code `rate_limited` and passes in a minute, and this
# dropzone's lockout after too many wrong passwords (`locked`).
# Anything but that code reads as the lockout, as in the browser.
_NOT_JSON = object()
_LOCKED = (r'too many incorrect passwords — this dropzone is locked', r'try again')


@pytest.mark.parametrize('body, words, not_words', [
    ({'error': 'Too many requests', 'code': 'rate_limited'},
     r'too many tries in a short time.*try again', r'locked'),
    ({'error': 'Too many attempts'}, *_LOCKED),
    ({'error': 'Too many attempts', 'code': 'something_else'}, *_LOCKED),
    (['not', 'an', 'object'], *_LOCKED),
    (_NOT_JSON, *_LOCKED),
])
def test_a_429_on_release_says_whether_to_wait_or_that_the_dropzone_is_locked(
        monkeypatch, capsys, body, words, not_words):
    def respond(method, server, token, path, **_kwargs):
        if path.endswith('/release'):
            refusal = _NotJson() if body is _NOT_JSON else _Answer(body)
            refusal.ok, refusal.status_code = False, 429
            return refusal
        return _Answer({'salt': SALT, 'status': 'active', 'submission': {'wk': WK, 'type': 'file'}})

    monkeypatch.setattr(buzz, '_dropzone_request', respond)
    monkeypatch.setattr(buzz, 'read_token_file', lambda **_kwargs: ('token', 'https://buzz.example'))
    with pytest.raises(SystemExit):
        buzz.cmd_dropzone_collect(argparse.Namespace(
            server=None, insecure=False, dropzone_id='dz-1', password='pw', output=None))

    err = capsys.readouterr().err
    assert re.search(words, err)
    assert not re.search(not_words, err)


class _BrokenBlob(_Blob):
    """A submission whose body breaks off after its first chunk."""

    def __init__(self, error):
        super().__init__(b'x' * buzz.DOWNLOAD_CHUNK_SIZE * 2, buzz.DOWNLOAD_CHUNK_SIZE * 2)
        self.error = error

    def iter_content(self, chunk_size):
        yield self.blob[:chunk_size]
        raise self.error


def _collect_answered_with(monkeypatch, output, submission):
    """Collect, with the release passing and /submission answered with `submission`."""
    def respond(method, server, token, path, **_kwargs):
        if path.endswith('/release'):
            return _Answer({'ws': WS})
        if path.endswith('/submission'):
            return submission
        return _Answer({'salt': SALT, 'status': 'active', 'submission': {'wk': WK, 'type': 'file'}})

    monkeypatch.setattr(buzz, '_dropzone_request', respond)
    reports = _record_reports(monkeypatch)
    monkeypatch.setattr(buzz, 'read_token_file', lambda **_kwargs: ('token', 'https://buzz.example'))
    with pytest.raises(SystemExit):
        buzz.cmd_dropzone_collect(argparse.Namespace(
            server=None, insecure=False, dropzone_id='dz-1', password='pw', output=output))
    # Whoever collects sees the failure here, so none is reported (#578).
    assert reports == []


@pytest.mark.parametrize('error', [
    'ChunkedEncodingError',  # the connection broke
    'ConnectionError',       # a read timed out: requests wraps urllib3's ReadTimeoutError in it
])
def test_a_submission_that_breaks_off_says_it_is_lost(monkeypatch, capsys, tmp_path, error):
    requests = pytest.importorskip('requests')

    _collect_answered_with(monkeypatch, str(tmp_path),
                           _BrokenBlob(getattr(requests.exceptions, error)('boom')))

    err = capsys.readouterr().err
    assert 'boom' in err
    assert buzz._SUBMISSION_LOST in err
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize('missing', [1, buzz.DOWNLOAD_CHUNK_SIZE])
def test_a_submission_that_ends_short_without_an_error_says_it_is_lost(
        monkeypatch, capsys, tmp_path, missing):
    blob = b'x' * buzz.DOWNLOAD_CHUNK_SIZE

    _collect_answered_with(monkeypatch, str(tmp_path), _Blob(blob, len(blob) + missing))

    err = capsys.readouterr().err
    assert f'{len(blob)} of {len(blob) + missing} bytes' in err
    assert buzz._SUBMISSION_LOST in err
    assert list(tmp_path.iterdir()) == []


def test_a_submission_that_doesnt_decrypt_says_it_is_lost(monkeypatch, capsys, tmp_path):
    blob = b'x' * buzz.DOWNLOAD_CHUNK_SIZE

    _collect_answered_with(monkeypatch, str(tmp_path), _Blob(blob, len(blob)))

    err = capsys.readouterr().err
    assert 'decryption failed' in err
    assert buzz._SUBMISSION_LOST.capitalize() in err


@pytest.mark.parametrize('error', ['ReadTimeout', 'ConnectionError'])
def test_a_submission_whose_answer_never_comes_says_it_is_lost_if_the_server_got_the_request(
        monkeypatch, capsys, error):
    requests = pytest.importorskip('requests')

    def send(method, url, **_kwargs):
        if url.endswith('/release'):
            return _Answer({'ws': WS})
        if url.endswith('/submission'):
            raise getattr(requests.exceptions, error)('boom')
        return _Answer({'salt': SALT, 'status': 'active', 'submission': {'wk': WK, 'type': 'file'}})

    monkeypatch.setattr(requests, 'request', send)
    monkeypatch.setattr(buzz, 'read_token_file', lambda **_kwargs: ('token', 'https://buzz.example'))
    with pytest.raises(SystemExit):
        buzz.cmd_dropzone_collect(argparse.Namespace(
            server=None, insecure=False, dropzone_id='dz-1', password='pw', output=None))

    assert f'If the server got the request, {buzz._SUBMISSION_LOST}.' in capsys.readouterr().err


# --- `buzz dropzone list` states, and collect's wording (#576) -------------
#
# The CLI shows the browser's five states (`zoneState`), checks a lock
# before asking for the password, and gives each 410 `code` its own line.


@pytest.mark.parametrize('zone, state', [
    ({'status': 'expired', 'collected_at': 'x', 'attempts_remaining': 0,
      'link_consumed_at': 'x'}, 'expired'),
    ({'status': 'active', 'collected_at': 'x', 'attempts_remaining': 0,
      'link_consumed_at': 'x'}, 'collected'),
    ({'status': 'active', 'collected_at': None, 'attempts_remaining': 0,
      'link_consumed_at': 'x'}, 'locked'),
    # One attempt left: the other side of the lock (0, above).
    ({'status': 'active', 'collected_at': None, 'attempts_remaining': 1,
      'link_consumed_at': 'x'}, 'ready'),
    ({'status': 'active', 'collected_at': None, 'attempts_remaining': 1,
      'link_consumed_at': None}, 'awaiting'),
    # An older server names no attempts_remaining: no `locked`, as the
    # browser computes it (None is not 0).
    ({'status': 'active', 'link_consumed_at': 'x'}, 'ready'),
])
def test_the_list_shows_the_browsers_five_states(monkeypatch, capsys, zone, state):
    zone.setdefault('id', 'dz-1')
    monkeypatch.setattr(buzz, '_dropzone_request',
                        lambda *_args, **_kwargs: _Answer({'dropzones': [zone]}))
    monkeypatch.setattr(buzz, 'read_token_file',
                        lambda **_kwargs: ('token', 'https://buzz.example'))
    buzz.cmd_dropzone_list(argparse.Namespace(server=None, insecure=False))

    assert re.search(rf'\b{state}\b', capsys.readouterr().out)


def _zone(**fields):
    base = {'salt': SALT, 'status': 'active',
            'submission': {'wk': WK, 'type': 'file'}}
    base.update(fields)
    return base


def _collect_zone(monkeypatch, zone, password='pw'):
    """Run collect against a server answering `zone`; release is never
    reached unless the caller stubs it."""

    def respond(_method, _server, _token, path, **_kwargs):
        if path.endswith('/release'):
            raise AssertionError('release was called')
        return _Answer(zone)

    monkeypatch.setattr(buzz, '_dropzone_request', respond)
    monkeypatch.setattr(buzz, 'read_token_file',
                        lambda **_kwargs: ('token', 'https://buzz.example'))
    with pytest.raises(SystemExit):
        buzz.cmd_dropzone_collect(argparse.Namespace(
            server=None, insecure=False, dropzone_id='dz-1',
            password=password, output=None))


def test_a_locked_dropzone_is_refused_before_the_password(monkeypatch, capsys):
    _collect_zone(monkeypatch, _zone(attempts_remaining=0), password=None)
    assert 'too many incorrect passwords — this dropzone is locked' in capsys.readouterr().err


@pytest.mark.parametrize('zone', [{'attempts_remaining': 1}, {}])
def test_a_dropzone_that_isnt_locked_goes_on_to_the_release(monkeypatch, zone):
    """One attempt left, or an older server that doesn't say how many."""
    class ReachedTheRelease(Exception):
        pass

    def respond(_method, _server, _token, path, **_kwargs):
        if path.endswith('/release'):
            raise ReachedTheRelease
        return _Answer(_zone(**zone))

    monkeypatch.setattr(buzz, '_dropzone_request', respond)
    monkeypatch.setattr(buzz, 'read_token_file',
                        lambda **_kwargs: ('token', 'https://buzz.example'))
    with pytest.raises(ReachedTheRelease):
        buzz.cmd_dropzone_collect(argparse.Namespace(
            server=None, insecure=False, dropzone_id='dz-1',
            password='pw', output=None))


def test_an_expired_dropzone_says_so_before_the_password(monkeypatch, capsys):
    _collect_zone(monkeypatch, _zone(status='expired'), password=None)
    assert 'this dropzone has expired' in capsys.readouterr().err


def test_a_collected_dropzone_says_so_before_the_password(monkeypatch, capsys):
    _collect_zone(monkeypatch, _zone(collected_at='2026-01-01T00:00:00+00:00'),
                  password=None)
    assert 'this submission was already collected' in capsys.readouterr().err


@pytest.mark.parametrize('code, words', [
    ('released', r'already released.*no longer be collected'),
    ('expired', r'this dropzone has expired'),
    ('collected', r'no longer be collected'),
    (None, r'no longer be collected'),
])
def test_a_410_on_release_names_what_is_gone(monkeypatch, capsys, code, words):
    def respond(_method, _server, _token, path, **_kwargs):
        if path.endswith('/release'):
            refusal = _Answer({} if code is None else {'code': code, 'error': 'x'})
            refusal.ok, refusal.status_code = False, 410
            return refusal
        return _Answer(_zone())

    monkeypatch.setattr(buzz, '_dropzone_request', respond)
    monkeypatch.setattr(buzz, 'read_token_file',
                        lambda **_kwargs: ('token', 'https://buzz.example'))
    with pytest.raises(SystemExit):
        buzz.cmd_dropzone_collect(argparse.Namespace(
            server=None, insecure=False, dropzone_id='dz-1',
            password='pw', output=None))

    assert re.search(words, capsys.readouterr().err)


@pytest.mark.parametrize('code, words', [
    ('collected', r'this submission was already collected'),
    # The submission is still there, so nothing says it was collected.
    ('claimed', r'^Error: the server did not accept the collect ticket\.$'),
    ('expired', r'this dropzone has expired'),
    (None, r'this submission was already collected'),
])
def test_a_410_on_submission_names_what_is_gone(monkeypatch, capsys, code, words):
    refusal = _Answer({} if code is None else {'code': code, 'error': 'x'})
    refusal.ok, refusal.status_code = False, 410
    _collect_answered_with(monkeypatch, None, refusal)

    assert re.search(words, capsys.readouterr().err)


# --- `buzz dropzone create --notify` (#575) ---------------------------------
#
# The server sends a submission notification only to the account's own
# email, so the CLI offers no option to choose another address.

# Strong enough to pass the CLI's password check (#546).
ZONE_PASSWORD = 'violet harbor ember quartz lantern'


def _bodies_sent_by_create(monkeypatch, *argv):
    """Run `buzz dropzone create -p ZONE_PASSWORD <argv>`; return the JSON bodies it sent."""
    sent = []

    def request(_method, _server, _token, _path, json_body=None, **_kwargs):
        sent.append(json_body)
        return _Answer({'dropzone_id': 'zone-1'})

    monkeypatch.setattr(buzz, 'read_token_file', lambda **_k: ('token', 'https://buzz.example'))
    monkeypatch.setattr(buzz, '_dropzone_request', request)
    buzz.dropzone_main(['create', '-p', ZONE_PASSWORD, *argv])
    return sent


def test_notify_asks_for_a_submission_notification_and_names_no_address(monkeypatch):
    [body] = _bodies_sent_by_create(monkeypatch, '--notify')
    assert body['notify_on_submission'] is True
    assert 'notification_email' not in body


def test_create_has_no_email_option(monkeypatch, capsys):
    with pytest.raises(SystemExit):
        _bodies_sent_by_create(monkeypatch, '--notify', '--email', 'someone@example.com')
    assert 'unrecognized arguments: --email' in capsys.readouterr().err


def test_notify_help_says_where_the_email_goes(capsys):
    with pytest.raises(SystemExit):
        buzz.dropzone_main(['create', '--help'])
    help_text = ' '.join(capsys.readouterr().out.split())
    assert '--email' not in help_text
    assert "Email you, at your account's address, when a submission lands" in help_text


# --- `buzz dropzone create --memo` (#571) -----------------------------------
#
# The limit counts code points, as the server does: letters of one, two and
# four bytes, a combining accent, and a line break, which is one character
# also when it is written as CRLF.
LONGEST_MEMOS = [
    *(letter * buzz.MEMO_MAX_LENGTH for letter in ('x', 'ż', '🔑', '\u0301')),
    'a\r\n' * (buzz.MEMO_MAX_LENGTH // 2 - 1) + 'ab',
]


def test_the_cli_memo_limit_matches_the_server():
    from app import MEMO_MAX_LENGTH

    assert buzz.MEMO_MAX_LENGTH == MEMO_MAX_LENGTH


@pytest.mark.parametrize('memo', LONGEST_MEMOS)
def test_create_sends_the_longest_memo(monkeypatch, memo):
    [body] = _bodies_sent_by_create(monkeypatch, '--memo', f' {memo} ')
    assert body['memo'] == memo.replace('\r\n', '\n')


@pytest.mark.parametrize('memo', ['', '   '])
def test_create_sends_no_blank_memo(monkeypatch, memo):
    [body] = _bodies_sent_by_create(monkeypatch, '--memo', memo)
    assert 'memo' not in body


@pytest.mark.parametrize('memo', [memo + memo[-1] for memo in LONGEST_MEMOS])
def test_create_refuses_a_longer_memo_before_it_reads_the_token(monkeypatch, capsys, memo):
    """Without a token file, reading it logs in to the server."""
    def fail(*_args, **_kwargs):
        raise AssertionError('create went on with a memo that is too long')

    monkeypatch.setattr(buzz, 'read_token_file', fail)
    monkeypatch.setattr(buzz, '_dropzone_request', fail)
    with pytest.raises(SystemExit) as exit_info:
        buzz.dropzone_main(['create', '-p', ZONE_PASSWORD, '--memo', memo])
    assert exit_info.value.code == 1
    assert f'the memo can be at most {buzz.MEMO_MAX_LENGTH} characters' in capsys.readouterr().err
