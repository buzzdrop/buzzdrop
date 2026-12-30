"""The stable ``code`` on JSON error responses the web UI may show (#285).

The browser maps ``code`` to its own message and never displays ``error``,
which stays English for the CLI and other API clients.
"""
import base64
import io

import pytest
from flask import url_for

import app as app_module
from app import MEMO_MAX_LENGTH
from auth import get_users
from conftest import (
    CSRF_TOKEN, ENVELOPE, MOMENTS_IN_RANGE, MOMENTS_OUT_OF_RANGE, OVER_FLASKS_FIELD_LIMIT,
    TICK, dropzone_payload, envelope, multipart_request,
)
from tokens import TOKEN_LABEL_MAX_LENGTH, generate_api_token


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


# An envelope with no padding, one '=' and two.
@pytest.mark.parametrize('note_text', [
    base64.b64encode(envelope(b'\x33' * length)).decode() for length in (31, 32, 33)])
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
        data={'file': (io.BytesIO(ENVELOPE), 'a.txt'), 'file_id': file_id,
              'key_verifier': 'cc' * 32, 'receipt_hash': 'dd' * 32,
              'protocol': app_module.SHARE_PROTOCOL_VERSION, 'csrf_token': CSRF_TOKEN})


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


def test_upload_with_the_last_expiry_in_range(client, key_release_upload):
    login(client)
    _id, _h, _r, response = key_release_upload(data={'expiry': MOMENTS_IN_RANGE[-1]})
    assert response.status_code == 200


# The first moment UTC can name has long passed (#573).
@pytest.mark.parametrize('expiry', [MOMENTS_IN_RANGE[0], '2000-01-01T00:00Z'])
def test_upload_with_an_expiry_that_has_passed(client, key_release_upload, expiry):
    login(client)
    _id, _h, _r, response = key_release_upload(data={'expiry': expiry})
    assert_refused(response, 400, 'invalid_expiry', app_module.EXPIRY_PASSED)


def test_upload_with_an_expiry_of_now(client, key_release_upload, clock):
    login(client)
    _id, _h, _r, response = key_release_upload(data={'expiry': clock.iso()})
    assert_refused(response, 400, 'invalid_expiry', app_module.EXPIRY_PASSED)


def test_upload_with_an_expiry_a_moment_ahead(client, key_release_upload, clock):
    login(client)
    _id, _h, _r, response = key_release_upload(data={'expiry': clock.iso(TICK)})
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


def test_upload_whose_file_cannot_be_read(client, files_store, key_release_upload, monkeypatch):
    """A read fault is not a verdict on the content: it is refused as
    unreadable, not as "Not a BKV3 envelope", and nothing is bound."""
    import werkzeug.formparser
    from werkzeug.datastructures import FileStorage

    class UnreadableStream(io.BytesIO):
        def read(self, *_args):
            raise OSError('connection reset')

    class UnreadableUpload(FileStorage):
        def __init__(self, _stream, *args, **kwargs):
            super().__init__(UnreadableStream(), *args, **kwargs)
    monkeypatch.setattr(werkzeug.formparser, 'FileStorage', UnreadableUpload)
    login(client)
    file_id, _h, _r, response = key_release_upload()
    assert_refused(response, 400, 'invalid_upload', 'Could not read the file')
    assert files_store.get_key_share(file_id)['v'] is None


def upload_body(file_id):
    return multipart_request({
        'file': (io.BytesIO(ENVELOPE), 'a.txt'), 'file_id': file_id,
        'key_verifier': 'cc' * 32, 'receipt_hash': 'dd' * 32,
        'protocol': app_module.SHARE_PROTOCOL_VERSION, 'csrf_token': CSRF_TOKEN})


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


# Base64 writes each 3 bytes as 4 characters.
BASE64_GROUP_BYTES = 3
BASE64_CHARS_PER_GROUP = 4


def long_note_text(length):
    """A note's base64 field ``length`` characters long: an envelope
    whose ciphertext runs on as zero bytes. The head is a whole number of
    base64 groups, so the 'A's after it decode cleanly."""
    sealed = envelope(b'')
    head = base64.b64encode(sealed + b'\x33' * (-len(sealed) % BASE64_GROUP_BYTES)).decode()
    assert length % BASE64_CHARS_PER_GROUP == 0
    return head + 'A' * (length - len(head))


def note_upload_body(file_id):
    """A long note, in multipart form as the browser sends it."""
    return multipart_request({
        'note_text': long_note_text(OVER_FLASKS_FIELD_LIMIT), 'type': 'text', 'file_id': file_id,
        'key_verifier': 'cc' * 32, 'receipt_hash': 'dd' * 32,
        'protocol': app_module.SHARE_PROTOCOL_VERSION, 'csrf_token': CSRF_TOKEN})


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


def test_flash_for_an_expiry_that_has_passed(client, key_release_upload, clock):
    login(client)
    _id, _h, _r, response = key_release_upload(data={'expiry': clock.iso()}, xhr=False)
    assert_flashed(client, response, 'Choose a valid expiry time.')


@pytest.mark.parametrize('language, message', [
    ('en', f'A memo can be at most {MEMO_MAX_LENGTH} characters.'),
    ('pl', f'Dopisek może mieć najwyżej {MEMO_MAX_LENGTH} znaków.'),
])
def test_flash_for_a_memo_over_the_limit(client, key_release_upload, language, message):
    login(client)
    client.set_cookie('lang', language)
    _id, _h, _r, response = key_release_upload(
        data={'private_note': 'x' * (MEMO_MAX_LENGTH + 1)}, xhr=False)
    assert_flashed(client, response, message)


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
    data = ({'type': 'text', 'note_text': base64.b64encode(ENVELOPE).decode()}
            if content == 'note' else None)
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
    assert response.get_json() == {'error': 'Too many file IDs', 'code': 'too_many_ids'}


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
                           json=dropzone_payload(notify_on_submission=True))
    assert_refused(response, 400, code, error)


def test_create_dropzone_notifying_another_address(client, app, csrf_headers, monkeypatch, restore_config):
    sign_in_for_notifications(client, app, monkeypatch, 'testuser:password:false:testuser@example.com')
    response = client.post(url_for('create_dropzone'), headers=csrf_headers, json=dropzone_payload(
        notify_on_submission=True, notification_email='other@example.com'))
    assert_refused(response, 400, 'notification_email_mismatch', NOTIFICATION_EMAIL_MISMATCH)


# --- /upload's inputs, answered as /dropzone/<id>/submit answers them (#577) -

# The shortest BKV3 envelope anyone could open: no name and no data (#590).
SHORTEST_ENVELOPE = envelope(b'')


@pytest.mark.parametrize('content', [
    b'',
    b'plain text, not an envelope',
    b'BKD1' + SHORTEST_ENVELOPE[len(app_module._ENVELOPE_MAGIC):],  # a submission's magic
    b'bkv3' + SHORTEST_ENVELOPE[len(app_module._ENVELOPE_MAGIC):],  # the magic in lower case
    SHORTEST_ENVELOPE[:app_module._ENVELOPE_PREFIX_LENGTH - 1],     # one byte short of a salt
    SHORTEST_ENVELOPE[:app_module._ENVELOPE_PREFIX_LENGTH],         # a salt, nothing after (#590)
    SHORTEST_ENVELOPE[:-1],                   # one byte short of the shortest blob (#590)
])
@pytest.mark.parametrize('upload_type', ['file', 'text'])
def test_upload_of_a_blob_that_is_not_an_envelope(
        client, files_store, key_release_upload, content, upload_type):
    """No one could ever open it, so it is refused before the share is bound
    and the upload can be retried."""
    login(client)
    data = ({'note_text': base64.b64encode(content).decode(), 'type': 'text'}
            if upload_type == 'text' else None)
    file_id, _h, _r, response = key_release_upload(data=data, content=content)
    if upload_type == 'text' and not content:
        # An empty note is no note: the request names no file either.
        assert_refused(response, 400, 'invalid_upload', 'No file part')
    else:
        assert_refused(response, 400, 'invalid_upload', 'Not a BKV3 envelope')
    assert files_store.get_key_share(file_id)['v'] is None
    assert files_store.get_by_id(file_id) is None


@pytest.mark.parametrize('upload_type', ['file', 'text'])
def test_upload_of_the_shortest_envelope(client, files_store, key_release_upload, upload_type):
    login(client)
    data = ({'note_text': base64.b64encode(SHORTEST_ENVELOPE).decode(), 'type': 'text'}
            if upload_type == 'text' else None)
    file_id, _h, _r, response = key_release_upload(data=data, content=SHORTEST_ENVELOPE)
    assert response.status_code == 200
    assert files_store.get_by_id(file_id)['type'] == upload_type


def api_token_headers(app):
    with app.app_context():
        from tokens import generate_api_token
        return {'Authorization': f'Bearer {generate_api_token("testuser")}'}


def test_upload_without_a_file_from_the_page(client, key_release_upload):
    login(client)
    _id, _h, _r, response = key_release_upload(data={'file': None})
    assert_refused(response, 400, 'invalid_upload', 'No file part')


def test_upload_without_a_file_from_an_api_client(app, client, key_share):
    file_id, _h = key_share()
    response = client.post(
        '/upload', content_type='multipart/form-data', headers=api_token_headers(app),
        data={'file_id': file_id, 'key_verifier': 'cc' * 32, 'receipt_hash': 'dd' * 32,
              'protocol': app_module.SHARE_PROTOCOL_VERSION})
    assert_refused(response, 400, 'invalid_upload', 'No file part')


def test_upload_with_an_empty_file_name(client, key_release_upload):
    login(client)
    _id, _h, _r, response = key_release_upload(filename='')
    assert_refused(response, 400, 'invalid_upload', 'No selected file')


# --- A code on every refusal of the share routes (#577) ---------------------
# Clients told these apart by status alone. The uniform answers (#240) keep
# one fixed body each, code included, so they still reveal nothing.

FORBIDDEN = {'error': 'Forbidden', 'code': 'forbidden'}
NOT_FOUND = {'error': 'Not found', 'code': 'not_found'}
INVALID_REQUEST = {'error': 'Invalid request', 'code': 'invalid_request'}
INVALID_RECEIPT = {'error': 'Invalid receipt', 'code': 'invalid_receipt'}
LOCKED = {'error': 'Too many attempts', 'code': 'locked'}


@pytest.mark.parametrize('result, status, body', [
    ({'status': 'denied', 'attempts_remaining': 2}, 403,
     {'error': 'Incorrect password', 'code': 'incorrect_password', 'attempts_remaining': 2}),
    ({'status': 'locked'}, 429, LOCKED),
    ({'status': 'released'}, 410, {'error': 'Already released', 'code': 'released'}),
    ({'status': 'missing_file'}, 404, NOT_FOUND),
    ({'status': 'missing_share'}, 404, NOT_FOUND),
    ({'status': 'pending'}, 404, NOT_FOUND),
])
def test_release_refusals(client, monkeypatch, result, status, body):
    monkeypatch.setattr(app_module.file_repo, 'attempt_key_release', lambda *_args: result)
    response = client.post(url_for('release_key', file_id='any'), json={'v': 'cc' * 32})
    assert response.status_code == status
    assert response.get_json() == body


@pytest.mark.parametrize('body', [None, ['v'], {'v': 'not-hex'}])
def test_release_with_an_invalid_body(client, body):
    response = client.post(url_for('release_key', file_id='any'), json=body)
    assert response.status_code == 400
    assert response.get_json() == INVALID_REQUEST


def test_download_without_a_ticket(client):
    response = client.get(url_for('download_file', file_id='any'))
    assert response.status_code == 403
    assert response.get_json() == FORBIDDEN


@pytest.mark.parametrize('result, status, body', [
    ({'status': 'forbidden'}, 403, FORBIDDEN),
    ({'status': 'already_downloaded'}, 410,
     {'error': 'This file has already been downloaded', 'code': 'downloaded'}),
])
def test_download_refusals(client, monkeypatch, result, status, body):
    monkeypatch.setattr(app_module.file_repo, 'claim_download_with_ticket', lambda *_args: result)
    response = client.get(url_for('download_file', file_id='any'),
                          headers={'X-Download-Ticket': 'ab' * 32})
    assert response.status_code == status
    assert response.get_json() == body


def test_download_probed_with_head(client):
    response = client.head(url_for('download_file', file_id='any'),
                           headers={'X-Download-Ticket': 'ab' * 32})
    assert response.status_code == 405


def test_download_probed_with_head_answers_a_code(client, monkeypatch):
    """A HEAD carries no body, so the GET view's answer is read directly."""
    with app_module.app.test_request_context(
            url_for('download_file', file_id='any'), method='HEAD'):
        body, status = app_module.download_file('any')
    assert status == 405
    assert body == {'error': 'Method not allowed', 'code': 'method_not_allowed'}


@pytest.fixture
def drop_with_receipt(file_record, receipt_pair_value):
    receipt_hex, receipt_hash = receipt_pair_value
    return file_record(receipt_hash=receipt_hash), receipt_hex


@pytest.fixture
def receipt_pair_value():
    from conftest import receipt_pair
    return receipt_pair()


def test_report_for_no_drop(client):
    response = client.post(url_for('report_decryption', file_id='any'),
                           json={'success': True, 'receipt': 'ab' * 32})
    assert response.status_code == 404
    assert response.get_json() == {'error': 'Not found', 'code': 'not_found'}


@pytest.mark.parametrize('body', [None, {'success': 'yes', 'receipt': 'ab' * 32},
                                  {'success': True, 'receipt': 'not-hex'}])
def test_report_with_an_invalid_body(client, drop_with_receipt, body):
    file_id, _receipt = drop_with_receipt
    response = client.post(url_for('report_decryption', file_id=file_id), json=body)
    assert response.status_code == 400
    assert response.get_json() == INVALID_REQUEST


def test_report_with_another_receipt(client, drop_with_receipt):
    file_id, _receipt = drop_with_receipt
    response = client.post(url_for('report_decryption', file_id=file_id),
                           json={'success': True, 'receipt': 'ab' * 32})
    assert response.status_code == 403
    assert response.get_json() == INVALID_RECEIPT


# --- The dropzone routes -----------------------------------------------------

DZ_V = 'cc' * 32
DZ_SV = 'dd' * 32
DZ_WK = 'ee' * 60
DZ_BLOB = b'BKD1' + b'\x10' * 12 + b'\x99' * 48
DZ_CSRF = {'X-CSRF-Token': CSRF_TOKEN, 'X-Requested-With': 'XMLHttpRequest'}


@pytest.fixture
def dropzone(client):
    """A zone of the logged-in test user, with nothing submitted."""
    login(client)
    response = client.post(url_for('create_dropzone'), headers=DZ_CSRF, json={
        'salt': 'aa' * 16, 'ws': 'bb' * 60, 'v': DZ_V, 'sv': DZ_SV})
    assert response.status_code == 200, response.get_json()
    return response.get_json()['dropzone_id']


def submit_to(client, dropzone_id, receipt_hash='ab' * 32, **form):
    data = {'sv': DZ_SV, 'wk': DZ_WK, 'receipt_hash': receipt_hash, 'type': 'file',
            'file': (io.BytesIO(DZ_BLOB), 'submission')}
    data.update(form)
    return client.post(url_for('submit_dropzone', dropzone_id=dropzone_id),
                       data=data, content_type='multipart/form-data')


# Text that isn't base64 is refused, as /upload refuses it (#549).
@pytest.mark.parametrize('note_text', ['A', 'żż', '!!', 'QktEMQ==!!!', 'QktEMQ==\n'])
def test_submit_a_note_that_is_not_base64(client, files_store, dropzone, note_text):
    response = submit_to(client, dropzone, type='text', note_text=note_text, file=None)
    assert response.status_code == 400
    assert response.get_json() == {'error': 'Invalid submission', 'code': 'invalid_submission'}
    assert files_store.get_dropzone_submission(dropzone) is None


def test_submit_a_note_that_is_base64(client, files_store, dropzone):
    response = submit_to(client, dropzone, type='text', file=None,
                         note_text=base64.b64encode(DZ_BLOB).decode())
    assert response.status_code == 200


@pytest.mark.parametrize('result, status, body', [
    ({'status': 'denied', 'attempts_remaining': 2}, 403,
     {'error': 'Incorrect password', 'code': 'incorrect_password', 'attempts_remaining': 2}),
    ({'status': 'locked'}, 429, LOCKED),
    ({'status': 'released'}, 410, {'error': 'Already released', 'code': 'released'}),
    ({'status': 'missing'}, 404, NOT_FOUND),
])
def test_dropzone_release_refusals(client, monkeypatch, dropzone, result, status, body):
    monkeypatch.setattr(app_module.file_repo, 'attempt_dropzone_release', lambda *_args: result)
    response = client.post(url_for('release_dropzone', dropzone_id=dropzone),
                           json={'v': DZ_V}, headers=DZ_CSRF)
    assert response.status_code == status
    assert response.get_json() == body


@pytest.mark.parametrize('body', [None, ['v'], {'v': 'not-hex'}])
def test_dropzone_release_with_an_invalid_body(client, dropzone, body):
    response = client.post(url_for('release_dropzone', dropzone_id=dropzone),
                           json=body, headers=DZ_CSRF)
    assert response.status_code == 400
    assert response.get_json() == INVALID_REQUEST


@pytest.mark.parametrize('method, endpoint', [
    ('get', 'get_dropzone_route'),
    ('post', 'release_dropzone'),
    ('get', 'collect_dropzone_submission'),
    ('post', 'delete_dropzone'),
])
def test_dropzone_routes_for_no_zone(client, method, endpoint):
    login(client)
    response = getattr(client, method)(url_for(endpoint, dropzone_id='any'),
                                       json={'v': DZ_V}, headers=DZ_CSRF)
    assert response.status_code == 404
    assert response.get_json() == NOT_FOUND


# Every release and report route reads its body before it looks the id up,
# so a malformed request is a 400 for an id that exists and one that
# doesn't alike (#577).
@pytest.mark.parametrize('endpoint, kwargs, body', [
    ('release_key', {'file_id': 'any'}, {'v': 'not-hex'}),
    ('report_decryption', {'file_id': 'any'}, {'success': 'yes', 'receipt': 'ab' * 32}),
    ('release_dropzone', {'dropzone_id': 'any'}, {'v': 'not-hex'}),
    ('report_dropzone_decryption', {'dropzone_id': 'any'}, {'success': True}),
])
def test_invalid_body_for_no_drop_or_zone(client, endpoint, kwargs, body):
    login(client)
    response = client.post(url_for(endpoint, **kwargs), json=body, headers=DZ_CSRF)
    assert response.status_code == 400
    assert response.get_json() == INVALID_REQUEST


@pytest.mark.parametrize('result, status, body', [
    ({'status': 'not_released'}, 403, FORBIDDEN),
    ({'status': 'missing'}, 404, NOT_FOUND),
    ({'status': 'no_submission'}, 404, NOT_FOUND),
])
def test_dropzone_submission_refusals(client, monkeypatch, dropzone, result, status, body):
    monkeypatch.setattr(app_module.file_repo, 'collect_dropzone_submission',
                        lambda *_args: result)
    response = client.get(url_for('collect_dropzone_submission', dropzone_id=dropzone))
    assert response.status_code == status
    assert response.get_json() == body


def test_dropzone_report_for_no_submission(client, dropzone):
    response = client.post(url_for('report_dropzone_decryption', dropzone_id=dropzone),
                           json={'success': True, 'receipt': 'ab' * 32})
    assert response.status_code == 404
    assert response.get_json() == NOT_FOUND


@pytest.mark.parametrize('body', [None, {'success': 'yes', 'receipt': 'ab' * 32},
                                  {'success': True, 'receipt': 'not-hex'}])
def test_dropzone_report_with_an_invalid_body(client, dropzone, body):
    assert submit_to(client, dropzone).status_code == 200
    response = client.post(url_for('report_dropzone_decryption', dropzone_id=dropzone), json=body)
    assert response.status_code == 400
    assert response.get_json() == INVALID_REQUEST


def test_dropzone_report_with_another_receipt(client, dropzone):
    assert submit_to(client, dropzone).status_code == 200
    response = client.post(url_for('report_dropzone_decryption', dropzone_id=dropzone),
                           json={'success': True, 'receipt': 'cd' * 32})
    assert response.status_code == 403
    assert response.get_json() == INVALID_RECEIPT


# --- The token routes API clients read (#579) --------------------------------

@pytest.fixture
def admins_token_id(app, tokens_store):
    """The id of a token of the admin's, which testuser may not touch."""
    with app.app_context():
        generate_api_token('adminuser')
        return tokens_store.get_by(username='adminuser')['doc_id']


def test_listing_another_users_tokens_without_admin(client):
    login(client)
    response = client.get('/api/tokens?username=adminuser')
    assert_refused(response, 403, 'admin_required', 'Admin access required to list tokens for other users')


def test_listing_the_tokens_of_an_unknown_user(client):
    login(client, 'adminuser', 'adminpass')
    assert_refused(client.get('/api/tokens?username=nobody'), 404, 'unknown_user', 'Unknown user')


def test_revoking_a_token_that_does_not_exist(client, csrf_headers, tokens_store):
    login(client)
    response = client.post('/api/tokens/1/revoke', headers=csrf_headers)
    assert_refused(response, 404, 'not_found', 'Token not found')


def test_revoking_another_users_token_without_admin(client, csrf_headers, admins_token_id):
    login(client)
    response = client.post(f'/api/tokens/{admins_token_id}/revoke', headers=csrf_headers)
    assert_refused(response, 403, 'admin_required', 'Admin access required to revoke tokens for other users')


def test_revoking_a_token_without_csrf(client, admins_token_id):
    login(client, 'adminuser', 'adminpass')
    response = client.post(f'/api/tokens/{admins_token_id}/revoke',
                           headers={'X-Requested-With': 'XMLHttpRequest'})
    assert_refused(response, 403, 'csrf_failed', 'CSRF validation failed')
