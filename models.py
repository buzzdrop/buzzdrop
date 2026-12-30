"""
Data models and repository pattern for Buzzdrop.
Provides abstraction over database operations — the public facade stays
stable while the actual storage lives behind the FileStore interface
(see db/base.py).
"""
import secrets
import uuid
from datetime import datetime
from typing import Optional, List, Iterable, Tuple

from timestamps import now_iso, to_utc_iso

from db import FileStore


class FileRepository:
    """Repository for file database operations."""

    def __init__(self, files_store: Optional[FileStore] = None):
        """
        Initialize file repository.

        Args:
            files_store: FileStore implementation (optional, will use
                get_files_store() if not provided)
        """
        self._store = files_store

    @property
    def store(self) -> FileStore:
        """Get the files store, using get_files_store if not set."""
        if self._store is None:
            from app import get_files_store
            return get_files_store()
        return self._store

    def record_decryption_result(self, file_id: str, success: bool) -> bool:
        """
        Record the decryption outcome — first report with a valid proof
        wins: the receipt for a success, the spent ticket for a failure.

        Returns:
            True when this call wrote the outcome.
        """
        return self.store.record_decryption_result(file_id, success)

    def create(self, file_data: dict, file_id: Optional[str] = None) -> str:
        """
        Create a new file entry.

        Args:
            file_data: Dictionary with file information
                Required: original_name, path, uploaded_by
                Optional: expiry_at, type, shared_with
            file_id: Optional file ID (if not provided, generates UUID)

        Returns:
            File ID (UUID string)
        """
        if file_id is None:
            file_id = str(uuid.uuid4())

        entry = {
            'id': file_id,
            'original_name': file_data['original_name'],
            'path': file_data['path'],
            'created_at': now_iso(),
            'downloaded_at': None,
            'uploaded_by': file_data['uploaded_by'],
            'expiry_at': file_data.get('expiry_at'),
            'status': 'active',
            'decryption_success': None,
            'type': file_data.get('type', 'file'),
            'private_note': file_data.get('private_note'),
            'shared_with': file_data.get('shared_with', []),
            'notify_on_open': file_data.get('notify_on_open', False),
            'notification_email': file_data.get('notification_email'),
            'notification_sent_at': file_data.get('notification_sent_at'),
            'notification_claimed_at': file_data.get('notification_claimed_at'),
            'receipt_hash': file_data.get('receipt_hash'),
            'spent_ticket_hash': None,
            # The language the drop-opened email is written in (#293); it
            # has no column and lands in the backend's `extra` overflow.
            'language': file_data.get('language'),
        }

        # Opt-in recipient metadata: only a truthy flag is persisted (it
        # lands in the backend's `extra` overflow). Absent == hidden.

        self.store.insert(entry)
        return file_id

    def get_by_id(self, file_id: str) -> Optional[dict]:
        """
        Get file by ID.

        Args:
            file_id: File UUID

        Returns:
            File dictionary or None if not found
        """
        return self.store.get_by_id(file_id)

    def get_user_files(self, username: str) -> List[dict]:
        """
        Get all files uploaded by a user.

        Args:
            username: Username

        Returns:
            List of file dictionaries
        """
        return self.store.list_by(uploaded_by=username)

    def get_user_files_by_ids(self, username: str,
                              file_ids: Iterable[str]) -> List[dict]:
        """
        Get files uploaded by a user, restricted to the given file ids.

        Args:
            username: Username
            file_ids: Iterable of file UUIDs

        Returns:
            List of file dictionaries (uploaded_by == username and id in file_ids)
        """
        wanted = set(file_ids)
        if not wanted:
            return []
        return [
            file_info for file_info in self.store.list_by(uploaded_by=username)
            if file_info.get('id') in wanted
        ]

    def get_shared_files(self, username: str) -> List[dict]:
        """
        Get files shared with a user (excluding files uploaded by the user).

        Args:
            username: Username

        Returns:
            List of file dictionaries
        """
        return [
            file_info for file_info in self.store.all()
            if username in (file_info.get('shared_with') or [])
            and file_info.get('uploaded_by') != username
        ]

    def get_all_active(self) -> List[dict]:
        """
        Get all active (non-expired) files.

        Returns:
            List of active file dictionaries
        """
        return self.store.list_by(status='active')

    def get_all(self) -> List[dict]:
        """
        Get all files.

        Returns:
            List of all file dictionaries
        """
        return self.store.all()

    def mark_expired(self, file_id: str):
        """
        Mark file as expired.

        Args:
            file_id: File UUID
        """
        self.store.update_fields(file_id, {'status': 'expired'})

    def delete(self, file_id: str):
        """
        Delete file entry from database.

        Also drops the key-release share when present — a deleted share
        must not leave its server half behind.

        Args:
            file_id: File UUID
        """
        self.store.delete(file_id)
        self.store.delete_key_share(file_id)

    # -- server-gated key release ----------------------------------

    def create_key_share(self, created_by: Optional[str] = None
                         ) -> Tuple[str, str]:
        """
        Begin a two-phase key-release upload: mint a file_id plus the random
        32-byte server share H, and persist the pending share bound to
        the uploader's username.

        Returns:
            (file_id, h_hex) — H leaves the server exactly twice in its
            lifetime: here to the uploader's browser (it holds the
            plaintext anyway) and once via attempt_key_release.
        """
        file_id = str(uuid.uuid4())
        h_hex = secrets.token_hex(32)
        self.store.create_key_share(file_id, h_hex, created_by=created_by)
        return file_id, h_hex

    def get_key_share(self, file_id: str) -> Optional[dict]:
        """Return the key-share record for a file_id, or None."""
        return self.store.get_key_share(file_id)

    def bind_key_verifier(self, file_id: str, v_hex: str,
                          salt_hex: Optional[str] = None) -> bool:
        """Bind the password verifier (and the envelope salt) to a pending share."""
        return self.store.bind_key_verifier(file_id, v_hex, salt_hex)

    def attempt_key_release(self, file_id: str, v_hex: str,
                            max_attempts: int,
                            burn_on_lockout: bool) -> dict:
        """
        One atomic release attempt — see FileStore.attempt_key_release.

        Returns:
            The store's structured result dict (status + payload).
        """
        return self.store.attempt_key_release(
            file_id, v_hex, max_attempts, burn_on_lockout)

    def claim_download_with_ticket(self, file_id: str,
                                   ticket_hex: Optional[str],
                                   ip_address: str,
                                   download_ttl_seconds: Optional[int] = None
                                   ) -> dict:
        """
        Verify the release-minted download ticket and claim the blob —
        one atomic step. See FileStore.claim_download_with_ticket for the
        status vocabulary.
        """
        return self.store.claim_download_with_ticket(
            file_id, ticket_hex, ip_address, download_ttl_seconds)

    def expire_unclaimed_releases(self, older_than_seconds: int) -> list:
        """Expire released-but-never-downloaded drops past the TTL;
        returns ``[{'id', 'path'}]`` for the caller to delete the blobs."""
        return self.store.expire_unclaimed_releases(older_than_seconds)

    def purge_stale_key_shares(self, older_than_seconds: int) -> int:
        """Delete pending shares older than the TTL; returns the count."""
        return self.store.purge_stale_key_shares(older_than_seconds)

    def burn_key_share(self, file_id: str) -> bool:
        """Destroy the share (and with it H) on lockout burn or expiry."""
        return self.store.burn_key_share(file_id)

    def mark_notification_sent(self, file_id: str):
        """Mark uploader notification as sent."""
        self.store.update_fields(file_id, {
            'notification_sent_at': now_iso(),
            'notification_claimed_at': None,
        })

    def claim_notification_send(self, file_id: str) -> bool:
        """Claim a pending notification send slot for a share."""
        return self.store.claim_notification_send(file_id)

    def clear_notification_claim(self, file_id: str):
        """Release a notification claim after a failed send attempt."""
        self.store.update_fields(file_id, {'notification_claimed_at': None})

    def get_downloaded_before(self, cutoff_datetime: datetime) -> List[dict]:
        """
        Get files downloaded before a certain datetime.

        Args:
            cutoff_datetime: Cutoff datetime

        Returns:
            List of file dictionaries
        """
        cutoff_iso = to_utc_iso(cutoff_datetime)
        return [
            file_info for file_info in self.store.all()
            if file_info.get('downloaded_at')
            and file_info['downloaded_at'] < cutoff_iso
        ]

    # -- dropzones (docs/adr/0001) --------------------------------------

    def create_dropzone(self, data: dict) -> str:
        """
        Insert a dropzone record and return its public id.

        The secrets (``salt``/``ws``/``v``/``sv``) arrive already derived —
        the server never sees ``s`` or the dropzone password.
        """
        dropzone_id = str(uuid.uuid4())
        self.store.create_dropzone({
            'id': dropzone_id,
            'salt': data['salt'],
            'ws': data['ws'],
            'v': data['v'],
            'sv': data['sv'],
            'attempts': 0,
            'expiry_at': data.get('expiry_at'),
            'created_by': data['created_by'],
            'created_at': now_iso(),
            'status': 'active',
            'notify_on_submission': data.get('notify_on_submission', False),
            'notification_email': data.get('notification_email'),
            'language': data.get('language'),
            'memo': data.get('memo'),
        })
        return dropzone_id

    def get_dropzone(self, dropzone_id: str) -> Optional[dict]:
        """Return the dropzone record, or None."""
        return self.store.get_dropzone(dropzone_id)

    def list_dropzones(self, username: str) -> List[dict]:
        """Return the requester's dropzones."""
        return self.store.list_dropzones(username)

    def expire_dropzone_unconsumed(self, dropzone_id: str) -> bool:
        """Pass-through to FileStore.expire_dropzone_unconsumed."""
        return self.store.expire_dropzone_unconsumed(dropzone_id)

    def get_dropzone_submission(self, dropzone_id: str) -> Optional[dict]:
        """Return the zone's submission record, or None."""
        return self.store.get_dropzone_submission(dropzone_id)

    def consume_for_submission(self, dropzone_id: str, sv_hex: str,
                               submission: dict) -> dict:
        """Gate on sv + consume the link + store the submission, atomically."""
        return self.store.consume_for_submission(
            dropzone_id, sv_hex, submission)

    def attempt_dropzone_release(self, dropzone_id: str, v_hex: str,
                                 max_attempts: int,
                                 burn_on_lockout: bool) -> dict:
        """One atomic collection attempt — see the store's status vocabulary."""
        return self.store.attempt_dropzone_release(
            dropzone_id, v_hex, max_attempts, burn_on_lockout)

    def collect_dropzone_submission(self, dropzone_id: str, ip_address: str,
                                    ticket_hex: Optional[str] = None,
                                    ttl_seconds: Optional[int] = None) -> dict:
        """Collect the released submission blob, atomically."""
        return self.store.collect_dropzone_submission(
            dropzone_id, ip_address, ticket_hex, ttl_seconds)

    def delete_dropzone(self, dropzone_id: str) -> Optional[dict]:
        """Delete zone + submission; returns the cleanup dict or None."""
        return self.store.delete_dropzone(dropzone_id)

    def purge_expired_dropzones(self) -> List[dict]:
        """Expire zones past expiry; returns ``[{'id', 'path'}]`` for
        the caller to delete the submission blobs."""
        return self.store.purge_expired_dropzones()

    def expire_uncollected_dropzone_releases(self, older_than_seconds: int
                                             ) -> List[dict]:
        """Expire released-but-never-collected zones past the TTL."""
        return self.store.expire_uncollected_dropzone_releases(
            older_than_seconds)

    def record_dropzone_decryption(self, dropzone_id: str) -> bool:
        """Mark the submission decrypted, once (a failure isn't recorded)."""
        return self.store.record_dropzone_decryption(dropzone_id)

    def mark_dropzone_notification_sent(self, dropzone_id: str):
        """Mark submission notification as sent."""
        self.store.update_dropzone_fields(dropzone_id, {
            'notification_sent_at': now_iso(),
            'notification_claimed_at': None,
        })

    def claim_dropzone_notification_send(self, dropzone_id: str) -> bool:
        """Claim a pending submission-notification send slot."""
        return self.store.claim_dropzone_notification_send(dropzone_id)

    def clear_dropzone_notification_claim(self, dropzone_id: str):
        """Release a submission-notification claim after a failed send."""
        self.store.update_dropzone_fields(
            dropzone_id, {'notification_claimed_at': None})
