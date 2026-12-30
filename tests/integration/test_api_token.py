"""Integration tests for API token authentication and the /api/token endpoint."""
import io
import os
import sys
from datetime import timedelta
import pytest
import regex
from app import SHARE_PROTOCOL_VERSION

from conftest import MAX_SQLITE_INTEGER, envelope
from tokens import (
    MAX_TOKEN_EXPIRY_DAYS, TOKEN_LABEL_INVISIBLE, TOKEN_LABEL_MAX_LENGTH, TOKEN_LABEL_REFUSED,
)


def _csrf_headers(client):
    with client.session_transaction() as session:
        csrf_token = session['csrf_token']
    return {
        'X-Requested-With': 'XMLHttpRequest',
        'X-CSRF-Token': csrf_token,
    }


@pytest.fixture
def admin_client(client):
    """A test client logged in as admin."""
    client.post('/login', data={'username': 'adminuser', 'password': 'adminpass', 'csrf_token': 'test-csrf-token'})
    # login rotates the session CSRF token — pin a known value for tests
    with client.session_transaction() as session:
        session['csrf_token'] = 'test-csrf-token'
    return client


@pytest.fixture
def user_client(client):
    """A test client logged in as a regular user."""
    client.post('/login', data={'username': 'testuser', 'password': 'password', 'csrf_token': 'test-csrf-token'})
    with client.session_transaction() as session:
        session['csrf_token'] = 'test-csrf-token'
    return client


@pytest.fixture
def clear_user_cache(monkeypatch):
    from auth import get_users
    get_users.cache_clear()
    yield
    monkeypatch.undo()
    get_users.cache_clear()


# ---------------------------------------------------------------------------
# Token creation
# ---------------------------------------------------------------------------

def test_create_token_unauthenticated(client):
    resp = client.post('/api/token', json={'username': 'testuser'})
    assert resp.status_code == 401


def test_revoke_form_without_a_session_goes_to_login(client):
    resp = client.post('/api/tokens/1/revoke')
    assert resp.status_code == 302
    assert resp.headers['Location'] == '/login'


def test_create_token_requires_csrf(user_client):
    """Session-authed token creation without a CSRF token → 403.

    A cross-site form could ride the victim's session cookie; without a
    token the request must not mint a credential for the attacker.
    """
    with user_client.session_transaction() as session:
        session.pop('csrf_token', None)
    resp = user_client.post('/api/token', json={'username': 'testuser'})
    assert resp.status_code == 403
    assert resp.get_json()['error'] == 'CSRF validation failed'


def test_create_token_for_self(user_client):
    """Regular users can generate a token for themselves."""
    resp = user_client.post('/api/token', headers=_csrf_headers(user_client), json={'username': 'testuser'})
    assert resp.status_code == 201
    data = resp.get_json()
    assert 'token' in data
    assert 'expires_at' in data
    assert len(data['token']) == 64


def test_create_token_for_self_no_username(user_client):
    """Omitting username defaults to the logged-in user."""
    resp = user_client.post('/api/token', headers=_csrf_headers(user_client), json={})
    assert resp.status_code == 201
    assert len(resp.get_json()['token']) == 64
    assert 'expires_at' in resp.get_json()


def test_create_token_for_other_user_forbidden(user_client):
    """Non-admin cannot generate a token for a different user."""
    resp = user_client.post('/api/token', headers=_csrf_headers(user_client), json={'username': 'adminuser'})
    assert resp.status_code == 403


def test_admin_can_create_token_for_any_user(admin_client):
    """Admins can generate a token for any existing user."""
    resp = admin_client.post('/api/token', headers=_csrf_headers(admin_client), json={'username': 'testuser'})
    assert resp.status_code == 201
    assert len(resp.get_json()['token']) == 64
    assert 'expires_at' in resp.get_json()


def test_create_token_unknown_user(admin_client):
    resp = admin_client.post('/api/token', headers=_csrf_headers(admin_client), json={'username': 'nobody'})
    assert resp.status_code == 404


@pytest.mark.parametrize('days', [0, -1, '0', '-1'])
def test_create_token_rejects_invalid_expiry(user_client, days):
    resp = user_client.post('/api/token', headers=_csrf_headers(user_client), json={'expires_in_days': days})
    assert resp.status_code == 400
    assert resp.get_json()['error'] == 'expires_in_days must be a positive integer'


def test_create_token_accepts_an_expiry_of_one_day(user_client, db_instance, clock):
    resp = user_client.post('/api/token', headers=_csrf_headers(user_client), json={'expires_in_days': 1})
    assert resp.status_code == 201
    assert resp.get_json()['expires_at'] == clock.iso(timedelta(days=1))


# The last two look like digits to str.isdigit(), and int() refuses both: it
# reads no superscript and no more than sys.get_int_max_str_digits() digits.
@pytest.mark.parametrize('expires_in_days', [
    1.5, '1.5', True, None, '', ' ', 'thirty', [], float('inf'), float('-inf'), float('nan'),
    '²', '9' * (sys.get_int_max_str_digits() + 1),
])
def test_create_token_rejects_non_integer_expiry_values(user_client, expires_in_days):
    resp = user_client.post('/api/token', headers=_csrf_headers(user_client), json={'expires_in_days': expires_in_days})
    assert resp.status_code == 400
    assert resp.get_json()['error'] == 'expires_in_days must be a positive integer'


@pytest.mark.parametrize('days', [MAX_TOKEN_EXPIRY_DAYS, float(MAX_TOKEN_EXPIRY_DAYS), f' {MAX_TOKEN_EXPIRY_DAYS} '])
def test_create_token_accepts_the_longest_lifetime(user_client, db_instance, clock, days):
    resp = user_client.post('/api/token', headers=_csrf_headers(user_client), json={'expires_in_days': days})
    assert resp.status_code == 201
    assert resp.get_json()['expires_at'] == clock.iso(timedelta(days=MAX_TOKEN_EXPIRY_DAYS))


# One day too long, and more days than a date can hold (#526).
@pytest.mark.parametrize('days', [
    MAX_TOKEN_EXPIRY_DAYS + 1, str(MAX_TOKEN_EXPIRY_DAYS + 1), timedelta.max.days + 1, 1e308])
def test_create_token_rejects_a_longer_lifetime(user_client, db_instance, days):
    resp = user_client.post('/api/token', headers=_csrf_headers(user_client), json={'expires_in_days': days})
    assert resp.status_code == 400
    assert resp.get_json() == {
        'error': f'expires_in_days can be at most {MAX_TOKEN_EXPIRY_DAYS}',
        'code': 'invalid_expiry_days'}
    assert _created_token_labels(user_client) == []


def _created_token_labels(client):
    return [token['label'] for token in client.get('/api/tokens').get_json()['tokens']]


def test_create_token_stores_its_label_trimmed(user_client, db_instance):
    resp = user_client.post('/api/token', headers=_csrf_headers(user_client), json={'label': '  backup job  '})
    assert resp.status_code == 201
    assert _created_token_labels(user_client) == ['backup job']


@pytest.mark.parametrize('body', [{}, {'label': None}, {'label': '   '}])
def test_create_token_without_a_label_stores_none(user_client, db_instance, body):
    resp = user_client.post('/api/token', headers=_csrf_headers(user_client), json=body)
    assert resp.status_code == 201
    assert _created_token_labels(user_client) == [None]


# Joiners alone, one of them among spaces, a Hangul filler, a blank Braille
# pattern, an emoji's variation selector and a tag character, up to the limit.
INVISIBLE_LABELS = [
    '\u200d', ' \u200b \xa0\u200b ', '\u3164', '\u2800', '\ufe0f', '\U000e0067',
    '\u200d' * TOKEN_LABEL_MAX_LENGTH,
]


@pytest.mark.parametrize('label', INVISIBLE_LABELS)
def test_create_token_with_an_invisible_label_stores_none(user_client, db_instance, label):
    resp = user_client.post('/api/token', headers=_csrf_headers(user_client), json={'label': label})
    assert resp.status_code == 201
    assert [token['label'] for token in db_instance.tokens.all()] == [None]
    assert _created_token_labels(user_client) == [None]


@pytest.mark.parametrize('label', INVISIBLE_LABELS)
def test_create_token_keeps_a_label_with_one_visible_character(user_client, db_instance, label):
    label = f'x{label.strip()}'[:TOKEN_LABEL_MAX_LENGTH]
    resp = user_client.post('/api/token', headers=_csrf_headers(user_client), json={'label': label})
    assert resp.status_code == 201
    assert _created_token_labels(user_client) == [label]


def test_the_invisible_characters_are_those_unicode_draws_as_nothing():
    drawn_as_nothing = regex.compile(r'[\p{White_Space}\p{Default_Ignorable_Code_Point}\u2800]')
    expected = [character for character in map(chr, range(sys.maxunicode + 1))
                if drawn_as_nothing.match(character) and not TOKEN_LABEL_REFUSED.match(character)]
    invisible = [character for character in map(chr, range(sys.maxunicode + 1))
                 if TOKEN_LABEL_INVISIBLE.fullmatch(character)]
    assert invisible == expected


def test_users_page_shows_a_dash_for_an_invisible_label_stored_before(app, admin_client, db_instance):
    with app.app_context():
        from tokens import generate_api_token
        generate_api_token('testuser', label='backup job')
        token_id = db_instance.tokens.all()[0]['doc_id']
        db_instance.tokens.update_fields(token_id, {'label': '\u3164'})

    page = admin_client.get('/users').get_data(as_text=True)
    assert '<td class="px-4 py-3 text-slate-300">—</td>' in page
    assert 'data-token-label=""' in page


def test_token_list_answers_null_for_an_invisible_label_stored_before(user_client, db_instance):
    resp = user_client.post('/api/token', headers=_csrf_headers(user_client), json={'label': 'backup job'})
    assert resp.status_code == 201
    token_id = db_instance.tokens.all()[0]['doc_id']
    db_instance.tokens.update_fields(token_id, {'label': '\u3164'})

    assert _created_token_labels(user_client) == [None]


# The limit counts characters, not bytes, so each of these has the most: in
# one byte each, two, four, and as letters with a combining accent of their own.
LONGEST_LABELS = [
    'x' * TOKEN_LABEL_MAX_LENGTH,
    'ż' * TOKEN_LABEL_MAX_LENGTH,
    '🔑' * TOKEN_LABEL_MAX_LENGTH,
    'z\u0307' * (TOKEN_LABEL_MAX_LENGTH // 2),
]


# The first and last of each refused range, and the breaks a label could hold.
REFUSED_CHARACTERS = [
    '\x00', '\t', '\n', '\r', '\x1f', '\x7f', '\x85', '\x9f',
    '\u2028', '\u2029', '\u202a', '\u202e', '\u2066', '\u2069',
]
# Their nearest neighbours outside, then what str.isprintable() would refuse:
# an emoji held together by joiners, a flag made of tag characters, a
# non-breaking and an ideographic space, a zero-width space, a right-to-left
# mark, a character of private use and one Unicode hasn't assigned.
ALLOWED_LABELS = [
    *(f'a{character}b' for character in (
        ' ', '~', '\xa0', '\u2027', '\u202f', '\u2065', '\u206a', '\ud7ff', '\ue000')),
    'laptop 👨\u200d💻', '🏴\U000e0067\U000e0062\U000e0065\U000e006e\U000e0067\U000e007f',
    'a\u3000b', 'zero\u200bwidth', 'גיבוי\u200f 1', 'a\U0010ffffb',
]


@pytest.mark.parametrize('label', ALLOWED_LABELS)
def test_create_token_keeps_a_label_as_typed(user_client, db_instance, label):
    resp = user_client.post('/api/token', headers=_csrf_headers(user_client), json={'label': label})
    assert resp.status_code == 201
    assert _created_token_labels(user_client) == [label]


@pytest.mark.parametrize('label', LONGEST_LABELS)
def test_create_token_accepts_a_label_of_the_maximum_length(user_client, db_instance, label):
    resp = user_client.post('/api/token', headers=_csrf_headers(user_client), json={'label': f' {label} '})
    assert resp.status_code == 201
    assert _created_token_labels(user_client) == [label]


@pytest.mark.parametrize('label, error', [
    *((label + label[-1], f'label must be at most {TOKEN_LABEL_MAX_LENGTH} characters')
      for label in [*LONGEST_LABELS, '\u200d' * TOKEN_LABEL_MAX_LENGTH]),
    ('\u202e', 'label must not contain control characters, '
     'line breaks or text-direction controls'),
    *((f'a{character}b', 'label must not contain control characters, '
       'line breaks or text-direction controls') for character in REFUSED_CHARACTERS),
    ('lone\ud800surrogate', 'label must be valid Unicode text'),
    ('lone\udfffsurrogate', 'label must be valid Unicode text'),
    (42, 'label must be a string'),
    (['backup'], 'label must be a string'),
])
def test_create_token_rejects_an_invalid_label(user_client, db_instance, label, error):
    resp = user_client.post('/api/token', headers=_csrf_headers(user_client), json={'label': label})
    assert resp.status_code == 400
    assert resp.get_json() == {'error': error, 'code': 'invalid_label'}
    assert _created_token_labels(user_client) == []


def test_users_page_shows_a_token_label_escaped(app, admin_client, db_instance):
    with app.app_context():
        from tokens import generate_api_token
        generate_api_token('testuser', label='<b>backup</b> job')

    page = admin_client.get('/users').get_data(as_text=True)
    assert '<span translate="no">&lt;b&gt;backup&lt;/b&gt; job</span>' in page
    assert 'data-token-label="&lt;b&gt;backup&lt;/b&gt; job"' in page
    assert '<b>backup</b>' not in page


def test_list_tokens_for_self(app, user_client, db_instance):
    with app.app_context():
        from tokens import generate_api_token
        generate_api_token('testuser')

    resp = user_client.get('/api/tokens')
    assert resp.status_code == 200
    tokens = resp.get_json()['tokens']
    assert len(tokens) == 1
    assert tokens[0]['username'] == 'testuser'
    assert tokens[0]['expires_at'] is not None


def test_user_cannot_list_other_users_tokens(app, user_client, db_instance):
    with app.app_context():
        from tokens import generate_api_token
        generate_api_token('adminuser')

    resp = user_client.get('/api/tokens?username=adminuser')
    assert resp.status_code == 403


def test_user_can_revoke_own_token(app, user_client, db_instance):
    with app.app_context():
        from app import get_backend
        from tokens import generate_api_token, validate_api_token

        token = generate_api_token('testuser')
        token_entry = get_backend().tokens.get_by(username='testuser')
        token_id = token_entry['doc_id']
        assert validate_api_token(token) == 'testuser'

    resp = user_client.post(
        f'/api/tokens/{token_id}/revoke',
        headers=_csrf_headers(user_client),
    )
    assert resp.status_code == 200
    assert resp.get_json()['status'] == 'revoked'

    with app.app_context():
        from tokens import validate_api_token
        assert validate_api_token(token) is None


def test_user_cannot_revoke_other_users_token(app, user_client, db_instance):
    with app.app_context():
        from app import get_backend
        from tokens import generate_api_token

        generate_api_token('adminuser')
        token_entry = get_backend().tokens.get_by(username='adminuser')
        token_id = token_entry['doc_id']

    resp = user_client.post(
        f'/api/tokens/{token_id}/revoke',
        headers=_csrf_headers(user_client),
    )
    assert resp.status_code == 403


def test_admin_can_revoke_other_users_token(app, admin_client, db_instance):
    with app.app_context():
        from app import get_backend
        from tokens import generate_api_token, validate_api_token

        token = generate_api_token('testuser')
        token_entry = get_backend().tokens.get_by(username='testuser')
        token_id = token_entry['doc_id']
        assert validate_api_token(token) == 'testuser'

    resp = admin_client.post(
        f'/api/tokens/{token_id}/revoke',
        headers=_csrf_headers(admin_client),
    )
    assert resp.status_code == 200
    assert resp.get_json()['status'] == 'revoked'

    with app.app_context():
        from tokens import list_api_tokens, validate_api_token
        assert validate_api_token(token) is None
        assert list_api_tokens('testuser') == []


def test_revoke_token_requires_csrf(app, user_client, db_instance):
    with app.app_context():
        from app import get_backend
        from tokens import generate_api_token

        generate_api_token('testuser')
        token_entry = get_backend().tokens.get_by(username='testuser')
        token_id = token_entry['doc_id']

    resp = user_client.post(
        f'/api/tokens/{token_id}/revoke',
        headers={'X-Requested-With': 'XMLHttpRequest'},
    )
    assert resp.status_code == 403
    assert resp.get_json()['error'] == 'CSRF validation failed'


# ---------------------------------------------------------------------------
# Upload with Bearer token
# ---------------------------------------------------------------------------

def _make_fake_upload():
    """Return a BytesIO with the shortest blob /upload stores."""
    return io.BytesIO(envelope(b''))


def test_upload_with_valid_token(app, client, db_instance, key_share):
    with app.app_context():
        from tokens import generate_api_token
        token = generate_api_token('testuser')

    file_id, _h = key_share()
    resp = client.post(
        '/upload',
        data={
            'file': (_make_fake_upload(), 'test.pdf'),
            'file_id': file_id,
            'key_verifier': 'cc' * 32,
            'receipt_hash': 'aa' * 32,
            'protocol': SHARE_PROTOCOL_VERSION,
            'csrf_token': 'test-csrf-token',
        },
        headers={
            'Authorization': f'Bearer {token}',
            'X-Requested-With': 'XMLHttpRequest',
        },
        content_type='multipart/form-data',
    )
    assert resp.status_code == 200
    body = resp.get_json()
    assert 'file_id' in body
    assert 'share_link' in body


def test_upload_with_invalid_token(client):
    import io
    resp = client.post(
        '/upload',
        data={'file': (io.BytesIO(envelope(b'\x00' * 44)), 'test.pdf')},
        headers={
            'Authorization': 'Bearer ' + '0' * 64,
            'X-Requested-With': 'XMLHttpRequest',
        },
        content_type='multipart/form-data',
    )
    assert resp.status_code == 401
    assert resp.get_json() == {'error': 'Invalid or expired token', 'code': 'invalid_token'}


def test_upload_with_removed_token_user_is_rejected(app, client, monkeypatch, clear_user_cache):
    with app.app_context():
        from tokens import generate_api_token
        token = generate_api_token('testuser')

    monkeypatch.delenv('FLASK_USER_1', raising=False)
    from auth import get_users
    get_users.cache_clear()

    resp = client.post(
        '/upload',
        data={'file': (_make_fake_upload(), 'test.pdf')},
        headers={
            'Authorization': 'Bearer ' + token,
            'X-Requested-With': 'XMLHttpRequest',
        },
        content_type='multipart/form-data',
    )

    assert resp.status_code == 401
    assert resp.get_json() == {'error': 'Invalid or expired token', 'code': 'invalid_token'}


def test_upload_with_session_still_works(user_client, db_instance, key_share):
    """Existing web-UI session auth must remain functional."""
    import io, os
    file_id, _h = key_share()
    resp = user_client.post(
        '/upload',
        data={
            'file': (io.BytesIO(envelope(os.urandom(44))), 'test.pdf'),
            'file_id': file_id,
            'key_verifier': 'cc' * 32,
            'receipt_hash': 'aa' * 32,
            'protocol': SHARE_PROTOCOL_VERSION,
            'csrf_token': 'test-csrf-token',
        },
        headers={'X-Requested-With': 'XMLHttpRequest',
                      'X-CSRF-Token': 'test-csrf-token'},
        content_type='multipart/form-data',
    )
    assert resp.status_code == 200
    assert 'file_id' in resp.get_json()


def test_upload_with_removed_session_user_is_refused(user_client, monkeypatch, clear_user_cache):
    monkeypatch.delenv('FLASK_USER_1', raising=False)
    from auth import get_users
    get_users.cache_clear()

    resp = user_client.post(
        '/upload',
        data={'file': (_make_fake_upload(), 'test.pdf')},
        content_type='multipart/form-data',
    )

    assert resp.status_code == 401
    assert resp.get_json()['code'] == 'login_required'
    with user_client.session_transaction() as sess:
        assert 'username' not in sess
        assert 'is_admin' not in sess


def test_upload_token_sets_uploaded_by(app, client, db_instance, key_share):
    """Files uploaded via token should be attributed to the token's owner."""
    with app.app_context():
        from tokens import generate_api_token
        token = generate_api_token('testuser')

    import io, os
    file_id, _h = key_share()
    resp = client.post(
        '/upload',
        data={
            'file': (io.BytesIO(envelope(os.urandom(44))), 'myfile.txt'),
            'file_id': file_id,
            'key_verifier': 'cc' * 32,
            'receipt_hash': 'aa' * 32,
            'protocol': SHARE_PROTOCOL_VERSION,
            'csrf_token': 'test-csrf-token',
        },
        headers={
            'Authorization': f'Bearer {token}',
            'X-Requested-With': 'XMLHttpRequest',
        },
        content_type='multipart/form-data',
    )
    assert resp.status_code == 200
    file_id = resp.get_json()['file_id']
    with app.app_context():
        from models import FileRepository
        repo = FileRepository()
        entry = repo.get_by_id(file_id)
    assert entry['uploaded_by'] == 'testuser'


@pytest.mark.parametrize('token_id', [0, MAX_SQLITE_INTEGER, MAX_SQLITE_INTEGER + 1])
def test_revoking_an_id_no_token_has_is_a_404(user_client, db_instance, token_id):
    """Past SQLite's largest INTEGER no row can have the id (#549)."""
    resp = user_client.post(f'/api/tokens/{token_id}/revoke', headers=_csrf_headers(user_client))
    assert resp.status_code == 404


@pytest.mark.parametrize('token_id', [MAX_SQLITE_INTEGER, MAX_SQLITE_INTEGER + 1])
def test_revoking_an_id_no_token_has_from_the_page_flashes_not_found(user_client, db_instance, token_id):
    with user_client.session_transaction() as session:
        csrf_token = session['csrf_token']
    resp = user_client.post(f'/api/tokens/{token_id}/revoke', data={'csrf_token': csrf_token})
    assert resp.status_code == 302
    with user_client.session_transaction() as session:
        assert session['_flashes'][-1] == ('message', 'API token not found')
