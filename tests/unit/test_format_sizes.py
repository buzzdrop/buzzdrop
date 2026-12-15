"""
The sizes of what the server, the CLI and the browser exchange.

A change to one locks people out of stored drops, or leaves the three
speaking different formats, so this file states the numbers. Every other test
imports the constant. The browser's half is tests/js/format-sizes.test.js.
"""
import app
from conftest import import_buzz

buzz = import_buzz()


def test_the_cli_formats_sizes_in_bytes():
    assert {name: getattr(buzz, name) for name in (
        '_SALT_LEN', '_H_LEN', '_WRAPPED_KEY_LEN', '_MIN_SUBMISSION_LEN', '_MAX_NAME_BYTES')} == {
        '_SALT_LEN': 16,
        '_H_LEN': 32,
        '_WRAPPED_KEY_LEN': 60,
        '_MIN_SUBMISSION_LEN': 32,
        '_MAX_NAME_BYTES': 65535,
    }


def test_the_server_takes_the_sizes_the_cli_sends():
    """Two hex characters to a byte."""
    assert app._KEY_MATERIAL_HEX_LENGTH == 2 * buzz._H_LEN
    assert app._WRAPPED_KEY_HEX_LENGTH == 2 * buzz._WRAPPED_KEY_LEN
    assert app._DROPZONE_SALT_LENGTH == 2 * buzz._SALT_LEN
    assert app._ENVELOPE_PREFIX_LENGTH == len(buzz.MAGIC_V3) + buzz._SALT_LEN
