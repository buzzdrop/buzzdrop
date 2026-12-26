"""GET /api/limits tells an API client the limits the pages already render (#569)."""
from flask import url_for

from app import DROPZONE_MEMO_MAX_LENGTH
from tokens import TOKEN_LABEL_MAX_LENGTH


def login_user(client):
    with client.session_transaction() as session:
        session['csrf_token'] = 'test-csrf-token'
    client.post('/login', data={
        'username': 'testuser', 'password': 'password', 'csrf_token': 'test-csrf-token',
    })


def test_api_limits_requires_auth(client):
    response = client.get(url_for('api_limits'))

    assert response.status_code == 401
    assert response.get_json()['code'] == 'login_required'


def test_api_limits_reflects_the_config(client, app, monkeypatch):
    login_user(client)
    monkeypatch.setitem(app.config, 'ALLOWED_EXTENSIONS', {'zzz', 'txt', 'pdf'})
    monkeypatch.setitem(app.config, 'MAX_CONTENT_LENGTH', 1234)

    response = client.get(url_for('api_limits'))

    assert response.status_code == 200
    assert response.get_json() == {
        'allowed_extensions': ['pdf', 'txt', 'zzz'],
        'max_request_bytes': 1234,
        'dropzone_memo_max_length': DROPZONE_MEMO_MAX_LENGTH,
        'token_label_max_length': TOKEN_LABEL_MAX_LENGTH,
    }


def test_api_limits_accepts_a_bearer_token(client, app):
    from tokens import generate_api_token
    token = generate_api_token('testuser')

    response = client.get(
        url_for('api_limits'), headers={'Authorization': f'Bearer {token}'})

    assert response.status_code == 200
    assert response.get_json()['max_request_bytes'] == app.config['MAX_CONTENT_LENGTH']
