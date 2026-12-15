"""
The server takes key material, wrapped keys and salts of the size the CLI
sends. The sizes themselves are stated in test_cli_crypto.py, and the
browser's in tests/js/crypto.test.js and dropzone-crypto.test.js.
"""
import app
from conftest import import_buzz

buzz = import_buzz()


def test_the_server_takes_the_sizes_the_cli_sends():
    """Two hex characters to a byte."""
    assert app._KEY_MATERIAL_HEX_LENGTH == 2 * buzz._H_LEN
    assert app._WRAPPED_KEY_HEX_LENGTH == 2 * buzz._WRAPPED_KEY_LEN
    assert app._DROPZONE_SALT_LENGTH == 2 * buzz._SALT_LEN
    assert app._ENVELOPE_PREFIX_LENGTH == len(buzz.MAGIC_V3) + buzz._SALT_LEN
