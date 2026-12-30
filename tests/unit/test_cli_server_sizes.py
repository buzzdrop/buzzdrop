"""
The server takes key material, wrapped keys and salts of the size the CLI
sends, and refuses a blob shorter than the shortest the CLI writes. The
CLI's sizes themselves are stated in test_cli_crypto.py, and the browser's in
tests/js/crypto.test.js and dropzone-crypto.test.js; the server's shortest
blob, MIN_BLOB_LENGTH, is stated here.
"""
import os

import app
from conftest import import_buzz

buzz = import_buzz()


def test_the_server_takes_the_sizes_the_cli_sends():
    """Two hex characters to a byte."""
    assert app._KEY_MATERIAL_HEX_LENGTH == 2 * buzz._H_LEN
    assert app._WRAPPED_KEY_HEX_LENGTH == 2 * buzz._WRAPPED_KEY_LEN
    assert app._DROPZONE_SALT_LENGTH == 2 * buzz._SALT_LEN
    assert app._ENVELOPE_PREFIX_LENGTH == len(buzz.MAGIC_V3) + buzz._SALT_LEN


def test_the_server_counts_the_parts_of_a_blob_the_cli_writes():
    """Each part of MIN_BLOB_LENGTH, so two parts can't drift apart and
    still add up to the pinned total (#590)."""
    assert app._ENVELOPE_MAGIC == buzz.MAGIC_V3
    assert app._ENVELOPE_SALT_LENGTH == buzz._SALT_LEN
    assert app._GCM_IV_LENGTH == buzz._IV_LEN
    assert app._GCM_TAG_LENGTH == buzz._TAG_LEN
    assert app._PAYLOAD_HEADER == buzz.PLAINTEXT_MAGIC
    assert app._KEY_MATERIAL_LENGTH == buzz._RECEIPT_LEN
    assert app._PAYLOAD_NAME_LENGTH_BYTES == buzz._NAME_LEN_BYTES


def test_the_shortest_blob_is_90_bytes():
    """/upload's floor is the browser's MIN_BLOB_LENGTH, which
    tests/js/crypto.test.js pins to the same 90: the two must agree, or
    one side refuses what the other writes or opens (#590)."""
    assert app.MIN_BLOB_LENGTH == 90


def test_the_cli_never_writes_a_blob_the_server_refuses():
    """No name and no data is the shortest share the CLI can seal: it is
    exactly the server's floor (#590)."""
    blob, _v, _receipt_hash = buzz.encrypt_file(b'', 'pw', h=os.urandom(buzz._H_LEN), name='')
    assert len(blob) == app.MIN_BLOB_LENGTH
