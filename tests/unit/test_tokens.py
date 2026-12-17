"""Unit tests for API token generation and validation."""
import hashlib
from datetime import datetime, timedelta
from timestamps import now_iso

import pytest

from conftest import TICK
from tokens import (
    DEFAULT_TOKEN_EXPIRY_DAYS, MAX_TOKEN_EXPIRY_DAYS, TOKEN_HASH_BYTES,
    TOKEN_HASH_ITERATIONS,
)

DEFAULT_LIFETIME = timedelta(days=DEFAULT_TOKEN_EXPIRY_DAYS)


def _historical_legacy_token_hash(raw_token: str) -> str:
    return hashlib.pbkdf2_hmac(
        'sha256',
        raw_token.encode(),
        b'buzzdrop-api-token-legacy-v1',
        120_000,
        dklen=32,
    ).hex()


@pytest.fixture
def clear_user_cache(monkeypatch):
    from auth import get_users
    get_users.cache_clear()
    yield
    monkeypatch.undo()
    get_users.cache_clear()


def test_a_token_lasts_at_most_365_days():
    # A longer life weakens security: a leaked token works until it expires.
    assert MAX_TOKEN_EXPIRY_DAYS == 365


def test_generate_api_token_takes_the_longest_lifetime(app, db_instance, clock):
    with app.app_context():
        from app import get_backend
        from tokens import generate_api_token

        longest = timedelta(days=MAX_TOKEN_EXPIRY_DAYS)
        generate_api_token('testuser', expires_at=clock.now + longest)
        [entry] = get_backend().tokens.all()
        assert entry['expires_at'] == clock.iso(longest)


def test_generate_api_token_refuses_a_longer_lifetime(app, db_instance, clock):
    # /api/token answers 400 first; this holds for any other caller (#526).
    with app.app_context():
        from app import get_backend
        from tokens import generate_api_token

        with pytest.raises(ValueError, match='at most 365 days'):
            generate_api_token(
                'testuser', expires_at=clock.now + timedelta(days=MAX_TOKEN_EXPIRY_DAYS) + TICK)
        assert get_backend().tokens.all() == []


def test_generate_api_token_returns_hex_string(app):
    with app.app_context():
        from tokens import generate_api_token
        token = generate_api_token('testuser')
        assert isinstance(token, str)
        assert len(token) == 64  # secrets.token_hex(32)
        int(token, 16)  # must be valid hex


def test_validate_api_token_valid(app):
    with app.app_context():
        from tokens import generate_api_token, validate_api_token
        token = generate_api_token('testuser')
        assert validate_api_token(token) == 'testuser'


def test_validate_api_token_invalid(app):
    with app.app_context():
        from tokens import validate_api_token
        assert validate_api_token('0' * 64) is None


def test_validate_api_token_expired(app, db_instance, clock):
    """Valid until the last microsecond before expires_at, refused at it."""
    with app.app_context():
        from app import get_backend
        from tokens import generate_api_token, validate_api_token

        token = generate_api_token('testuser', expires_at=clock.now + TICK)
        assert validate_api_token(token) == 'testuser'

        clock.advance(TICK)
        assert validate_api_token(token) is None
        assert get_backend().tokens.all() == []


def test_get_api_token_drops_a_token_at_its_expiry(app, db_instance, clock):
    with app.app_context():
        from app import get_backend
        from tokens import generate_api_token, get_api_token

        generate_api_token('testuser', expires_at=clock.now + TICK)
        [entry] = get_backend().tokens.all()
        assert get_api_token(entry['doc_id'])['username'] == 'testuser'

        clock.advance(TICK)
        assert get_api_token(entry['doc_id']) is None
        assert get_backend().tokens.all() == []


def test_the_default_token_lifetime_is_30_days():
    """A longer one would leave a lost token working for longer."""
    assert DEFAULT_TOKEN_EXPIRY_DAYS == 30


def test_a_token_without_a_given_expiry_lives_the_default_lifetime(app, db_instance, clock):
    with app.app_context():
        from tokens import generate_api_token, validate_api_token

        token = generate_api_token('testuser')
        clock.advance(DEFAULT_LIFETIME - TICK)
        assert validate_api_token(token) == 'testuser'

        clock.advance(TICK)
        assert validate_api_token(token) is None


def test_validate_api_token_rejects_removed_user(app, monkeypatch, clear_user_cache):
    with app.app_context():
        from app import get_backend
        from auth import get_users

        from tokens import _hash_token, generate_api_token, validate_api_token

        token = generate_api_token('testuser')
        token_hash = _hash_token(token)

        monkeypatch.delenv('FLASK_USER_1', raising=False)
        get_users.cache_clear()

        assert validate_api_token(token) is None

        entry = get_backend().tokens.get_by_token_hash(token_hash)
        assert entry is None


def test_token_stored_as_hash_not_plaintext(app):
    with app.app_context():
        from app import get_backend
        from tokens import TOKEN_HASH_VERSION, _hash_token, generate_api_token

        token = generate_api_token('testuser')
        table = get_backend().tokens
        entry = table.all()[-1]
        assert 'token_hash' in entry
        assert entry.get('token_hash') != token
        assert entry['token_hash'] == _hash_token(token)
        assert entry['token_hash_version'] == TOKEN_HASH_VERSION
        assert entry.get('expires_at') is not None


def test_token_hash_requires_stable_secret_configuration(app, monkeypatch):
    with app.app_context():
        from tokens import _hash_token

        monkeypatch.delenv('FLASK_SECRET_KEY', raising=False)
        app.config.pop('TOKEN_HASH_SECRET', None)

        app.config['SECRET_KEY'] = 'temporary-session-key-1'
        with pytest.raises(RuntimeError, match='TOKEN_HASH_SECRET or FLASK_SECRET_KEY'):
            _hash_token('a' * 64)


def test_token_hash_secret_required_in_production(app, monkeypatch):
    """In production the FLASK_SECRET_KEY fallback is refused outright."""
    with app.app_context():
        from tokens import _hash_token

        monkeypatch.setenv('FLASK_ENV', 'production')
        monkeypatch.delenv('TOKEN_HASH_SECRET', raising=False)
        app.config.pop('TOKEN_HASH_SECRET', None)

        with pytest.raises(RuntimeError, match='TOKEN_HASH_SECRET must be set in production'):
            _hash_token('a' * 64)


def test_token_hash_secret_used_in_production_when_set(app, monkeypatch):
    with app.app_context():
        from tokens import _hash_token

        monkeypatch.setenv('FLASK_ENV', 'production')
        monkeypatch.setenv('TOKEN_HASH_SECRET', 'dedicated-token-secret')
        app.config.pop('TOKEN_HASH_SECRET', None)

        # No exception — dedicated secret is honored.
        assert _hash_token('a' * 64)


def test_validate_api_token_rejects_legacy_hash(app, db_instance):
    with app.app_context():
        from app import get_backend
        from tokens import validate_api_token

        token = 'a' * 64
        legacy_hash = _historical_legacy_token_hash(token)
        get_backend().tokens.insert({
            'token_hash': legacy_hash,
            'token_hash_version': 'legacy-pbkdf2-sha256-v1',
            'username': 'testuser',
            'created_at': now_iso(),
            'last_used_at': None,
        })

        assert validate_api_token(token) is None
        stored_entry = get_backend().tokens.all()[-1]
        assert stored_entry['token_hash'] == legacy_hash
        assert stored_entry['token_hash_version'] == 'legacy-pbkdf2-sha256-v1'
        assert stored_entry.get('last_used_at') is None


def test_validate_api_token_sets_missing_hash_version(app, db_instance):
    with app.app_context():
        from app import get_backend

        from tokens import TOKEN_HASH_VERSION, _hash_token, validate_api_token

        token = 'b' * 64
        token_hash = _hash_token(token)
        table = get_backend().tokens
        table.insert({
            'token_hash': token_hash,
            'username': 'testuser',
            'created_at': now_iso(),
            'last_used_at': None,
        })

        assert validate_api_token(token) == 'testuser'
        entry = table.get_by_token_hash(token_hash)
        assert entry['token_hash_version'] == TOKEN_HASH_VERSION
        assert entry['last_used_at'] is not None


def test_validate_updates_last_used_at(app, db_instance):
    with app.app_context():
        from app import get_backend

        from tokens import _hash_token, generate_api_token, validate_api_token

        token = generate_api_token('testuser')
        table = get_backend().tokens
        token_hash = _hash_token(token)
        entry_before = table.get_by_token_hash(token_hash)
        assert entry_before['last_used_at'] is None

        validate_api_token(token)
        entry_after = table.get_by_token_hash(token_hash)
        assert entry_after['last_used_at'] is not None


def test_revoke_api_token(app):
    with app.app_context():
        from tokens import generate_api_token, revoke_api_token, validate_api_token

        token = generate_api_token('testuser')
        assert validate_api_token(token) == 'testuser'
        assert revoke_api_token(token) is True
        assert validate_api_token(token) is None


def test_revoke_api_token_does_not_remove_legacy_hash(app, db_instance):
    with app.app_context():
        from app import get_backend

        from tokens import revoke_api_token

        token = 'a' * 64
        legacy_hash = _historical_legacy_token_hash(token)
        table = get_backend().tokens
        table.insert({
            'token_hash': legacy_hash,
            'token_hash_version': 'legacy-pbkdf2-sha256-v1',
            'username': 'testuser',
            'created_at': now_iso(),
            'last_used_at': None,
        })

        assert revoke_api_token(token) is False
        assert table.get_by_token_hash(legacy_hash) is not None


def test_revoke_nonexistent_token(app):
    with app.app_context():
        from tokens import revoke_api_token
        assert revoke_api_token('0' * 64) is False


def test_list_api_tokens_drops_a_token_at_its_expiry(app, db_instance, clock):
    with app.app_context():
        from app import get_backend
        from tokens import generate_api_token, list_api_tokens

        generate_api_token('testuser', expires_at=clock.now + TICK)
        assert len(list_api_tokens('testuser')) == 1

        clock.advance(TICK)
        assert list_api_tokens('testuser') == []
        assert get_backend().tokens.all() == []


def test_list_api_tokens_filters_expired_and_legacy_tokens(app, db_instance, clock):
    """A legacy token, stored with no expiry, lives the default lifetime from its creation."""
    with app.app_context():
        from app import get_backend
        from tokens import list_api_tokens

        table = get_backend().tokens
        table.insert({
            'token_hash': 'legacy-active',
            'username': 'testuser',
            'created_at': clock.iso(-DEFAULT_LIFETIME + TICK),
            'last_used_at': None,
        })
        table.insert({
            'token_hash': 'legacy-expired',
            'username': 'testuser',
            'created_at': clock.iso(-DEFAULT_LIFETIME),
            'last_used_at': None,
        })

        tokens = list_api_tokens('testuser')

        assert len(tokens) == 1
        assert tokens[0]['username'] == 'testuser'
        assert tokens[0]['expires_at'] is not None
        assert len(table.all()) == 1


def test_a_token_hash_takes_310000_iterations():
    """Another count orphans every stored token, and a lower one makes a stolen
    database cheaper to search."""
    assert TOKEN_HASH_ITERATIONS == 310_000


def test_a_token_hash_is_32_bytes():
    """Another length orphans every stored token."""
    assert TOKEN_HASH_BYTES == 32


@pytest.mark.parametrize('raw_token', ['', 'a' * 64, 'żółć', '🔑', 'a' * 100_000])
def test_a_token_is_hashed_with_those_parameters(app, raw_token):
    """Any text a client sends as a token gets a hash, whatever its length."""
    from tokens import _get_token_hash_secret, _hash_token
    with app.app_context():
        expected = hashlib.pbkdf2_hmac(
            'sha256', raw_token.encode(), _get_token_hash_secret(),
            TOKEN_HASH_ITERATIONS, dklen=TOKEN_HASH_BYTES)
        assert _hash_token(raw_token) == expected.hex()


def test_list_api_tokens_of_no_tokens(app, db_instance):
    with app.app_context():
        from tokens import list_api_tokens
        assert list_api_tokens() == []
