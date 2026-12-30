"""`buzz` streams an upload in chunks, to draw its progress bar."""
import re

import pytest

from conftest import import_buzz

requests = pytest.importorskip('requests')

buzz = import_buzz()


class _Answer:
    ok = True
    status_code = 200

    def json(self):
        return {'file_id': 'file-1'}


def _chunks_sent(monkeypatch, blob_size, expiry=None):
    """Upload a blob of this size; return the sizes of the chunks sent."""
    sizes = []

    def send(_session, prepared, **_kwargs):
        sizes.extend(len(chunk) for chunk in prepared.body)
        assert prepared.headers['Content-Length'] == str(sum(sizes))
        return _Answer()

    monkeypatch.setattr(requests.Session, 'send', send)
    buzz.upload('https://buzz.example', 'token', 'a.txt', b'x' * blob_size,
                file_id='f' * 36, key_verifier='c' * 64, receipt_hash='d' * 64,
                expiry=expiry)
    return sizes


@pytest.mark.parametrize('body_size, chunks', [
    (buzz.UPLOAD_CHUNK_SIZE, [buzz.UPLOAD_CHUNK_SIZE]),
    (buzz.UPLOAD_CHUNK_SIZE + 1, [buzz.UPLOAD_CHUNK_SIZE, 1]),
])
def test_a_body_one_byte_over_a_chunk_takes_another(monkeypatch, body_size, chunks):
    form = sum(_chunks_sent(monkeypatch, 0))  # the body around the blob

    assert _chunks_sent(monkeypatch, body_size - form) == chunks


def test_the_widest_form_fits_inside_the_reserved_form_bytes(monkeypatch):
    """The size preflight reserves DROP_FORM_BYTES for everything but the
    sealed blob and the multipart filename; measure that reserve against a
    real requests multipart body with an expiry in it."""
    form = sum(_chunks_sent(
        monkeypatch, 0, expiry='2030-12-31T22:59:00.000000+00:00'))

    assert form - len('drop.txt') <= buzz.DROP_FORM_BYTES


def test_a_body_of_exactly_two_chunks_takes_two(monkeypatch):
    form = sum(_chunks_sent(monkeypatch, 0))

    assert _chunks_sent(monkeypatch, 2 * buzz.UPLOAD_CHUNK_SIZE - form) == 2 * [buzz.UPLOAD_CHUNK_SIZE]


class _BeginAnswer:
    """A /upload/begin response with the given JSON body."""
    ok = True
    status_code = 200

    def __init__(self, body):
        self._body = body

    def json(self):
        return self._body


def _begin_against(monkeypatch, body):
    """Run upload_begin against a server answering with this JSON body."""
    monkeypatch.setattr(requests, 'post', lambda *a, **kw: _BeginAnswer(body))
    return buzz.upload_begin('https://buzz.example', 'token')


def test_upload_begin_aborts_when_the_server_speaks_another_protocol(monkeypatch):
    """A 200 that names a version buzz doesn't speak is a split (#346):
    abort before any ciphertext exists, naming both sides."""
    body = {'file_id': 'file-1', 'h': 'ab' * 32,
            'protocol': buzz.PROTOCOL_VERSION + 'x'}
    with pytest.raises(SystemExit):
        _begin_against(monkeypatch, body)


def test_upload_begin_tolerates_a_response_naming_no_protocol(monkeypatch):
    """An older server answers without `protocol` at all; buzz still
    uploads to it (#346) — the refusal is the server's job."""
    answer = _begin_against(monkeypatch, {'file_id': 'file-1', 'h': 'ab' * 32})
    assert answer['file_id'] == 'file-1'
    assert answer['h'] == bytes.fromhex('ab' * 32)


def test_upload_begin_accepts_the_matching_protocol(monkeypatch):
    body = {'file_id': 'file-1', 'h': 'ab' * 32,
            'protocol': buzz.PROTOCOL_VERSION}
    answer = _begin_against(monkeypatch, body)
    assert answer['file_id'] == 'file-1'


class _Refusal:
    """A failed upload reply with a JSON error body."""
    ok = False
    status_code = 400

    def __init__(self, body):
        self._body = body

    def json(self):
        return self._body


@pytest.mark.parametrize('body, words', [
    ({'error': 'That file is too large', 'code': 'file_too_large'},
     r'Server returned 400: That file is too large \(file_too_large\)'),
    ({'error': 'Nope'}, r'Server returned 400: Nope\n'),
    ({'code': 'nope'}, r'Server returned 400 \(nope\)\n'),
    ({}, r'Server returned 400\n'),
    (['not', 'an', 'object'], r'Server returned 400\n'),
])
def test_a_server_refusal_names_the_code_for_scripts(capsys, body, words):
    with pytest.raises(SystemExit):
        buzz._server_refusal(_Refusal(body))
    assert re.search(words, capsys.readouterr().err)
