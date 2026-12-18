"""`buzz` streams an upload in chunks, to draw its progress bar."""
import pytest

from conftest import import_buzz

requests = pytest.importorskip('requests')

buzz = import_buzz()


class _Answer:
    ok = True
    status_code = 200

    def json(self):
        return {'file_id': 'file-1'}


def _chunks_sent(monkeypatch, blob_size):
    """Upload a blob of this size; return the sizes of the chunks sent."""
    sizes = []

    def send(_session, prepared, **_kwargs):
        sizes.extend(len(chunk) for chunk in prepared.body)
        assert prepared.headers['Content-Length'] == str(sum(sizes))
        return _Answer()

    monkeypatch.setattr(requests.Session, 'send', send)
    buzz.upload('https://buzz.example', 'token', 'a.txt', b'x' * blob_size,
                file_id='file-1', key_verifier='c' * 64, receipt_hash='d' * 64)
    return sizes


@pytest.mark.parametrize('body_size, chunks', [
    (buzz.UPLOAD_CHUNK_SIZE, [buzz.UPLOAD_CHUNK_SIZE]),
    (buzz.UPLOAD_CHUNK_SIZE + 1, [buzz.UPLOAD_CHUNK_SIZE, 1]),
])
def test_a_body_one_byte_over_a_chunk_takes_another(monkeypatch, body_size, chunks):
    form = sum(_chunks_sent(monkeypatch, 0))  # the body around the blob

    assert _chunks_sent(monkeypatch, body_size - form) == chunks


def test_a_body_of_exactly_two_chunks_takes_two(monkeypatch):
    form = sum(_chunks_sent(monkeypatch, 0))

    assert _chunks_sent(monkeypatch, 2 * buzz.UPLOAD_CHUNK_SIZE - form) == 2 * [buzz.UPLOAD_CHUNK_SIZE]
