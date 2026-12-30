import base64
from markupsafe import escape
import pytest
from flask import url_for

from app import _ENVELOPE_MAGIC, _ENVELOPE_PREFIX_LENGTH, MIN_BLOB_LENGTH, SHARE_PROTOCOL_VERSION

from unittest import mock
from conftest import envelope

def login_user(client, username, password):
    """Helper function to log in a user."""
    response = client.post(url_for('login'), data={'username': username, 'password': password, 'csrf_token': 'test-csrf-token'}, follow_redirects=True)
    with client.session_transaction() as session:
        session['csrf_token'] = 'test-csrf-token'
    return response

def upload_note(client, files_store, data=None, headers=None, xhr=True):
    """Upload a text note through the mandatory two-phase key-release flow.

    The response gets a ``.receipt`` attribute — the hex receipt matching
    the uploaded ``receipt_hash`` — for /report_decryption tests.
    """
    import hashlib
    import secrets
    import uuid
    file_id = str(uuid.uuid4())
    receipt = secrets.token_bytes(32)
    files_store.create_key_share(file_id, secrets.token_hex(32), created_by='testuser')
    form = {
        'note_text': base64.b64encode(envelope(b"Test note")).decode('utf-8'),
        'type': 'text',
        'file_id': file_id,
        'key_verifier': 'cc' * 32,
        'receipt_hash': hashlib.sha256(receipt).hexdigest(),
        'protocol': SHARE_PROTOCOL_VERSION,
        'csrf_token': 'test-csrf-token',
    }
    form.update(data or {})
    if headers is None:
        headers = {'X-Requested-With': 'XMLHttpRequest'} if xhr else {}
    response = client.post(
        url_for('upload_file'),
        data=form,
        follow_redirects=False,
        headers=headers,
    )
    response.receipt = receipt.hex()
    return response

def test_upload_text_note_requires_login(client):
    """Test that uploading a text note requires authentication."""
    # Mock encrypted text data (base64 encoded)
    mock_encrypted = base64.b64encode(envelope(b"mock encrypted data")).decode('utf-8')
    data = {
        'note_text': mock_encrypted,
        'type': 'text'
    }
    response = client.post(url_for('upload_file'), data=data, follow_redirects=False)
    assert response.status_code == 401
    assert response.get_json()['code'] == 'login_required'

def test_upload_text_note_success(client, app, files_store):
    """Test successful text note upload."""
    login_user(client, 'testuser', 'password')

    # Simulate encrypted text (base64 encoded)
    test_text = envelope(b"This is a secret text note")
    mock_encrypted = base64.b64encode(test_text).decode('utf-8')

    response = upload_note(client, files_store, data={'note_text': mock_encrypted})

    assert response.status_code == 200
    json_data = response.get_json()
    assert 'file_id' in json_data
    assert 'share_link' in json_data
    assert json_data['type'] == 'text'

    # Verify database entry

    note_info = files_store.get_by_id(json_data['file_id'])
    assert note_info is not None
    assert note_info['type'] == 'text'
    assert note_info['original_name'] == 'Secret Note'
    assert note_info['uploaded_by'] == 'testuser'
    assert note_info['status'] == 'active'

def test_upload_text_note_with_expiry(client, app, files_store):
    """Test text note upload with expiry date."""
    login_user(client, 'testuser', 'password')

    mock_encrypted = base64.b64encode(envelope(b"Expiring note")).decode('utf-8')
    expiry_date = '2099-12-31T23:59+01:00'

    response = upload_note(
        client, files_store,
        data={'note_text': mock_encrypted, 'expiry': expiry_date},
    )

    assert response.status_code == 200
    json_data = response.get_json()


    note_info = files_store.get_by_id(json_data['file_id'])
    assert note_info is not None
    assert note_info['expiry_at'] is not None
    assert '2099-12-31' in note_info['expiry_at']

def test_upload_text_note_stores_private_note(client, files_store):
    """Test text note upload stores a memo for the sender."""
    login_user(client, 'testuser', 'password')

    response = upload_note(
        client, files_store,
        data={'private_note': 'Password for the ZIP'},
    )

    assert response.status_code == 200


    note_info = files_store.get_by_id(response.get_json()['file_id'])
    assert note_info is not None
    assert note_info['private_note'] == 'Password for the ZIP'

def test_upload_keeps_the_salt_of_the_shortest_envelope(client, files_store):
    """The salt rides on the share row, read off the blob after its magic.
    Anything shorter is refused (#577, #590): test_error_codes.py."""
    login_user(client, 'testuser', 'password')
    salt = b'\xab' * (_ENVELOPE_PREFIX_LENGTH - len(_ENVELOPE_MAGIC))
    blob = _ENVELOPE_MAGIC + salt + b'\0' * (MIN_BLOB_LENGTH - _ENVELOPE_PREFIX_LENGTH)

    response = upload_note(client, files_store,
                           data={'note_text': base64.b64encode(blob).decode()})

    assert response.status_code == 200
    share = files_store.get_key_share(response.get_json()['file_id'])
    assert share['salt'] == salt.hex()


def test_view_text_note_shows_correct_template(client, app, files_store):
    """Test that viewing a text note shows the correct template with text type."""
    login_user(client, 'testuser', 'password')

    # Upload a text note first
    response = upload_note(client, files_store)
    note_id = response.get_json()['file_id']

    # View the note (confirm page) — the unauthenticated recipient sees
    # the note's label.
    response = client.get(url_for('view_file', file_id=note_id))
    assert response.status_code == 200
    assert b'A secret note' in response.data
    assert b'Ready to view?' in response.data
    assert b'This note can be opened once.' in response.data
    assert b'If the sender shared the password separately' in response.data
    assert b'id="password-hint"' in response.data

def test_confirm_view_text_note(client, app, files_store, csrf_form_data):
    """Test the confirm view page for text notes."""
    login_user(client, 'testuser', 'password')

    # Upload a text note first
    response = upload_note(client, files_store)
    note_id = response.get_json()['file_id']

    # Confirm view
    response = client.post(url_for('confirm_view_file', file_id=note_id), data=csrf_form_data())
    assert response.status_code == 200
    assert b'Decrypt and view' in response.data
    # File type travels via the view-config-json data island (CSP-safe),
    # not an inline window.* script.
    assert b'"fileType": "text"' in response.data
    assert b'text-display' in response.data  # Text display div should be present

def test_text_note_type_field_in_database(client, app, files_store):
    """Test that text notes have correct type field in database."""
    login_user(client, 'testuser', 'password')

    # Upload text note
    response = upload_note(client, files_store)
    note_id = response.get_json()['file_id']

    # Check database

    note_info = files_store.get_by_id(note_id)
    assert note_info['type'] == 'text'

    # Compare with regular file upload
    import io
    import secrets
    import uuid
    file_id = str(uuid.uuid4())
    files_store.create_key_share(file_id, secrets.token_hex(32), created_by='testuser')
    file_response = client.post(
        url_for('upload_file'),
        data={
            'file': (io.BytesIO(envelope(b"test content")), "test.txt"),
            'file_id': file_id,
            'key_verifier': 'cc' * 32,
            'receipt_hash': 'aa' * 32,
            'protocol': SHARE_PROTOCOL_VERSION,
            'csrf_token': 'test-csrf-token',
        },
        content_type='multipart/form-data',
        follow_redirects=False
    )
    # Extract file_id from response
    assert file_response.status_code == 200

    # Get the most recent file that's not the note
    all_files = files_store.all()
    file_upload = [f for f in all_files if f['id'] != note_id][0]
    assert file_upload['type'] == 'file'

def test_text_note_success_page(client, app, files_store):
    """Test that success page shows correct message for text notes."""
    login_user(client, 'testuser', 'password')

    mock_encrypted = base64.b64encode(envelope(b"Test note")).decode('utf-8')

    # Post without AJAX to get HTML response
    response = upload_note(client, files_store, xhr=False)

    assert response.status_code == 200
    assert b'Note is in the hive' in response.data
    assert b'The note opens once, when the recipient enters the password' in response.data

def test_text_note_deletion_after_view(client, app, files_store, claim_ticket):
    """Test that text note is marked as downloaded after viewing."""
    login_user(client, 'testuser', 'password')

    # Upload text note
    response = upload_note(client, files_store)
    note_id = response.get_json()['file_id']

    # Download the note — with the ticket its /release minted
    from conftest import ticket_headers
    response = client.get(url_for('download_file', file_id=note_id),
                          headers=ticket_headers(claim_ticket(note_id)))
    assert response.status_code == 200

    # Verify it's marked as downloaded

    note_info = files_store.get_by_id(note_id)
    assert note_info['downloaded_at'] is not None

    # Try to view again - should fail
    response = client.get(url_for('view_file', file_id=note_id))
    assert response.status_code == 404  # The uniform dead-link page

def test_delete_text_note_before_view(client, app, files_store, csrf_form_data):
    """Test manual deletion of text note before it's viewed."""
    login_user(client, 'testuser', 'password')

    # Upload text note
    response = upload_note(client, files_store)
    note_id = response.get_json()['file_id']

    # Delete the note
    response = client.post(url_for('delete_file', file_id=note_id), data=csrf_form_data(), follow_redirects=True)
    assert response.status_code == 200

    # Verify it's removed from database

    note_info = files_store.get_by_id(note_id)
    assert note_info is None

def test_text_note_empty_content(client, app, key_share):
    """Test that empty text note is rejected."""
    login_user(client, 'testuser', 'password')

    # Try to upload empty note
    file_id, _h = key_share()
    data = {
        'note_text': '',
        'type': 'text',
        'file_id': file_id,
        'key_verifier': 'cc' * 32,
            'receipt_hash': 'aa' * 32,
            'protocol': SHARE_PROTOCOL_VERSION,
            'csrf_token': 'test-csrf-token',
    }

    response = client.post(
        url_for('upload_file'),
        data=data,
        follow_redirects=False
    )

    # Should redirect back to index or show error
    # Since note_text is empty, the backend will skip text note handling
    # and fall through to file upload logic which will fail
    assert response.status_code in [302, 400]

def test_report_decryption_for_text_note(client, app, files_store):
    """Test reporting decryption success for text notes."""
    login_user(client, 'testuser', 'password')

    # Upload text note
    response = upload_note(client, files_store)
    note_id = response.get_json()['file_id']
    receipt = response.receipt

    # Report decryption success — the receipt proves the decrypt happened
    response = client.post(
        url_for('report_decryption', file_id=note_id),
        json={'success': True, 'receipt': receipt}
    )
    assert response.status_code == 200

    # Verify in database

    note_info = files_store.get_by_id(note_id)
    assert note_info['decryption_success'] is True


def test_report_decryption_for_text_note_sends_failed_notification(client, app, files_store, monkeypatch, claim_ticket):
    """Test reporting a failed decryption sends one notification for text notes."""
    monkeypatch.setenv('FLASK_USER_1', 'testuser:password:false:testuser@example.com')
    from auth import get_users
    get_users.cache_clear()
    login_user(client, 'testuser', 'password')
    app.config.update({
        'SMTP_HOST': 'smtp.example.com',
        'SMTP_FROM_EMAIL': 'buzzdrop@example.com',
    })
    sent_messages = []
    monkeypatch.setattr('app._send_email', lambda recipient, subject, body: sent_messages.append((recipient, subject, body)))

    response = upload_note(client, files_store, data={'notify_on_open': 'true'})
    note_id = response.get_json()['file_id']

    from conftest import ticket_headers
    ticket = claim_ticket(note_id)
    client.get(url_for('download_file', file_id=note_id),
               headers=ticket_headers(ticket))

    for _ in range(2):
        response = client.post(
            url_for('report_decryption', file_id=note_id),
            json={'success': False, 'ticket': ticket}
        )
        assert response.status_code == 200

    assert len(sent_messages) == 1
    assert sent_messages[0][0] == 'testuser@example.com'
    assert sent_messages[0][1] == 'Buzzdrop note opened'
    body = sent_messages[0][2]
    assert 'Your drop was opened, but it could not be decrypted.' in body
    assert 'send the drop again' in body
    assert 'Decryption status: failed' in body


def test_text_note_notifications_can_use_verified_account_email(client, app, files_store, monkeypatch, claim_ticket):
    login_user(client, 'testuser', 'password')
    app.config.update({
        'SMTP_HOST': 'smtp.example.com',
        'SMTP_FROM_EMAIL': 'buzzdrop@example.com',
    })
    monkeypatch.setenv('FLASK_USER_1', 'testuser:password:false:testuser@example.com')
    from auth import get_users
    get_users.cache_clear()

    sent_messages = []
    monkeypatch.setattr('app._send_email', lambda recipient, subject, body: sent_messages.append((recipient, subject, body)))

    response = upload_note(client, files_store, data={'notify_on_open': 'true'})
    note_id = response.get_json()['file_id']

    from conftest import ticket_headers
    client.get(url_for('download_file', file_id=note_id),
               headers=ticket_headers(claim_ticket(note_id)))
    response = client.post(
        url_for('report_decryption', file_id=note_id),
        json={'success': True, 'receipt': response.receipt}
    )

    assert response.status_code == 200
    assert len(sent_messages) == 1
    assert sent_messages[0][0] == 'testuser@example.com'


def test_success_route_shows_note_wording_after_xhr_upload(client, app, files_store):
    """The browser flow redirects to /success/<id>; it must say "Note" (#188)."""
    login_user(client, 'testuser', 'password')
    file_id = upload_note(client, files_store).get_json()['file_id']

    response = client.get(url_for('upload_success', file_id=file_id))

    assert response.status_code == 200
    assert b'Note is in the hive' in response.data
    assert b'The note opens once' in response.data


def test_success_route_shows_file_wording_for_files(client, app, key_release_upload):
    login_user(client, 'testuser', 'password')
    file_id, _h, _receipt, upload = key_release_upload()
    assert upload.status_code == 200

    response = client.get(url_for('upload_success', file_id=file_id))

    assert response.status_code == 200
    assert b'File is in the hive' in response.data
    assert b'The file downloads once' in response.data


def test_success_route_unknown_id_is_no_such_drop(client, app):
    login_user(client, 'testuser', 'password')

    response = client.get(url_for('upload_success', file_id='no-such-id'), follow_redirects=True)

    assert response.request.path == url_for('new_drop')
    assert str(escape("There's no such drop")) in response.get_data(as_text=True)
    assert b'is in the hive' not in response.data


def test_success_route_says_no_such_drop_in_the_page_language(client):
    login_user(client, 'testuser', 'password')

    response = client.get(url_for('upload_success', file_id='nonexistentid'),
                          headers={'Accept-Language': 'pl'}, follow_redirects=True)

    assert response.request.path == url_for('new_drop')
    assert 'Nie ma takiej przesyłki' in response.get_data(as_text=True)


def test_success_route_hides_other_users_share(client, app, files_store):
    login_user(client, 'testuser', 'password')
    file_id = upload_note(client, files_store).get_json()['file_id']
    other = app.test_client()
    with other.session_transaction() as session:
        session['csrf_token'] = 'test-csrf-token'
    login_user(other, 'adminuser', 'adminpass')

    response = other.get(url_for('upload_success', file_id=file_id), follow_redirects=True)

    assert response.request.path == url_for('new_drop')
    assert str(escape("There's no such drop")) in response.get_data(as_text=True)
    assert b'is in the hive' not in response.data


def test_success_route_says_no_such_drop_for_other_users_share_in_the_page_language(
        client, app, files_store):
    login_user(client, 'testuser', 'password')
    file_id = upload_note(client, files_store).get_json()['file_id']
    other = app.test_client()
    with other.session_transaction() as session:
        session['csrf_token'] = 'test-csrf-token'
    login_user(other, 'adminuser', 'adminpass')

    response = other.get(url_for('upload_success', file_id=file_id),
                         headers={'Accept-Language': 'pl'}, follow_redirects=True)

    assert response.request.path == url_for('new_drop')
    assert 'Nie ma takiej przesyłki' in response.get_data(as_text=True)


def test_success_route_says_the_drop_was_opened(client, app, files_store, claim_ticket):
    """An already-opened drop has no live link to celebrate (#233). It is
    the sender's own, so /success says it was opened rather than
    pretending it isn't there."""
    login_user(client, 'testuser', 'password')
    file_id = upload_note(client, files_store).get_json()['file_id']

    from conftest import ticket_headers
    client.get(url_for('download_file', file_id=file_id),
               headers=ticket_headers(claim_ticket(file_id)))

    opened = client.get(url_for('upload_success', file_id=file_id), follow_redirects=True)

    assert opened.request.path == url_for('new_drop')
    assert 'This drop has already been opened.' in opened.get_data(as_text=True)
    assert b'is in the hive' not in opened.data
