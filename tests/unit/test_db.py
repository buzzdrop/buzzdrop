import pytest
import os
import shutil # For file operations in cleanup test setup
from utils import cleanup_orphaned_files

from unittest import mock
# Fixtures 'app', 'db_instance', 'files_store' will be injected from conftest.py

def test_add_and_get_file_record(files_store):
    # files_store fixture ensures the table is empty at the start of the test
    assert len(files_store.all()) == 0

    file_data = {
        'id': 'uuid1',
        'original_name': 'test.txt',
        'path': '/fake/path/uuid1',
        'uploaded_by': 'testuser',
        'shared_with': []
    }
    files_store.insert(file_data)

    assert len(files_store.all()) == 1

    retrieved_file = files_store.get_by_id('uuid1')
    assert retrieved_file is not None
    assert retrieved_file['original_name'] == 'test.txt'
    assert retrieved_file['uploaded_by'] == 'testuser'

def test_get_non_existent_file_record(files_store):

    retrieved_file = files_store.get_by_id('nonexistent')
    assert retrieved_file is None

def test_cleanup_orphaned_files_no_orphans(app, files_store):
    # app fixture provides UPLOAD_FOLDER
    # files_store fixture provides the db table
    upload_dir = app.config['UPLOAD_FOLDER']

    # Clean the upload directory before the test to remove leftovers from other tests
    for item in os.listdir(upload_dir):
        item_path = os.path.join(upload_dir, item)
        if os.path.isfile(item_path):
            os.remove(item_path)
        elif os.path.isdir(item_path):
            shutil.rmtree(item_path)

    # Create a dummy file on disk that IS tracked
    tracked_file_on_disk_path = os.path.join(upload_dir, "tracked_file.txt")
    with open(tracked_file_on_disk_path, "w") as f:
        f.write("content")

    files_store.insert({'id': '1', 'path': tracked_file_on_disk_path, 'original_name': 'tracked_file.txt'})

    # Get tracked files from database
    tracked_files = set(f['path'].split(os.sep)[-1] for f in files_store.all())

    with mock.patch('os.remove') as mock_remove:
        cleanup_orphaned_files(upload_dir, tracked_files)
        mock_remove.assert_not_called() # No files should be removed

    # Ensure the tracked file is still there (optional, os.remove is mocked)
    assert os.path.exists(tracked_file_on_disk_path)
    # Clean up the created file
    os.remove(tracked_file_on_disk_path)

def test_cleanup_orphaned_files_with_orphans(app, files_store):
    upload_dir = app.config['UPLOAD_FOLDER']

    # Clean the upload directory before the test
    for item in os.listdir(upload_dir):
        item_path = os.path.join(upload_dir, item)
        if os.path.isfile(item_path):
            os.remove(item_path)
        elif os.path.isdir(item_path):
            shutil.rmtree(item_path)

    # File on disk, tracked in DB
    tracked_file_path = os.path.join(upload_dir, "tracked.txt")
    with open(tracked_file_path, "w") as f: f.write("tracked")
    files_store.insert({'id': 't1', 'path': tracked_file_path, 'original_name': 'tracked.txt'})

    # File on disk, NOT tracked in DB (orphan)
    orphaned_file_path = os.path.join(upload_dir, "orphaned.txt")
    with open(orphaned_file_path, "w") as f: f.write("orphan")

    # File in DB, NOT on disk (should be ignored by cleanup_orphaned_files)
    files_store.insert({'id': 'db_only', 'path': os.path.join(upload_dir, "db_only_missing_on_disk.txt"), 'original_name': 'db_only.txt'})

    # Get tracked files from database
    tracked_files = set(f['path'].split(os.sep)[-1] for f in files_store.all())

    # Mock os.remove to check it's called on the correct file
    # os.listdir and os.path.exists will operate on the actual temp test upload folder
    removed_paths = []
    original_os_remove = os.remove
    def mock_os_remove(path):
        removed_paths.append(path)
        original_os_remove(path) # actually remove for post-condition check

    with mock.patch('os.remove', side_effect=mock_os_remove) as mocked_remove:
        with app.app_context():
             cleanup_orphaned_files(upload_dir, tracked_files)

        # Assertions
        assert orphaned_file_path in removed_paths
        assert tracked_file_path not in removed_paths

        mocked_remove.assert_any_call(orphaned_file_path) # Check that os.remove was called with the orphan

        # Verify actual file system state
        assert os.path.exists(tracked_file_path)
        assert not os.path.exists(orphaned_file_path)

    # Cleanup
    if os.path.exists(tracked_file_path):
        os.remove(tracked_file_path)


def test_cleanup_orphaned_files_empty_uploads_dir(app, files_store):
    upload_dir = app.config['UPLOAD_FOLDER']
    # Clean the upload directory before the test (it should be empty for this test's purpose anyway)
    for item in os.listdir(upload_dir):
        item_path = os.path.join(upload_dir, item)
        if os.path.isfile(item_path):
            os.remove(item_path)
        elif os.path.isdir(item_path):
            shutil.rmtree(item_path)

    files_store.insert({'id': 'db_only', 'path': os.path.join(upload_dir, "some_file_in_db.txt")})

    # Get tracked files from database
    tracked_files = set(f['path'].split(os.sep)[-1] for f in files_store.all())

    with mock.patch('os.remove') as mock_remove:
        cleanup_orphaned_files(upload_dir, tracked_files)
        mock_remove.assert_not_called()

def test_cleanup_orphaned_files_uploads_dir_does_not_exist(app, files_store):
    # This test needs to temporarily remove the upload directory.
    upload_dir = app.config['UPLOAD_FOLDER']
    original_upload_dir_path = upload_dir

    # Temporarily "remove" the directory by renaming it, or ensure it's gone
    # For this test, cleanup_orphaned_files itself checks os.path.exists(upload_dir)
    # So, we can mock os.path.exists for the upload_dir path to return False.

    with mock.patch('os.path.exists') as mock_path_exists, \
         mock.patch('os.listdir') as mock_listdir, \
         mock.patch('os.remove') as mock_remove:

        # Make os.path.exists return False only for the specific upload_dir path
        def side_effect_exists(path):
            if path == upload_dir:
                return False
            return os.path.exists(path) # Call original for other paths
        mock_path_exists.side_effect = side_effect_exists

        # Get tracked files from database  
        tracked_files = set(f['path'].split(os.sep)[-1] for f in files_store.all())

        cleanup_orphaned_files(upload_dir, tracked_files)

        mock_listdir.assert_not_called() # Should not attempt to listdir if path doesn't exist
        mock_remove.assert_not_called() # No removal attempts


# --- schema evolution: opening a backend on a stale database --------

def _legacy_doc_blob_db(path):
    """Create a database in the original doc-blob shape (doc TEXT NOT NULL)."""
    import sqlite3
    import json
    conn = sqlite3.connect(path)
    conn.execute(
        'CREATE TABLE files (doc_id INTEGER PRIMARY KEY AUTOINCREMENT, '
        'doc TEXT NOT NULL)')
    conn.execute(
        'CREATE TABLE api_tokens (doc_id INTEGER PRIMARY KEY AUTOINCREMENT, '
        'doc TEXT NOT NULL)')
    conn.execute('INSERT INTO files (doc) VALUES (?)', (json.dumps({
        'id': 'legacy-1', 'original_name': 'old.txt', 'status': 'active',
        'notify_on_open': True, 'unknown_field': 'kept-in-extra',
    }),))
    conn.execute('INSERT INTO api_tokens (doc) VALUES (?)', (json.dumps({
        'token_hash': 'th-1', 'username': 'legacyuser',
    }),))
    conn.commit()
    conn.close()


def test_legacy_doc_blob_tables_are_rebuilt(tmp_path):
    """A doc-blob schema DB must be rebuilt with data and doc_ids preserved."""
    import sqlite3
    from db.sqlite_backend import SQLiteBackend

    path = tmp_path / 'legacy.db'
    _legacy_doc_blob_db(str(path))

    backend = SQLiteBackend(str(path))
    try:
        doc = backend.files.get_by_id('legacy-1')
        assert doc is not None
        assert doc['doc_id'] == 1                     # doc_id preserved
        assert doc['original_name'] == 'old.txt'
        assert doc['notify_on_open'] is True          # bool round-trip
        assert doc['unknown_field'] == 'kept-in-extra'  # extra overflow

        token = backend.tokens.get_by_token_hash('th-1')
        assert token is not None and token['doc_id'] == 1

        # the failure mode the rebuild exists for: inserts must work
        assert backend.files.insert({'id': 'new-1'}) == 2

        cols = {r[1] for r in sqlite3.connect(str(path)).execute(
            'PRAGMA table_info(files)')}
        assert 'doc' not in cols
        assert 'notification_claimed_at' in cols
    finally:
        backend.close()


def test_missing_columns_added_to_existing_table(tmp_path):
    """A table missing recently-added columns gets them via ALTER TABLE."""
    import sqlite3
    from db.sqlite_backend import SQLiteBackend

    path = tmp_path / 'older.db'
    conn = sqlite3.connect(str(path))
    conn.execute(
        'CREATE TABLE files (doc_id INTEGER PRIMARY KEY AUTOINCREMENT, '
        'id TEXT UNIQUE, original_name TEXT, extra TEXT)')
    conn.execute(
        'CREATE TABLE api_tokens '
        '(doc_id INTEGER PRIMARY KEY AUTOINCREMENT, token_hash TEXT)')
    conn.commit()
    conn.close()

    backend = SQLiteBackend(str(path))
    try:
        cols = {r[1] for r in sqlite3.connect(str(path)).execute(
            'PRAGMA table_info(files)')}
        assert 'notification_claimed_at' in cols
        # insert using the previously-missing column must not fail
        assert backend.files.insert(
            {'id': 'x', 'notification_claimed_at': None}) == 1
        # a token table from before #368 gains the label column
        token_id = backend.tokens.insert({'token_hash': 'h', 'label': 'backup job'})
        assert backend.tokens.get_by_id(token_id)['label'] == 'backup job'
    finally:
        backend.close()


def test_incompatible_not_null_column_fails_fast(tmp_path):
    """An unexpected NOT NULL column must raise a clear error, not a
    cryptic IntegrityError on first insert."""
    import sqlite3
    from db.sqlite_backend import SQLiteBackend

    path = tmp_path / 'weird.db'
    conn = sqlite3.connect(str(path))
    conn.execute(
        'CREATE TABLE files (doc_id INTEGER PRIMARY KEY AUTOINCREMENT, '
        'id TEXT UNIQUE, mystery TEXT NOT NULL)')
    conn.commit()
    conn.close()

    with pytest.raises(sqlite3.DatabaseError, match='mystery'):
        SQLiteBackend(str(path))


def test_sqlite_backend_creates_a_missing_database_directory(tmp_path):
    """A host's fresh disk has no data/ yet: the backend makes it (#386)."""
    from db.sqlite_backend import SQLiteBackend

    path = tmp_path / 'data' / 'nested' / 'buzzdrop.db'
    backend = SQLiteBackend(str(path))
    try:
        backend.ping()
        assert path.exists()
    finally:
        backend.close()


def test_sqlite_connection_sets_busy_timeout_before_wal(tmp_path, monkeypatch):
    """WAL needs a lock a second process may hold, so wait first (#386)."""
    import sqlite3
    from db.sqlite_backend import _BUSY_TIMEOUT_MS, SQLiteBackend

    pragmas = []
    real_connect = sqlite3.connect

    def tracing_connect(*args, **kwargs):
        conn = real_connect(*args, **kwargs)
        conn.set_trace_callback(
            lambda sql: pragmas.append(sql) if sql.startswith('PRAGMA') else None)
        return conn

    monkeypatch.setattr(sqlite3, 'connect', tracing_connect)
    backend = SQLiteBackend(str(tmp_path / 'trace.db'))
    try:
        assert pragmas.index(f'PRAGMA busy_timeout={_BUSY_TIMEOUT_MS}') < pragmas.index('PRAGMA journal_mode=WAL')
    finally:
        backend.close()


def test_a_write_waits_for_a_lock_and_gives_up_past_the_timeout(tmp_path, monkeypatch):
    import sqlite3
    import threading
    from db import sqlite_backend

    waits_long_enough = sqlite_backend._BUSY_TIMEOUT_MS
    monkeypatch.setattr(sqlite_backend, '_BUSY_TIMEOUT_MS', 50)
    backend = sqlite_backend.SQLiteBackend(str(tmp_path / 'locked.db'))
    other = sqlite3.connect(backend.path, isolation_level=None, check_same_thread=False)
    try:
        other.execute('BEGIN IMMEDIATE')
        with pytest.raises(sqlite3.OperationalError, match='database is locked'):
            backend.files.create_key_share('late', 'aa' * 32)

        # Released while the writer still waits: the write goes through.
        backend._connection().execute(f'PRAGMA busy_timeout={waits_long_enough}')
        release = threading.Timer(0.05, other.execute, ['COMMIT'])
        release.start()
        assert backend.files.create_key_share('waited', 'aa' * 32) is True
        release.join()
    finally:
        other.close()
        backend.close()
