"""Unit tests for the expiry sweep (issue #126).

Expiry must be enforced even when nobody ever touches the link:
``sweep_expired_files`` walks every active drop and lets
``check_and_handle_expiry`` do the destruction — blob from storage,
key share from file_keys, status flipped to 'expired'.
"""
import os
import secrets
import time
from datetime import datetime, timedelta
from timestamps import to_utc_iso, utcnow

from conftest import TICK
from config import MAX_DURATION_SECONDS
from app import (
    sweep_expired_files,
    start_expiry_sweep_thread,
    storage,
)


def test_sweep_expires_past_due_drop(files_store, file_record, clock):
    """An expired drop nobody opened is destroyed: blob + share + status."""
    file_id = file_record(expiry_at=clock.iso())
    path = storage.save(file_id, b'ciphertext')
    files_store.update_fields(file_id, {'path': path})
    files_store.create_key_share(
        file_id, secrets.token_hex(32), created_by='testuser')

    removed = sweep_expired_files()

    assert removed == 1
    file_info = files_store.get_by_id(file_id)
    assert file_info['status'] == 'expired'
    # ciphertext is gone from storage
    assert not os.path.exists(path)
    # the key share was burned — H must not outlive the file
    assert files_store.get_key_share(file_id) is None


def test_sweep_leaves_unexpired_drop_alone(files_store, file_record, clock):
    file_id = file_record(expiry_at=clock.iso(TICK))
    path = storage.save(file_id, b'ciphertext')
    files_store.update_fields(file_id, {'path': path})

    try:
        assert sweep_expired_files() == 0
        file_info = files_store.get_by_id(file_id)
        assert file_info['status'] == 'active'
        assert os.path.exists(path)
    finally:
        storage.delete(path)


def test_sweep_ignores_drop_without_expiry(files_store, file_record):
    file_id = file_record(expiry_at=None)

    assert sweep_expired_files() == 0
    assert files_store.get_by_id(file_id)['status'] == 'active'


def test_sweep_does_not_recount_already_expired(file_record):
    file_record(
        expiry_at=to_utc_iso(utcnow() - timedelta(minutes=1)),
        status='expired',
    )

    assert sweep_expired_files() == 0


def test_sweep_counts_each_expired_drop_once(file_record):
    past = to_utc_iso(utcnow() - timedelta(minutes=1))
    file_record(expiry_at=past)
    file_record(expiry_at=past)

    assert sweep_expired_files() == 2
    # a second pass finds nothing left to expire
    assert sweep_expired_files() == 0


def test_sweep_survives_one_bad_row(files_store, file_record):
    """A row whose expiry handling explodes must not stop the sweep."""
    good_id = file_record(
        expiry_at=to_utc_iso(utcnow() - timedelta(minutes=1)),
    )
    bad_id = file_record(
        expiry_at=to_utc_iso(utcnow() - timedelta(minutes=1)),
    )
    files_store.update_fields(bad_id, {'path': None})

    import app as app_module
    original = app_module.check_and_handle_expiry
    try:
        def _exploding(file_info):
            if file_info.get('id') == bad_id:
                raise RuntimeError('boom')
            return original(file_info)
        app_module.check_and_handle_expiry = _exploding
        assert sweep_expired_files() == 1
    finally:
        app_module.check_and_handle_expiry = original

    assert files_store.get_by_id(good_id)['status'] == 'expired'


def test_sweep_expires_unclaimed_release(app, files_store, file_record, clock):
    """A release nobody downloaded within the window loses its blob and
    share; until the window closes it is left alone."""
    file_id = file_record()
    path = storage.save(file_id, b'ciphertext')
    files_store.update_fields(file_id, {'path': path})
    files_store.create_key_share(
        file_id, secrets.token_hex(32), created_by='testuser')
    files_store.bind_key_verifier(file_id, 'cc' * 32)
    assert files_store.attempt_key_release(
        file_id, 'cc' * 32, 1, True)['status'] == 'ok'

    window = timedelta(seconds=app.config['KEY_RELEASE_DOWNLOAD_TTL_SECONDS'])
    clock.advance(window - TICK)
    assert sweep_expired_files() == 0
    assert os.path.exists(path)

    clock.advance(TICK)
    assert sweep_expired_files() == 1

    assert files_store.get_by_id(file_id)['status'] == 'expired'
    assert files_store.get_key_share(file_id) is None
    assert not os.path.exists(path)


def test_sweep_thread_disabled_returns_none():
    # 0 is the last interval that disables it; the next test runs a short one.
    assert start_expiry_sweep_thread(0) is None
    assert start_expiry_sweep_thread(-1) is None


def test_sweep_thread_expires_drop_on_interval(files_store, file_record):
    """The daemon thread actually re-sweeps while the app is running."""
    file_id = file_record(
        expiry_at=to_utc_iso(utcnow() - timedelta(minutes=1)),
    )
    thread = start_expiry_sweep_thread(0.05)
    assert thread is not None and thread.daemon
    try:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if files_store.get_by_id(file_id)['status'] == 'expired':
                break
            time.sleep(0.05)
        assert files_store.get_by_id(file_id)['status'] == 'expired'
    finally:
        # stop the sweeper so it can't race the rest of the suite
        thread.sweep_stop.set()
        thread.join(timeout=5)


# --- the longest window Config.validate() allows (#550) ---------------------

def test_the_sweeps_run_with_every_window_at_its_maximum(files_store):
    """A window as long as validate() allows still makes a cutoff date: past
    it, the startup sweep raised OverflowError and the app never started."""
    files_store.purge_stale_key_shares(MAX_DURATION_SECONDS)
    files_store.expire_unclaimed_releases(MAX_DURATION_SECONDS)
    files_store.expire_uncollected_dropzone_releases(MAX_DURATION_SECONDS)


def test_the_sweep_thread_waits_out_the_longest_interval():
    """Past what a C timeout holds, the thread would die on its first wait."""
    # Long enough for a thread that overflows its first wait to have died.
    first_wait_seconds = 0.2
    thread = start_expiry_sweep_thread(MAX_DURATION_SECONDS)
    try:
        thread.join(timeout=first_wait_seconds)
        assert thread.is_alive()
    finally:
        thread.sweep_stop.set()
        thread.join(timeout=5)
