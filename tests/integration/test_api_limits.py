"""GET /api/limits tells an API client the limits the pages already render (#569)."""
from flask import url_for

from app import DROPZONE_MEMO_MAX_LENGTH
from tokens import TOKEN_LABEL_MAX_LENGTH, generate_api_token


def _limits_with_a_token(client):
    """GET /api/limits as a Bearer client. test_rate_limiting.py asks with a session."""
    token = generate_api_token('testuser')
    return client.get(
        url_for('api_limits'), headers={'Authorization': f'Bearer {token}'})


def test_api_limits_requires_auth(client):
    response = client.get(url_for('api_limits'))

    assert response.status_code == 401
    assert response.get_json()['code'] == 'login_required'


def test_api_limits_reflects_the_config(client, app, monkeypatch):
    monkeypatch.setitem(app.config, 'ALLOWED_EXTENSIONS', {'zzz', 'txt', 'pdf'})
    monkeypatch.setitem(app.config, 'MAX_CONTENT_LENGTH', 1234)

    response = _limits_with_a_token(client)

    assert response.status_code == 200
    assert response.get_json() == {
        'allowed_extensions': ['pdf', 'txt', 'zzz'],
        'max_request_bytes': 1234,
        'dropzone_memo_max_length': DROPZONE_MEMO_MAX_LENGTH,
        'token_label_max_length': TOKEN_LABEL_MAX_LENGTH,
    }
