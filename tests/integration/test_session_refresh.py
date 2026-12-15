"""
Which responses send the session cookie back.

The session lives in the cookie, so a response that started before a
logout and ends after it would put the signed-in session back. Files never
send it, and background requests send it only when they change the session.
"""
import time

import pytest
from flask import url_for

from conftest import CSRF_TOKEN

STATIC_FILE = 'js/features/toasts/toasts.js'


def _session_cookies(response):
    return [cookie for cookie in response.headers.getlist('Set-Cookie')
            if cookie.startswith('session=')]


@pytest.fixture
def signed_in(client):
    client.post(url_for('login'), data={
        'csrf_token': CSRF_TOKEN, 'username': 'testuser', 'password': 'password'})
    with client.session_transaction() as session:
        assert session['username'] == 'testuser'
    return client


def test_static_file_does_not_send_the_session_cookie(signed_in):
    response = signed_in.get(url_for('static', filename=STATIC_FILE))

    assert response.status_code == 200
    assert _session_cookies(response) == []


def test_favicon_does_not_send_the_session_cookie(signed_in):
    response = signed_in.get(url_for('favicon'))

    assert response.status_code == 200
    assert _session_cookies(response) == []


@pytest.mark.parametrize('filename, status', [(STATIC_FILE, 304), ('no-such-file.js', 404)])
def test_static_refusals_do_not_send_the_session_cookie(signed_in, filename, status):
    etag = signed_in.get(url_for('static', filename=STATIC_FILE)).headers['ETag']

    response = signed_in.get(url_for('static', filename=filename), headers={'If-None-Match': etag})

    assert response.status_code == status
    assert _session_cookies(response) == []


def test_page_still_extends_the_session(signed_in):
    response = signed_in.get(url_for('new_drop'))

    [cookie] = _session_cookies(response)
    assert 'Expires=' in cookie


def test_the_session_ends_when_its_lifetime_has_passed(app, signed_in, monkeypatch):
    """Signed cookies are dated in whole seconds: the last one, then the next."""
    started = int(time.time())
    monkeypatch.setattr(time, 'time', lambda: started)
    signed_in.get(url_for('new_drop'))  # a page dates the session from now
    lifetime = app.config['PERMANENT_SESSION_LIFETIME']
    # JSON, so that asking doesn't extend the session.
    statuses = url_for('user_file_statuses')

    monkeypatch.setattr(time, 'time', lambda: started + lifetime)
    assert signed_in.get(statuses).status_code == 200

    monkeypatch.setattr(time, 'time', lambda: started + lifetime + 1)
    assert signed_in.get(statuses).status_code == 401


def test_static_file_leaves_the_session_usable(signed_in):
    signed_in.get(url_for('static', filename=STATIC_FILE))

    assert signed_in.get(url_for('new_drop')).status_code == 200
    with signed_in.session_transaction() as session:
        assert session['username'] == 'testuser'
        assert session['csrf_token']


def test_background_request_does_not_send_the_session_cookie(signed_in):
    response = signed_in.get(url_for('user_file_statuses', id='some-id'))

    assert response.status_code == 200
    assert _session_cookies(response) == []
    assert 'Cookie' in response.vary


def test_background_request_still_saves_a_changed_session(signed_in, monkeypatch):
    # The admin flag is read live: a deploy can grant it mid-session.
    monkeypatch.setenv('FLASK_USER_1', 'testuser:password:true')
    from auth import get_users
    get_users.cache_clear()

    response = signed_in.get(url_for('user_file_statuses', id='some-id'))

    assert len(_session_cookies(response)) == 1
    with signed_in.session_transaction() as session:
        assert session['is_admin'] is True


def test_late_background_response_does_not_undo_a_logout(signed_in):
    late = signed_in.get(url_for('user_file_statuses', id='some-id'))
    with signed_in.session_transaction() as session:
        csrf_token = session['csrf_token']
    signed_in.post(url_for('logout'), data={'csrf_token': csrf_token})

    # The browser applies the late response's cookies after the logout's.
    for cookie in _session_cookies(late):
        signed_in.set_cookie('session', cookie.split(';')[0].split('=', 1)[1])

    assert signed_in.get(url_for('user_file_statuses', id='some-id')).status_code == 401
