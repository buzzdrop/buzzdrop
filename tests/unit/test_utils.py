import pytest
from auth import hash_password, get_users
from utils import allowed_file
from werkzeug.security import check_password_hash
import os # For mocking
from unittest import mock # For mocking

# Fixture to clear get_users cache before each test that uses it
@pytest.fixture(autouse=True)
def clear_user_cache():
    """Clear the LRU cache on get_users before each test."""
    get_users.cache_clear()
    yield
    get_users.cache_clear()

def test_hash_password():
    password = "testpassword"
    hashed = hash_password(password)
    assert hashed is not None
    assert isinstance(hashed, str)
    # With PBKDF2, each hash is different due to random salt (secure behavior)
    # So we check if the hash can verify the original password
    assert check_password_hash(hashed, password)
    assert hashed != password # Ensure it's not returning the plain password
    # Verify hashes are different each time (random salt)
    hashed2 = hash_password(password)
    assert hashed != hashed2  # Different salt = different hash

def test_hash_password_different_passwords():
    password_a = "testpasswordA"
    password_b = "testpasswordB"
    assert hash_password(password_a) != hash_password(password_b)

# This test requires the app context to access app.config['ALLOWED_EXTENSIONS']
# The 'app' fixture from conftest.py will provide this
def test_allowed_file_with_app_context(app):
    with app.app_context():
        # Test with default extensions from conftest.py app fixture if not overridden
        # Or, set them directly for more precise testing if needed:
        # current_app.config['ALLOWED_EXTENSIONS'] = {'txt', 'pdf', 'png'}

        assert allowed_file("test.txt") == True
        assert allowed_file("document.pdf") == True
        assert allowed_file("image.PNG") == True # Test case insensitivity
        assert allowed_file("archive.zip") == False
        assert allowed_file("no_extension") == False
        assert allowed_file(".hiddenfile") == False # No extension part
        assert allowed_file("image.jpeg") == True # From default list
        assert allowed_file("archive.tar.gz") == False # Only last part is considered

@mock.patch.dict(os.environ, {}, clear=True) # Start with a clean slate for os.environ
def test_get_users_no_users():
    users = get_users()
    assert users == {}

@mock.patch.dict(os.environ, {"FLASK_USER_1": "user1:pass1:false"}, clear=True)
def test_get_users_single_user():
    users = get_users()
    assert "user1" in users
    # Check password can verify the original plaintext (hashes differ due to salt)
    assert check_password_hash(users["user1"]["password"], "pass1")
    assert users["user1"]["is_admin"] == False

@mock.patch.dict(os.environ, {
    "FLASK_USER_1": "user1:pass1:false",
    "FLASK_USER_2": "admin:adminpass:true"
}, clear=True)
def test_get_users_multiple_users():
    users = get_users()
    assert "user1" in users
    assert "admin" in users
    assert users["user1"]["is_admin"] == False
    assert users["admin"]["is_admin"] == True
    # Check password can verify the original plaintext
    assert check_password_hash(users["admin"]["password"], "adminpass")

@mock.patch.dict(os.environ, {
    "FLASK_USER_1": "user1:pass1:false:user1@example.com",
}, clear=True)
def test_get_users_optional_email_metadata():
    users = get_users()
    assert users["user1"]["email"] == "user1@example.com"

@mock.patch.dict(os.environ, {
    "FLASK_USER_1": "user1:pa:ss:false",
}, clear=True)
def test_get_users_password_with_colon():
    users = get_users()
    assert check_password_hash(users["user1"]["password"], "pa:ss")

@mock.patch.dict(os.environ, {
    "FLASK_USER_1": "user1:pa:false:true",
}, clear=True)
def test_get_users_legacy_format_password_not_misread_as_email():
    users = get_users()
    assert check_password_hash(users["user1"]["password"], "pa:false")
    assert users["user1"]["is_admin"] is True
    assert users["user1"]["email"] is None

@mock.patch.dict(os.environ, {"FLASK_USER_1": "user1:pass1:invalid_bool"}, clear=True)
def test_get_users_invalid_admin_flag():
    users = get_users()
    assert "user1" in users # User should still be processed
    assert users["user1"]["is_admin"] == False # Defaults to False or handles error gracefully

@mock.patch.dict(os.environ, {"FLASK_USER_1": "user1_too_few_parts"}, clear=True)
def test_get_users_invalid_format_parts(capsys): # capsys to capture print warnings
    users = get_users()
    assert users == {} # User with invalid format should be skipped
    captured = capsys.readouterr()
    assert "Warning: Invalid user format in environment variable FLASK_USER_1" in captured.out # or captured.err

@mock.patch.dict(os.environ, {
    "FLASK_USER_1": "user1:pass1:false",
    "FLASK_USER_X": "invalid_variable_name", # Should be ignored by the loop
    "FLASK_USER_3": "user3:pass3:true" # Test non-sequential numbering
}, clear=True)
def test_get_users_non_sequential_and_invalid_vars():
    users = get_users()
    assert "user1" in users
    assert "user3" in users
    assert "FLASK_USER_X" not in users # Ensure it's not misinterpreted
    assert len(users) == 2


from utils import enhance_file_display, format_timestamp, iso_twin


def test_status_display_downloaded_without_decryption_report():
    """Wrong-password flow: blob claimed, no report → 'Opened', not Active."""
    f = {
        'status': 'active',
        'downloaded_at': '2026-10-04T21:21:08',
        'decryption_success': None,
    }
    enhance_file_display(f)
    assert f['status_display'] == 'Opened'
    assert f['status_key'] == 'downloaded'


def test_status_display_decrypted():
    f = {
        'status': 'active',
        'downloaded_at': '2026-10-04T21:21:08',
        'decryption_success': True,
    }
    enhance_file_display(f)
    assert (f['status_key'], f['status_display']) == ('decrypted', 'Decrypted')


def test_status_display_lockout_with_or_without_download():
    """Key-release lockout stamps decryption_success=False. The browser
    downloads the blob before asking for the key, so the real flow has a
    download; a direct /release call doesn't."""
    for downloaded_at in ('2026-10-04T21:21:08', None):
        f = {'status': 'active', 'downloaded_at': downloaded_at,
             'decryption_success': False}
        enhance_file_display(f)
        assert (f['status_key'], f['status_display']) == ('locked-out', 'Locked')


def test_status_display_reported_failed():
    """A receipt-backed success=false report is a lying recipient — the
    receipt only exists in the plaintext. Flagged decryption_reported by
    record_decryption_result, it shows 'Reported as failed' (#465)."""
    f = {'status': 'active',
         'downloaded_at': '2026-10-04T21:21:08',
         'decryption_success': False,
         'decryption_reported': True}
    enhance_file_display(f)
    assert (f['status_key'], f['status_display']) == (
        'reported-failed', 'Reported as failed')


def test_status_display_expired_and_active():
    expired = {'status': 'expired', 'downloaded_at': None, 'decryption_success': None}
    enhance_file_display(expired)
    assert (expired['status_key'], expired['status_display']) == ('expired', 'Expired')

    active = {'status': 'active', 'downloaded_at': None, 'decryption_success': None}
    enhance_file_display(active)
    assert (active['status_key'], active['status_display']) == ('active', 'Active')


def test_enhance_keeps_machine_readable_timestamps():
    """The page shows each time in the viewer's zone from the _iso twin
    (the browser formats it); the server's own text is UTC, never the
    host's zone (#250)."""
    f = {'created_at': '2026-10-06T19:35:29.000000+00:00', 'downloaded_at': None,
         'expiry_at': '2026-01-15T09:30:00.000000+00:00'}
    enhance_file_display(f)
    assert f['created_at'] == '2026-10-06 19:35:29 UTC'
    assert f['created_at_iso'] == '2026-10-06T19:35:29+00:00'
    assert f['expiry_at_iso'] == '2026-01-15T09:30:00+00:00'
    assert f['downloaded_at_iso'] is None


def test_format_timestamp_in_a_named_zone_for_text_with_no_browser():
    assert format_timestamp('2026-10-06T19:35:29.000000+00:00', 'Europe/Warsaw') \
        == '2026-10-06 21:35:29 CEST'
    # A value still without an offset is UTC, as every stored value is.
    assert format_timestamp('2026-10-06T19:35:29') == '2026-10-06 19:35:29 UTC'


def test_iso_twin_is_to_the_second_with_an_offset():
    """<time datetime> on /users (#280): Date.parse reads it in every browser."""
    assert iso_twin('2026-10-06T19:35:29.123456+00:00') == '2026-10-06T19:35:29+00:00'
    assert iso_twin('not a time') is None


def test_display_name_of_a_file_is_its_memo():
    """The stored label 'File' is neutral: the list titles a file by the
    sender's memo, never by the real name the server no longer has (#246)."""
    f = {'type': 'file', 'original_name': 'File', 'private_note': 'Q3',
         'created_at': '2026-10-06T19:35:29.000000+00:00'}
    enhance_file_display(f)
    assert f['display_name'] == 'Q3'
    assert f['display_time_iso'] is None


def test_display_name_of_a_file_without_a_memo_carries_its_time():
    f = {'type': 'file', 'original_name': 'File', 'private_note': '',
         'created_at': '2026-10-06T19:35:29.000000+00:00'}
    enhance_file_display(f)
    # UTC until the browser puts the time in the viewer's zone.
    assert f['display_name'] == 'File \u00b7 19:35'
    assert f['display_time_iso'] == '2026-10-06T19:35:29+00:00'


def test_display_name_of_a_file_without_a_memo_or_a_time_is_its_label():
    f = {'type': 'file', 'original_name': 'File', 'private_note': '',
         'created_at': None}
    enhance_file_display(f)
    assert f['display_name'] == 'File'
    assert f['display_time_iso'] is None


def test_display_name_of_a_text_note_is_its_private_note():
    f = {'type': 'text', 'original_name': 'Secret Note',
         'private_note': '  For the auditor ', 'created_at': '2026-10-06T19:35:29.000000+00:00'}
    enhance_file_display(f)
    assert f['display_name'] == 'For the auditor'
    assert f['display_time_iso'] is None


def test_display_name_of_a_text_note_without_a_note_carries_its_time():
    f = {'type': 'text', 'original_name': 'Secret Note', 'private_note': '',
         'created_at': '2026-10-06T19:35:29.000000+00:00'}
    enhance_file_display(f)
    # UTC until the browser puts the time in the viewer's zone.
    assert f['display_name'] == 'Note \u00b7 19:35'
    assert f['display_time_iso'] == '2026-10-06T19:35:29+00:00'


def test_the_list_words_are_translated_by_the_given_function():
    """The page's language comes from the request, so the route passes its
    gettext; JSON callers keep the English default."""
    pirate = {'Opened': 'Plundered', 'Note \u00b7 %(time)s': 'Scroll \u00b7 %(time)s'}.get
    f = {'type': 'text', 'private_note': '', 'status': 'active',
         'created_at': '2026-10-06T19:35:29.000000+00:00',
         'downloaded_at': '2026-10-06T20:00:00.000000+00:00'}
    enhance_file_display(f, translate=lambda text: pirate(text, text))
    assert (f['status_key'], f['status_display']) == ('downloaded', 'Plundered')
    assert f['display_name'] == 'Scroll \u00b7 19:35'


def test_status_labels_cover_every_status_key():
    from utils import status_labels
    assert status_labels(str.upper) == {
        'active': 'ACTIVE', 'decrypted': 'DECRYPTED',
        'reported-failed': 'REPORTED AS FAILED', 'locked-out': 'LOCKED',
        'downloaded': 'OPENED', 'expired': 'EXPIRED'}


# How old an untracked file must be, in these tests, before it is removed.
MIN_AGE_SECONDS = 3600
MICROSECOND_NS = 1000


def test_cleanup_script_skips_young_blobs(tmp_path, monkeypatch):
    """cleanup_orphans.py draws the line where the startup cleanup does."""
    import os, time
    import cleanup_orphans
    from config import get_config
    uploads = tmp_path / 'uploads'
    uploads.mkdir()
    config = get_config()
    monkeypatch.setattr(config, 'UPLOAD_FOLDER', str(uploads))
    monkeypatch.setattr(config, 'STORAGE_BACKEND', 'local')
    monkeypatch.setattr(config, 'KEY_SHARE_PENDING_TTL_SECONDS', MIN_AGE_SECONDS)
    monkeypatch.setattr(config, 'get_database_url',
                        classmethod(lambda cls: f'sqlite:///{tmp_path}/orphans.db'))
    monkeypatch.setattr('sys.argv', ['cleanup_orphans.py'])
    now = 1_750_000_000
    monkeypatch.setattr(time, 'time', lambda: float(now))
    old_ns = (now - MIN_AGE_SECONDS) * 10**9
    for name, mtime in (('young', old_ns + MICROSECOND_NS), ('old', old_ns)):
        (uploads / name).write_bytes(b'x')
        os.utime(uploads / name, ns=(mtime, mtime))

    assert cleanup_orphans.main() == 0

    assert os.listdir(uploads) == ['young']


def test_cleanup_orphaned_files_skips_young_files(tmp_path, monkeypatch):
    """A file exactly min_age_seconds old goes; a microsecond younger stays."""
    import os, time
    from utils import cleanup_orphaned_files
    young = tmp_path / 'in-flight'
    young.write_bytes(b'x')
    old = tmp_path / 'stale-orphan'
    old.write_bytes(b'x')
    now = 1_750_000_000
    monkeypatch.setattr(time, 'time', lambda: float(now))
    old_ns = (now - MIN_AGE_SECONDS) * 10**9
    os.utime(old, ns=(old_ns, old_ns))
    os.utime(young, ns=(old_ns + MICROSECOND_NS, old_ns + MICROSECOND_NS))

    removed = cleanup_orphaned_files(
        str(tmp_path), tracked_files=set(), min_age_seconds=MIN_AGE_SECONDS)

    assert removed == 1
    assert young.exists() and not old.exists()


def test_a_password_salt_is_at_least_16_characters():
    """A shorter one brings back precomputed tables."""
    from auth.env_backend import PASSWORD_SALT_LENGTH
    assert PASSWORD_SALT_LENGTH >= 16


def test_a_password_hash_has_a_salt_of_its_length():
    from auth.env_backend import PASSWORD_SALT_LENGTH, hash_password
    _method, salt, _digest = hash_password('password').split('$')
    assert len(salt) == PASSWORD_SALT_LENGTH


@pytest.mark.parametrize('password', ['', 'p', 'zażółć', '🔑' * 1000, 'z\u0307'])
def test_a_password_of_any_length_is_checked_whole(password):
    from werkzeug.security import check_password_hash
    from auth.env_backend import hash_password
    hashed = hash_password(password)
    assert check_password_hash(hashed, password)
    assert not check_password_hash(hashed, password + 'x')


@pytest.mark.parametrize('filename, allowed', [
    ('', False), ('.', False), ('drop.', False), ('.txt', True), ('a.b.txt', True), ('drop.txt ', False),
])
def test_allowed_file_at_the_edges_of_a_name(app, filename, allowed):
    with app.app_context():
        assert allowed_file(filename) is allowed


def test_cleanup_with_no_minimum_age_removes_a_file_made_this_instant(tmp_path, monkeypatch):
    import os, time
    from utils import cleanup_orphaned_files
    (tmp_path / 'orphan').write_bytes(b'')
    now = 1_750_000_000
    os.utime(tmp_path / 'orphan', (now, now))
    monkeypatch.setattr(time, 'time', lambda: float(now))

    assert cleanup_orphaned_files(str(tmp_path), tracked_files=set()) == 1
