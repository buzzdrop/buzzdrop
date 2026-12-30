import pytest
import os
import re
from flask import url_for, session

import io
from urllib.parse import urlparse
from app import MEMO_MAX_LENGTH, SHARE_PROTOCOL_VERSION
from tokens import TOKEN_LABEL_MAX_LENGTH
from conftest import envelope
# Fixtures: 'app', 'client', 'db_instance', 'files_store' from conftest.py
# Test users from conftest.py: 'testuser:password:false', 'adminuser:adminpass:true'

def login_user(client, username, password):
    response = client.post(url_for('login'), data={'username': username, 'password': password, 'csrf_token': 'test-csrf-token'}, follow_redirects=True)
    with client.session_transaction() as session:
        session['csrf_token'] = 'test-csrf-token'
    return response

# Helper function to upload a file for a user (for testing index page listings)
def upload_file_for_user(client, app, files_store, filename, content, username_for_db_record):
    # Assumes client is already logged in as the user who can upload
    # username_for_db_record is the 'uploaded_by' field in the db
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
    # Make sure to use the logged-in client to POST
    response = client.post(url_for('upload_file'), data=file_data, content_type='multipart/form-data')

    # The row is the share this helper minted: query it by id. (The
    # multipart filename is no longer stored, so it cannot key the
    # lookup, #246.)
    file_info = files_store.get_by_id(file_id)
    return (file_info['id'], receipt.hex()) if file_info else (None, None)

def test_index_anonymous_user_is_sent_to_login(client):
    response = client.get(url_for('new_drop'))
    assert response.status_code == 302
    assert urlparse(response.headers['Location']).path == url_for('login')


def test_a_flash_set_before_the_redirect_shows_on_the_login_page(client):
    # A CSRF-refused POST /logout flashes 'Invalid request' and redirects to
    # `/`: the message must survive the extra hop to /login (#359). (A dead
    # /download link no longer flashes — it answers a bare 403, #240.)
    page = client.post(url_for('logout'), follow_redirects=True)

    assert page.request.path == url_for('login')
    assert 'Invalid request' in page.get_data(as_text=True)


def test_local_stylesheet_is_served(client):
    response = client.get('/static/css/app.css')
    assert response.status_code == 200
    assert b'.btn-primary' in response.data

def test_index_logged_in_user_no_files(client, app, db_instance):
    login_user(client, 'testuser', 'password')
    response = client.get(url_for('new_drop'))
    assert response.status_code == 200
    assert b'testuser' in response.data # Username badge in the header
    assert b'What are you sending?' in response.data # Composer, only on the upload form
    assert b'id="shared-password"' in response.data
    assert b'id="note-password"' not in response.data
    assert b'id="note-expiry"' not in response.data
    # No drops: the drop list is still a tab away (#491), and says it is empty.
    assert b'You have no drops yet.' in response.data
    # ...but the Collect half is there all the same (#410).
    assert b'id="dz-create-btn"' in response.data
    # And no shared files section means no "No files shared with you" text either.
    # Also, no "No files uploaded yet" text because the section itself is conditional.

def _mode_panels(html):
    """Which of the Send / Collect panels and tabs the page opens on (#410)."""
    def opening_tag(element_id):
        start = html.index(f'id="{element_id}"')
        return html[html.rindex('<', 0, start):html.index('>', start)]
    return {
        mode: {
            'selected': 'aria-selected="true"' in opening_tag(f'{mode}-mode-tab'),
            'hidden': ' hidden' in opening_tag(f'{mode}-mode-panel'),
        }
        for mode in ('send', 'collect')
    }


def test_index_opens_on_send_by_default(client, app, db_instance):
    login_user(client, 'testuser', 'password')
    html = client.get(url_for('new_drop')).data.decode('utf-8')

    assert _mode_panels(html) == {
        'send': {'selected': True, 'hidden': False},
        'collect': {'selected': False, 'hidden': True},
    }


def _view_panels(html):
    """Which of the four views (#491) the page opens on: tab selected, panel shown."""
    def opening_tag(element_id):
        start = html.index(f'id="{element_id}"')
        return html[html.rindex('<', 0, start):html.index('>', start)]
    return {
        view: {
            'selected': 'aria-selected="true"' in opening_tag(f'{view}-tab'),
            'hidden': ' hidden' in opening_tag(f'{view}-panel'),
        }
        for view in ('new-drop', 'drop-list', 'new-dropzone', 'dropzone-list')
    }


@pytest.mark.parametrize('endpoint, mode, view', [
    ('new_drop', 'send', 'new-drop'),
    ('drop_list', 'send', 'drop-list'),
    ('new_dropzone', 'collect', 'new-dropzone'),
    ('dropzone_list', 'collect', 'dropzone-list'),
])
def test_each_view_opens_at_its_own_address(client, app, db_instance, endpoint, mode, view):
    login_user(client, 'testuser', 'password')
    response = client.get(url_for(endpoint))
    assert response.status_code == 200
    html = response.data.decode('utf-8')

    assert _mode_panels(html)[mode] == {'selected': True, 'hidden': False}
    panels = _view_panels(html)
    assert panels[view] == {'selected': True, 'hidden': False}
    # The other view of the same half is there, out of sight.
    sibling = {'new-drop': 'drop-list', 'drop-list': 'new-drop',
               'new-dropzone': 'dropzone-list', 'dropzone-list': 'new-dropzone'}[view]
    assert panels[sibling] == {'selected': False, 'hidden': True}


def test_the_view_paths_name_what_they_hold(app):
    assert [url_for(e) for e in ('new_drop', 'drop_list', 'new_dropzone', 'dropzone_list')] == [
        '/drops/new', '/drops', '/dropzones/new', '/dropzones']


def test_the_front_door_is_the_new_drop_view(client, app, db_instance):
    login_user(client, 'testuser', 'password')
    response = client.get('/')
    assert response.status_code == 302
    assert response.headers['Location'] == '/drops/new'


@pytest.mark.parametrize('query, location', [
    # #410's links land on the new-dropzone view; the rest of the query rides along.
    ('mode=collect', '/dropzones/new'),
    ('mode=collect&shared_search=cet', '/dropzones/new?shared_search=cet'),
    ('mode=nonsense', '/drops/new'),
])
def test_an_old_mode_link_lands_on_its_view(client, app, db_instance, query, location):
    login_user(client, 'testuser', 'password')
    response = client.get(f'/?{query}')
    assert response.status_code == 302
    assert response.headers['Location'] == location


def test_a_plain_front_door_sends_a_visitor_to_login(client):
    # No anonymous landing page (#359), and nothing to come back to.
    response = client.get('/')
    assert response.status_code == 302
    assert response.headers['Location'] == url_for('login')


def test_the_list_counts_every_drop_even_when_empty(client, app, db_instance):
    login_user(client, 'testuser', 'password')
    html = client.get(url_for('drop_list')).data.decode('utf-8')

    assert 'id="drop-list-count" class="view-tab-count" data-view-count>0<' in html
    assert 'You have no drops yet.' in html


def test_a_collect_link_survives_the_login_hop(client):
    # A logged-out visitor opening /?mode=collect signs in and lands on
    # the new-dropzone view, not on the default new-drop one (#410, #491).
    response = client.get('/?mode=collect')
    assert response.status_code == 302
    assert response.headers['Location'] == '/dropzones/new'
    response = client.get('/dropzones/new')
    login_url = response.headers['Location']
    assert urlparse(login_url).path == url_for('login')

    response = client.post(login_url, data={'csrf_token': 'test-csrf-token', 'username': 'testuser', 'password': 'password'})
    assert response.status_code == 302
    assert response.headers['Location'] == '/dropzones/new'

    html = client.get(response.headers['Location']).data.decode('utf-8')
    assert _view_panels(html)['new-dropzone'] == {'selected': True, 'hidden': False}


# The page script checks these limits: maxlength counts UTF-16 units, so it
# would stop at half as many emoji as the server takes (#571, #572).
@pytest.mark.parametrize('path, label, longest', [
    ('/drops/new', 'id="shared-private-note"', MEMO_MAX_LENGTH),
    ('/dropzones/new', 'id="dz-memo"', MEMO_MAX_LENGTH),
    ('/users', 'aria-label="Token label"', TOKEN_LABEL_MAX_LENGTH),
])
def test_a_field_takes_no_more_than_the_server_keeps(client, path, label, longest):
    """The server's own limits: test_files.py, test_dropzones.py and test_api_token.py."""
    login_user(client, 'adminuser', 'adminpass')
    html = client.get(path).get_data(as_text=True)

    fields = [tag for tag in re.findall(r'<(?:input|textarea)\b[^>]*>', html) if label in tag]
    assert fields
    assert all(f'data-max-characters="{longest}"' in tag for tag in fields)
    assert not any('maxlength' in tag for tag in fields)


def test_login_ignores_a_next_that_leaves_the_site(client):
    response = client.post('/login?next=//evil.example/', data={'csrf_token': 'test-csrf-token', 'username': 'testuser', 'password': 'password'})
    assert response.status_code == 302
    assert urlparse(response.headers['Location']).netloc in ('', 'localhost')
    assert urlparse(response.headers['Location']).path == url_for('index')


def test_index_logged_in_user_uses_shared_controls_for_both_tabs(client, app, db_instance):
    login_user(client, 'testuser', 'password')
    response = client.get(url_for('new_drop'))
    assert response.status_code == 200

    html = response.data.decode('utf-8')
    assert 'id="file-tab"' in html
    assert 'id="text-tab"' in html
    assert html.count('id="share-action-btn"') == 1
    assert html.count('id="shared-password"') == 1
    assert html.count('id="shared-expiry"') == 1
    assert 'id="note-password"' not in html
    assert 'id="note-expiry"' not in html

def test_index_logged_in_user_with_own_files(client, app, files_store):
    login_user(client, 'testuser', 'password')

    file_id, _rc = upload_file_for_user(client, app, files_store, "my_document.txt", "Hello world", "testuser")
    assert file_id is not None

    response = client.get(url_for('new_drop'))
    assert response.status_code == 200
    assert b'Your drops' in response.data # This section title should now appear
    # The stored name is a neutral label (#246): the list titles the drop
    # "File · HH:MM", and the real filename is nowhere on the page.
    assert 'File \u00b7'.encode() in response.data
    assert b'my_document.txt' not in response.data
    assert b'id="shared-files-search"' in response.data
    assert b'id="shared-files-sort"' in response.data
    assert b'value="uploaded:desc" selected' in response.data
    assert b'data-uploaded-at=' in response.data
    assert b'data-expiry-at=' in response.data
    assert b'data-downloaded-at=' in response.data
    assert b'id="shared-files-prev"' in response.data
    assert b'id="shared-files-next"' in response.data
    assert response.headers['Cache-Control'] == 'no-store'
    # The "Shared With Me" section is missing in the template, so no assertions for it or its placeholders.

def test_user_file_status_endpoint_returns_only_owned_file_statuses(client, app, files_store):
    login_user(client, 'testuser', 'password')
    for index in range(6):
        files_store.insert({
            'id': f'file-{index}',
            'original_name': f'file-{index}.txt',
            'path': f'/fake/file-{index}',
            'uploaded_by': 'testuser',
            'created_at': '2025-01-01T12:00:00',
            'downloaded_at': None,
            'status': 'active',
        })

    files_store.update_fields('file-5', {'downloaded_at': '2025-01-02T11:00:00.000000+00:00'})
    files_store.insert({
        'id': 'another-users-file',
        'uploaded_by': 'adminuser',
        'status': 'active',
    })

    response = client.get(url_for('user_file_statuses', id=['file-5', 'another-users-file']))

    assert response.status_code == 200
    assert response.headers['Cache-Control'] == 'no-store'
    status = response.json['files'][0]
    assert status == {
        'id': 'file-5',
        'status': 'active',
        'status_key': 'downloaded',
        'status_display': 'Opened',
        'downloaded_at': '2025-01-02 11:00:00 UTC',
        'downloaded_at_iso': '2025-01-02T11:00:00+00:00',
        'downloaded_by_ip': None,
    }


def test_user_file_status_endpoint_stays_english_for_a_polish_page(client, app, files_store):
    """JSON stays English: the page names a status by its key."""
    login_user(client, 'testuser', 'password')
    files_store.insert({
        'id': 'file-1', 'original_name': 'file-1.txt', 'path': '/fake/file-1',
        'uploaded_by': 'testuser', 'created_at': '2025-01-01T12:00:00.000000+00:00',
        'downloaded_at': '2025-01-02T11:00:00.000000+00:00', 'status': 'active',
    })

    response = client.get(url_for('user_file_statuses', id=['file-1']), headers={'Accept-Language': 'pl'})

    status = response.json['files'][0]
    assert (status['status_key'], status['status_display']) == ('downloaded', 'Opened')

def test_index_logged_in_user_sees_own_private_note(client, app, files_store):
    login_user(client, 'testuser', 'password')

    import secrets
    import uuid
    file_id = str(uuid.uuid4())
    files_store.create_key_share(
        file_id, secrets.token_hex(32), created_by='testuser')
    response = client.post(
        url_for('upload_file'),
        data={
            'file': (io.BytesIO(envelope(b"Hello world")), "noted_document.txt"),
            'private_note': 'haslo do wordpressa',
            'file_id': file_id,
            'key_verifier': 'cc' * 32,
            'receipt_hash': 'aa' * 32,
            'protocol': SHARE_PROTOCOL_VERSION,
            'csrf_token': 'test-csrf-token',
        },
        content_type='multipart/form-data',
        follow_redirects=False
    )
    assert response.status_code == 200

    response = client.get(url_for('new_drop'))
    assert response.status_code == 200
    # The memo is the drop's title now; the filename never appears (#246).
    assert b'noted_document.txt' not in response.data
    assert b'haslo do wordpressa' in response.data

def test_index_logged_in_user_with_shared_files(client, app, files_store):
    # NOTE: The current index.html template does NOT display files shared with the user.
    # This test will need to be adjusted if/when the template is fixed.
    # For now, we test that the shared file does NOT appear, as per current template.
    shared_file_id = "shared_file_uuid"
    files_store.insert({
        'id': shared_file_id,
        'original_name': 'shared_document.pdf',
        'path': '/fake/path/shared_document.pdf',
        'uploaded_by': 'adminuser',
        'shared_with': ['testuser'],
        'created_at': '2023-01-01T12:00:00'
    })

    login_user(client, 'testuser', 'password')

    response = client.get(url_for('new_drop'))
    assert response.status_code == 200
    # Assert that the shared file is NOT visible due to template limitation
    assert b'shared_document.pdf' not in response.data
    assert b'(by adminuser)' not in response.data
    # Check that user's own files section (if they had any) would still be there or absent if none.
    assert b'You have no drops yet.' in response.data # testuser has no files of their own here

def test_manage_users_page_for_admin(client, app, db_instance):
    login_user(client, 'adminuser', 'adminpass')

    with app.app_context():
        from tokens import generate_api_token
        generate_api_token('testuser')

    response = client.get(url_for('manage_users'))
    assert response.status_code == 200
    assert b'User management' in response.data # Page title from users.html
    assert b'Active API tokens' in response.data
    assert b'Revoke' in response.data
    assert b'name="csrf_token"' in response.data

    assert b'testuser' in response.data
    # From users.html: <span class="px-2 inline-flex text-xs leading-5 font-semibold rounded-full bg-gray-100 text-gray-800">User</span>
    assert b'User' in response.data # Role for testuser

    assert b'adminuser' in response.data
    # From users.html: <span class="px-2 inline-flex text-xs leading-5 font-semibold rounded-full bg-green-100 text-green-800">Admin</span>
    assert b'Admin' in response.data # Role for adminuser

    # Check that literal passwords from config are not displayed
    assert b'testuser:password:false' not in response.data # Raw config string
    assert b'adminuser:adminpass:true' not in response.data # Raw config string
    # The import map lists module URLs such as lib/one-click-link.js, and
    # the page strings hold the copy announcements ('Password copied to
    # clipboard.'); neither carries user data, so the bare-word check skips
    # both.
    page = re.sub(rb'<script (?:type="importmap"|id="page-strings-json" type="application/json")>.*?</script>',
                  b'', response.data, flags=re.S)
    assert b'password' not in page # The literal string 'password'
    assert b'adminpass' not in response.data # The literal string 'adminpass'


def test_manage_users_token_without_times_shows_no_none(client, app, db_instance):
    """A token row with no created_at has no expiry either (it never
    expires), and no label: its cells read dashes and Never, not Python's
    None."""
    login_user(client, 'adminuser', 'adminpass')
    with app.app_context():
        from app import get_backend
        get_backend().tokens.insert({
            'token_hash': 'ef' * 32,
            'username': 'testuser',
            'created_at': None,
            'last_used_at': None,
        })

    response = client.get(url_for('manage_users'))
    assert response.status_code == 200
    row = re.search(rb'<tbody>.*?</tbody>', response.data, flags=re.S).group(0)
    cells = [re.sub(rb'\s+', b' ', cell).strip()
             for cell in re.findall(rb'<td[^>]*>(.*?)</td>', row, flags=re.S)[:4]]
    assert cells == ['—'.encode(), '—'.encode(), b'Never', b'Never']

# Removing placeholder tests as the template logic for empty lists is different
# (it omits the section rather than showing a placeholder message within the section)
# The test_index_logged_in_user_no_files already covers the "no files" scenario by asserting absence of the section.

# Removing the duplicated test_manage_users_page_passwords_not_exposed
# The refined test_manage_users_page_for_admin covers the necessary checks.


def test_index_lists_own_files_newest_upload_first(client, app, files_store):
    """The list's default sort is Uploaded (newest); the server renders that
    order too, so the page reads right before (or without) the page script."""
    login_user(client, 'testuser', 'password')
    for file_id, created_at in (('b-older', '2025-01-01T12:00:00'),
                                ('a-newer', '2025-01-03T12:00:00'),
                                ('c-middle', '2025-01-02T12:00:00')):
        files_store.insert({
            'id': file_id,
            # The stored label is neutral (#246): a memo titles the row.
            'original_name': 'File',
            'private_note': f'{file_id}.txt',
            'path': f'/fake/{file_id}',
            'uploaded_by': 'testuser',
            'created_at': created_at,
            'status': 'active',
        })

    html = client.get(url_for('new_drop')).data.decode()

    assert html.index('a-newer.txt') < html.index('c-middle.txt') < html.index('b-older.txt')
    assert re.search(r'<div id="shared-files-pagination"[^>]*\bhidden\b', html)
