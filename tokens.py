"""
API token management for Buzzdrop.
Tokens are stored as deterministic PBKDF2-HMAC-SHA256 digests with a stable
hash secret; the raw token is shown only once at generation.
"""
import hashlib
import os
import re
import secrets
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from flask import current_app, has_app_context

from timestamps import now_iso, parse_timestamp, to_utc_iso, utcnow

DEFAULT_TOKEN_EXPIRY_DAYS = 30
# The longest lifetime a new token can ask for: a leaked one works until it
# expires or is revoked (#526).
MAX_TOKEN_EXPIRY_DAYS = 365
TOKEN_HASH_ITERATIONS = 310_000
TOKEN_HASH_BYTES = 32
TOKEN_HASH_VERSION = 'pbkdf2-sha256-v1'
# A token's label names what uses it ("laptop CLI", "backup job"), so the
# users page can tell a person's tokens apart (#368).
TOKEN_LABEL_MAX_LENGTH = 64
# What a label can't hold (#572): the C0 and C1 control characters, line feed
# among them; the line and paragraph separators (U+2028, U+2029); and the
# characters that force a text direction (U+202A-U+202E, U+2066-U+2069), which
# could make the words around a label read as something else. The rest is
# allowed, the joiner inside emoji like 👨‍💻 and non-breaking spaces included.
# These are fixed code points, not str.isprintable(), whose answer changes with
# Python's Unicode version, so buzz (cli/buzz keeps a copy) always agrees.
TOKEN_LABEL_REFUSED = re.compile('[\x00-\x1f\x7f-\x9f\u2028-\u202e\u2066-\u2069]')
# A label made only of these looks empty, so it counts as none: spaces, the
# characters Unicode says to draw as nothing (Default_Ignorable_Code_Point,
# without those refused above) and the blank Braille pattern. Fixed code points
# again, and buzz keeps a copy. Next to a visible character they are kept, as
# in 👨‍💻.
TOKEN_LABEL_INVISIBLE = re.compile(
    r'[ \xa0\u00ad\u034f\u061c\u115f\u1160\u1680\u17b4\u17b5\u180b-\u180f\u2000-\u200f'
    r'\u202f\u205f-\u2065\u206a-\u206f\u2800\u3000\u3164\ufe00-\ufe0f\ufeff\uffa0\ufff0-\ufff8'
    r'\U0001bca0-\U0001bca3\U0001d173-\U0001d17a\U000e0000-\U000e0fff]*')
# Half of a character. No text encoding can hold it, so it can't be stored.
LONE_SURROGATE = re.compile('[\ud800-\udfff]')


def _get_token_store():
    from app import get_backend
    return get_backend().tokens


def _parse_timestamp(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        return parse_timestamp(value)
    except ValueError:
        return None


def _get_token_expiry(entry: Dict[str, Any]) -> Optional[datetime]:
    expires_at = _parse_timestamp(entry.get('expires_at'))
    if expires_at is not None:
        return expires_at

    created_at = _parse_timestamp(entry.get('created_at'))
    if created_at is None:
        return None
    return created_at + timedelta(days=DEFAULT_TOKEN_EXPIRY_DAYS)


def _is_token_expired(entry: Dict[str, Any]) -> bool:
    expires_at = _get_token_expiry(entry)
    return expires_at is not None and utcnow() >= expires_at


def _visible_label(label: Optional[str]) -> Optional[str]:
    """Return a label, or None when it has no character a person can see."""
    if label is None or TOKEN_LABEL_INVISIBLE.fullmatch(label):
        return None
    return label


def _serialize_token(entry: Dict[str, Any]) -> Dict[str, Any]:
    expires_at = _get_token_expiry(entry)
    return {
        'id': entry['doc_id'],
        'username': entry['username'],
        'label': _visible_label(entry.get('label')),
        'created_at': entry.get('created_at'),
        'last_used_at': entry.get('last_used_at'),
        'expires_at': to_utc_iso(expires_at) if expires_at is not None else None,
    }


def _is_production() -> bool:
    """Mirror the FLASK_ENV switch used by config.get_config()."""
    return os.getenv('FLASK_ENV', 'development').strip().lower() == 'production'


def _get_token_hash_secret() -> bytes:
    token_hash_secret = current_app.config.get('TOKEN_HASH_SECRET') if has_app_context() else None

    if not token_hash_secret:
        token_hash_secret = os.getenv('TOKEN_HASH_SECRET')
    if not token_hash_secret and _is_production():
        # One secret must not protect both session cookies and token
        # hashes — fail loudly instead of silently reusing the key.
        raise RuntimeError(
            'TOKEN_HASH_SECRET must be set in production; refusing to fall '
            'back to FLASK_SECRET_KEY'
        )
    if not token_hash_secret:
        # Development/testing only: tolerate the FLASK_SECRET_KEY fallback.
        token_hash_secret = os.getenv('FLASK_SECRET_KEY')
    if not token_hash_secret:
        raise RuntimeError('API token hashing requires TOKEN_HASH_SECRET or FLASK_SECRET_KEY')
    if isinstance(token_hash_secret, str):
        token_hash_secret = token_hash_secret.encode()
    return token_hash_secret


def _hash_token(raw_token: str) -> str:
    """Derive the current deterministic digest for API token storage and lookup."""
    digest = hashlib.pbkdf2_hmac(
        'sha256',
        raw_token.encode(),
        _get_token_hash_secret(),
        TOKEN_HASH_ITERATIONS,
        dklen=TOKEN_HASH_BYTES,
    )
    return digest.hex()


class InvalidTokenLabel(ValueError):
    """A requested token label normalize_token_label refuses; str() says why."""


def normalize_token_label(value: Any) -> Optional[str]:
    """
    Return a requested token label as stored: trimmed, or None when it is
    blank or holds only TOKEN_LABEL_INVISIBLE characters.

    Raises:
        InvalidTokenLabel: the label is not a string, is longer than
            TOKEN_LABEL_MAX_LENGTH code points, or holds a character of
            TOKEN_LABEL_REFUSED or a LONE_SURROGATE.
    """
    if value is None:
        return None
    if not isinstance(value, str):
        raise InvalidTokenLabel('label must be a string')
    label = value.strip()
    if len(label) > TOKEN_LABEL_MAX_LENGTH:
        raise InvalidTokenLabel(f'label must be at most {TOKEN_LABEL_MAX_LENGTH} characters')
    if TOKEN_LABEL_REFUSED.search(label):
        raise InvalidTokenLabel('label must not contain control characters, '
                                'line breaks or text-direction controls')
    if LONE_SURROGATE.search(label):
        raise InvalidTokenLabel('label must be valid Unicode text')
    return _visible_label(label)


def generate_api_token(username: str, expires_at: Optional[datetime] = None,
                       label: Optional[str] = None) -> str:
    """
    Generate a new API token for a user, store its hash, and return the raw token.

    The raw token is returned exactly once and never stored. Future lookups use
    the derived token digest.

    Args:
        username: Username to associate with the token
        label: Optional name for the token; normalize_token_label trims it

    Returns:
        Raw 64-character hex token (show to user once)

    Raises:
        InvalidTokenLabel: the label is one normalize_token_label refuses.
        ValueError: expires_at is over MAX_TOKEN_EXPIRY_DAYS away. A caller
            that takes the lifetime from a request checks it first.
    """
    label = normalize_token_label(label)
    now = utcnow()
    if expires_at and expires_at > now + timedelta(days=MAX_TOKEN_EXPIRY_DAYS):
        raise ValueError(f'a token can last at most {MAX_TOKEN_EXPIRY_DAYS} days')
    raw_token = secrets.token_hex(32)
    token_hash = _hash_token(raw_token)
    expires_at = expires_at or (now + timedelta(days=DEFAULT_TOKEN_EXPIRY_DAYS))
    _get_token_store().insert({
        'token_hash': token_hash,
        'token_hash_version': TOKEN_HASH_VERSION,
        'username': username,
        'label': label,
        'created_at': to_utc_iso(now),
        'last_used_at': None,
        'expires_at': to_utc_iso(expires_at),
    })
    return raw_token


def validate_api_token(raw_token: str) -> Optional[str]:
    """
    Validate a raw token and return its associated username, or None if invalid.

    Also updates last_used_at on success.

    Args:
        raw_token: Raw token string from the Authorization header

    Returns:
        Username string if valid, None otherwise
    """
    token_hash = _hash_token(raw_token)
    store = _get_token_store()

    entry = store.get_by_token_hash(token_hash)
    if not entry:
        return None

    from auth import get_users
    if entry['username'] not in get_users():
        store.remove_by_id(entry['doc_id'])
        return None

    if _is_token_expired(entry):
        store.remove_by_id(entry['doc_id'])
        return None

    updates = {'last_used_at': now_iso()}
    expires_at = _get_token_expiry(entry)
    if expires_at is not None and not entry.get('expires_at'):
        updates['expires_at'] = to_utc_iso(expires_at)

    if not entry.get('token_hash_version'):
        updates['token_hash_version'] = TOKEN_HASH_VERSION

    store.update_fields(entry['doc_id'], updates)
    return entry['username']


def list_api_tokens(username: Optional[str] = None) -> List[Dict[str, Any]]:
    """
    List active API tokens, optionally scoped to a single user.

    Expired tokens are removed from storage as part of the listing operation.
    """
    store = _get_token_store()
    active_tokens = []
    expired_token_ids = []

    # Cheap first pass: rows with an explicit expires_at already past due.
    store.purge_expired(now_iso())

    for entry in store.all():
        if _is_token_expired(entry):
            expired_token_ids.append(entry['doc_id'])
            continue
        if username and entry.get('username') != username:
            continue
        active_tokens.append(_serialize_token(entry))

    if expired_token_ids:
        store.remove_by_ids(expired_token_ids)

    return sorted(active_tokens, key=lambda token: token['created_at'] or '', reverse=True)


def get_api_token(token_id: int) -> Optional[Dict[str, Any]]:
    """Return active token metadata by document ID."""
    store = _get_token_store()
    entry = store.get_by_id(token_id)
    if not entry:
        return None
    if _is_token_expired(entry):
        store.remove_by_id(token_id)
        return None
    return _serialize_token(entry)


def revoke_api_token_by_id(token_id: int) -> bool:
    """Revoke a token by document ID."""
    return _get_token_store().remove_by_id(token_id)


def revoke_api_token(raw_token: str) -> bool:
    """
    Revoke a token by removing it from the store.

    Args:
        raw_token: Raw token string to revoke

    Returns:
        True if the token existed and was removed, False otherwise
    """
    token_hash = _hash_token(raw_token)
    return _get_token_store().remove_by_hash(token_hash)
