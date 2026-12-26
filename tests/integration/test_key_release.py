"""
Integration tests for server-gated key release .

Covers the two-phase upload (/upload/begin + /upload carrying
file_id/key_verifier/receipt_hash) and the one-time /release endpoint:
verifier checks, atomic attempt counting, lockout/burn policy, owner
binding, and expiry destroying the share.
"""
import io
import os
from datetime import timedelta

import pytest
from flask import url_for
from werkzeug.datastructures import MultiDict

from app import _KEY_MATERIAL_HEX_LENGTH, SHARE_PROTOCOL_VERSION
from conftest import TICK, envelope, import_buzz

# Fixtures: 'app', 'client', 'db_instance', 'files_store' from conftest.py
# Test users from conftest.py: 'testuser:password:false', 'adminuser:adminpass:true'

def login_user(client, username='testuser', password='password'):
    # /login ignores a POST while a session is active (#404), so switching
    # accounts mid-test starts by clearing the old session.
    with client.session_transaction() as session:
        session.clear()
        session['csrf_token'] = 'test-csrf-token'
    response = client.post(
        url_for('login'),
        data={'username': username, 'password': password, 'csrf_token': 'test-csrf-token'},
        follow_redirects=True,
    )
    with client.session_transaction() as session:
        session['csrf_token'] = 'test-csrf-token'
    return response


def _clear_csrf(client):
    """Remove the seeded session CSRF token — simulate a forged request."""
    with client.session_transaction() as session:
        session.pop('csrf_token', None)


def _bound_share(files_store, file_record, file_id='file-1', h='aa' * 32, v='bb' * 32):
    """Persist a complete key share + file record, return (file_id, h, v)."""
    file_record(file_id)
    files_store.create_key_share(file_id, h)
    files_store.bind_key_verifier(file_id, v)
    return file_id, h, v


def _key_release_upload(client, filename='key-release.txt', content=b'encrypted blob'):
    """Drive the full two-phase upload; returns (file_id, h, receipt_hex, upload_response)."""
    import hashlib
    import secrets
    begin = client.post(
        url_for('upload_begin'),
        data={'protocol': SHARE_PROTOCOL_VERSION},
        headers={'X-Requested-With': 'XMLHttpRequest',
                      'X-CSRF-Token': 'test-csrf-token'},
    )
    assert begin.status_code == 200
    file_id = begin.get_json()['file_id']
    h = begin.get_json()['h']
    receipt = secrets.token_bytes(32)

    finish = client.post(
        url_for('upload_file'),
        data={
            'file': (io.BytesIO(envelope(content)), filename),
            'file_id': file_id,
            'key_verifier': 'cc' * 32,
            'receipt_hash': hashlib.sha256(receipt).hexdigest(),
            'protocol': SHARE_PROTOCOL_VERSION,
            'csrf_token': 'test-csrf-token',
        },
        content_type='multipart/form-data',
        headers={'X-Requested-With': 'XMLHttpRequest',
                      'X-CSRF-Token': 'test-csrf-token'},
    )
    return file_id, h, receipt.hex(), finish


# ---------------------------------------------------------------------------
# /upload/begin
# ---------------------------------------------------------------------------

def test_upload_begin_requires_auth(client):
    response = client.post(url_for('upload_begin'))
    assert response.status_code == 401
    assert response.get_json()['code'] == 'login_required'


def test_upload_begin_requires_csrf_on_session(client):
    """A session-authed POST without a CSRF token is forge-proof: 403."""
    login_user(client)
    _clear_csrf(client)
    response = client.post(
        url_for('upload_begin'),
        headers={'X-Requested-With': 'XMLHttpRequest'},
    )
    assert response.status_code == 403
    assert response.get_json()['error'] == 'CSRF validation failed'


def test_upload_begin_bearer_exempt_from_csrf(client):
    """Bearer API clients are CSRF-immune — cross-site requests cannot
    set the Authorization header, so no token is required."""
    from tokens import generate_api_token
    token = generate_api_token('testuser')
    response = client.post(
        url_for('upload_begin'),
        data={'protocol': SHARE_PROTOCOL_VERSION},
        headers={'Authorization': f'Bearer {token}'},
    )
    assert response.status_code == 200
    assert 'h' in response.get_json()


def test_upload_begin_returns_pending_share(client, files_store):
    login_user(client)
    response = client.post(
        url_for('upload_begin'),
        data={'protocol': SHARE_PROTOCOL_VERSION},
        headers={'X-Requested-With': 'XMLHttpRequest',
                      'X-CSRF-Token': 'test-csrf-token'},
    )
    assert response.status_code == 200
    body = response.get_json()
    assert body['file_id']
    assert len(body['h']) == 64

    share = files_store.get_key_share(body['file_id'])
    assert share['h'] == body['h']
    assert share['v'] is None
    assert share['released_at'] is None
    # No files row yet — the record is created by the finish call.
    assert files_store.get_by_id(body['file_id']) is None


def test_upload_begin_names_the_share_protocol(client):
    """The response names the share-protocol version the app speaks
    (#346), so a client can fail fast when it stops matching."""
    login_user(client)
    response = client.post(
        url_for('upload_begin'),
        data={'protocol': SHARE_PROTOCOL_VERSION},
        headers={'X-Requested-With': 'XMLHttpRequest',
                      'X-CSRF-Token': 'test-csrf-token'},
    )
    assert response.status_code == 200
    assert response.get_json()['protocol'] == SHARE_PROTOCOL_VERSION


def test_upload_begin_refuses_a_declared_mismatch(client):
    """A client declaring a share protocol the server doesn't speak is
    refused before a share mints — no file_id, no dangling H (#346)."""
    login_user(client)
    response = client.post(
        url_for('upload_begin'),
        data={'protocol': SHARE_PROTOCOL_VERSION + 'x'},
        headers={'X-Requested-With': 'XMLHttpRequest',
                      'X-CSRF-Token': 'test-csrf-token'},
    )
    assert response.status_code == 400
    body = response.get_json()
    assert body['code'] == 'protocol_mismatch'
    assert body['protocol'] == SHARE_PROTOCOL_VERSION
    assert 'file_id' not in body


def test_upload_begin_refuses_an_undeclared_request(client):
    """Silence isn't a bypass: a missing ``protocol`` field is refused
    the same as a mismatched one (#346)."""
    login_user(client)
    response = client.post(
        url_for('upload_begin'),
        headers={'X-Requested-With': 'XMLHttpRequest',
                      'X-CSRF-Token': 'test-csrf-token'},
    )
    assert response.status_code == 400
    assert response.get_json()['code'] == 'protocol_mismatch'


def test_upload_refuses_a_declared_mismatch(client):
    """/upload runs the same check (#346): a declared-incompatible client
    stops before the share binds."""
    login_user(client)
    response = client.post(
        url_for('upload_file'),
        data={'protocol': SHARE_PROTOCOL_VERSION + 'x',
              'file': (io.BytesIO(b'blob'), 'x.txt')},
        content_type='multipart/form-data',
        headers={'X-Requested-With': 'XMLHttpRequest',
                      'X-CSRF-Token': 'test-csrf-token'},
    )
    assert response.status_code == 400
    assert response.get_json()['code'] == 'protocol_mismatch'


def _post_with_protocol(client, route, form):
    """POST to /upload/begin or /upload with the given protocol form fields."""
    headers = {'X-Requested-With': 'XMLHttpRequest',
               'X-CSRF-Token': 'test-csrf-token'}
    if route == 'upload_begin':
        return client.post(url_for(route), data=form, headers=headers)
    if isinstance(form, dict):
        form = {**form, 'file': (io.BytesIO(b'blob'), 'x.txt')}
    else:
        form = MultiDict(list(form) + [('file', (io.BytesIO(b'blob'), 'x.txt'))])
    return client.post(
        url_for(route), data=form, content_type='multipart/form-data',
        headers=headers)


@pytest.mark.parametrize('route', ['upload_begin', 'upload_file'])
@pytest.mark.parametrize('declared', [
    '',
    SHARE_PROTOCOL_VERSION.swapcase(),
    ' ' + SHARE_PROTOCOL_VERSION,
    SHARE_PROTOCOL_VERSION + ' ',
])
def test_refuses_a_protocol_that_is_not_the_exact_version(client, route, declared):
    """Empty, differently cased or padded declarations are mismatches
    (#346): the check is an exact comparison, nothing is normalised."""
    login_user(client)
    response = _post_with_protocol(client, route, {'protocol': declared})
    assert response.status_code == 400
    assert response.get_json()['code'] == 'protocol_mismatch'


@pytest.mark.parametrize('route', ['upload_begin', 'upload_file'])
@pytest.mark.parametrize('first_wins', [True, False])
def test_a_duplicated_protocol_takes_the_first_value(client, route, first_wins):
    """A request declaring ``protocol`` twice is judged by the first one
    (#346): ``request.form.get`` reads the first occurrence, which this
    pins. The second value never gets a say."""
    login_user(client)
    wrong = SHARE_PROTOCOL_VERSION + 'x'
    versions = [SHARE_PROTOCOL_VERSION, wrong] if first_wins else [wrong, SHARE_PROTOCOL_VERSION]
    form = MultiDict([('protocol', version) for version in versions])
    response = _post_with_protocol(client, route, form)
    if first_wins:
        assert response.get_json().get('code') != 'protocol_mismatch'
    else:
        assert response.status_code == 400
        assert response.get_json()['code'] == 'protocol_mismatch'


# ---------------------------------------------------------------------------
# /upload finish (key-release fields)
# ---------------------------------------------------------------------------

def test_key_release_upload_binds_verifier(client, files_store):
    login_user(client)
    file_id, _h, _rcpt, finish = _key_release_upload(client)
    assert finish.status_code == 200
    assert finish.get_json()['file_id'] == file_id

    share = files_store.get_key_share(file_id)
    assert share['v'] == 'cc' * 32
    file_info = files_store.get_by_id(file_id)
    assert file_info is not None
    assert file_info['uploaded_by'] == 'testuser'


def test_key_release_upload_rejects_unknown_share(client, files_store):
    login_user(client)
    response = client.post(
        url_for('upload_file'),
        data={
            'file': (io.BytesIO(envelope(b'blob')), 'x.txt'),
            'file_id': 'does-not-exist',
            'key_verifier': 'cc' * 32,
            'receipt_hash': 'aa' * 32,
            'protocol': SHARE_PROTOCOL_VERSION,
            'csrf_token': 'test-csrf-token',
        },
        content_type='multipart/form-data',
        headers={'X-Requested-With': 'XMLHttpRequest',
                      'X-CSRF-Token': 'test-csrf-token'},
    )
    assert response.status_code == 409


def test_key_release_upload_rejects_finalized_share(client, files_store):
    login_user(client)
    file_id, _h, _rcpt, finish = _key_release_upload(client)
    assert finish.status_code == 200

    second = client.post(
        url_for('upload_file'),
        data={
            'file': (io.BytesIO(envelope(b'blob2')), 'y.txt'),
            'file_id': file_id,
            'key_verifier': 'dd' * 32,
            'receipt_hash': 'aa' * 32,
            'protocol': SHARE_PROTOCOL_VERSION,
            'csrf_token': 'test-csrf-token',
        },
        content_type='multipart/form-data',
        headers={'X-Requested-With': 'XMLHttpRequest',
                      'X-CSRF-Token': 'test-csrf-token'},
    )
    assert second.status_code == 409


def test_key_release_upload_rejects_partial_handshake(client):
    login_user(client)
    csrf = 'test-csrf-token'
    for data in (
        {'file': (io.BytesIO(b'b'), 'x.txt'), 'file_id': 'abc',
         'protocol': SHARE_PROTOCOL_VERSION, 'csrf_token': csrf},
        {'file': (io.BytesIO(b'b'), 'x.txt'), 'key_verifier': 'cc' * 32,
         'protocol': SHARE_PROTOCOL_VERSION, 'csrf_token': csrf},
        {'file': (io.BytesIO(b'b'), 'x.txt'),
         'file_id': 'abc', 'key_verifier': 'not-hex', 'protocol': SHARE_PROTOCOL_VERSION,
         'csrf_token': csrf},
        # Key material of any other length.
        *({'file': (io.BytesIO(b'b'), 'x.txt'), 'file_id': 'abc',
           'key_verifier': 'c' * verifier, 'receipt_hash': 'd' * receipt_hash,
           'protocol': SHARE_PROTOCOL_VERSION, 'csrf_token': csrf}
          for verifier, receipt_hash in (
              (_KEY_MATERIAL_HEX_LENGTH - 1, _KEY_MATERIAL_HEX_LENGTH), (_KEY_MATERIAL_HEX_LENGTH + 1, _KEY_MATERIAL_HEX_LENGTH),
              (_KEY_MATERIAL_HEX_LENGTH, _KEY_MATERIAL_HEX_LENGTH - 1), (_KEY_MATERIAL_HEX_LENGTH, _KEY_MATERIAL_HEX_LENGTH + 1))),
    ):
        response = client.post(
            url_for('upload_file'),
            data=data,
            content_type='multipart/form-data',
            headers={'X-Requested-With': 'XMLHttpRequest',
                      'X-CSRF-Token': 'test-csrf-token'},
        )
        assert response.status_code == 400


def test_upload_finish_requires_csrf_on_session(client, key_share):
    """/upload with session auth but no CSRF token → 403."""
    login_user(client)
    _clear_csrf(client)
    file_id, _h = key_share()
    response = client.post(
        url_for('upload_file'),
        data={
            'file': (io.BytesIO(envelope(b'blob')), 'x.txt'),
            'file_id': file_id,
            'key_verifier': 'cc' * 32,
            'receipt_hash': 'aa' * 32,
        },
        content_type='multipart/form-data',
        headers={'X-Requested-With': 'XMLHttpRequest'},
    )
    assert response.status_code == 403
    assert response.get_json()['error'] == 'CSRF validation failed'


def test_upload_finish_bearer_exempt_from_csrf(client, key_share):
    """Bearer upload completes without any CSRF token."""
    from tokens import generate_api_token
    token = generate_api_token('testuser')
    file_id, _h = key_share()
    response = client.post(
        url_for('upload_file'),
        data={
            'file': (io.BytesIO(envelope(b'blob')), 'x.txt'),
            'file_id': file_id,
            'key_verifier': 'cc' * 32,
            'receipt_hash': 'aa' * 32,
            'protocol': SHARE_PROTOCOL_VERSION,
        },
        content_type='multipart/form-data',
        headers={'Authorization': f'Bearer {token}',
                 'X-Requested-With': 'XMLHttpRequest'},
    )
    assert response.status_code == 200


def test_upload_without_key_release_fields_rejected(client, files_store):
    """Every upload is two-phase — a bare multipart POST is a 400."""
    login_user(client)
    response = client.post(
        url_for('upload_file'),
        data={'file': (io.BytesIO(b'plain blob'), 'legacy.txt'),
              'protocol': SHARE_PROTOCOL_VERSION,
              'csrf_token': 'test-csrf-token'},
        content_type='multipart/form-data',
        headers={'X-Requested-With': 'XMLHttpRequest',
                      'X-CSRF-Token': 'test-csrf-token'},
    )
    assert response.status_code == 400
    assert files_store.get_by(original_name='legacy.txt') is None


def test_key_release_upload_rejects_other_users_share(client, files_store):
    """Owner binding: only the account that ran begin may finish it."""
    login_user(client)  # testuser mints the pending share
    begin = client.post(
        url_for('upload_begin'),
        data={'protocol': SHARE_PROTOCOL_VERSION},
        headers={'X-Requested-With': 'XMLHttpRequest',
                      'X-CSRF-Token': 'test-csrf-token'},
    )
    file_id = begin.get_json()['file_id']
    assert files_store.get_key_share(file_id)['created_by'] == 'testuser'

    login_user(client, 'adminuser', 'adminpass')  # different account finishes
    finish = client.post(
        url_for('upload_file'),
        data={
            'file': (io.BytesIO(envelope(b'blob')), 'x.txt'),
            'file_id': file_id,
            'key_verifier': 'cc' * 32,
            'receipt_hash': 'aa' * 32,
            'protocol': SHARE_PROTOCOL_VERSION,
            'csrf_token': 'test-csrf-token',
        },
        content_type='multipart/form-data',
        headers={'X-Requested-With': 'XMLHttpRequest',
                      'X-CSRF-Token': 'test-csrf-token'},
    )
    assert finish.status_code == 403
    # the share was NOT bound — still pending, still testuser's
    share = files_store.get_key_share(file_id)
    assert share['v'] is None
    assert share['created_by'] == 'testuser'


def test_upload_missing_receipt_hash_rejected(client, key_share):
    """receipt_hash is required — it backs the decryption report proof."""
    login_user(client)
    file_id, _h = key_share()
    response = client.post(
        url_for('upload_file'),
        data={
            'file': (io.BytesIO(envelope(b'blob')), 'x.txt'),
            'file_id': file_id,
            'key_verifier': 'cc' * 32,
            'protocol': SHARE_PROTOCOL_VERSION,
        },
        content_type='multipart/form-data',
        headers={'X-Requested-With': 'XMLHttpRequest',
                      'X-CSRF-Token': 'test-csrf-token'},
    )
    assert response.status_code == 400


# ---------------------------------------------------------------------------
# /release
# ---------------------------------------------------------------------------

def test_release_returns_h_once(client, files_store, file_record):
    file_id, h, v = _bound_share(files_store, file_record)

    first = client.post(url_for('release_key', file_id=file_id), json={'v': v})
    assert first.status_code == 200
    assert first.get_json()['h'] == h
    # The release mints the ticket's digest; the ticket itself derives
    # from H and is never sent.
    assert 'download_ticket' not in first.get_json()

    second = client.post(url_for('release_key', file_id=file_id), json={'v': v})
    assert second.status_code == 410


def test_release_wrong_verifier_counts_attempts(client, files_store, file_record, key_release_settings):
    # Opt out of the default burn to cover the lockout-keeps-row path.
    key_release_settings['KEY_RELEASE_BURN_ON_LOCKOUT'] = False
    file_id, _h, _v = _bound_share(files_store, file_record)

    # With the default of 1 max attempt, the first wrong verifier is
    # already the lockout event — 429 on the same request.
    response = client.post(
        url_for('release_key', file_id=file_id), json={'v': 'dd' * 32})
    assert response.status_code == 429
    share = files_store.get_key_share(file_id)
    assert share['attempts'] == 1
    assert share['released_at'] is None
    # Lockout without burn keeps H in place — only releases are refused.
    assert share['h'] is not None


def test_release_lockout_after_max_attempts(client, files_store, file_record, key_release_settings):
    key_release_settings['KEY_RELEASE_MAX_ATTEMPTS'] = 2
    key_release_settings['KEY_RELEASE_BURN_ON_LOCKOUT'] = False
    file_id, _h, _v = _bound_share(files_store, file_record)

    for expected_status in (403, 429):
        response = client.post(
            url_for('release_key', file_id=file_id), json={'v': 'dd' * 32})
        assert response.status_code == expected_status

    locked = client.post(
        url_for('release_key', file_id=file_id), json={'v': 'dd' * 32})
    assert locked.status_code == 429
    # Even the correct verifier is refused after lockout.
    correct = client.post(
        url_for('release_key', file_id=file_id), json={'v': 'bb' * 32})
    assert correct.status_code == 429
    # Lockout without burn keeps H — availability lost, not the share row.
    assert files_store.get_key_share(file_id) is not None


def test_release_takes_the_right_verifier_on_the_last_attempt(client, files_store, file_record, key_release_settings):
    key_release_settings['KEY_RELEASE_MAX_ATTEMPTS'] = 2
    file_id, h, v = _bound_share(files_store, file_record)
    url = url_for('release_key', file_id=file_id)

    miss = client.post(url, json={'v': 'dd' * 32})
    assert (miss.status_code, miss.get_json()['attempts_remaining']) == (403, 1)
    assert client.post(url, json={'v': v}).get_json() == {'h': h}


def test_release_burn_on_lockout(client, files_store, file_record, key_release_settings):
    # Burn is the default — only the attempt budget needs overriding.
    key_release_settings['KEY_RELEASE_MAX_ATTEMPTS'] = 1
    file_id, _h, _v = _bound_share(files_store, file_record)

    miss = client.post(
        url_for('release_key', file_id=file_id), json={'v': 'dd' * 32})
    assert miss.status_code == 429
    # Burned: H is gone for good, the ciphertext is mathematically dead.
    assert files_store.get_key_share(file_id) is None
    follow_up = client.post(
        url_for('release_key', file_id=file_id), json={'v': 'bb' * 32})
    assert follow_up.status_code == 404


@pytest.mark.parametrize(
    'missing', ['KEY_RELEASE_MAX_ATTEMPTS', 'KEY_RELEASE_BURN_ON_LOCKOUT'])
def test_release_raises_without_lockout_config(
        client, files_store, file_record, key_release_settings, missing):
    """A config missing a lockout key must not fall back to a weaker policy."""
    del key_release_settings[missing]
    file_id, _h, _v = _bound_share(files_store, file_record)

    with pytest.raises(KeyError, match=missing):
        client.post(
            url_for('release_key', file_id=file_id), json={'v': 'dd' * 32})
    # Nothing was attempted: the share is untouched.
    assert files_store.get_key_share(file_id)['attempts'] == 0


def test_release_without_key_share_is_404(client, file_record):
    """A file record with no share (e.g. after burn) has nothing to release."""
    file_record('legacy-1')
    response = client.post(
        url_for('release_key', file_id='legacy-1'), json={'v': 'bb' * 32})
    assert response.status_code == 404


def test_release_on_pending_share_is_404(client, files_store, file_record):
    """begin without finish leaves an unbound share — nothing to release."""
    file_record('pending-1')
    files_store.create_key_share('pending-1', 'aa' * 32)
    response = client.post(
        url_for('release_key', file_id='pending-1'), json={'v': 'bb' * 32})
    assert response.status_code == 404


def test_release_missing_file_is_404(client):
    response = client.post(
        url_for('release_key', file_id='ghost'), json={'v': 'bb' * 32})
    assert response.status_code == 404


@pytest.mark.parametrize('body', [
    {},
    {'v': 'b' * (_KEY_MATERIAL_HEX_LENGTH - 1)},
    {'v': 'b' * (_KEY_MATERIAL_HEX_LENGTH + 1)},
    {'v': 'zz' * 32},
    {'v': 123},
    {'v': None},
    ['not', 'a', 'dict'],
    'just-a-string',
])
def test_release_requires_valid_verifier(client, files_store, file_record, body):
    _bound_share(files_store, file_record, file_id='fmt-1')
    response = client.post(
        url_for('release_key', file_id='fmt-1'), json=body)
    assert response.status_code == 400
    # Malformed attempts must not drain the counter.
    assert files_store.get_key_share('fmt-1')['attempts'] == 0


def test_release_works_until_the_expiry(client, files_store, file_record, clock):
    _bound_share(files_store, file_record, file_id='live-1', v='bb' * 32)
    files_store.update_fields('live-1', {'expiry_at': clock.iso(TICK)})

    assert client.post(
        url_for('release_key', file_id='live-1'), json={'v': 'bb' * 32}).status_code == 200


def test_release_expired_file_is_410(client, files_store, file_record, clock):
    past = clock.iso()
    _bound_share(files_store, file_record, file_id='exp-1', v='bb' * 32)
    files_store.update_fields('exp-1', {'expiry_at': past})

    response = client.post(
        url_for('release_key', file_id='exp-1'), json={'v': 'bb' * 32})
    assert response.status_code == 410
    assert response.get_json()['code'] == 'expired'
    assert files_store.get_by_id('exp-1')['status'] == 'expired'
    # expiry destroys the share inside the same transaction — H is gone
    assert files_store.get_key_share('exp-1') is None


def test_release_then_ticketed_download(client, files_store, app):
    """The real order: /release mints the ticket, /download answers it."""
    login_user(client)
    file_id, h, _rcpt, finish = _key_release_upload(client, content=b'real blob')
    assert finish.status_code == 200
    v = 'cc' * 32

    # Without a ticket the blob is refused — it is dead without H anyway.
    refused = client.get(url_for('download_file', file_id=file_id))
    assert refused.status_code == 403

    release = client.post(
        url_for('release_key', file_id=file_id), json={'v': v})
    assert release.status_code == 200
    assert release.get_json()['h'] == h

    from conftest import download_ticket
    ticket = download_ticket(release.get_json()['h'])
    download = client.get(
        url_for('download_file', file_id=file_id),
        headers={'X-Download-Ticket': ticket})
    assert download.status_code == 200
    assert download.data == envelope(b'real blob')

    # The claim consumed the ticket: the same request again is the same
    # uniform 403 as any ticketless call (#240).
    again = client.get(
        url_for('download_file', file_id=file_id),
        headers={'X-Download-Ticket': ticket})
    assert again.status_code == 403


def test_ticket_works_until_the_download_window_closes(app, client, clock):
    from conftest import download_ticket
    login_user(client)
    file_id, _h, _rcpt, _finish = _key_release_upload(client)
    release = client.post(
        url_for('release_key', file_id=file_id), json={'v': 'cc' * 32})

    clock.advance(timedelta(seconds=app.config['KEY_RELEASE_DOWNLOAD_TTL_SECONDS']) - TICK)
    assert client.get(
        url_for('download_file', file_id=file_id),
        headers={'X-Download-Ticket': download_ticket(release.get_json()['h'])}
    ).status_code == 200


def test_ticket_refused_after_download_window(app, client, files_store, clock):
    """Once KEY_RELEASE_DOWNLOAD_TTL_SECONDS pass, the winner's own ticket no
    longer opens the blob: the drop expires and the blob is deleted."""
    login_user(client)
    file_id, _h, _rcpt, finish = _key_release_upload(client)
    assert finish.status_code == 200
    path = files_store.get_by_id(file_id)['path']
    assert os.path.exists(path)

    release = client.post(
        url_for('release_key', file_id=file_id), json={'v': 'cc' * 32})
    assert release.status_code == 200

    clock.advance(timedelta(seconds=app.config['KEY_RELEASE_DOWNLOAD_TTL_SECONDS']))
    from conftest import download_ticket
    download = client.get(
        url_for('download_file', file_id=file_id),
        headers={'X-Download-Ticket': download_ticket(release.get_json()['h'])})
    assert download.status_code == 410
    assert download.get_json() == {'error': 'File has expired', 'code': 'expired'}
    assert files_store.get_by_id(file_id)['status'] == 'expired'
    assert files_store.get_by_id(file_id)['downloaded_at'] is None
    assert files_store.get_key_share(file_id) is None
    assert not os.path.exists(path)


def test_delete_file_drops_key_share(client, files_store, csrf_form_data):
    login_user(client)
    file_id, _h, _rcpt, finish = _key_release_upload(client)
    assert finish.status_code == 200

    response = client.post(
        url_for('delete_file', file_id=file_id),
        data=csrf_form_data(),
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert files_store.get_key_share(file_id) is None


# ---------------------------------------------------------------------------
# End-to-end v3 crypto through the real routes
# ---------------------------------------------------------------------------

try:
    import cryptography  # noqa: F401
    _crypto_available = True
except ImportError:
    _crypto_available = False


@pytest.mark.skipif(not _crypto_available, reason='cryptography not installed')
def test_key_release_end_to_end(client, files_store, key_release_settings):
    """Full vertical slice: begin → v3 encrypt → finish → download →
    release → decrypt. Proves the CLI crypto and the server handshake
    agree byte-for-byte."""
    # Allow one miss before the winning release — the production
    # default of 1 would lock the share right after the wrong try.
    key_release_settings['KEY_RELEASE_MAX_ATTEMPTS'] = 2
    buzz = import_buzz()
    login_user(client)

    password = 'end-to-end-password'
    plaintext = b'true one-time payload'

    begin = client.post(
        url_for('upload_begin'),
        data={'protocol': SHARE_PROTOCOL_VERSION},
        headers={'X-Requested-With': 'XMLHttpRequest',
                      'X-CSRF-Token': 'test-csrf-token'},
    )
    file_id = begin.get_json()['file_id']
    h = bytes.fromhex(begin.get_json()['h'])

    blob, v_hex, receipt_hash = buzz.encrypt_file(
        plaintext, password, h, name='payload.txt')
    assert blob.startswith(b'BKV3')

    finish = client.post(
        url_for('upload_file'),
        data={
            'file': (io.BytesIO(blob), 'e2e.txt'),
            'file_id': file_id,
            'key_verifier': v_hex,
            'receipt_hash': receipt_hash,
            'protocol': SHARE_PROTOCOL_VERSION,
            'csrf_token': 'test-csrf-token',
        },
        content_type='multipart/form-data',
        headers={'X-Requested-With': 'XMLHttpRequest',
                      'X-CSRF-Token': 'test-csrf-token'},
    )
    assert finish.status_code == 200

    # Wrong password first: verifier miss, no H, attempt counted.
    salt = blob[4:20]
    _kp, wrong_v = buzz.derive_key_release_keys('wrong-password', salt)
    miss = client.post(
        url_for('release_key', file_id=file_id),
        json={'v': wrong_v.hex()},
    )
    assert miss.status_code == 403

    release = client.post(
        url_for('release_key', file_id=file_id), json={'v': v_hex})
    assert release.status_code == 200
    released_h = bytes.fromhex(release.get_json()['h'])
    assert released_h == h

    from conftest import download_ticket
    download = client.get(
        url_for('download_file', file_id=file_id),
        headers={'X-Download-Ticket': download_ticket(release.get_json()['h'])})
    assert download.status_code == 200
    served = download.data

    data, receipt, name = buzz.decrypt_file(served, password, h=released_h)
    assert data == plaintext
    assert name == 'payload.txt'

    # The receipt proves decryption — /report_decryption accepts it.
    report = client.post(
        url_for('report_decryption', file_id=file_id),
        json={'success': True, 'receipt': receipt.hex()})
    assert report.status_code == 200
    assert files_store.get_by_id(file_id)['decryption_success'] is True

    # H is single-use: the share is burned after release.
    again = client.post(
        url_for('release_key', file_id=file_id), json={'v': v_hex})
    assert again.status_code == 410


def test_begin_sweeps_pending_shares_past_their_time(app, client, files_store, clock):
    """A share whose upload never finished lasts KEY_SHARE_PENDING_TTL_SECONDS
    to the microsecond, then goes with the next /upload/begin."""
    login_user(client)
    window = timedelta(seconds=app.config['KEY_SHARE_PENDING_TTL_SECONDS'])

    def begin():
        return client.post(
            url_for('upload_begin'), data={'protocol': SHARE_PROTOCOL_VERSION},
            headers={'X-CSRF-Token': 'test-csrf-token'}).get_json()['file_id']

    pending = begin()

    clock.advance(window)
    begin()
    assert files_store.get_key_share(pending) is not None
    clock.advance(TICK)
    begin()
    assert files_store.get_key_share(pending) is None
