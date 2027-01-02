import io
import re

import limits
import pytest
from flask import url_for
from flask_limiter.util import get_qualified_name

from app import SHARE_PROTOCOL_VERSION, limiter
from config import ProductionConfig
from conftest import envelope


def login_user(client, username, password):
    response = client.post(url_for('login'), data={'username': username, 'password': password, 'csrf_token': 'test-csrf-token'}, follow_redirects=True)
    with client.session_transaction() as session:
        session['csrf_token'] = 'test-csrf-token'
    return response


@pytest.fixture
def restore_rate_limits(app):
    keys = (
        'LOGIN_RATE_LIMIT',
        'API_TOKEN_RATE_LIMIT',
        'UPLOAD_RATE_LIMIT',
        'PUBLIC_FILE_RATE_LIMIT',
        'REPORT_DECRYPTION_RATE_LIMIT',
    )
    original = {key: app.config[key] for key in keys}
    yield
    app.config.update(original)


def test_login_rate_limit_blocks_repeated_attempts(client, app, restore_rate_limits):
    app.config['LOGIN_RATE_LIMIT'] = '1 per minute'

    first = client.post(url_for('login'), data={'username': 'testuser', 'password': 'wrongpassword', 'csrf_token': 'test-csrf-token'})
    assert first.status_code == 200
    assert b'Invalid username or password' in first.data

    second = client.post(url_for('login'), data={'username': 'testuser', 'password': 'wrongpassword', 'csrf_token': 'test-csrf-token'})
    assert second.status_code == 429
    assert b'Too many requests. Please try again later.' in second.data


def test_login_rate_limit_shows_in_the_form_not_as_a_toast(client, app, restore_rate_limits):
    app.config['LOGIN_RATE_LIMIT'] = '1 per minute'
    attempt = {'username': 'testuser', 'password': 'wrongpassword', 'csrf_token': 'test-csrf-token'}

    client.post(url_for('login'), data=attempt)
    page = client.post(url_for('login'), data=attempt).get_data(as_text=True)

    form = re.search(r'<form method="POST".*?</form>', page, re.S).group(0)
    assert 'Too many requests. Please try again later.' in form
    assert form.count('aria-describedby="login-error"') == 2
    # Nobody checked the username or password, so neither is marked wrong.
    assert 'aria-invalid' not in form
    assert 'data-toast' not in page


def test_login_rate_limit_error_follows_the_language(client, app, restore_rate_limits):
    app.config['LOGIN_RATE_LIMIT'] = '1 per minute'
    polish = {'Accept-Language': 'pl'}
    attempt = {'username': 'testuser', 'password': 'wrongpassword', 'csrf_token': 'test-csrf-token'}

    client.post(url_for('login'), data=attempt, headers=polish)
    second = client.post(url_for('login'), data=attempt, headers=polish)

    assert second.status_code == 429
    assert 'Zbyt wiele żądań. Spróbuj ponownie później.' in second.get_data(as_text=True)


def test_api_rate_limit_stays_english_for_a_polish_client(client, app, restore_rate_limits):
    app.config['API_TOKEN_RATE_LIMIT'] = '1 per minute'
    login_user(client, 'testuser', 'password')
    request = {'json': {'csrf_token': 'test-csrf-token'}, 'headers': {'Accept-Language': 'pl'}}

    client.post(url_for('create_api_token'), **request)
    second = client.post(url_for('create_api_token'), **request)

    assert second.status_code == 429
    assert second.get_json()['error'] == 'Too many requests. Please try again later.'


def test_login_rate_limit_ignores_x_forwarded_for_spoofing(client, app, restore_rate_limits):
    app.config['LOGIN_RATE_LIMIT'] = '1 per minute'
    environ_overrides = {'REMOTE_ADDR': '203.0.113.5'}

    first = client.post(
        url_for('login'),
        data={'username': 'testuser', 'password': 'wrongpassword', 'csrf_token': 'test-csrf-token'},
        headers={'X-Forwarded-For': '198.51.100.10'},
        environ_overrides=environ_overrides,
    )
    assert first.status_code == 200
    assert b'Invalid username or password' in first.data

    second = client.post(
        url_for('login'),
        data={'username': 'testuser', 'password': 'wrongpassword', 'csrf_token': 'test-csrf-token'},
        headers={'X-Forwarded-For': '198.51.100.11'},
        environ_overrides=environ_overrides,
    )
    assert second.status_code == 429
    assert b'Too many requests. Please try again later.' in second.data


def test_api_token_rate_limit_returns_json(client, app, restore_rate_limits):
    app.config['API_TOKEN_RATE_LIMIT'] = '1 per minute'
    login_user(client, 'testuser', 'password')

    first = client.post(
        url_for('create_api_token'), json={'csrf_token': 'test-csrf-token'})
    assert first.status_code == 201
    assert 'token' in first.get_json()

    second = client.post(
        url_for('create_api_token'), json={'csrf_token': 'test-csrf-token'})
    assert second.status_code == 429
    assert second.get_json()['error'] == 'Too many requests. Please try again later.'


def test_upload_rate_limit_returns_json(client, app, files_store, key_share, restore_rate_limits):
    app.config['UPLOAD_RATE_LIMIT'] = '1 per minute'
    login_user(client, 'testuser', 'password')

    def _post_key_release_upload(name):
        file_id, _h = key_share()
        return client.post(
            url_for('upload_file'),
            data={
                'file': (io.BytesIO(envelope(b'x')), name),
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

    first = _post_key_release_upload('first.txt')
    assert first.status_code == 200

    second = _post_key_release_upload('second.txt')
    assert second.status_code == 429
    assert second.get_json()['error'] == 'Too many requests. Please try again later.'


def test_public_file_rate_limit_is_shared_across_view_and_download(client, app, files_store, key_share, restore_rate_limits, csrf_form_data):
    app.config['PUBLIC_FILE_RATE_LIMIT'] = '2 per minute'
    login_user(client, 'testuser', 'password')

    file_id, _h = key_share()
    upload = client.post(
        url_for('upload_file'),
        data={
            'file': (io.BytesIO(envelope(b'downloadable content')), 'shared.txt'),
            'file_id': file_id,
            'key_verifier': 'cc' * 32,
            'receipt_hash': 'aa' * 32,
            'protocol': SHARE_PROTOCOL_VERSION,
            'csrf_token': 'test-csrf-token',
        },
        content_type='multipart/form-data',
    )
    assert upload.status_code == 200

    file_info = files_store.get_by_id(file_id)
    assert file_info is not None

    first = client.get(url_for('view_file', file_id=file_info['id']))
    assert first.status_code == 200

    confirm = client.post(url_for('confirm_view_file', file_id=file_info['id']), data=csrf_form_data())
    assert confirm.status_code == 200

    second = client.get(url_for('download_file', file_id=file_info['id']))
    assert second.status_code == 429
    assert b'Too many requests. Please try again later.' in second.data


@pytest.mark.parametrize('setting, endpoint, arg, answer', [
    ('KEY_RELEASE_RATE_LIMIT', 'release_key', 'file_id', 400),
    ('REPORT_DECRYPTION_RATE_LIMIT', 'report_decryption', 'file_id', 400),
    ('DROPZONE_SUBMIT_RATE_LIMIT', 'submit_dropzone', 'dropzone_id', 400),
    ('DROPZONE_RELEASE_RATE_LIMIT', 'release_dropzone', 'dropzone_id', 400),
    ('REPORT_DECRYPTION_RATE_LIMIT', 'report_dropzone_decryption', 'dropzone_id', 400),
])
def test_per_id_rate_limit_refuses_the_first_request_over_it(client, app, monkeypatch, setting, endpoint, arg, answer):
    """The limit's last request gets the route's own answer, the next a 429,
    and another id still has its own count."""
    login_user(client, 'testuser', 'password')
    monkeypatch.setitem(app.config, setting, '2 per minute')

    def post(target):
        return client.post(url_for(endpoint, **{arg: target}), json={},
                           headers={'X-CSRF-Token': 'test-csrf-token'}).status_code

    assert [post('one'), post('one'), post('one')] == [answer, answer, 429]
    assert post('other') == answer


def test_api_limits_does_not_spend_the_upload_rate_limit(client, app, monkeypatch):
    """The preflight mints no share, so a limits lookup is not a third hit
    on every two-hit upload (#569)."""
    login_user(client, 'testuser', 'password')
    monkeypatch.setitem(app.config, 'UPLOAD_RATE_LIMIT', '1 per minute')

    assert client.get(url_for('api_limits')).status_code == 200
    assert client.get(url_for('api_limits')).status_code == 200
    begin = client.post(
        url_for('upload_begin'), data={'protocol': SHARE_PROTOCOL_VERSION},
        headers={'X-CSRF-Token': 'test-csrf-token'})

    assert begin.status_code == 200


@pytest.mark.parametrize('endpoint, answer', [('upload_begin', 200), ('create_dropzone', 400)])
def test_upload_rate_limit_covers_every_route_that_starts_one(client, app, monkeypatch, endpoint, answer):
    login_user(client, 'testuser', 'password')
    monkeypatch.setitem(app.config, 'UPLOAD_RATE_LIMIT', '2 per minute')

    def post():
        if endpoint == 'upload_begin':
            return client.post(url_for(endpoint), data={'protocol': SHARE_PROTOCOL_VERSION},
                               headers={'X-CSRF-Token': 'test-csrf-token'}).status_code
        return client.post(url_for(endpoint), json={},
                           headers={'X-CSRF-Token': 'test-csrf-token'}).status_code

    assert [post(), post(), post()] == [answer, answer, 429]


def test_report_decryption_rate_limit_is_per_file_id(client, app, restore_rate_limits):
    """The endpoint is unauthenticated (the receipt is the credential),
    so it gets the same per-file_id rate limiting as /release."""
    app.config['REPORT_DECRYPTION_RATE_LIMIT'] = '1 per minute'

    report = {'success': True, 'receipt': 'ab' * 32}
    url = url_for('report_decryption', file_id='missing-id')
    first = client.post(url, json=report)
    assert first.status_code == 404

    second = client.post(url, json=report)
    assert second.status_code == 429
    assert b'Too many requests. Please try again later.' in second.data

    # A different file_id gets its own bucket.
    other = client.post(
        url_for('report_decryption', file_id='other-id'),
        json=report)
    assert other.status_code == 404


# Every rate-limited route with the setting that limits it.
LIMITED_ROUTES = [
    ('post', 'login', {}, 'LOGIN_RATE_LIMIT'),
    ('post', 'auth_session', {}, 'LOGIN_RATE_LIMIT'),
    ('post', 'create_api_token', {}, 'API_TOKEN_RATE_LIMIT'),
    ('post', 'upload_begin', {}, 'UPLOAD_RATE_LIMIT'),
    ('post', 'upload_file', {}, 'UPLOAD_RATE_LIMIT'),
    ('post', 'create_dropzone', {}, 'UPLOAD_RATE_LIMIT'),
    ('get', 'view_file', {'file_id': 'drop-1'}, 'PUBLIC_FILE_RATE_LIMIT'),
    ('post', 'confirm_view_file', {'file_id': 'drop-1'}, 'PUBLIC_FILE_RATE_LIMIT'),
    ('get', 'download_file', {'file_id': 'drop-1'}, 'PUBLIC_FILE_RATE_LIMIT'),
    ('get', 'respond_dropzone', {'dropzone_id': 'zone-1'}, 'PUBLIC_FILE_RATE_LIMIT'),
    ('post', 'release_key', {'file_id': 'drop-1'}, 'KEY_RELEASE_RATE_LIMIT'),
    ('post', 'report_decryption', {'file_id': 'drop-1'}, 'REPORT_DECRYPTION_RATE_LIMIT'),
    ('post', 'report_dropzone_decryption', {'dropzone_id': 'zone-1'}, 'REPORT_DECRYPTION_RATE_LIMIT'),
    ('post', 'submit_dropzone', {'dropzone_id': 'zone-1'}, 'DROPZONE_SUBMIT_RATE_LIMIT'),
    ('post', 'release_dropzone', {'dropzone_id': 'zone-1'}, 'DROPZONE_RELEASE_RATE_LIMIT'),
]


@pytest.mark.parametrize('method, endpoint, args, setting', LIMITED_ROUTES)
def test_a_route_answers_up_to_its_default_limit_and_refuses_the_next(
        client, app, monkeypatch, method, endpoint, args, setting):
    default = getattr(ProductionConfig, setting)
    monkeypatch.setitem(app.config, setting, default)
    url = url_for(endpoint, **args)

    statuses = [getattr(client, method)(url).status_code
                for _ in range(limits.parse(default).amount + 1)]

    assert 429 not in statuses[:-1]
    assert statuses[-1] == 429


def test_every_rate_limited_route_is_tested_at_its_limit(app):
    """A new limited route gets a row in LIMITED_ROUTES."""
    limited = {endpoint for endpoint, view in app.view_functions.items()
               if limiter.limit_manager.decorated_limits(get_qualified_name(view))}

    assert limited == {endpoint for _method, endpoint, _args, _setting in LIMITED_ROUTES}


def test_the_count_starts_again_once_the_window_is_over(client, app, monkeypatch):
    """The limiter keeps the time; this pins that the setting's window is the
    one it gets, and that a refusal isn't for good."""
    import time
    monkeypatch.setitem(app.config, 'PUBLIC_FILE_RATE_LIMIT', '1 per minute')
    now = [1_750_000_000.0]
    monkeypatch.setattr(time, 'time', lambda: now[0])
    window = limits.parse('1 per minute').get_expiry()
    url = url_for('view_file', file_id='drop-1')

    assert client.get(url).status_code == 404
    now[0] += window - 1
    assert client.get(url).status_code == 429
    now[0] += 1
    assert client.get(url).status_code == 404


def test_signing_in_and_the_token_bridge_count_apart(client, app, monkeypatch):
    """Both take LOGIN_RATE_LIMIT, each with its own count."""
    monkeypatch.setitem(app.config, 'LOGIN_RATE_LIMIT', '1 per minute')

    assert client.post(url_for('login')).status_code != 429
    assert client.post(url_for('login')).status_code == 429
    assert client.post(url_for('auth_session')).status_code != 429
