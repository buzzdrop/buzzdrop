"""
Backend-agnostic storage interfaces for Buzzdrop.

These ABCs define the contract every storage backend must implement —
SQLite today, MySQL/PostgreSQL/Oracle later. Records are plain dicts:
``doc_id`` (int row id) plus the stored fields. New backends implement
:class:`FileStore` and :class:`TokenStore`, register in
:func:`db.create_backend`, and pass the contract suite in
``tests/contract/test_backend_contract.py``.
"""
from abc import ABC, abstractmethod
from typing import Any, Dict, Iterable, List, Mapping, Optional


class FileStore(ABC):
    """Storage operations for file/share records."""

    @abstractmethod
    def insert(self, doc: Mapping[str, Any], doc_id: Optional[int] = None) -> int:
        """
        Insert a file record.

        Args:
            doc: Field dict; ``doc['id']`` is the public file id.
            doc_id: Explicit row id (used only by the db.json migration path).

        Returns:
            The row doc_id (int).
        """

    @abstractmethod
    def get_by_id(self, file_id: str) -> Optional[Dict[str, Any]]:
        """Return the record with the given public file id, or None."""

    @abstractmethod
    def get_by(self, **filters: Any) -> Optional[Dict[str, Any]]:
        """Return the first record where every named field equals its value."""

    @abstractmethod
    def list_by(self, **filters: Any) -> List[Dict[str, Any]]:
        """Return all records where every named field equals its value."""

    @abstractmethod
    def all(self) -> List[Dict[str, Any]]:
        """Return every file record."""

    @abstractmethod
    def update_fields(self, file_id: str, fields: Mapping[str, Any]) -> bool:
        """Set the given fields on one record; True when a row was updated."""

    @abstractmethod
    def claim_notification_send(self, file_id: str) -> bool:
        """
        Atomically claim the pending uploader-notification slot.

        Sets ``notification_claimed_at`` iff both ``notification_sent_at``
        and ``notification_claimed_at`` are currently NULL.

        Returns:
            True when the claim succeeded, False otherwise.
        """

    @abstractmethod
    def delete(self, file_id: str) -> bool:
        """Delete the record; True when a row was removed."""

    # -- server-gated key release ----------------------------------
    #
    # The server-gated key-release design (docs/true-one-time.md §6) splits the file key in
    # two: Kp is derived client-side from the password, H is a random
    # 32-byte share the server holds and releases exactly once. The server
    # stores {H, V, attempts, released_at, created_by} per file_id where
    # V is a
    # one-way password verifier (HKDF domain-separated from Kp — the
    # server can check the password without ever seeing it or the key).
    # Rows are created by /upload/begin (H only, V unbound) and completed
    # by /upload. Every share has a key-share row; a missing row means
    # the share was burned on lockout or never finished uploading.

    @abstractmethod
    def create_key_share(self, file_id: str, h_hex: str,
                         created_by: Optional[str] = None,
                         created_at: Optional[str] = None) -> bool:
        """
        Insert a pending key share holding only the server half ``h_hex``.

        The share is unbound (``v is None``) until the upload finishes.
        Implementations MUST treat ``released_at`` as NULL and
        ``attempts`` as 0 for a fresh share, MUST record ``created_by``
        (the uploader's username — binding is refused for anyone else),
        and MUST honour an explicit ``created_at`` when given (tests and
        migrations; default is now).

        Returns:
            True when the share was created, False when one already
            exists for this file_id.
        """

    @abstractmethod
    def bind_key_verifier(self, file_id: str, v_hex: str,
                          salt_hex: Optional[str] = None) -> bool:
        """
        Bind the password verifier to a pending share.

        Sets ``v`` iff the share exists, is not yet bound
        (``v IS NULL``), and has not been released. ``salt_hex`` is the
        BKV3 envelope salt (hex) parsed from the uploaded blob: the view
        page needs it before /release so the client can derive V without
        fetching the ciphertext first.

        Returns:
            True when the verifier was bound, False otherwise.
        """

    @abstractmethod
    def get_key_share(self, file_id: str) -> Optional[Dict[str, Any]]:
        """
        Return the key-share record for a file_id, or None.

        Dict shape: ``{file_id, h, v, salt, ticket_hash, attempts,
        released_at, created_at, created_by}``. ``v is None`` marks a
        pending (unfinished) share. ``ticket_hash`` is the SHA-256 of the
        download ticket minted at release; the claim moves it to the files row.
        """

    @abstractmethod
    def attempt_key_release(self, file_id: str, v_hex: str,
                            max_attempts: int,
                            burn_on_lockout: bool) -> Dict[str, Any]:
        """
        Execute one full release attempt as a single atomic unit.

        Read-share-state → decide → write MUST happen inside one
        transaction that serializes against other attempts (e.g.
        ``BEGIN IMMEDIATE``), covering the share row AND the joined
        files row (expiry gate). Concurrent calls must not all pass a
        read gate and then race the write — that is the bug this method
        exists to close.

        The verifier comparison MUST be constant-time
        (``secrets.compare_digest``). On a match the implementation sets
        ``released_at`` AND wipes ``h``/``v`` in the same write, returning
        H exactly once across all callers.

        Args:
            file_id: Public file id.
            v_hex: Candidate verifier (hex) from the client.
            max_attempts: Lockout threshold for counted misses.
            burn_on_lockout: When True, delete the share row (destroying
                H) once the threshold is reached.

        Returns:
            A dict with ``status`` one of:
            ``'missing_file'`` (no files row), ``'missing_share'``,
            ``'pending'`` (v unbound), ``'released'``,
            ``'locked'`` (attempts exhausted — also NULL-guardedly marks
            the files row ``decryption_success=0``, since lockout is a
            terminal never-decrypted outcome), ``'expired'`` (share row
            deleted, files row marked expired, ``path`` included for
            blob cleanup),
            ``'ok'`` (with ``h`` — the released server share; on a
            release the implementation also stores the digest of the
            download ticket derived from H), or
            ``'denied'`` (with ``attempts`` and ``attempts_remaining``).
        """

    @abstractmethod
    def claim_download_with_ticket(self, file_id: str,
                                   ticket_hex: Optional[str],
                                   ip_address: str,
                                   download_ttl_seconds: Optional[int] = None
                                   ) -> Dict[str, Any]:
        """
        Verify the download ticket and claim the blob atomically.

        Verify-then-claim MUST run inside one transaction that serializes
        against concurrent claims (e.g. ``BEGIN IMMEDIATE``), covering the
        share row AND the joined files row. The ticket comparison MUST be
        constant-time (``secrets.compare_digest``) against the stored
        digest — never the raw ticket. A successful claim stamps
        ``downloaded_at``/``downloaded_by_ip`` with the
        ``downloaded_at IS NULL`` guard AND consumes the stored ticket
        digest in the same transaction: the digest moves from the share
        row to the files row's ``spent_ticket_hash``, which a failure
        report must match and which outlives the share row (#578).

        The ticket check MUST run before any state is told apart: a
        missing drop, an unreleased share and a wrong or spent ticket all
        answer ``'forbidden'`` indistinguishably (#240). The share
        destruction below therefore only ever runs for a real ticket
        holder.

        A released share whose ``released_at`` is at least
        ``download_ttl_seconds`` old (or unparseable — fail closed) is
        expired in the same transaction, exactly like a file past
        ``expiry_at``: files row marked expired, share row deleted.

        Args:
            file_id: Public file id.
            ticket_hex: The ticket presented by the client (hex), or None.
            ip_address: Downloader IP, recorded on the claim.
            download_ttl_seconds: How long after release the ticket is
                honoured; None disables the window.

        Returns:
            A dict with ``status`` one of: ``'forbidden'`` (missing drop,
            unreleased share, wrong or spent ticket — one answer for all),
            ``'already_downloaded'``, ``'expired'`` (share row destroyed,
            ``path`` included for blob cleanup), or ``'ok'``.
        """

    @abstractmethod
    def expire_unclaimed_releases(self, older_than_seconds: int
                                  ) -> List[Dict[str, Any]]:
        """
        Expire drops whose share was released but whose blob was never
        downloaded within ``older_than_seconds`` of the release.

        One transaction: every matching files row (``released_at`` at
        least that old or unparseable — fail closed — ``downloaded_at``
        NULL, status not yet expired) is marked expired and its share row
        deleted. The caller deletes the blobs.

        Returns:
            ``[{'id': file_id, 'path': storage_path}, ...]`` for the drops
            expired by this call.
        """

    @abstractmethod
    def record_decryption_result(self, file_id: str, success: bool) -> bool:
        """
        Atomically record the client-reported decryption outcome.

        MUST be a single conditional write (``UPDATE ... SET
        decryption_success=? WHERE id=? AND decryption_success IS NULL``)
        so the first of any number of racing reports wins.

        Returns:
            True when this call set the outcome, False otherwise.
        """

    @abstractmethod
    def purge_stale_key_shares(self, older_than_seconds: int) -> int:
        """
        Delete pending shares (``v IS NULL``) older than the given age.

        A share that never finished upload is dead weight — its H can
        never be legitimately bound again. Purging is fail-closed:
        malformed/unclearable timestamps count as stale.

        Returns:
            Number of share rows removed.
        """

    @abstractmethod
    def delete_key_share(self, file_id: str) -> bool:
        """
        Delete the key share (lockout burn or file cleanup).

        Deleting the share destroys H — the ciphertext becomes
        mathematically dead regardless of where copies survive.

        Returns:
            True when a row was removed.
        """

    @abstractmethod
    def burn_key_share(self, file_id: str) -> bool:
        """
        Delete the key share and flush destruction to stable storage.

        Same semantics as delete_key_share plus whatever backend-specific
        work makes H's removal durable (e.g. WAL checkpoint). Use this
        for security deletions (lockout burn, expiry); plain
        delete_key_share is fine for bookkeeping cleanup.

        Returns:
            True when a row was removed.
        """

    @abstractmethod
    def truncate(self) -> None:
        """Remove every record. Used by tests to isolate state."""

    # -- dropzones: the reversed flow (docs/adr/0001) ------------------
    #
    # A dropzone is a one-shot "send it to me" box. The requester's
    # browser draws a random secret ``s``, wraps it under a
    # password-derived key (``ws``), and hands out a request link
    # carrying ``s`` in the fragment. A responder encrypts under a fresh
    # random ``K`` wrapped under ``s`` (``wk``); ``sv = HKDF(s,'submit')``
    # stored on the zone gates submission on link possession, because a
    # bare dropzone_id rides in URL paths and logs. Collection mirrors
    # key release: prove ``v``, get ``ws`` exactly once, fetch the blob
    # once. Expiry and lockout-burn wipe the secret columns.

    @abstractmethod
    def create_dropzone(self, doc: Mapping[str, Any]) -> bool:
        """
        Insert a dropzone record.

        Args:
            doc: Field dict; ``doc['id']`` is the public dropzone id.
                Expected fields: ``salt``, ``ws``, ``v``, ``sv``,
                ``expiry_at``, ``created_by``, ``created_at``,
                ``notify_on_submission``, ``notification_email``,
                ``language``, ``memo``. Fresh zones have ``attempts`` 0,
                ``status`` 'active' and NULL lifecycle stamps.

        Returns:
            True when created, False when the id already exists.
        """

    @abstractmethod
    def get_dropzone(self, dropzone_id: str) -> Optional[Dict[str, Any]]:
        """Return the dropzone record, or None."""

    @abstractmethod
    def list_dropzones(self, username: str) -> List[Dict[str, Any]]:
        """Return the requester's dropzones."""

    @abstractmethod
    def update_dropzone_fields(self, dropzone_id: str,
                               fields: Mapping[str, Any]) -> bool:
        """Set the given fields on one dropzone; True when updated."""

    @abstractmethod
    def consume_for_submission(self, dropzone_id: str, sv_hex: str,
                               submission: Mapping[str, Any]) -> Dict[str, Any]:
        """
        Gate on ``sv``, consume the request link and store the submission
        — all in ONE transaction that serializes against concurrent
        submissions (e.g. ``BEGIN IMMEDIATE``), so racing submissions get
        exactly one winner. The ``sv`` comparison MUST be constant-time.

        Args:
            submission: Field dict for the dropzone_submissions row:
                ``id``, ``dropzone_id``, ``path``, ``type``, ``wk``,
                ``receipt_hash``, ``created_at``.

        Returns:
            A dict with ``status`` one of:
            ``'missing'`` (no zone), ``'bad_sv'`` (link stays alive),
            ``'consumed'`` (link already spent), ``'expired'`` (zone
            marked expired and its secrets wiped), or ``'ok'``
            (``link_consumed_at`` stamped, submission row inserted).
        """

    @abstractmethod
    def attempt_dropzone_release(self, dropzone_id: str, v_hex: str,
                                 max_attempts: int,
                                 burn_on_lockout: bool) -> Dict[str, Any]:
        """
        Execute one full collection attempt as a single atomic unit —
        the dropzone mirror of ``attempt_key_release``. Releasing before
        a submission lands is refused: ``ws`` may only ever be handed
        out once.

        On a match the implementation sets ``released_at`` and wipes
        ``v``/``ws`` in the same write, returning ``ws`` exactly once.
        The verifier comparison MUST be constant-time.

        Returns:
            A dict with ``status`` one of: ``'missing'``,
            ``'no_submission'``, ``'released'``, ``'locked'`` (zone's
            secrets wiped when burning), ``'expired'`` (secrets wiped,
            submission ``path`` included for blob cleanup), ``'ok'``
            (with ``ws``), or ``'denied'`` (with ``attempts`` and
            ``attempts_remaining``).
        """

    @abstractmethod
    def collect_dropzone_submission(self, dropzone_id: str, ip_address: str,
                                    ticket_hex: Optional[str] = None,
                                    ttl_seconds: Optional[int] = None
                                    ) -> Dict[str, Any]:
        """
        Collect the released submission blob in one transaction — the
        dropzone mirror of ``claim_download_with_ticket``, with session
        ownership checked by the caller, plus a collect ticket
        derived from wS at the winning release so the URL alone
        can't burn the one-shot claim.

        A release left uncollected for at least ``ttl_seconds`` (or an
        unparseable ``released_at`` — fail closed) expires the zone and
        wipes its secrets in the same transaction.

        Returns:
            A dict with ``status`` one of: ``'missing'``,
            ``'not_released'``, ``'no_submission'``,
            ``'already_collected'``, ``'expired'`` (submission ``path``
            included for blob cleanup), or ``'ok'`` (with ``path``,
            ``wk``, ``type``, ``submission_id``; ``collected_at`` and
            ``collected_by_ip`` stamped).
        """

    @abstractmethod
    def expire_dropzone_unconsumed(self, dropzone_id: str) -> bool:
        """Expire the zone only while its request link is unconsumed
        (atomic counterpart of the lazy expiry check — a concurrent
        consume wins)."""

    @abstractmethod
    def get_dropzone_submission(self, dropzone_id: str
                                ) -> Optional[Dict[str, Any]]:
        """Return the zone's submission record, or None."""

    @abstractmethod
    def list_dropzone_submissions(self) -> List[Dict[str, Any]]:
        """Return every submission record (startup orphan bookkeeping)."""

    @abstractmethod
    def delete_dropzone(self, dropzone_id: str) -> Optional[Dict[str, Any]]:
        """
        Delete the dropzone and its submission row.

        Returns:
            None when the zone didn't exist; otherwise
            ``{'existed': True, 'path': submission_path_or_None}`` —
            the caller deletes the blob.
        """

    @abstractmethod
    def purge_expired_dropzones(self) -> List[Dict[str, Any]]:
        """
        Mark every zone past ``expiry_at`` (or with an unparseable one —
        fail closed) as expired and wipe ``v``/``ws``/``sv`` — but only
        while the link is unconsumed: ``expiry_at`` bounds the submit
        window, so a zone holding a submission outlives it.

        Returns:
            ``[]`` always — zones with a submission never qualify, so
            there is never a blob to clean up.
        """

    @abstractmethod
    def expire_uncollected_dropzone_releases(self, older_than_seconds: int
                                             ) -> List[Dict[str, Any]]:
        """
        Expire zones whose ``released_at`` is at least
        ``older_than_seconds`` old (or unparseable — fail closed) and
        whose submission was never collected. Marks expired and wipes
        secrets; the caller deletes the blobs.

        Returns:
            ``[{'id': dropzone_id, 'path': submission_path}, ...]``.
        """

    @abstractmethod
    def record_dropzone_decryption(self, dropzone_id: str,
                                   success: bool) -> bool:
        """
        Atomically record the client-reported decryption outcome on the
        submission row — single conditional write, first report wins.

        Returns:
            True when this call set the outcome, False otherwise.
        """

    @abstractmethod
    def claim_dropzone_notification_send(self, dropzone_id: str) -> bool:
        """
        Atomically claim the pending submission-notification slot —
        the dropzone mirror of ``claim_notification_send``.

        Returns:
            True when the claim succeeded, False otherwise.
        """


class TokenStore(ABC):
    """Storage operations for API token records."""

    @abstractmethod
    def insert(self, doc: Mapping[str, Any], doc_id: Optional[int] = None) -> int:
        """
        Insert a token record.

        Args:
            doc: Field dict (``token_hash``, ``username``, ``created_at``, ...).
            doc_id: Explicit row id (used only by the db.json migration path).

        Returns:
            The row doc_id (int) — this is the public token id.
        """

    @abstractmethod
    def get_by_id(self, doc_id: int) -> Optional[Dict[str, Any]]:
        """Return the token with the given row id, or None."""

    @abstractmethod
    def get_by_token_hash(self, token_hash: str) -> Optional[Dict[str, Any]]:
        """Return the token with the given stored digest, or None."""

    @abstractmethod
    def get_by(self, **filters: Any) -> Optional[Dict[str, Any]]:
        """Return the first token where every named field equals its value."""

    @abstractmethod
    def list_by(self, **filters: Any) -> List[Dict[str, Any]]:
        """Return all tokens where every named field equals its value."""

    @abstractmethod
    def all(self) -> List[Dict[str, Any]]:
        """Return every token record."""

    @abstractmethod
    def update_fields(self, doc_id: int, fields: Mapping[str, Any]) -> bool:
        """Set the given fields on one token; True when a row was updated."""

    @abstractmethod
    def remove_by_id(self, doc_id: int) -> bool:
        """Delete one token by row id; True when a row was removed."""

    @abstractmethod
    def remove_by_ids(self, doc_ids: Iterable[int]) -> int:
        """Delete tokens by row ids; returns the number removed."""

    @abstractmethod
    def remove_by_hash(self, token_hash: str) -> bool:
        """Delete the token with the given stored digest."""

    @abstractmethod
    def purge_expired(self, cutoff_iso: str) -> int:
        """
        Delete tokens whose stored ``expires_at`` is earlier than ``cutoff_iso``.

        Tokens without a stored ``expires_at`` are left alone — the
        application-level fallback expiry is handled by tokens.py.

        Returns:
            Number of tokens removed.
        """

    @abstractmethod
    def truncate(self) -> None:
        """Remove every record. Used by tests to isolate state."""


class Backend(ABC):
    """
    A concrete storage backend: one FileStore + one TokenStore.

    Attributes:
        url: The canonicalized DATABASE_URL this backend was created from.
        files: FileStore implementation.
        tokens: TokenStore implementation.
        closed: True after close() — implementations should refuse work then.
    """

    url: str
    files: FileStore
    tokens: TokenStore
    closed: bool = False

    @abstractmethod
    def ping(self) -> None:
        """Run a trivial query; raise if the database can't answer (/healthz)."""

    @abstractmethod
    def close(self) -> None:
        """Release any held connections/resources and mark the backend closed."""
