"""Storage backend prefix reads and sizes — the envelope salt and the
download Content-Length come from these."""
import os
from io import BytesIO
from unittest.mock import MagicMock

import pytest

from storage import READ_CHUNK_BYTES, LocalStorage, S3Storage, StorageError


@pytest.fixture
def local(tmp_path):
    return LocalStorage(str(tmp_path))


def _write(local, name='blob.bin', data=b'BKV3-salt-and-ciphertext'):
    path = os.path.join(local.upload_folder, name)
    with open(path, 'wb') as f:
        f.write(data)
    return path


def test_local_read_prefix(local):
    path = _write(local)
    assert local.read_prefix(path, 20) == b'BKV3-salt-and-cipher'


def test_local_read_prefix_shorter_than_prefix(local):
    path = _write(local, data=b'BKV3')
    assert local.read_prefix(path, 20) == b'BKV3'


def test_local_read_prefix_missing(local):
    with pytest.raises(StorageError):
        local.read_prefix(os.path.join(local.upload_folder, 'gone'), 20)


def test_local_size(local):
    path = _write(local)
    assert local.size(path) == len(b'BKV3-salt-and-ciphertext')


def test_local_size_missing(local):
    with pytest.raises(StorageError):
        local.size(os.path.join(local.upload_folder, 'gone'))


def test_s3_read_prefix_uses_a_range_get():
    client = MagicMock()
    body = MagicMock()
    body.read.return_value = b'BKV3-salt'
    client.get_object.return_value = {'Body': body}
    storage = S3Storage('bucket', 'key', 'secret')
    storage.client = client

    result = storage.read_prefix('uploads/uuid', 20)

    client.get_object.assert_called_once_with(
        Bucket='bucket', Key='uploads/uuid', Range='bytes=0-19')
    assert result == b'BKV3-salt'


def test_s3_size_reads_content_length():
    client = MagicMock()
    client.head_object.return_value = {'ContentLength': 512}
    storage = S3Storage('bucket', 'key', 'secret')
    storage.client = client

    assert storage.size('uploads/uuid') == 512
    client.head_object.assert_called_once_with(Bucket='bucket', Key='uploads/uuid')


# How many bytes a blob has, and the sizes of the chunks it is read in.
CHUNKED_SIZES = [
    (0, []),
    (1, [1]),
    (READ_CHUNK_BYTES - 1, [READ_CHUNK_BYTES - 1]),
    (READ_CHUNK_BYTES, [READ_CHUNK_BYTES]),
    (READ_CHUNK_BYTES + 1, [READ_CHUNK_BYTES, 1]),
    (2 * READ_CHUNK_BYTES, [READ_CHUNK_BYTES, READ_CHUNK_BYTES]),
]


@pytest.mark.parametrize('size, chunk_sizes', CHUNKED_SIZES)
def test_local_retrieve_reads_the_whole_blob_in_chunks(local, size, chunk_sizes):
    data = os.urandom(size)
    path = _write(local, data=data)

    chunks = list(local.retrieve(path))

    assert [len(chunk) for chunk in chunks] == chunk_sizes
    assert b''.join(chunks) == data


@pytest.mark.parametrize('size, chunk_sizes', CHUNKED_SIZES)
def test_s3_retrieve_reads_the_whole_blob_in_chunks(size, chunk_sizes):
    data = os.urandom(size)
    storage = S3Storage('bucket', 'key', 'secret')
    storage.client = MagicMock()
    storage.client.get_object.return_value = {'Body': BytesIO(data)}

    chunks = list(storage.retrieve('uploads/uuid'))

    assert [len(chunk) for chunk in chunks] == chunk_sizes
    assert b''.join(chunks) == data


BLOB = b'BKV3-salt-and-ciphertext'


@pytest.mark.parametrize('length', [len(BLOB) - 1, len(BLOB), len(BLOB) + 1])
def test_local_read_prefix_around_the_blobs_own_length(local, length):
    assert local.read_prefix(_write(local, data=BLOB), length) == BLOB[:length]


@pytest.mark.parametrize('pages, keys', [
    ([{}], []),
    ([{'Contents': [{'Key': 'uploads/a'}]}], ['uploads/a']),
    ([{'Contents': [{'Key': 'uploads/a'}]}, {'Contents': [{'Key': 'uploads/b'}]}], ['uploads/a', 'uploads/b']),
])
def test_s3_list_files_goes_through_every_page(pages, keys):
    """S3 lists at most 1000 objects to a page."""
    storage = S3Storage('bucket', 'key', 'secret')
    storage.client = MagicMock()
    storage.client.get_paginator.return_value.paginate.return_value = pages

    assert storage.list_files() == keys
