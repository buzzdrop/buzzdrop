"""The stable ``code`` on JSON error responses the web UI may show (#285).

The browser maps ``code`` to its own message and never displays ``error``,
which stays English for the CLI and other API clients.
"""
import io

import pytest
from flask import url_for

import app as app_module
from auth import get_users
from conftest import (
    CSRF_TOKEN, MOMENTS_IN_RANGE, MOMENTS_OUT_OF_RANGE, OVER_FLASKS_FIELD_LIMIT,
    multipart_request,
)
from tests.integration.test_dropzones import _create_payload
from tokens import TOKEN_LABEL_MAX_LENGTH


def login(client, username='testuser', password='password'):
    client.post(url_for('login'), data={'username': username, 'password': password, 'csrf_token': 'test-csrf-token'})
    with client.session_transaction() as session:
        session['csrf_token'] = CSRF_TOKEN
        session.pop('_flashes', None)


def assert_refused(response, status, code, error):
    assert response.status_code == status
    assert response.get_json() == {'error': error, 'code': code}


@pytest.fixture
def restore_config(app):
    original = dict(app.config)
    yield
    app.config.clear()
    app.config.update(original)


# --- /upload (the index page's XHR) ----------------------------------------

def test_upload_without_csrf(client, key_release_upload):
    login(client)
    _id, _h, _r, response = key_release_upload(data={'csrf_token': ''})
    assert_refused(response, 403, 'csrf_failed', 'CSRF validation failed')


def test_upload_with_invalid_key_material(client, key_release_upload):
    login(client)
    _id, _h, _r, response = key_release_upload(verifier='not-hex')
    assert_refused(response, 400, 'invalid_upload', 'Invalid key-release upload')


# A note is base64 of its envelope. Text that isn't is refused before the
# share is bound, so the upload can be retried (#549).
@pytest.mark.parametrize('note_text', ['A', 'żż', '!!', 'QUJD!', 'QUJD\n'])
def test_upload_with_a_note_that_is_not_base64(client, files_store, key_release_upload, note_text):
    login(client)
    file_id, _h, _r, response = key_release_upload(data={'note_text': note_text, 'type': 'text'})
    assert_refused(response, 400, 'invalid_upload', 'Note is not valid base64')
    assert files_store.get_key_share(file_id)['v'] is None
    assert files_store.get_by_id(file_id) is None


@pytest.mark.parametrize('note_text', ['QUJD', 'QUI=', 'QQ=='])
def test_upload_with_a_note_that_is_base64(client, files_store, key_release_upload, note_text):
    login(client)
    file_id, _h, _r, response = key_release_upload(data={'note_text': note_text, 'type': 'text'})
    assert response.status_code == 200
    assert files_store.get_by_id(file_id)['type'] == 'text'


def post_upload(client, file_id, xhr=True):
    """Finish ``file_id`` as the page's XHR does, or as a plain form post."""
    return client.post(
        '/upload', content_type='multipart/form-data',
        headers={'X-Requested-With': 'XMLHttpRequest'} if xhr else {},
        data={'file': (io.BytesIO(b'x'), 'a.txt'), 'file_id': file_id,
              'key_verifier': 'cc' * 32, 'receipt_hash': 'dd' * 32,
              'csrf_token': CSRF_TOKEN})


def test_upload_to_a_finished_share(client, key_release_upload):
    login(client)
    file_id, _h, _r, first = key_release_upload()
    assert first.status_code == 200
    assert_refused(post_upload(client, file_id), 409, 'share_unavailable',
                   'Unknown or already finalized key-release upload')


@pytest.mark.parametrize('file_id', ['../escaped', '/tmp/escaped', '<script>alert(1)</script>'])
def test_upload_with_an_id_the_server_never_minted(client, monkeypatch, file_id):
    """Such an ID names no share, so it reaches neither storage nor the answer."""
    def no_save(*_args):
        pytest.fail('an unminted file_id reached storage')
    monkeypatch.setattr(app_module.storage, 'save', no_save)
    login(client)
    assert_refused(post_upload(client, file_id), 409, 'share_unavailable',
                   'Unknown or already finalized key-release upload')


def test_upload_stores_and_answers_with_the_minted_id(client, key_share, monkeypatch):
    """The blob's name and the answer come from the share row, not the request."""
    login(client)
    minted_id, _h = key_share(created_by='testuser')
    find = app_module.file_repo.get_key_share
    monkeypatch.setattr(app_module.file_repo, 'get_key_share',
                        lambda _requested: find(minted_id))
    saved = []
    save = app_module.storage.save
    monkeypatch.setattr(app_module.storage, 'save',
                        lambda file_id, data: saved.append(file_id) or save(file_id, data))

    response = post_upload(client, 'the-requests-copy')

    assert response.status_code == 200
    assert response.get_json()['file_id'] == minted_id
    assert saved == [minted_id]


def test_upload_to_another_accounts_share(client, key_share):
    login(client)
    other_id, _h = key_share(created_by='adminuser')
    assert_refused(post_upload(client, other_id), 403, 'share_not_owned',
                   'Key-release share belongs to another user')


def test_upload_with_a_zoneless_expiry(client, key_release_upload):
    login(client)
    _id, _h, _r, response = key_release_upload(data={'expiry': '2099-01-01T00:00'})
    assert_refused(response, 400, 'invalid_expiry',
                   'Expiry must be an ISO 8601 time with a time zone, e.g. 2026-12-31T23:59+01:00')


@pytest.mark.parametrize('expiry', MOMENTS_OUT_OF_RANGE)
def test_upload_with_an_expiry_out_of_range(client, key_release_upload, expiry):
    login(client)
    _id, _h, _r, response = key_release_upload(data={'expiry': expiry})
    assert_refused(response, 400, 'invalid_expiry',
                   'Expiry must fall in years 1 to 9999 in UTC')


@pytest.mark.parametrize('expiry', MOMENTS_IN_RANGE)
def test_upload_with_the_first_and_last_expiry_in_range(client, key_release_upload, expiry):
    login(client)
    _id, _h, _r, response = key_release_upload(data={'expiry': expiry})
    assert response.status_code == 200


def test_upload_of_a_disallowed_type(client, key_release_upload):
    login(client)
    _id, _h, _r, response = key_release_upload(filename='test.exe')
    assert_refused(response, 400, 'type_not_allowed', 'File type not allowed')
    assert flashed(client) == []


def test_upload_that_fails_to_store(client, key_release_upload, monkeypatch):
    login(client)

    def broken_save(*_args, **_kwargs):
        raise OSError('disk full')
    monkeypatch.setattr(app_module.storage, 'save', broken_save)
    _id, _h, _r, response = key_release_upload()
    assert_refused(response, 500, 'upload_failed', 'Upload failed')


def upload_body(file_id):
    return multipart_request({
        'file': (io.BytesIO(b'x'), 'a.txt'), 'file_id': file_id,
        'key_verifier': 'cc' * 32, 'receipt_hash': 'dd' * 32,
        'csrf_token': CSRF_TOKEN})


def test_upload_as_large_as_the_limit(client, app, key_share, restore_config):
    """The limit is on the whole request body, not the file alone."""
    login(client)
    body = upload_body(key_share()[0])
    app.config['MAX_CONTENT_LENGTH'] = len(body['data'])
    response = client.post('/upload', **body, headers={'X-Requested-With': 'XMLHttpRequest'})
    assert response.status_code == 200


def test_upload_too_large(client, app, key_share, restore_config):
    login(client)
    body = upload_body(key_share()[0])
    app.config['MAX_CONTENT_LENGTH'] = len(body['data']) - 1
    response = client.post('/upload', **body, headers={'X-Requested-With': 'XMLHttpRequest'})
    assert_refused(response, 413, 'file_too_large', 'File too large')


def note_upload_body(file_id):
    """A long note, in multipart form as the browser sends it."""
    return multipart_request({
        'note_text': 'A' * OVER_FLASKS_FIELD_LIMIT, 'type': 'text', 'file_id': file_id,
        'key_verifier': 'cc' * 32, 'receipt_hash': 'dd' * 32,
        'csrf_token': CSRF_TOKEN})


def test_upload_of_a_note_as_large_as_the_limit(client, app, key_share, restore_config):
    login(client)
    body = note_upload_body(key_share()[0])
    app.config['MAX_CONTENT_LENGTH'] = len(body['data'])
    response = client.post('/upload', **body, headers={'X-Requested-With': 'XMLHttpRequest'})
    assert response.status_code == 200


def test_upload_of_a_note_too_large(client, app, key_share, restore_config):
    login(client)
    body = note_upload_body(key_share()[0])
    app.config['MAX_CONTENT_LENGTH'] = len(body['data']) - 1
    response = client.post('/upload', **body, headers={'X-Requested-With': 'XMLHttpRequest'})
    assert_refused(response, 413, 'file_too_large', 'File too large')


def test_upload_too_large_from_an_api_client(app, client, restore_config):
    with app.app_context():
        from tokens import generate_api_token
        token = generate_api_token('testuser')
    body = multipart_request({'file': (io.BytesIO(b'x'), 'big.bin')})
    app.config['MAX_CONTENT_LENGTH'] = len(body['data']) - 1
    response = client.post('/upload', **body, headers={'Authorization': f'Bearer {token}'})
    assert_refused(response, 413, 'file_too_large', 'File too large')


# The `error` names no kind of notification: the same refusals answer an
# open notification on /upload and a submission notification on
# /api/dropzones (#575).
REFUSED_NOTIFICATIONS = [
    (None, 'testuser:password:false', 'notifications_unconfigured',
     'Notifications are not configured on this server'),
    ('smtp.example.com', 'testuser:password:false', 'account_email_missing',
     'Configure an account email before enabling notifications'),
    ('smtp.example.com', 'testuser:password:false:@example.com', 'account_email_invalid',
     'Your configured account email is invalid'),
]
NOTIFICATION_EMAIL_MISMATCH = 'Notifications can only be sent to your configured account email'


def sign_in_for_notifications(client, app, monkeypatch, account, smtp_host='smtp.example.com'):
    """Log in as testuser, defined by `account` (FLASK_USER_1, which may
    carry an email), on a server whose SMTP is `smtp_host` (None: no SMTP).
    Needs the restore_config fixture."""
    monkeypatch.setenv('FLASK_USER_1', account)
    get_users.cache_clear()
    login(client)
    app.config.update({'SMTP_HOST': smtp_host, 'SMTP_FROM_EMAIL': 'buzzdrop@example.com'})


@pytest.mark.parametrize('smtp_host, account, code, error', REFUSED_NOTIFICATIONS)
def test_upload_with_a_refused_open_notification(
        client, app, key_release_upload, monkeypatch, restore_config,
        smtp_host, account, code, error):
    sign_in_for_notifications(client, app, monkeypatch, account, smtp_host)
    _id, _h, _r, response = key_release_upload(data={'notify_on_open': 'true'})
    assert_refused(response, 400, code, error)


def test_upload_notifying_another_address(client, app, key_release_upload, monkeypatch, restore_config):
    sign_in_for_notifications(client, app, monkeypatch, 'testuser:password:false:testuser@example.com')
    _id, _h, _r, response = key_release_upload(
        data={'notify_on_open': 'true', 'notification_email': 'other@example.com'})
    assert_refused(response, 400, 'notification_email_mismatch', NOTIFICATION_EMAIL_MISMATCH)


def test_upload_rate_limited(client, app, key_release_upload, restore_config):
    login(client)
    app.config['UPLOAD_RATE_LIMIT'] = '1 per minute'
    key_release_upload()
    _id, _h, _r, response = key_release_upload()
    assert_refused(response, 429, 'rate_limited', 'Too many requests. Please try again later.')


# --- /upload's flashes (a form post without the XHR header, #305) ----------
#
# The flash is worded from the code, in the glossary's words; the JSON
# `error` above keeps its English for API clients.

def flashed(client):
    with client.session_transaction() as session:
        return [message for _category, message in session.get('_flashes', [])]


def assert_flashed(client, response, message):
    assert response.status_code == 302
    assert flashed(client) == [message]
    assert 'upload' not in message.lower()


def test_flash_for_invalid_key_material(client, key_release_upload):
    login(client)
    _id, _h, _r, response = key_release_upload(verifier='not-hex', xhr=False)
    assert_flashed(client, response, 'The server would not accept the drop. Please try again.')


def test_flash_for_a_finished_share(client, key_release_upload):
    login(client)
    file_id, _h, _r, _first = key_release_upload()
    assert_flashed(client, post_upload(client, file_id, xhr=False),
                   'The server would not accept the drop. Please try again.')


def test_flash_for_another_accounts_share(client, key_share):
    login(client)
    other_id, _h = key_share(created_by='adminuser')
    assert_flashed(client, post_upload(client, other_id, xhr=False),
                   'The server would not accept the drop. Please try again.')


def test_flash_for_a_zoneless_expiry(client, key_release_upload):
    login(client)
    _id, _h, _r, response = key_release_upload(data={'expiry': '2099-01-01T00:00'}, xhr=False)
    assert_flashed(client, response, 'Choose a valid expiry time.')


def test_flash_for_a_disallowed_type(client, key_release_upload):
    login(client)
    _id, _h, _r, response = key_release_upload(filename='test.exe', xhr=False)
    assert_flashed(client, response, 'That file type is not allowed.')


@pytest.fixture
def broken_storage(monkeypatch):
    def broken_save(*_args, **_kwargs):
        raise OSError('disk full')
    monkeypatch.setattr(app_module.storage, 'save', broken_save)


@pytest.mark.parametrize('content', [None, 'note'])
def test_flash_for_a_drop_that_fails_to_store(client, key_release_upload, broken_storage, content):
    login(client)
    data = {'type': 'text', 'note_text': 'QkQ='} if content == 'note' else None
    _id, _h, _r, response = key_release_upload(data=data, xhr=False)
    assert_flashed(client, response, 'Could not send the drop. Please try again.')


@pytest.mark.parametrize('smtp_host, account, data, message', [
    (None, 'testuser:password:false', {},
     'Open notifications are not configured on this server.'),
    ('smtp.example.com', 'testuser:password:false', {},
     'Configure an account email before enabling open notifications.'),
    ('smtp.example.com', 'testuser:password:false:@example.com', {},
     'Your configured account email is invalid.'),
    ('smtp.example.com', 'testuser:password:false:testuser@example.com',
     {'notification_email': 'other@example.com'},
     'Open notifications can only be sent to your configured account email.'),
])
def test_flash_for_a_refused_open_notification(
        client, app, key_release_upload, monkeypatch, restore_config,
        smtp_host, account, data, message):
    sign_in_for_notifications(client, app, monkeypatch, account, smtp_host)
    _id, _h, _r, response = key_release_upload(data={'notify_on_open': 'true', **data}, xhr=False)
    assert_flashed(client, response, message)


def test_flash_for_an_unmapped_code(client, key_release_upload, broken_storage, monkeypatch):
    login(client)
    flashes = {k: v for k, v in app_module.UPLOAD_REFUSAL_FLASHES.items() if k != 'upload_failed'}
    monkeypatch.setattr(app_module, 'UPLOAD_REFUSAL_FLASHES', flashes)
    _id, _h, _r, response = key_release_upload(xhr=False)
    assert_flashed(client, response, 'The server would not accept the drop. Please try again.')


def test_flash_in_polish(client, key_release_upload, broken_storage):
    login(client)
    client.set_cookie('lang', 'pl')
    _id, _h, _r, response = key_release_upload(xhr=False)
    assert response.status_code == 302
    assert flashed(client) == ['Nie udało się wysłać przesyłki. Spróbuj ponownie.']


# --- /api/user/files/status (the drop list's poll) --------------------------

def test_drop_statuses_without_a_session(client):
    response = client.get(url_for('user_file_statuses', id=['file-1']),
                          headers={'X-Requested-With': 'XMLHttpRequest'})
    assert_refused(response, 401, 'login_required', 'Login required')
    assert flashed(client) == []


def test_drop_statuses_of_the_most_drops_at_once(client, file_record):
    login(client)
    ids = [file_record(f'file-{i}') for i in range(app_module.MAX_STATUS_IDS)]
    response = client.get(url_for('user_file_statuses', id=ids))
    assert response.status_code == 200
    assert len(response.get_json()['files']) == app_module.MAX_STATUS_IDS


@pytest.mark.parametrize('ids', [[], ['']])
def test_drop_statuses_of_no_drops(client, ids):
    login(client)
    response = client.get(url_for('user_file_statuses', id=ids))
    assert response.status_code == 200
    assert response.get_json() == {'files': []}


def test_drop_statuses_count_a_repeated_drop_once(client, file_record):
    login(client)
    ids = [file_record(f'file-{i}') for i in range(app_module.MAX_STATUS_IDS)]
    response = client.get(url_for('user_file_statuses', id=[*ids, ids[0]]))
    assert response.status_code == 200
    assert len(response.get_json()['files']) == app_module.MAX_STATUS_IDS


def test_drop_statuses_of_one_drop_too_many(client):
    login(client)
    ids = [f'file-{i}' for i in range(app_module.MAX_STATUS_IDS + 1)]
    response = client.get(url_for('user_file_statuses', id=ids))
    assert response.status_code == 400
    assert response.get_json() == {'error': 'Too many file IDs'}


# --- @api_auth_required, with no Bearer token and no session ----------------

@pytest.mark.parametrize('method, endpoint, args', [
    ('post', 'upload_begin', {}),
    ('post', 'upload_file', {}),
    ('post', 'create_dropzone', {}),
    ('get', 'list_dropzones_route', {}),
    ('get', 'get_dropzone_route', {'dropzone_id': 'zone-1'}),
    ('post', 'release_dropzone', {'dropzone_id': 'zone-1'}),
    ('get', 'collect_dropzone_submission', {'dropzone_id': 'zone-1'}),
    ('post', 'delete_dropzone', {'dropzone_id': 'zone-1'}),
])
def test_dual_auth_route_without_a_session(client, method, endpoint, args):
    response = getattr(client, method)(url_for(endpoint, **args))
    assert_refused(response, 401, 'login_required', 'Login required')
    assert flashed(client) == []


# --- /api/token (the users page) -------------------------------------------

def test_token_without_a_session(client):
    response = client.post(url_for('create_api_token'), json={'username': 'testuser'})
    assert_refused(response, 401, 'login_required', 'Login required')
    assert flashed(client) == []


def test_token_without_csrf(client):
    login(client)
    response = client.post(url_for('create_api_token'), json={'username': 'testuser'})
    assert_refused(response, 403, 'csrf_failed', 'CSRF validation failed')


# A CSRF token the session could never have issued is refused like a wrong
# one, not compared: compare_digest takes only ASCII strings (#549).
@pytest.mark.parametrize('csrf_token', ['ż', 1, True, ['x'], {'x': 1}, None])
def test_token_with_a_csrf_token_that_is_not_an_ascii_string(client, csrf_token):
    login(client)
    response = client.post(url_for('create_api_token'), json={'csrf_token': csrf_token})
    assert_refused(response, 403, 'csrf_failed', 'CSRF validation failed')


def test_token_with_a_csrf_header_that_is_not_ascii(client):
    login(client)
    response = client.post(url_for('create_api_token'), json={},
                           headers={'X-CSRF-Token': 'é'})
    assert_refused(response, 403, 'csrf_failed', 'CSRF validation failed')


def test_token_with_the_session_csrf_token_in_the_body(client):
    login(client)
    response = client.post(url_for('create_api_token'), json={'csrf_token': CSRF_TOKEN})
    assert response.status_code == 201


@pytest.mark.parametrize('body', ['[1]', '[]', '"testuser"', '1', 'null', '{'])
def test_token_with_a_body_that_is_not_an_object(client, body):
    login(client)
    response = client.post(url_for('create_api_token'), data=body,
                           content_type='application/json',
                           headers={'X-CSRF-Token': CSRF_TOKEN})
    assert_refused(response, 400, 'invalid_request', 'Invalid request')


# A username that isn't a string can't name a user; an admin's request used
# to reach the user lookup with it (#549).
@pytest.mark.parametrize('username', [[1], {'a': 1}, 1, True])
@pytest.mark.parametrize('account', [('testuser', 'password'), ('adminuser', 'adminpass')])
def test_token_for_a_username_that_is_not_a_string(client, account, username):
    login(client, *account)
    response = client.post(url_for('create_api_token'), json={'username': username},
                           headers={'X-CSRF-Token': CSRF_TOKEN})
    assert_refused(response, 400, 'invalid_request', 'Invalid request')


@pytest.mark.parametrize('username', ['', None, [], {}, 0, False])
def test_token_for_an_empty_username_is_for_yourself(client, username):
    login(client)
    response = client.post(url_for('create_api_token'), json={'username': username},
                           headers={'X-CSRF-Token': CSRF_TOKEN})
    assert response.status_code == 201


def test_token_with_a_list_body_and_no_csrf_token(client):
    login(client)
    response = client.post(url_for('create_api_token'), json=[1])
    assert_refused(response, 403, 'csrf_failed', 'CSRF validation failed')


@pytest.mark.parametrize('body', [{}, {'username': 'testuser'}])
def test_token_with_an_object_body(client, body):
    login(client)
    response = client.post(url_for('create_api_token'), json=body,
                           headers={'X-CSRF-Token': CSRF_TOKEN})
    assert response.status_code == 201


def test_token_with_no_body(client):
    login(client)
    response = client.post(url_for('create_api_token'),
                           headers={'X-CSRF-Token': CSRF_TOKEN})
    assert response.status_code == 201


def test_token_for_another_user_as_non_admin(client):
    login(client)
    response = client.post(url_for('create_api_token'),
                           json={'username': 'adminuser', 'csrf_token': CSRF_TOKEN})
    assert_refused(response, 403, 'admin_required',
                   'Admin access required to generate tokens for other users')


def test_token_for_an_unknown_user(client):
    login(client, 'adminuser', 'adminpass')
    response = client.post(url_for('create_api_token'),
                           json={'username': 'nobody', 'csrf_token': CSRF_TOKEN})
    assert_refused(response, 404, 'unknown_user', 'Unknown user')


def test_token_with_an_invalid_expiry(client):
    login(client)
    response = client.post(url_for('create_api_token'),
                           json={'expires_in_days': 0, 'csrf_token': CSRF_TOKEN})
    assert_refused(response, 400, 'invalid_expiry_days',
                   'expires_in_days must be a positive integer')


def test_token_with_an_overlong_label(client):
    login(client)
    response = client.post(url_for('create_api_token'),
                           json={'label': 'x' * (TOKEN_LABEL_MAX_LENGTH + 1), 'csrf_token': CSRF_TOKEN})
    assert_refused(response, 400, 'invalid_label',
                   f'label must be at most {TOKEN_LABEL_MAX_LENGTH} characters')


# --- /api/dropzones: refused submission notifications (#575) ---------------


@pytest.mark.parametrize('smtp_host, account, code, error', REFUSED_NOTIFICATIONS)
def test_create_dropzone_with_a_refused_submission_notification(
        client, app, csrf_headers, monkeypatch, restore_config, smtp_host, account, code, error):
    sign_in_for_notifications(client, app, monkeypatch, account, smtp_host)
    response = client.post(url_for('create_dropzone'), headers=csrf_headers,
                           json=_create_payload(notify_on_submission=True))
    assert_refused(response, 400, code, error)


def test_create_dropzone_notifying_another_address(client, app, csrf_headers, monkeypatch, restore_config):
    sign_in_for_notifications(client, app, monkeypatch, 'testuser:password:false:testuser@example.com')
    response = client.post(url_for('create_dropzone'), headers=csrf_headers, json=_create_payload(
        notify_on_submission=True, notification_email='other@example.com'))
    assert_refused(response, 400, 'notification_email_mismatch', NOTIFICATION_EMAIL_MISMATCH)
