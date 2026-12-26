"""
Unit tests for the CLI encryption/decryption functions.

These tests verify that the Python encrypt_file() output can be correctly
parsed (correct header offsets, correct binary layout) and that a
round-trip encrypt→decrypt produces the original data for the key-release
(BKV3) payload format:

    'BKV3' (4B) + salt (16B) + iv (12B) + AES-GCM ciphertext
    master   = PBKDF2-SHA256(NFC(password), salt, 600k)
    Kp       = HKDF(master, salt, 'enc'); V = HKDF(master, salt, 'ver')
    file_key = HKDF(Kp ‖ H, salt, 'file')

The V3_FIXTURE hex blob below is shared verbatim with
tests/js/crypto.test.js so both implementations are pinned to identical
bytes: salt = bytes(range(16)), iv = bytes(range(16, 28)),
h = bytes(range(32, 64)), receipt = bytes(range(64, 96)),
password = 'fixture-password-123', plaintext payload = b'fixture-data'.
"""
import os
import re
import sys
from fractions import Fraction
from math import ceil, floor

import pytest

from conftest import import_buzz

# Make cli/buzz importable as a module
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..', 'cli'))


try:
    _cryptography_available = True
    import cryptography  # noqa: F401
except ImportError:
    _cryptography_available = False

requires_cryptography = pytest.mark.skipif(
    not _cryptography_available,
    reason='cryptography package not installed',
)

# Deterministic fixtures (salt = 0x00..0x0f, iv = 0x10..0x1b,
# h = 0x20..0x3f, receipt = 0x40..0x5f).
FIXTURE_PASSWORD = 'fixture-password-123'
FIXTURE_DATA = b'fixture-data'
# v3 blob: 'BKV3' + salt(16) + iv(12) + AES-GCM('BKP-FIL2' + receipt
# + name_len + name + data), key-release KDF; name = 'fixture.txt'.
V3_FIXTURE = bytes.fromhex(
    '424b5633'
    '000102030405060708090a0b0c0d0e0f'
    '101112131415161718191a1b'
    '9d9e3a85dc0667b82d932f2ff111e26d53863a05b353260ca7f44e971372b9'
    '1bc0238a04ef05c5b181fd357cbea013ea3d0aea2827e2a9a028d27eca72df'
    '74344c7ea12e03f2d5554b18f6b1a2eeda326a'
)
V3_FIXTURE_NAME = 'fixture.txt'
V3_FIXTURE_H = bytes.fromhex(
    '202122232425262728292a2b2c2d2e2f303132333435363738393a3b3c3d3e3f'
)
V3_FIXTURE_V = (
    '0ec3a6fe37dd4e652583c3dcde17bad20e019cbbf47d8f281bbf3f028ab482db'
)
V3_FIXTURE_RECEIPT = bytes.fromhex(
    '404142434445464748494a4b4c4d4e4f505152535455565758595a5b5c5d5e5f'
)


# The sizes stored drops, the server and the browser rely on: with another one,
# what is already stored no longer opens. Every other test uses the constant.

def test_a_salt_is_16_bytes():
    assert import_buzz()._SALT_LEN == 16


def test_the_server_share_is_32_bytes():
    assert import_buzz()._H_LEN == 32


def test_a_wrapped_key_is_60_bytes():
    """iv (12), key (32) and tag (16)."""
    assert import_buzz()._WRAPPED_KEY_LEN == 60


def test_the_shortest_submission_is_32_bytes():
    """'BKD1' (4), iv (12) and tag (16)."""
    assert import_buzz()._MIN_SUBMISSION_LEN == 32


def test_the_longest_name_is_65535_bytes():
    """All its two length bytes can count."""
    assert import_buzz()._MAX_NAME_BYTES == 65535


def test_a_key_takes_600000_iterations():
    """Another count opens nothing already stored, nor what the browser makes."""
    assert import_buzz().ITERATIONS == 600_000


def test_a_receipt_is_32_bytes():
    assert import_buzz()._RECEIPT_LEN == 32


def test_a_names_length_takes_2_bytes():
    assert import_buzz()._NAME_LEN_BYTES == 2


def test_an_iv_is_12_bytes():
    assert import_buzz()._IV_LEN == 12


def test_a_gcm_tag_is_16_bytes():
    assert import_buzz()._TAG_LEN == 16


def test_the_shortest_blob_is_90_bytes():
    """Envelope magic (4), salt (16), iv (12), tag (16) and the shortest plaintext (42)."""
    assert import_buzz().MIN_BLOB_LENGTH == 90


def test_a_dropzones_secret_is_32_bytes():
    assert import_buzz()._DZ_SECRET_LEN == 32


def test_a_generated_passphrase_has_at_least_6_words():
    """Fewer are easier to guess."""
    assert import_buzz().PASSPHRASE_WORDS >= 6


@pytest.mark.parametrize('name, js_file', [
    ('ITERATIONS', 'kdf.js'), ('PASSPHRASE_WORDS', 'passphrase.js'),
])
def test_the_cli_and_the_browser_keep_the_same_number(name, js_file):
    js_path = os.path.join(os.path.dirname(__file__), '..', '..', 'static', 'js', 'lib', js_file)
    with open(js_path, encoding='utf-8') as source:
        in_js = re.search(rf'const {name} = ([\d_]+);', source.read())
    assert in_js, f'{js_file} no longer writes {name} as `const {name} = <number>;`: update this test to read it'
    assert getattr(import_buzz(), name) == int(in_js.group(1))


@requires_cryptography
def test_encrypt_output_length():
    buzz = import_buzz()
    data = b'hello world'
    blob, _v, receipt_hash = buzz.encrypt_file(
        data, 'test-password', h=os.urandom(32), name='hello.txt')
    # magic(4) + salt(16) + iv(12) + AES-GCM(tag=16 + plaintext with
    # 8-byte header + 32-byte receipt + 2-byte name length + name)
    expected_min = 4 + 16 + 12 + 16 + 8 + 32 + 2 + len('hello.txt') + len(data)
    assert len(blob) == expected_min
    assert len(receipt_hash) == 64


@requires_cryptography
def test_encrypt_receipt_hash_matches_payload():
    """The stored receipt_hash is SHA-256 of the in-plaintext receipt."""
    import hashlib
    buzz = import_buzz()
    h = os.urandom(32)
    blob, _v, receipt_hash = buzz.encrypt_file(b'data', 'pw', h)
    _data, receipt, _name = buzz.decrypt_file(blob, 'pw', h)
    assert hashlib.sha256(receipt).hexdigest() == receipt_hash


@requires_cryptography
def test_encrypt_produces_v3_envelope():
    """encrypt_file() must emit the BKV3 envelope magic at offset 0."""
    buzz = import_buzz()
    blob, v_hex, _rh = buzz.encrypt_file(b'data', 'pw', h=os.urandom(32))
    assert blob[:4] == buzz.MAGIC_V3 == b'BKV3'
    assert len(v_hex) == 64


@requires_cryptography
def test_encrypt_rejects_bad_h_length():
    buzz = import_buzz()
    for length in (buzz._H_LEN - 1, buzz._H_LEN + 1):
        with pytest.raises(ValueError, match='must be 32 bytes'):
            buzz.encrypt_file(b'data', 'pw', h=b'h' * length)


@requires_cryptography
def test_encrypt_decrypt_roundtrip():
    """encrypt_file + decrypt_file(h) returns the original bytes."""
    buzz = import_buzz()
    original = b'key-release payload \x00\xff'
    h = os.urandom(32)
    blob, _v, _rh = buzz.encrypt_file(original, 'pw', h, name='payload.bin')
    data, receipt, name = buzz.decrypt_file(blob, 'pw', h=h)
    assert data == original
    assert len(receipt) == 32
    assert name == 'payload.bin'


@requires_cryptography
def test_a_drop_opens_whether_its_password_accents_are_written_apart_or_not():
    """NFD when sealing, NFC when opening: both derive from NFC (#574)."""
    buzz = import_buzz()
    h = os.urandom(32)
    blob, _v, _rh = buzz.encrypt_file(b'x', 'Ze\u0301ro zaz\u0307o\u0301\u0142c\u0301 1234', h)
    data, _receipt, _name = buzz.decrypt_file(blob, 'Z\u00e9ro za\u017c\u00f3\u0142\u0107 1234', h=h)
    assert data == b'x'


@requires_cryptography
def test_v3_fixture_decrypts_and_verifier_matches():
    """Pinned v3 fixture: same bytes in JS test (crypto.test.js)."""
    buzz = import_buzz()
    data, receipt, name = buzz.decrypt_file(
        V3_FIXTURE, FIXTURE_PASSWORD, h=V3_FIXTURE_H)
    assert data == FIXTURE_DATA
    assert receipt == V3_FIXTURE_RECEIPT
    assert name == V3_FIXTURE_NAME
    # The verifier the client binds is derivable from password + blob salt.
    salt = V3_FIXTURE[4:20]
    _kp, v = buzz.derive_key_release_keys(FIXTURE_PASSWORD, salt)
    assert v.hex() == V3_FIXTURE_V


@requires_cryptography
def test_decrypt_requires_v3_magic():
    """Only BKV3 is supported — other formats fail loudly."""
    buzz = import_buzz()
    with pytest.raises(ValueError):
        buzz.decrypt_file(b'BKV2' + V3_FIXTURE[4:], FIXTURE_PASSWORD, h=V3_FIXTURE_H)
    with pytest.raises(ValueError):
        buzz.decrypt_file(os.urandom(64), FIXTURE_PASSWORD, h=V3_FIXTURE_H)


@requires_cryptography
def test_decrypt_requires_server_share():
    """The whole point: a blob alone cannot be decrypted."""
    buzz = import_buzz()
    with pytest.raises(ValueError):
        buzz.decrypt_file(V3_FIXTURE, FIXTURE_PASSWORD, h=None)
    for length in (buzz._H_LEN - 1, buzz._H_LEN + 1):
        with pytest.raises(ValueError, match='32-byte server share'):
            buzz.decrypt_file(V3_FIXTURE, FIXTURE_PASSWORD, h=b'h' * length)


@requires_cryptography
@pytest.mark.parametrize('over', [0, 1])
def test_encrypt_cuts_the_name_at_what_its_length_field_holds(over):
    buzz = import_buzz()
    longest = buzz._MAX_NAME_BYTES
    h = os.urandom(32)
    blob, _v, _rh = buzz.encrypt_file(b'data', 'pw', h, name='n' * (longest + over))

    data, _receipt, name = buzz.decrypt_file(blob, 'pw', h)
    assert name == 'n' * longest
    assert data == b'data'


@requires_cryptography
@pytest.mark.parametrize('letters, tail', [
    ('ż', '\ufffd'),    # two bytes: the odd limit falls inside one
    ('🔑', '\ufffd'),   # four bytes: three of the last one fit
    ('€a', '€'),        # three and one: the cut falls between two letters
    ('z\u0307', ''),    # a letter and its accent, three bytes: the cut falls between pairs
])
def test_encrypt_cuts_a_name_by_bytes_not_letters(letters, tail):
    """The cut may fall inside a letter; the name still opens, its broken last
    letter shown as U+FFFD, and the data after it is whole."""
    buzz = import_buzz()
    fit = buzz._MAX_NAME_BYTES // len(letters.encode())
    h = os.urandom(buzz._H_LEN)
    blob, _v, _rh = buzz.encrypt_file(b'data', 'pw', h, name=letters * (fit + 1))

    data, _receipt, name = buzz.decrypt_file(blob, 'pw', h)
    assert name == letters * fit + tail
    assert data == b'data'


@requires_cryptography
def test_encrypt_cuts_a_name_between_a_letter_and_its_accent():
    """Two one-byte letters first move the cut to just after a z, before its
    two-byte accent: the z stays and the accent goes, as the browser shows it."""
    buzz = import_buzz()
    prefix, pair = 'ab', 'z\u0307'
    room = buzz._MAX_NAME_BYTES - len(prefix.encode())
    fit = room // len(pair.encode())
    assert room - fit * len(pair.encode()) == len('z'.encode())
    h = os.urandom(buzz._H_LEN)
    blob, _v, _rh = buzz.encrypt_file(b'data', 'pw', h, name=prefix + pair * (fit + 1))

    data, _receipt, name = buzz.decrypt_file(blob, 'pw', h)
    assert name == prefix + pair * fit + 'z'
    assert data == b'data'


@requires_cryptography
@pytest.mark.parametrize('name', ['', 'a', 'ż', '🔑', 'z\u0307'])
@pytest.mark.parametrize('data', [b'', b'x'])
def test_encrypt_takes_the_smallest_files_and_names(name, data):
    buzz = import_buzz()
    h = os.urandom(buzz._H_LEN)
    blob, _v, _rh = buzz.encrypt_file(data, 'pw', h, name=name)
    opened, _receipt, opened_name = buzz.decrypt_file(blob, 'pw', h)
    assert (opened, opened_name) == (data, name)


@requires_cryptography
def test_decrypt_refuses_the_shortest_drop_cut_anywhere():
    """A drop with no name and no data opens; a byte less, or a cut inside its
    magic, its salt, its iv or its tag, doesn't."""
    from cryptography.exceptions import InvalidTag
    buzz = import_buzz()
    h = os.urandom(buzz._H_LEN)
    shortest, _v, _rh = buzz.encrypt_file(b'', 'pw', h)
    assert buzz.decrypt_file(shortest, 'pw', h)[0] == b''

    magic = len(buzz.MAGIC_V3)
    salt = magic + buzz._SALT_LEN
    iv = salt + buzz._IV_LEN
    for length in (0, magic - 1, magic, salt - 1, salt, iv - 1, iv, iv + buzz._TAG_LEN - 1,
                   len(shortest) - 1):
        with pytest.raises((ValueError, InvalidTag)):
            buzz.decrypt_file(shortest[:length], 'pw', h)


# The shortest plaintexts: header(8) + receipt(32) + name length(2) + name.
NO_NAME = b'BKP-FIL2' + b'r' * 32 + b'\x00\x00'
TWO_LETTER_NAME = b'BKP-FIL2' + b'r' * 32 + b'\x00\x02ab'


def _drop_of(buzz, plaintext):
    """decrypt_file() on a drop holding exactly ``plaintext``."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    h, salt, iv = b'h' * 32, b's' * 16, b'i' * 12
    kp, _v = buzz.derive_key_release_keys('pw', salt)
    key = buzz._derive_file_key(kp, h, salt)
    return buzz.decrypt_file(
        b'BKV3' + salt + iv + AESGCM(key).encrypt(iv, plaintext, None), 'pw', h)


def _submission_of(buzz, plaintext):
    """decrypt_dropzone_submission() on one holding exactly ``plaintext``."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    key, iv = b'k' * 32, b'i' * 12
    return buzz.decrypt_dropzone_submission(
        b'BKD1' + iv + AESGCM(key).encrypt(iv, plaintext, None), key)


@requires_cryptography
@pytest.mark.parametrize('opened', [_drop_of, _submission_of])
@pytest.mark.parametrize('plaintext, name', [(NO_NAME, ''), (TWO_LETTER_NAME, 'ab')])
def test_decrypt_takes_a_plaintext_that_ends_with_its_head(opened, plaintext, name):
    assert opened(import_buzz(), plaintext) == (b'', b'r' * 32, name)


@requires_cryptography
@pytest.mark.parametrize('opened', [_drop_of, _submission_of])
@pytest.mark.parametrize('plaintext', [NO_NAME[:-1], TWO_LETTER_NAME[:-1]])
def test_decrypt_refuses_a_plaintext_a_byte_short_of_its_head(opened, plaintext):
    with pytest.raises(ValueError, match='corrupted data'):
        opened(import_buzz(), plaintext)


@requires_cryptography
def test_decrypt_submission_needs_room_for_the_iv_and_tag():
    from cryptography.exceptions import InvalidTag
    buzz = import_buzz()
    blob = b'BKD1'.ljust(buzz._MIN_SUBMISSION_LEN, b'\x00')
    with pytest.raises(InvalidTag):
        buzz.decrypt_dropzone_submission(blob, b'k' * 32)
    with pytest.raises(ValueError, match='Unsupported share format'):
        buzz.decrypt_dropzone_submission(blob[:-1], b'k' * 32)


@requires_cryptography
def test_unwrap_takes_a_wrapped_key_of_exactly_its_size():
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    buzz = import_buzz()
    key, iv, secret = b'k' * 32, b'i' * 12, b's' * 32
    wrapped = iv + AESGCM(key).encrypt(iv, secret, None)
    assert len(wrapped) == buzz._WRAPPED_KEY_LEN
    assert buzz._unwrap_dropzone_key(key, wrapped) == secret
    for wrong in (wrapped[:-1], wrapped + b'x'):
        with pytest.raises(ValueError, match='Invalid wrapped key'):
            buzz._unwrap_dropzone_key(key, wrong)


@pytest.mark.parametrize('size, text', [
    (0, '0.0 B'),
    (1, '1.0 B'),
    (1023, '1023.0 B'),
    (1024, '1.0 KB'),
    (1024 ** 2, '1.0 MB'),
    (1024 ** 3, '1.0 GB'),
    (1024 ** 4, '1.0 TB'),
    (1024 ** 5, '1024.0 TB'),  # the last unit there is
])
def test_format_size_changes_unit_at_1024(size, text):
    assert import_buzz()._format_size(size) == text


@pytest.mark.parametrize('power, below, above', [
    (1, '1023.0 B', '1.0 KB'),
    (2, '1023.9 KB', '1.0 MB'),
    (3, '1023.9 MB', '1.0 GB'),
    (4, '1023.9 GB', '1.0 TB'),
])
def test_format_size_reads_in_the_unit_it_rounds_to(power, below, above):
    """
    #551: the unit is chosen after rounding, so no size reads "1024.0 KB".
    The edge is half the last digit shown below the step: the last size that
    rounds down in the smaller unit, and the first that rounds up out of it.
    """
    buzz = import_buzz()
    half_last_digit = Fraction(buzz.SIZE_STEP ** (power - 1), 2 * 10 ** buzz.SIZE_DECIMALS)
    assert buzz._format_size(buzz.SIZE_STEP ** power - ceil(half_last_digit)) == below
    assert buzz._format_size(buzz.SIZE_STEP ** power - floor(half_last_digit)) == above


@pytest.mark.parametrize('done, total, percent', [(0, 0, '100.0%'), (0, 1, '  0.0%'), (1, 1, '100.0%')])
def test_progress_of_an_empty_body_is_complete(capsys, done, total, percent):
    import_buzz()._render_progress(done, total)

    assert percent in capsys.readouterr().out


@requires_cryptography
def test_wrong_password_or_h_fails():
    from cryptography.exceptions import InvalidTag
    buzz = import_buzz()
    with pytest.raises(InvalidTag):
        buzz.decrypt_file(V3_FIXTURE, 'wrong-password', h=V3_FIXTURE_H)
    with pytest.raises(InvalidTag):
        buzz.decrypt_file(V3_FIXTURE, FIXTURE_PASSWORD, h=os.urandom(32))


@requires_cryptography
def test_hkdf_domain_separation():
    """Kp, V and file_key must be pairwise distinct for the same master."""
    buzz = import_buzz()
    salt = bytes(range(16))
    kp, v = buzz.derive_key_release_keys('pw', salt)
    fk = buzz._derive_file_key(kp, bytes(range(32, 64)), salt)
    assert kp != v != fk


@requires_cryptography
def test_encrypt_is_non_deterministic():
    """Each call should produce different ciphertext (random salt+iv)."""
    buzz = import_buzz()
    h = os.urandom(32)
    blob1, _v1, _r1 = buzz.encrypt_file(b'same data', 'same-password', h)
    blob2, _v2, _r2 = buzz.encrypt_file(b'same data', 'same-password', h)
    assert blob1 != blob2


@requires_cryptography
def test_unicode_password():
    """Non-ASCII passwords should work and round-trip correctly."""
    buzz = import_buzz()
    original = b'secret data'
    password = 'pässwörd-日本語'
    h = os.urandom(32)

    blob, _v, _rh = buzz.encrypt_file(original, password, h)
    data, _receipt, _n = buzz.decrypt_file(blob, password, h=h)
    assert data == original


@pytest.mark.parametrize('count', [0, 1, 2])
def test_generate_passphrase_of_a_few_words(monkeypatch, count):
    buzz = import_buzz()
    monkeypatch.setattr(buzz.secrets, 'choice', lambda words: words[-1])
    assert buzz.generate_passphrase(count) == '-'.join(['zoom'] * count)


def test_generate_passphrase_format():
    buzz = import_buzz()
    phrase = buzz.generate_passphrase()
    # Four EFF words contain a hyphen ('yo-yo', 't-shirt', ...), so a
    # naive split('-') overcounts. Re-merge fragments when the joined
    # form is a real word, then check the word count.
    raw = phrase.split('-')
    parts = []
    i = 0
    while i < len(raw):
        if i + 1 < len(raw) and f"{raw[i]}-{raw[i + 1]}" in buzz._WORDS:
            parts.append(f"{raw[i]}-{raw[i + 1]}")
            i += 2
        else:
            parts.append(raw[i])
            i += 1
    assert len(parts) == buzz.PASSPHRASE_WORDS
    for part in parts:
        assert part in buzz._WORDS


def test_wordlist_is_eff_large_wordlist():
    """The bundled list must be the full EFF large wordlist.

    Regression protection: an earlier list claimed ~400 words but had
    duplicates and only 691 entries — the whole point of a passphrase
    generator is entropy, so guard the list size and uniqueness.
    """
    buzz = import_buzz()
    assert len(buzz._WORDS) == 7776
    assert len(set(buzz._WORDS)) == 7776


def test_js_wordlist_matches_cli():
    """static/js/lib/eff-wordlist.js must be the same list as cli/buzz's."""
    import re
    buzz = import_buzz()
    js_path = os.path.abspath(
        os.path.join(os.path.dirname(__file__), '..', '..',
                     'static', 'js', 'lib', 'eff-wordlist.js')
    )
    with open(js_path) as fh:
        js_words = re.findall(r"'([a-z-]+)'", fh.read())
    assert js_words == buzz._WORDS


def test_generate_passphrase_entropy():
    """Default passphrases should carry ~77.5 bits of entropy."""
    import math
    buzz = import_buzz()
    bits_per_word = math.log2(len(buzz._WORDS))
    assert buzz.PASSPHRASE_WORDS * bits_per_word >= 75


def test_generate_passphrase_is_random():
    buzz = import_buzz()
    phrases = {buzz.generate_passphrase() for _ in range(20)}
    assert len(phrases) > 1


# Each verifier derived by cli/buzz under V3_FIXTURE's salt. The browser
# checks the same vectors from its side (PASSWORD_VECTORS in
# tests/js/crypto.test.js, from #557): the two derive alike from any password.
# Both normalize to NFC first (#574), so an accent written apart (NFD)
# derives what the precomposed letter derives.
PASSWORD_VECTORS = [
    ('zażółć 🔑', '3957f5ccd31a06da53da29ef492ff507c65616fb4f7fb2057fa33dcdb199934d'),
    ('\u017c', '98143e93f19d4cd022b74cf3cd157d6929a93e24dcc5d25e36471526cd31769e'),
    ('z\u0307', '98143e93f19d4cd022b74cf3cd157d6929a93e24dcc5d25e36471526cd31769e'),
    ('', '106d00799b601d44911b42ba01de8d9459e4e5ee826e8b97e20043c02e4cc4c8'),
    ('e\u0301', 'c1460c2d11f69323612c9603757ac50a204f27f52ceefd7588c9a978953c6161'),
    ('\u00e9', 'c1460c2d11f69323612c9603757ac50a204f27f52ceefd7588c9a978953c6161'),
]


@requires_cryptography
@pytest.mark.parametrize('password, verifier', PASSWORD_VECTORS)
def test_a_password_derives_the_verifier_the_browser_derives(password, verifier):
    _kp, v = import_buzz().derive_key_release_keys(password, V3_FIXTURE[4:20])
    assert v.hex() == verifier


@requires_cryptography
def test_a_password_is_normalized_to_nfc_not_nfkc():
    """A compatibility form stays another password (#574). NFD against NFC
    is pinned by PASSWORD_VECTORS."""
    buzz = import_buzz()
    salt = bytes(buzz._SALT_LEN)
    assert buzz._derive_master('\ufb01', salt) != buzz._derive_master('fi', salt)
