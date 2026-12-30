import pytest
from markupsafe import escape
import os
import re
from flask import url_for, session, current_app
from app import _KEY_MATERIAL_HEX_LENGTH, MEMO_MAX_LENGTH, SHARE_PROTOCOL_VERSION

from unittest import mock

import io # For creating dummy file content for uploads
from datetime import datetime, timedelta
from timestamps import parse_timestamp
from auth import get_users
from conftest import TICK, envelope, multipart_request
import i18n
# Fixtures: 'app', 'client', 'db_instance', 'files_store' from conftest.py
# Test users from conftest.py: 'testuser:password:false', 'adminuser:adminpass:true'

def login_user(client, username, password):
    response = client.post(url_for('login'), data={'username': username, 'password': password, 'csrf_token': 'test-csrf-token'}, follow_redirects=True)
    with client.session_transaction() as session:
        session['csrf_token'] = 'test-csrf-token'
    return response

# Helper function to upload a file for a user
def upload_file_for_user(client, app, files_store, filename, content, username_for_db_record):
    import hashlib
    import secrets
    import uuid
    file_id = str(uuid.uuid4())
    receipt = secrets.token_bytes(32)
    files_store.create_key_share(
        file_id, secrets.token_hex(32), created_by=username_for_db_record)
    file_data = {
        'file': (io.BytesIO(envelope(content.encode())), filename),
        'file_id': file_id,
        'key_verifier': 'cc' * 32,
        'receipt_hash': hashlib.sha256(receipt).hexdigest(),
        'protocol': SHARE_PROTOCOL_VERSION,
        'csrf_token': 'test-csrf-token',
    }
    client.post(url_for('upload_file'), data=file_data, content_type='multipart/form-data')


    # The row is the share this helper minted: query it by id. (The
    # multipart filename is no longer stored, so it cannot key the
    # lookup, #246.)
    file_info = files_store.get_by_id(file_id)
    return (file_info['id'], receipt.hex()) if file_info else (None, None)

def test_upload_file_requires_login(client):
    response = client.post(url_for('upload_file'), data={'file': (io.BytesIO(envelope(b"test content")), "test.txt")})
    assert response.status_code == 401
    assert response.get_json()['code'] == 'login_required'

def test_upload_file_success(client, app, files_store, key_release_upload):
    login_user(client, 'testuser', 'password')

    file_content = envelope(b"This is a test file.")
    file_name = "upload_test.txt"
    data = {'file': (io.BytesIO(file_content), file_name)}

    # Using follow_redirects=False. If successful, should render success.html directly with 200.
    # If it redirects, status would be 302.
    file_id, _h, receipt, response = key_release_upload(data=data, xhr=False)

    assert response.status_code == 200
    # Ensure content from success.html is present, not index.html
    assert b'File is in the hive' in response.data
    assert b'id="share-link"' in response.data # Check that the input field for the link is there


    file_info = files_store.get_by_id(file_id)
    assert file_info is not None
    # The multipart filename is not stored: the row keeps a neutral label
    # while the real name rides inside the ciphertext (#246).
    assert file_info['original_name'] == 'File'
    assert file_info['uploaded_by'] == 'testuser'

    # Use the path from file_info which is set by storage backend
    file_path_on_disk = file_info['path']
    assert os.path.exists(file_path_on_disk)
    with open(file_path_on_disk, 'rb') as f:
        assert f.read() == file_content

def test_upload_file_stores_private_note(client, files_store, key_release_upload):
    login_user(client, 'testuser', 'password')

    file_id, _h, receipt, response = key_release_upload(
        data={
            'file': (io.BytesIO(envelope(b"test content")), "private_note.txt"),
            'private_note': 'Internal handoff note'
        },
        xhr=False,
    )

    assert response.status_code == 200


    file_info = files_store.get_by_id(file_id)
    assert file_info is not None
    assert file_info['private_note'] == 'Internal handoff note'


# The memo's limit counts code points: letters of one, two and four bytes,
# and a combining accent, which is one of its own. A line break is one too,
# though a multipart form sends it as CRLF (#571).
LONGEST_MEMOS = [
    *((letters * MEMO_MAX_LENGTH)[:MEMO_MAX_LENGTH] for letters in ('ab', 'żó', '🔑📦')),
    'z\u0307' * (MEMO_MAX_LENGTH // 2),
    'a\r\n' * (MEMO_MAX_LENGTH // 2 - 1) + 'ab',
]


@pytest.mark.parametrize('memo', LONGEST_MEMOS)
def test_a_drop_keeps_the_longest_memo(client, files_store, key_release_upload, memo):
    login_user(client, 'testuser', 'password')
    file_id, _h, _receipt, response = key_release_upload(data={'private_note': memo})
    assert response.status_code == 200
    assert files_store.get_by_id(file_id)['private_note'] == memo.replace('\r\n', '\n')


@pytest.mark.parametrize('memo', [memo + memo[-1] for memo in LONGEST_MEMOS])
def test_a_drop_with_a_longer_memo_is_refused_and_its_share_can_be_sent_again(
        client, files_store, key_share, memo):
    login_user(client, 'testuser', 'password')
    file_id, _h = key_share()

    def send(private_note):
        return client.post('/upload', headers={'X-Requested-With': 'XMLHttpRequest'}, data={
            'file': (io.BytesIO(envelope(b'x')), 'drop.txt'), 'file_id': file_id,
            'key_verifier': 'cc' * 32, 'receipt_hash': 'dd' * 32, 'private_note': private_note,
            'protocol': SHARE_PROTOCOL_VERSION, 'csrf_token': 'test-csrf-token'})

    response = send(memo)
    assert response.status_code == 400
    assert response.get_json() == {'error': 'Memo too long', 'code': 'invalid_memo'}
    assert files_store.get_by_id(file_id) is None

    assert send(memo[:-1]).status_code == 200


@pytest.mark.parametrize('memo, stored', [
    ('', None),
    (' \r\n ', None),
    ('a', 'a'),
    # Spaces around a memo don't count towards its length.
    (' ' * MEMO_MAX_LENGTH + 'memo\r\n', 'memo'),
])
def test_a_drop_stores_a_short_or_empty_memo(client, files_store, key_release_upload, memo, stored):
    login_user(client, 'testuser', 'password')
    file_id, _h, _receipt, response = key_release_upload(data={'private_note': memo})
    assert response.status_code == 200
    assert files_store.get_by_id(file_id)['private_note'] == stored


def test_upload_file_no_file_part(client, key_share):
    login_user(client, 'testuser', 'password')
    file_id, _h = key_share()
    response = client.post(
        url_for('upload_file'),
        data={'file_id': file_id, 'key_verifier': 'cc' * 32,
              'receipt_hash': 'aa' * 32, 'protocol': SHARE_PROTOCOL_VERSION,
              'csrf_token': 'test-csrf-token'},
        follow_redirects=True,
    )
    assert b'The server would not accept the drop' in response.data
    assert url_for('new_drop') in response.request.path # Lands on the new-drop view

def test_upload_file_no_selected_file(client, key_share):
    login_user(client, 'testuser', 'password')
    file_id, _h = key_share()
    response = client.post(
        url_for('upload_file'),
        data={
            'file': (io.BytesIO(b""), ""),
            'file_id': file_id,
            'key_verifier': 'cc' * 32,
            'receipt_hash': 'aa' * 32,
            'protocol': SHARE_PROTOCOL_VERSION,
            'csrf_token': 'test-csrf-token',
        },
        follow_redirects=True,
    ) # Empty filename
    assert b'The server would not accept the drop' in response.data
    assert url_for('new_drop') in response.request.path

def test_upload_file_disallowed_extension(client, app, key_share):
    login_user(client, 'testuser', 'password')
    file_id, _h = key_share()
    data = {
        'file': (io.BytesIO(b"some data"), "test.exe"),
        'file_id': file_id,
        'key_verifier': 'cc' * 32,
            'receipt_hash': 'aa' * 32,
            'protocol': SHARE_PROTOCOL_VERSION,
            'csrf_token': 'test-csrf-token',
    }
    response = client.post(url_for('upload_file'), data=data, content_type='multipart/form-data', follow_redirects=True)
    assert b'That file type is not allowed.' in response.data
    assert url_for('new_drop') in response.request.path

def test_upload_file_too_large(client, app, monkeypatch):
    """One byte over the limit, measured on the whole request body."""
    login_user(client, 'testuser', 'password')
    body = multipart_request({'file': (io.BytesIO(envelope(b'content')), 'large_file.txt'),
                              'csrf_token': 'test-csrf-token'})
    monkeypatch.setitem(app.config, 'MAX_CONTENT_LENGTH', len(body['data']) - 1)

    response = client.post(url_for('upload_file'), **body, follow_redirects=True)
    assert b'Drop too large' in response.data
    assert url_for('new_drop') in response.request.path

def test_download_file_success(client, app, files_store, key_release_upload, claim_ticket):
    login_user(client, 'testuser', 'password')

    file_content = envelope(b"Downloadable content.")
    file_name = "download_me.txt"
    file_id, _h, _rcpt, _resp = key_release_upload(
        data={'file': (io.BytesIO(file_content), file_name)})

    file_info = files_store.get_by_id(file_id)
    assert file_info is not None

    # Use the path from file_info which is set by storage backend
    file_path_on_disk = file_info['path']
    assert os.path.exists(file_path_on_disk)

    # The ciphertext answers only the ticket the winning /release minted.
    from conftest import ticket_headers
    response = client.get(url_for('download_file', file_id=file_id),
                          headers=ticket_headers(claim_ticket(file_id)))
    assert response.status_code == 200
    assert response.data == file_content
    # The download's filename stays neutral: the real one travels inside
    # the ciphertext and the page names the saved blob itself (#246).
    assert response.headers['Content-Disposition'] == 'attachment; filename="download"'

    updated_file_info = files_store.get_by_id(file_id)
    assert updated_file_info is not None
    assert updated_file_info['downloaded_at'] is not None
    # File should be deleted after download
    assert not os.path.exists(file_path_on_disk)

def test_download_file_not_found(client):
    login_user(client, 'testuser', 'password')
    # Without a ticket the answer is one uniform 403 — nothing about
    # whether the drop ever existed (#240), no redirect, no flash.
    response = client.get(url_for('download_file', file_id='nonexistentid'))
    assert response.status_code == 403
    assert response.get_json() == {'error': 'Forbidden', 'code': 'forbidden'}
    assert 'Location' not in response.headers

def test_download_file_already_downloaded(client, app, files_store, key_release_upload, claim_ticket):
    login_user(client, 'testuser', 'password')

    file_content = envelope(b"Already downloaded.")
    file_name = "download_once.txt"
    file_id, _h, _rcpt, _resp = key_release_upload(
        data={'file': (io.BytesIO(file_content), file_name)})
    from conftest import ticket_headers
    ticket = claim_ticket(file_id)
    client.get(url_for('download_file', file_id=file_id),
               headers=ticket_headers(ticket))

    # A bare visit is the same uniform 403 as a never-existing drop.
    bare = client.get(url_for('download_file', file_id=file_id))
    assert bare.status_code == 403
    # The spent ticket gets the same uniform 403 — once its digest is
    # consumed, its holder is indistinguishable from anyone else (#240).
    again = client.get(url_for('download_file', file_id=file_id),
                       headers=ticket_headers(ticket))
    assert again.status_code == 403
    assert again.get_json() == {'error': 'Forbidden', 'code': 'forbidden'}

@pytest.mark.parametrize('status, http, body', [
    ('forbidden', 403, {'error': 'Forbidden', 'code': 'forbidden'}),
    ('already_downloaded', 410, {'error': 'This file has already been downloaded', 'code': 'downloaded'}),
    ('expired', 410, {'error': 'File has expired', 'code': 'expired'}),
])
def test_download_maps_the_claim_status_to_plain_json(
        client, file_record, monkeypatch, status, http, body):
    """Every refusal the claim reports is plain JSON — the page script is
    the only ticket holder (#240)."""
    import app as app_module
    monkeypatch.setattr(app_module.file_repo, 'claim_download_with_ticket',
                        lambda *args: {'status': status})
    login_user(client, 'testuser', 'password')

    response = client.get(url_for('download_file', file_id=file_record()),
                          headers={'X-Download-Ticket': 'ab' * 32})

    assert response.status_code == http
    assert response.get_json() == body


def test_download_with_another_ticket_is_the_same_403(
        client, key_release_upload, claim_ticket):
    """A released share plus a wrong ticket answers the same uniform 403
    as no ticket at all (#240)."""
    login_user(client, 'testuser', 'password')
    file_id, _h, _rcpt, _resp = key_release_upload()
    claim_ticket(file_id)

    response = client.get(url_for('download_file', file_id=file_id),
                          headers={'X-Download-Ticket': 'ab' * 32})

    assert response.status_code == 403
    assert response.get_json() == {'error': 'Forbidden', 'code': 'forbidden'}


def test_download_when_the_download_window_has_passed(
        app, client, key_release_upload, claim_ticket, clock):
    login_user(client, 'testuser', 'password')
    file_id, _h, _rcpt, _resp = key_release_upload()
    ticket = claim_ticket(file_id)
    clock.advance(timedelta(seconds=app.config['KEY_RELEASE_DOWNLOAD_TTL_SECONDS']))

    response = client.get(url_for('download_file', file_id=file_id),
                          headers={'X-Download-Ticket': ticket})

    assert response.status_code == 410
    assert response.get_json() == {'error': 'File has expired', 'code': 'expired'}


def test_view_file_success(client, app, files_store, key_release_upload):
    login_user(client, 'testuser', 'password')

    file_name = "view_me.txt"
    file_id, _h, _rcpt, _resp = key_release_upload(
        data={'file': (io.BytesIO(envelope(b"view content")), file_name)})

    response = client.get(url_for('view_file', file_id=file_id))
    assert response.status_code == 200
    # The filename stays inside the ciphertext (#246); the page still
    # identifies the drop itself.
    assert file_name.encode() not in response.data
    assert file_id.encode() in response.data

def test_public_views_do_not_show_private_note(client, files_store, csrf_form_data, key_release_upload):
    login_user(client, 'testuser', 'password')

    file_id, _h, receipt, response = key_release_upload(
        data={
            'file': (io.BytesIO(envelope(b"view content")), "private_view.txt"),
            'private_note': 'Only uploader should see this'
        },
    )
    assert response.status_code == 200


    file_info = files_store.get_by_id(file_id)
    assert file_info is not None

    client.post(url_for('logout'), data={'csrf_token': 'test-csrf-token'})

    public_response = client.get(url_for('view_file', file_id=file_info['id']))
    assert public_response.status_code == 200
    assert b'Only uploader should see this' not in public_response.data

    confirm_response = client.post(url_for('confirm_view_file', file_id=file_info['id']), data=csrf_form_data())
    assert confirm_response.status_code == 200
    assert b'Only uploader should see this' not in confirm_response.data

def test_view_file_not_found_or_downloaded(client):
    response = client.get(url_for('view_file', file_id='nonexistentid'))
    assert response.status_code == 404
    assert str(escape("There's no drop at this link")) in response.get_data(as_text=True)


def test_delete_file_requires_login(client):
    response = client.post(url_for('delete_file', file_id='someid'), follow_redirects=True)
    assert url_for('login') in response.request.path
    assert b'Please log in to access this page' in response.data


def test_delete_file_before_download(client, app, files_store, csrf_form_data):
    login_user(client, 'testuser', 'password')

    file_id, _rc = upload_file_for_user(client, app, files_store, 'del.txt', 'hi', 'testuser')

    file_info = files_store.get_by_id(file_id)
    file_path = file_info['path']
    assert os.path.exists(file_path)

    response = client.post(url_for('delete_file', file_id=file_id), data=csrf_form_data(), follow_redirects=True)
    assert response.status_code == 200
    assert b'Drop deleted' in response.data
    assert files_store.get_by_id(file_id) is None
    assert not os.path.exists(file_path)
    # Back on the drop list, where the delete was asked for (#491).
    assert response.request.path == url_for('drop_list')


def test_delete_file_comes_back_to_the_list_as_it_was(client, app, files_store, csrf_form_data):
    login_user(client, 'testuser', 'password')
    file_id, _rc = upload_file_for_user(client, app, files_store, 'del.txt', 'hi', 'testuser')
    view = 'shared_search=a%26b+%C5%BC&shared_status=active&shared_page=2'

    response = client.post(f"{url_for('delete_file', file_id=file_id)}?{view}", data=csrf_form_data())

    assert response.status_code == 302
    assert response.location == f"{url_for('drop_list')}?{view}"


def test_delete_file_says_so_in_the_page_language(client, app, files_store, csrf_form_data):
    login_user(client, 'testuser', 'password')
    file_id, _rc = upload_file_for_user(client, app, files_store, 'del.txt', 'hi', 'testuser')
    polish = {'Accept-Language': 'pl'}

    deleted = client.post(url_for('delete_file', file_id=file_id), data=csrf_form_data(),
                          headers=polish, follow_redirects=True)
    again = client.post(url_for('delete_file', file_id=file_id), data=csrf_form_data(),
                        headers=polish, follow_redirects=True)

    assert 'Przesyłkę usunięto' in deleted.get_data(as_text=True)
    assert 'Nie ma takiej przesyłki' in again.get_data(as_text=True)


def test_delete_file_requires_csrf(client, app, files_store):
    login_user(client, 'testuser', 'password')

    file_id, _rc = upload_file_for_user(client, app, files_store, 'needs_csrf.txt', 'hi', 'testuser')
    response = client.post(url_for('delete_file', file_id=file_id), follow_redirects=True)

    assert response.status_code == 200
    assert b'Invalid request' in response.data

    assert files_store.get_by_id(file_id) is not None


def test_delete_file_after_download(client, app, files_store, csrf_form_data, claim_ticket):
    login_user(client, 'testuser', 'password')

    file_id, _rc = upload_file_for_user(client, app, files_store, 'del_after.txt', 'content', 'testuser')
    from conftest import ticket_headers
    download_response = client.get(url_for('download_file', file_id=file_id),
                                   headers=ticket_headers(claim_ticket(file_id)))
    assert download_response.status_code == 200
    _ = download_response.data


    file_info = files_store.get_by_id(file_id)
    file_path = file_info['path']
    assert not os.path.exists(file_path)

    response = client.post(url_for('delete_file', file_id=file_id), data=csrf_form_data(), follow_redirects=True)
    assert response.status_code == 200
    assert b'Drop deleted' in response.data
    assert files_store.get_by_id(file_id) is None


def test_view_file_expired(client, app, files_store, key_release_upload, clock):
    """The link works until the last microsecond before the expiry."""
    login_user(client, 'testuser', 'password')

    file_data = {
        'file': (io.BytesIO(envelope(b'expired')), 'exp.txt'),
        'expiry': clock.iso(TICK),
    }
    file_id, _h, _rcpt, _resp = key_release_upload(data=file_data)
    assert client.get(url_for('view_file', file_id=file_id)).status_code == 200

    clock.advance(TICK)
    response = client.get(url_for('view_file', file_id=file_id))
    assert response.status_code == 404
    assert str(escape("There's no drop at this link")) in response.get_data(as_text=True)
    updated = files_store.get_by_id(file_id)
    assert updated['status'] == 'expired'
    assert not os.path.exists(updated['path'])


def test_view_file_hides_filename_from_recipient(client, app, files_store, key_release_upload, claim_ticket):
    """The filename reaches the recipient only inside the ciphertext:
    view/confirm pages and the download's Content-Disposition stay
    neutral so the bare link doesn't reveal it (#246)."""
    login_user(client, 'testuser', 'password')

    file_id, _h, _rcpt, response = key_release_upload(
        data={'file': (io.BytesIO(envelope(b'content')), 'medical-records.txt')})
    assert response.status_code == 200

    view = client.get(url_for('view_file', file_id=file_id))
    assert view.status_code == 200
    assert b'medical-records.txt' not in view.data

    confirm = client.post(
        url_for('confirm_view_file', file_id=file_id),
        data={'csrf_token': 'test-csrf-token'})
    assert confirm.status_code == 200
    assert b'medical-records.txt' not in confirm.data

    from conftest import ticket_headers
    download = client.get(url_for('download_file', file_id=file_id),
                          headers=ticket_headers(claim_ticket(file_id)))
    assert download.headers['Content-Disposition'] == 'attachment; filename="download"'

def test_report_decryption_success(client, app, files_store, claim_ticket):
    login_user(client, 'testuser', 'password')

    file_id, receipt = upload_file_for_user(client, app, files_store, 'dec.txt', 'content', 'testuser')

    from conftest import ticket_headers
    client.get(url_for('download_file', file_id=file_id),
               headers=ticket_headers(claim_ticket(file_id)))

    res = client.post(
        url_for('report_decryption', file_id=file_id),
        json={'success': True, 'receipt': receipt})
    assert res.status_code == 200


    info = files_store.get_by_id(file_id)
    assert info['decryption_success'] is True


def test_upload_file_uses_verified_account_notification_email(client, app, files_store, monkeypatch, key_release_upload):
    monkeypatch.setenv('FLASK_USER_1', 'testuser:password:false:testuser@example.com')
    get_users.cache_clear()
    login_user(client, 'testuser', 'password')
    app.config.update({
        'SMTP_HOST': 'smtp.example.com',
        'SMTP_FROM_EMAIL': 'buzzdrop@example.com',
    })

    file_id, _h, receipt, response = key_release_upload(
        data={
            'file': (io.BytesIO(envelope(b"test content")), "notify_me.txt"),
            'notify_on_open': 'true',
        },
    )

    assert response.status_code == 200


    info = files_store.get_by_id(file_id)
    assert info['notify_on_open'] is True
    assert info['notification_email'] == 'testuser@example.com'


def test_report_decryption_sends_notification_once(client, app, files_store, monkeypatch, key_release_upload, claim_ticket):
    monkeypatch.setenv('FLASK_USER_1', 'testuser:password:false:testuser@example.com')
    get_users.cache_clear()
    login_user(client, 'testuser', 'password')
    sent_messages = []
    app.config.update({
        'SMTP_HOST': 'smtp.example.com',
        'SMTP_FROM_EMAIL': 'buzzdrop@example.com',
    })
    monkeypatch.setattr('app._send_email', lambda recipient, subject, body: sent_messages.append((recipient, subject, body)))

    file_id, _h, receipt, response = key_release_upload(
        data={
            'file': (io.BytesIO(envelope(b"content")), "notify_once.txt"),
            'notify_on_open': 'true',
        },
    )

    from conftest import ticket_headers
    client.get(url_for('download_file', file_id=file_id),
               headers=ticket_headers(claim_ticket(file_id)))

    res = client.post(
        url_for('report_decryption', file_id=file_id),
        json={'success': True, 'receipt': receipt})
    assert res.status_code == 200

    res = client.post(
        url_for('report_decryption', file_id=file_id),
        json={'success': True, 'receipt': receipt})
    assert res.status_code == 200

    assert len(sent_messages) == 1
    assert sent_messages[0][0] == 'testuser@example.com'
    # The filename is nowhere in the notification: the server never had
    # it — it stayed inside the ciphertext (#246).
    assert 'notify_once.txt' not in sent_messages[0][1]
    assert 'notify_once.txt' not in sent_messages[0][2]
    assert 'Decryption status: successful' in sent_messages[0][2]
    # An email has no browser to show the time in the reader's zone: it is
    # written in DEFAULT_TIMEZONE, not UTC and not the host's zone (#250).
    # Its zone is named; English has no short name for Warsaw's (#293).
    opened = i18n.format_full_time(
        parse_timestamp(files_store.get_by_id(file_id)['downloaded_at']),
        app.config['DEFAULT_TIMEZONE'], 'en')
    assert re.search(r' GMT\+[12]$', opened)
    assert f'Opened at: {opened}' in sent_messages[0][2]


    info = files_store.get_by_id(file_id)
    assert info['notification_sent_at'] is not None


@pytest.mark.parametrize('payload', [
    {},
    {'success': 'false'},
    {'success': 0},
    {'success': 1},
    {'success': None},
])
def test_report_decryption_requires_boolean_success(client, app, files_store, payload):
    login_user(client, 'testuser', 'password')
    file_id, _rc = upload_file_for_user(client, app, files_store, 'bool.txt', 'content', 'testuser')

    res = client.post(url_for('report_decryption', file_id=file_id), json=payload)
    assert res.status_code == 400


def test_report_decryption_rejects_forged_receipt(client, app, files_store):
    """A receipt whose hash doesn't match proves nothing — UUID alone
    must not be enough to fake a decryption report."""
    login_user(client, 'testuser', 'password')
    file_id, _rc = upload_file_for_user(
        client, app, files_store, 'forge.txt', 'content', 'testuser')

    res = client.post(
        url_for('report_decryption', file_id=file_id),
        json={'success': True, 'receipt': 'ff' * 32})
    assert res.status_code == 403
    assert files_store.get_by_id(file_id)['decryption_success'] is None


@pytest.mark.parametrize('request_kwargs', [
    {},
    {'data': 'success=true', 'content_type': 'application/x-www-form-urlencoded'},
    {'json': ['not', 'a', 'dict']},
])
def test_report_decryption_requires_json_body(client, app, files_store, request_kwargs):
    login_user(client, 'testuser', 'password')
    file_id, _rc = upload_file_for_user(client, app, files_store, 'bool-json.txt', 'content', 'testuser')

    res = client.post(url_for('report_decryption', file_id=file_id), **request_kwargs)
    assert res.status_code == 400


@pytest.mark.parametrize('body', [
    {'success': True, 'receipt': 'ab' * 32},
    {'success': False, 'ticket': 'ab' * 32},
])
def test_report_decryption_file_not_found(client, body):
    res = client.post(url_for('report_decryption', file_id='missing'), json=body)
    assert res.status_code == 404


# --- A failure, proven by the download ticket (#578) ---

@pytest.fixture
def released_drop(client, app, files_store, claim_ticket):
    """``(file_id, receipt, ticket)`` of a drop released, not yet downloaded."""
    login_user(client, 'testuser', 'password')
    file_id, receipt = upload_file_for_user(
        client, app, files_store, 'damaged.txt', 'content', 'testuser')
    return file_id, receipt, claim_ticket(file_id)


def _download(client, file_id, ticket):
    from conftest import ticket_headers
    response = client.get(url_for('download_file', file_id=file_id),
                          headers=ticket_headers(ticket))
    assert response.status_code == 200


def _report(client, file_id, **body):
    return client.post(url_for('report_decryption', file_id=file_id), json=body)


def test_a_failure_is_recorded_for_the_ticket_that_downloaded(client, files_store, released_drop):
    file_id, _receipt, ticket = released_drop
    _download(client, file_id, ticket)

    # Canonicalized like every other hex credential.
    res = _report(client, file_id, success=False, ticket=f' {ticket.upper()} ')
    assert res.status_code == 200
    assert res.get_json() == {'status': 'recorded'}
    assert files_store.get_by_id(file_id)['decryption_success'] is False
    # The sender's list says so, and doesn't call the drop locked.
    status = client.get(url_for('user_file_statuses', id=file_id)).get_json()
    assert 'Reported as failed' in str(status)


def test_a_failure_needs_the_ticket_spent(client, files_store, released_drop):
    """Until the ciphertext went out, nobody can have failed to decrypt it."""
    file_id, _receipt, ticket = released_drop

    res = _report(client, file_id, success=False, ticket=ticket)
    assert res.status_code == 403
    assert res.get_json() == {'error': 'Invalid ticket', 'code': 'invalid_ticket'}
    assert files_store.get_by_id(file_id)['decryption_success'] is None

    # The refused report didn't spend the ticket.
    _download(client, file_id, ticket)


def test_a_failure_with_another_ticket_is_refused(client, files_store, released_drop):
    file_id, receipt, ticket = released_drop
    _download(client, file_id, ticket)

    for wrong in ('ff' * 32, receipt):
        res = _report(client, file_id, success=False, ticket=wrong)
        assert res.status_code == 403
    assert files_store.get_by_id(file_id)['decryption_success'] is None


def test_each_outcome_takes_its_own_proof(client, files_store, released_drop):
    """The ticket never proves a decryption, and the receipt, which only a
    decryption gives, never proves a failure."""
    file_id, receipt, ticket = released_drop
    _download(client, file_id, ticket)

    assert _report(client, file_id, success=True, ticket=ticket).status_code == 400
    assert _report(client, file_id, success=False, receipt=receipt).status_code == 400
    assert _report(client, file_id, success=True, receipt=ticket).status_code == 403
    assert files_store.get_by_id(file_id)['decryption_success'] is None


@pytest.mark.parametrize('ticket', [
    None, '', 7, 'z' * _KEY_MATERIAL_HEX_LENGTH,
    'a' * (_KEY_MATERIAL_HEX_LENGTH - 1), 'a' * (_KEY_MATERIAL_HEX_LENGTH + 1),
])
def test_a_failure_with_a_malformed_ticket_is_invalid(client, released_drop, ticket):
    file_id, _receipt, _ticket = released_drop
    assert _report(client, file_id, success=False, ticket=ticket).status_code == 400


@pytest.mark.parametrize('first', [True, False])
def test_the_first_report_wins(client, files_store, released_drop, first):
    file_id, receipt, ticket = released_drop
    _download(client, file_id, ticket)
    proofs = {True: {'receipt': receipt}, False: {'ticket': ticket}}

    assert _report(client, file_id, success=first, **proofs[first]).status_code == 200
    assert _report(client, file_id, success=not first, **proofs[not first]).status_code == 200
    assert files_store.get_by_id(file_id)['decryption_success'] is first


def test_a_failure_is_recorded_after_the_drop_expired(client, files_store, released_drop):
    """A download can outlast the expiry, which burns the key share."""
    file_id, _receipt, ticket = released_drop
    _download(client, file_id, ticket)
    files_store.burn_key_share(file_id)
    files_store.update_fields(file_id, {'status': 'expired'})

    assert _report(client, file_id, success=False, ticket=ticket).status_code == 200
    assert files_store.get_by_id(file_id)['decryption_success'] is False


def test_head_on_download_is_refused_before_the_ticket(client):
    # A HEAD probe must not reach the ticket claim — it would burn the
    # one-shot ticket and deliver nothing (#465).
    resp = client.head('/download/whatever')
    assert resp.status_code == 405


def test_success_page_leads_to_another_drop_or_the_drop_list(client, app, files_store):
    # Two ways on from a sent drop (#491): send another, or see it among the rest.
    login_user(client, 'testuser', 'password')
    file_id, _rc = upload_file_for_user(client, app, files_store, 'next.txt', 'hi', 'testuser')

    html = client.get(url_for('upload_success', file_id=file_id)).data.decode('utf-8')

    assert f'href="{url_for("new_drop")}"' in html and 'Send another drop' in html
    assert f'href="{url_for("drop_list")}"' in html and 'See it in your drops' in html


@pytest.mark.parametrize('use_ssl, smtp_class', [(False, 'SMTP'), (True, 'SMTP_SSL')])
def test_a_mail_server_gets_the_configured_timeout(app, monkeypatch, use_ssl, smtp_class):
    """smtplib does the waiting, so what matters is the number it is handed."""
    import smtplib
    from app import _send_email
    server = mock.MagicMock()
    monkeypatch.setattr(smtplib, smtp_class, server)
    for name, value in (('SMTP_HOST', 'mail.example.test'), ('SMTP_FROM_EMAIL', 'app@example.test'),
                        ('SMTP_USE_SSL', use_ssl), ('SMTP_TIMEOUT_SECONDS', 7)):
        monkeypatch.setitem(app.config, name, value)

    with app.app_context():
        _send_email('sender@example.test', 'subject', 'body')

    assert server.call_args.kwargs == {'timeout': 7}


def test_a_mail_server_that_times_out_leaves_the_notification_to_send(
        app, files_store, file_record, monkeypatch):
    import app as app_module
    file_id = file_record(notify_on_open=True, notification_email='sender@example.test')
    monkeypatch.setattr(app_module, '_send_email', mock.Mock(side_effect=TimeoutError))

    with app.test_request_context():
        with pytest.raises(TimeoutError):
            app_module.send_open_notification_email(files_store.get_by_id(file_id))

    drop = files_store.get_by_id(file_id)
    assert drop['notification_sent_at'] is None
    assert drop['notification_claimed_at'] is None
    assert files_store.claim_notification_send(file_id) is True
