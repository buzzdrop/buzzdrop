"""
SQLite storage backend for Buzzdrop.

Implements FileStore/TokenStore from db.base with stdlib sqlite3 — no ORM,
no extra dependencies. Records are typed columns; fields without a column
are preserved in an ``extra`` JSON column so the schema can grow.

Each thread gets its own connection (thread-local storage) with WAL mode
and a busy timeout, so concurrent writers serialize through SQLite locking
instead of racing a shared file. Per-thread connections live as long as
their worker threads; they are all closed by Backend.close().
"""
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from db.base import Backend, FileStore, TokenStore
from timestamps import now_iso, parse_timestamp, to_utc_iso, utcnow

_SQLITE_MAGIC = b'SQLite format 3\x00'

# SQLite variable limit is 999 (newer builds allow more); chunk well under it.
_MAX_VARS_PER_STATEMENT = 500

# How long a writer waits for another's lock before "database is locked".
_BUSY_TIMEOUT_MS = 10_000

# The range of SQLite's INTEGER, the type of every integer id it stores. A
# Python int outside it can't be bound to a query at all, so it names no row
# (#549).
MIN_SQLITE_INTEGER = -2**63
MAX_SQLITE_INTEGER = 2**63 - 1

# A download or collect ticket is an HKDF-SHA256 output, 32 bytes, as hex.
_TICKET_HEX_LENGTH = 64


def _is_storable_integer(value: int) -> bool:
    """Whether SQLite can hold ``value`` as an INTEGER, so a row may have it."""
    return MIN_SQLITE_INTEGER <= value <= MAX_SQLITE_INTEGER


_SAFE_IDENTIFIER = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')


def _is_iso_timestamp(value: Any) -> int:
    """SQLite UDF: 1 when the value parses as an ISO-8601 timestamp."""
    if not isinstance(value, str):
        return 0
    try:
        datetime.fromisoformat(value)
        return 1
    except ValueError:
        return 0

# Columns stored as INTEGER 0/1/NULL and decoded back to bool/None.
FILE_BOOL_COLUMNS = frozenset({'decryption_success', 'notify_on_open'})
# Columns stored as JSON text and decoded back to Python objects.
FILE_JSON_COLUMNS = frozenset({'shared_with'})
FILE_TEXT_COLUMNS = frozenset({
    'id', 'original_name', 'path', 'created_at', 'downloaded_at',
    'downloaded_by_ip', 'expiry_at', 'uploaded_by', 'status', 'type',
    'private_note', 'notification_email', 'notification_sent_at',
    'notification_claimed_at', 'receipt_hash', 'spent_ticket_hash',
})
FILE_COLUMNS = FILE_BOOL_COLUMNS | FILE_JSON_COLUMNS | FILE_TEXT_COLUMNS

TOKEN_BOOL_COLUMNS = frozenset()
TOKEN_JSON_COLUMNS = frozenset()
TOKEN_TEXT_COLUMNS = frozenset({
    'token_hash', 'token_hash_version', 'username', 'label', 'created_at',
    'last_used_at', 'expires_at',
})
TOKEN_COLUMNS = TOKEN_BOOL_COLUMNS | TOKEN_JSON_COLUMNS | TOKEN_TEXT_COLUMNS

_FILES_DDL = """
CREATE TABLE IF NOT EXISTS files (
    doc_id INTEGER PRIMARY KEY AUTOINCREMENT,
    id TEXT UNIQUE,
    original_name TEXT,
    path TEXT,
    created_at TEXT,
    downloaded_at TEXT,
    downloaded_by_ip TEXT,
    expiry_at TEXT,
    uploaded_by TEXT,
    status TEXT,
    decryption_success INTEGER,
    type TEXT,
    private_note TEXT,
    shared_with TEXT,
    notify_on_open INTEGER,
    notification_email TEXT,
    notification_sent_at TEXT,
    notification_claimed_at TEXT,
    receipt_hash TEXT,
    spent_ticket_hash TEXT,
    extra TEXT
)
"""

_TOKENS_DDL = """
CREATE TABLE IF NOT EXISTS api_tokens (
    doc_id INTEGER PRIMARY KEY AUTOINCREMENT,
    token_hash TEXT,
    token_hash_version TEXT,
    username TEXT,
    label TEXT,
    created_at TEXT,
    last_used_at TEXT,
    expires_at TEXT,
    extra TEXT
)
"""

_TOKENS_HASH_INDEX = """
CREATE INDEX IF NOT EXISTS idx_api_tokens_hash ON api_tokens (token_hash)
"""

# Columns addable via ALTER TABLE for databases created before they
# existed. Plain types only — UNIQUE/NOT NULL can't come through ALTER.
_FILE_MIGRATABLE_COLUMNS = {
    c: ('INTEGER' if c in FILE_BOOL_COLUMNS else 'TEXT')
    for c in FILE_COLUMNS
} | {'extra': 'TEXT'}
_TOKEN_MIGRATABLE_COLUMNS = {
    c: 'TEXT' for c in TOKEN_COLUMNS
} | {'extra': 'TEXT'}


def _add_missing_columns(conn: sqlite3.Connection, table: str,
                         columns: Dict[str, str]) -> None:
    """ALTER TABLE ADD COLUMN for columns missing from an existing table."""
    existing = {row[1] for row in conn.execute(f'PRAGMA table_info("{table}")')}
    for name, col_type in columns.items():
        if name not in existing:
            conn.execute(f'ALTER TABLE "{table}" ADD COLUMN "{name}" {col_type}')


def _table_columns(conn: sqlite3.Connection, table: str) -> List[sqlite3.Row]:
    return conn.execute(f'PRAGMA table_info("{table}")').fetchall()


def _rebuild_legacy_doc_table(conn: sqlite3.Connection, table: str,
                              ddl: str, known_columns: frozenset,
                              bool_columns: frozenset,
                              json_columns: frozenset) -> None:
    """Rebuild a legacy doc-blob table (doc_id, doc TEXT NOT NULL) into the
    typed-column schema, preserving doc_ids and migrating row data.

    Development versions of this backend stored each record as a JSON
    blob in a ``doc`` column. An old DB carried over crashes every insert
    with ``NOT NULL constraint failed: <table>.doc`` — detect the shape,
    rebuild, and re-import the JSON payloads.
    """
    # Whole rebuild in one transaction — the connection is autocommit,
    # so a mid-migration crash must not leave a renamed-away table.
    conn.execute('BEGIN IMMEDIATE')
    migrated = 0
    try:
        rows = conn.execute(f'SELECT doc_id, doc FROM "{table}"').fetchall()
        conn.execute(f'ALTER TABLE "{table}" RENAME TO "{table}_legacy"')
        conn.execute(ddl)
        for doc_id, doc_json in rows:
            try:
                doc = json.loads(doc_json)
            except (TypeError, json.JSONDecodeError):
                doc = None
            if not isinstance(doc, dict):
                logging.warning(
                    'Skipping unparseable legacy row doc_id=%s in %s',
                    doc_id, table,
                )
                continue
            known, extra = _split_doc(doc, known_columns)
            names = [c for c in known_columns if c in known]
            values = [
                _serialize_value(c, known[c], bool_columns, json_columns)
                for c in names
            ]
            if extra:
                names.append('extra')
                values.append(json.dumps(extra))
            names.insert(0, 'doc_id')
            values.insert(0, doc_id)
            placeholders = ', '.join('?' for _ in values)
            conn.execute(
                f'INSERT INTO "{table}" ({", ".join(names)}) '
                f'VALUES ({placeholders})',
                tuple(values),
            )
            migrated += 1
        conn.execute(f'DROP TABLE "{table}_legacy"')
    except Exception:
        conn.execute('ROLLBACK')
        raise
    else:
        conn.execute('COMMIT')
    logging.info('Migrated %d row(s) from legacy doc-blob table %r',
                 migrated, table)


def _guard_incompatible_columns(conn: sqlite3.Connection, table: str,
                                known_columns: frozenset) -> None:
    """Fail fast on NOT NULL columns the current schema doesn't write.

    A leftover NOT NULL column we never populate makes every insert fail
    with a cryptic IntegrityError — surface it as an actionable error.
    """
    allowed = set(known_columns) | {'doc_id', 'extra'}
    offenders = [
        row[1] for row in _table_columns(conn, table)
        if row[1] not in allowed and row[3] and row[4] is None
    ]
    if offenders:
        raise sqlite3.DatabaseError(
            f'Table {table!r} has NOT NULL column(s) the current schema '
            f'does not write: {", ".join(offenders)}. The database was '
            'created by an incompatible version — back it up and remove '
            'it, or migrate the data manually.'
        )

# Server-gated key release (docs/true-one-time.md §6): one row per
# key-release share, keyed by the public file id. `v` NULL marks a
# pending share (/upload/begin done, /upload not yet finished); a row is
# deleted outright to burn H on lockout, expiry or manual deletion.
# Kept off the files table because the share must exist before the file
# record does (two-phase upload). `created_by` binds the pending share
# to the account that minted it. Columns added post-release are covered
# by _MIGRATABLE_COLUMNS below.
_FILE_KEYS_DDL = """
CREATE TABLE IF NOT EXISTS file_keys (
    doc_id INTEGER PRIMARY KEY AUTOINCREMENT,
    file_id TEXT UNIQUE,
    h TEXT,
    v TEXT,
    salt TEXT,
    ticket_hash TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    released_at TEXT,
    created_at TEXT,
    created_by TEXT
)
"""

# Columns added after a table first shipped land here: _ensure_schema
# back-fills them via ALTER TABLE on databases created before they
# existed, so upgrading in place needs no migration script.
_MIGRATABLE_COLUMNS = (
    ('files', 'receipt_hash', 'TEXT'),
    ('file_keys', 'created_by', 'TEXT'),
    ('file_keys', 'salt', 'TEXT'),
    ('file_keys', 'ticket_hash', 'TEXT'),
)

# Dropzones (docs/adr/0001): the one-shot reversed flow. `v`/`ws`/`sv`
# are wiped (NULLed) on release, expiry and lockout-burn — the zone row
# stays for bookkeeping, like files outliving file_keys. A zone carries
# exactly one link (`link_consumed_at` stamps its death) and at most
# one submission (`dropzone_id UNIQUE` on dropzone_submissions).
DROPZONE_BOOL_COLUMNS = frozenset({'notify_on_submission'})
DROPZONE_JSON_COLUMNS = frozenset()
DROPZONE_TEXT_COLUMNS = frozenset({
    'id', 'salt', 'ws', 'v', 'sv', 'attempts', 'expiry_at', 'created_at',
    'created_by', 'link_consumed_at', 'released_at', 'collected_at',
    'collected_by_ip', 'status', 'notification_email',
    'notification_sent_at', 'notification_claimed_at', 'language',
    'memo',
})
DROPZONE_COLUMNS = (
    DROPZONE_BOOL_COLUMNS | DROPZONE_JSON_COLUMNS | DROPZONE_TEXT_COLUMNS
)

DROPZONE_SUBMISSION_BOOL_COLUMNS = frozenset({'decryption_success'})
DROPZONE_SUBMISSION_JSON_COLUMNS = frozenset()
DROPZONE_SUBMISSION_TEXT_COLUMNS = frozenset({
    'submitted_by_ip',
    'id', 'dropzone_id', 'path', 'type', 'wk', 'receipt_hash',
    'created_at',
})
DROPZONE_SUBMISSION_COLUMNS = (
    DROPZONE_SUBMISSION_BOOL_COLUMNS | DROPZONE_SUBMISSION_JSON_COLUMNS
    | DROPZONE_SUBMISSION_TEXT_COLUMNS
)

_DROPZONES_DDL = """
CREATE TABLE IF NOT EXISTS dropzones (
    doc_id INTEGER PRIMARY KEY AUTOINCREMENT,
    id TEXT UNIQUE,
    salt TEXT,
    ws TEXT,
    v TEXT,
    sv TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    expiry_at TEXT,
    created_at TEXT,
    created_by TEXT,
    link_consumed_at TEXT,
    released_at TEXT,
    ticket_hash TEXT,
    collected_at TEXT,
    collected_by_ip TEXT,
    status TEXT,
    notify_on_submission INTEGER,
    notification_email TEXT,
    notification_sent_at TEXT,
    notification_claimed_at TEXT,
    language TEXT,
    memo TEXT,
    extra TEXT
)
"""

_DROPZONE_SUBMISSIONS_DDL = """
CREATE TABLE IF NOT EXISTS dropzone_submissions (
    doc_id INTEGER PRIMARY KEY AUTOINCREMENT,
    id TEXT UNIQUE,
    dropzone_id TEXT UNIQUE,
    path TEXT,
    type TEXT,
    wk TEXT,
    receipt_hash TEXT,
    submitted_by_ip TEXT,
    decryption_success INTEGER,
    created_at TEXT,
    extra TEXT
)
"""

# Domain label for the bearer ticket a released share downloads with. The
# ticket is deterministic — HKDF-SHA256(ikm=H) — so the winner recomputes
# it from the H /release handed it; the server stores only its SHA-256 and
# the ticket itself never leaves either side in a response body.
_DOWNLOAD_TICKET_INFO = b'buzzdrop-download-ticket'


def _dz_collect_ticket(ws_hex: str) -> str:
    """Derive the collect ticket (hex) from the released wS — the
    dropzone mirror of _download_ticket. The release winner recomputes
    it client-side; the server stores only its SHA-256."""
    prk = hmac.new(b'\x00' * 32, bytes.fromhex(ws_hex), hashlib.sha256).digest()
    return hmac.new(prk, b'buzzdrop-collect-ticket' + b'\x01',
                    hashlib.sha256).hexdigest()


def _download_ticket(h_hex: str) -> str:
    """Derive the download ticket (hex) from the server share H —
    RFC 5869 HKDF-SHA256 with a zero salt, one expand block."""
    prk = hmac.new(b'\x00' * 32, bytes.fromhex(h_hex), hashlib.sha256).digest()
    return hmac.new(prk, _DOWNLOAD_TICKET_INFO + b'\x01',
                    hashlib.sha256).hexdigest()


def _is_valid_ticket(ticket_hex) -> bool:
    """A ticket is _TICKET_HEX_LENGTH lowercase hex characters — anything
    else is refused before it can reach bytes.fromhex."""
    return (isinstance(ticket_hex, str) and len(ticket_hex) == _TICKET_HEX_LENGTH
            and all(c in '0123456789abcdef' for c in ticket_hex))


def _ticket_digest(ticket_hex: str) -> str:
    """What the store keeps of a ticket: its SHA-256, never the ticket."""
    return hashlib.sha256(bytes.fromhex(ticket_hex)).hexdigest()


def _serialize_value(column: str, value: Any,
                     bool_columns: frozenset,
                     json_columns: frozenset) -> Any:
    if value is None:
        return None
    if column in bool_columns:
        return 1 if value else 0
    if column in json_columns:
        return json.dumps(value)
    return value


def _split_doc(doc: Mapping[str, Any], known_columns: frozenset
               ) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Split a field dict into known columns and an `extra` overflow dict."""
    known: Dict[str, Any] = {}
    extra: Dict[str, Any] = {}
    for key, value in doc.items():
        if key == 'doc_id' or key == 'extra':
            logging.warning(
                'Document key %r conflicts with a reserved column name and '
                'was dropped on write', key,
            )
            continue
        if key in known_columns:
            known[key] = value
        else:
            extra[key] = value
    return known, extra


class _SQLiteStoreBase:
    """Shared row<->dict plumbing for the SQLite stores."""

    table: str = ''
    columns: frozenset = frozenset()
    bool_columns: frozenset = frozenset()
    json_columns: frozenset = frozenset()

    def __init__(self, backend: 'SQLiteBackend'):
        self._backend = backend

    def _conn(self) -> sqlite3.Connection:
        return self._backend._connection()

    # -- row mapping -----------------------------------------------------
    def _row_to_doc(self, row: sqlite3.Row) -> Dict[str, Any]:
        doc: Dict[str, Any] = {'doc_id': row['doc_id']}
        for column in self.columns:
            value = row[column]
            if column in self.bool_columns:
                doc[column] = None if value is None else bool(value)
            elif column in self.json_columns:
                doc[column] = None if value is None else json.loads(value)
            else:
                doc[column] = value
        if row['extra']:
            # setdefault: typed columns win over stale extra copies, so a
            # field promoted to a real column later is never shadowed.
            for key, value in json.loads(row['extra']).items():
                doc.setdefault(key, value)
        return doc

    def _doc_to_insert(self, doc: Mapping[str, Any],
                       doc_id: Optional[int]) -> Tuple[List[str], List[Any]]:
        known, extra = _split_doc(doc, self.columns)
        names = [c for c in self.columns if c in known]
        values = [
            _serialize_value(c, known[c], self.bool_columns, self.json_columns)
            for c in names
        ]
        if extra:
            names.append('extra')
            values.append(json.dumps(extra))
        if doc_id is not None:
            names.insert(0, 'doc_id')
            values.insert(0, doc_id)
        return names, values

    # -- shared helpers ----------------------------------------------------
    def _select(self, where: str = '', params: Tuple[Any, ...] = ()
                ) -> List[Dict[str, Any]]:
        sql = f'SELECT * FROM "{self.table}"'
        if where:
            sql += f' WHERE {where}'
        sql += ' ORDER BY doc_id'
        cursor = self._conn().execute(sql, params)
        return [self._row_to_doc(row) for row in cursor.fetchall()]

    def _filter_clause(self, filters: Mapping[str, Any],
                       ) -> Tuple[str, Tuple[Any, ...], Dict[str, Any]]:
        """
        Split equality filters into a SQL WHERE clause for known columns
        plus a leftover dict evaluated in Python.
        """
        clauses: List[str] = []
        params: List[Any] = []
        leftover: Dict[str, Any] = {}
        for key, value in filters.items():
            if key == 'doc_id':
                clauses.append('doc_id = ?')
                params.append(value)
            elif key in self.columns and key not in self.json_columns:
                if value is None:
                    clauses.append(f'"{key}" IS NULL')
                elif key in self.bool_columns:
                    clauses.append(f'"{key}" = ?')
                    params.append(1 if value else 0)
                else:
                    clauses.append(f'"{key}" = ?')
                    params.append(value)
            else:
                # JSON columns and unknown fields compare in Python
                leftover[key] = value
        return ' AND '.join(clauses), tuple(params), leftover

    @staticmethod
    def _match_leftover(doc: Dict[str, Any], leftover: Dict[str, Any]) -> bool:
        return all(doc.get(key) == value for key, value in leftover.items())

    def all(self) -> List[Dict[str, Any]]:
        return self._select()

    def list_by(self, **filters: Any) -> List[Dict[str, Any]]:
        where, params, leftover = self._filter_clause(filters)
        rows = self._select(where, params)
        if leftover:
            rows = [doc for doc in rows if self._match_leftover(doc, leftover)]
        return rows

    def get_by(self, **filters: Any) -> Optional[Dict[str, Any]]:
        rows = self.list_by(**filters)
        return rows[0] if rows else None

    def _update_by_clause(self, fields: Mapping[str, Any],
                          where: str, params: Tuple[Any, ...]) -> bool:
        assignments: List[str] = []
        values: List[Any] = []
        extra_updates: Dict[str, Any] = {}
        for key, value in fields.items():
            if key == 'doc_id':
                raise ValueError('doc_id cannot be updated')
            if key in self.columns:
                assignments.append(f'"{key}" = ?')
                values.append(
                    _serialize_value(key, value, self.bool_columns, self.json_columns)
                )
            else:
                if not _SAFE_IDENTIFIER.match(key):
                    raise ValueError(f'Cannot update non-identifier field {key!r}')
                extra_updates[key] = value
        if extra_updates:
            assignments.append(
                "extra = json_set(COALESCE(extra, '{}'), "
                + ', '.join(
                    f"'$.{key}', json(?)" for key in extra_updates
                )
                + ')'
            )
            values.extend(json.dumps(v) for v in extra_updates.values())
        if not assignments:
            return False
        cursor = self._conn().execute(
            f'UPDATE "{self.table}" SET {", ".join(assignments)} WHERE {where}',
            tuple(values) + params,
        )
        return cursor.rowcount > 0

    def truncate(self) -> None:
        self._conn().execute(f'DELETE FROM "{self.table}"')


class SQLiteFileStore(_SQLiteStoreBase, FileStore):
    """FileStore backed by the `files` table."""

    table = 'files'
    columns = FILE_COLUMNS
    bool_columns = FILE_BOOL_COLUMNS
    json_columns = FILE_JSON_COLUMNS

    def insert(self, doc: Mapping[str, Any], doc_id: Optional[int] = None) -> int:
        names, values = self._doc_to_insert(doc, doc_id)
        placeholders = ', '.join('?' for _ in values)
        cursor = self._conn().execute(
            f'INSERT INTO "{self.table}" ({", ".join(names)}) '
            f'VALUES ({placeholders})',
            tuple(values),
        )
        return cursor.lastrowid

    def get_by_id(self, file_id: str) -> Optional[Dict[str, Any]]:
        return self.get_by(id=file_id)

    def update_fields(self, file_id: str, fields: Mapping[str, Any]) -> bool:
        return self._update_by_clause(fields, 'id = ?', (file_id,))

    def claim_notification_send(self, file_id: str) -> bool:
        cursor = self._conn().execute(
            f'UPDATE "{self.table}" '
            'SET notification_claimed_at = ? '
            'WHERE id = ? '
            'AND notification_sent_at IS NULL '
            'AND notification_claimed_at IS NULL',
            (now_iso(), file_id),
        )
        return cursor.rowcount > 0

    def delete(self, file_id: str) -> bool:
        cursor = self._conn().execute(
            f'DELETE FROM "{self.table}" WHERE id = ?', (file_id,)
        )
        return cursor.rowcount > 0

    # -- file_keys: server-gated key release --------------------------------

    def create_key_share(self, file_id: str, h_hex: str,
                         created_by: Optional[str] = None,
                         created_at: Optional[str] = None) -> bool:
        try:
            self._conn().execute(
                'INSERT INTO file_keys '
                '(file_id, h, v, attempts, released_at, created_at, '
                ' created_by) '
                'VALUES (?, ?, NULL, 0, NULL, ?, ?)',
                (file_id, h_hex,
                 created_at or now_iso(), created_by),
            )
            return True
        except sqlite3.IntegrityError:
            # file_id UNIQUE collision — a share already exists
            return False

    def bind_key_verifier(self, file_id: str, v_hex: str,
                          salt_hex: Optional[str] = None) -> bool:
        cursor = self._conn().execute(
            'UPDATE file_keys SET v = ?, salt = ? '
            'WHERE file_id = ? AND v IS NULL AND released_at IS NULL',
            (v_hex, salt_hex, file_id),
        )
        return cursor.rowcount > 0

    def get_key_share(self, file_id: str) -> Optional[Dict[str, Any]]:
        row = self._conn().execute(
            'SELECT file_id, h, v, salt, ticket_hash, attempts, '
            'released_at, created_at, created_by '
            'FROM file_keys WHERE file_id = ?',
            (file_id,),
        ).fetchone()
        return dict(row) if row else None

    def attempt_key_release(self, file_id: str, v_hex: str,
                            max_attempts: int,
                            burn_on_lockout: bool) -> Dict[str, Any]:
        """
        One full release attempt — read, decide, and write inside a single
        BEGIN IMMEDIATE transaction, so concurrent requests serialize on
        the write lock instead of all passing a shared read gate.

        Returns a dict with ``status``:
          'missing_file'  — no files row for file_id
          'missing_share' — file exists, no file_keys row
          'pending'       — share exists but V was never bound
          'released'      — released_at already set
          'locked'        — attempts exhausted (row deleted when burning)
          'expired'       — file past expiry_at (share deleted, row
                            marked expired; caller deletes the blob via
                            the returned ``path``)
          'ok'            — verifier matched; ``h`` released once and
                            h/v wiped from the row; the digest of the
                            download ticket derived from H is stored on
                            the row (the ticket itself is not returned —
                            the client recomputes it from ``h``)
          'denied'        — verifier miss; ``attempts``/``attempts_remaining``
                            describe the counted failure
        """
        conn = self._conn()
        destroyed = False  # a row holding H was deleted → checkpoint WAL
        conn.execute('BEGIN IMMEDIATE')
        try:
            row = conn.execute(
                'SELECT f.status AS file_status, f.expiry_at, f.path, '
                '       k.h, k.v, k.attempts, k.released_at '
                'FROM files f LEFT JOIN file_keys k ON k.file_id = f.id '
                'WHERE f.id = ?',
                (file_id,),
            ).fetchone()

            if row is None:
                result: Dict[str, Any] = {'status': 'missing_file'}
            elif row['released_at'] is not None:
                result = {'status': 'released'}
            elif row['h'] is None and row['v'] is None \
                    and row['attempts'] is None:
                result = {'status': 'missing_share'}
            elif row['v'] is None:
                result = {'status': 'pending'}
            elif row['attempts'] >= max_attempts:
                if burn_on_lockout:
                    conn.execute(
                        'DELETE FROM file_keys WHERE file_id = ?',
                        (file_id,))
                    destroyed = True
                self._mark_release_failed(conn, file_id)
                result = {'status': 'locked'}
            elif self._share_file_expired(row):
                # Expired = share gone: flip the record and destroy H in
                # the same transaction.
                if row['file_status'] != 'expired':
                    conn.execute(
                        "UPDATE files SET status = 'expired' WHERE id = ?",
                        (file_id,))
                conn.execute(
                    'DELETE FROM file_keys WHERE file_id = ?', (file_id,))
                destroyed = True
                result = {'status': 'expired', 'path': row['path']}
            # Constant-time verifier check — the match decision must not
            # leak timing. Everything above and below runs under the write
            # lock, so only this attempt observes this share state.
            elif secrets.compare_digest(row['v'], v_hex):
                ticket_hash = _ticket_digest(_download_ticket(row['h']))
                conn.execute(
                    'UPDATE file_keys SET released_at = ?, '
                    'h = NULL, v = NULL, ticket_hash = ? WHERE file_id = ?',
                    (now_iso(), ticket_hash, file_id),
                )
                # H and V are wiped with the claim: post-release the row
                # keeps only bookkeeping plus the ticket digest, so a
                # later DB theft yields nothing crackable. The ticket
                # itself is never stored nor sent — the winner recomputes
                # it from the H it just got.
                result = {'status': 'ok', 'h': row['h']}
            else:
                conn.execute(
                    'UPDATE file_keys SET attempts = attempts + 1 '
                    'WHERE file_id = ?',
                    (file_id,))
                attempts = row['attempts'] + 1
                if attempts >= max_attempts:
                    if burn_on_lockout:
                        conn.execute(
                            'DELETE FROM file_keys WHERE file_id = ?',
                            (file_id,))
                        destroyed = True
                    self._mark_release_failed(conn, file_id)
                    result = {'status': 'locked'}
                else:
                    result = {
                        'status': 'denied',
                        'attempts': attempts,
                        'attempts_remaining': max_attempts - attempts,
                    }
            conn.execute('COMMIT')
        except Exception:
            conn.execute('ROLLBACK')
            raise
        if destroyed:
            self._backend.checkpoint_wal()
        return result

    @staticmethod
    def _mark_release_failed(conn, file_id: str) -> None:
        """Lockout is a terminal "never decrypted" — record it on the
        files row (NULL-guarded, like record_decryption_result) so the
        dashboard shows Failed instead of a misleading Downloaded."""
        conn.execute(
            'UPDATE files SET decryption_success = 0 WHERE id = ? '
            'AND decryption_success IS NULL',
            (file_id,))

    @staticmethod
    def _release_stale(released_at: Optional[str],
                       ttl_seconds: Optional[int]) -> bool:
        """True when a released share's download window has closed —
        released at least ttl_seconds ago, or an unparseable timestamp
        (fail closed)."""
        if released_at is None or ttl_seconds is None:
            return False
        try:
            released = parse_timestamp(released_at)
        except (TypeError, ValueError):
            return True
        return utcnow() >= released + timedelta(seconds=ttl_seconds)

    @staticmethod
    def _share_file_expired(joined_row) -> bool:
        """True when the joined files row is expired/expiring now."""
        if joined_row['file_status'] == 'expired':
            return True
        expiry_at = joined_row['expiry_at']
        if not expiry_at:
            return False
        try:
            return utcnow() >= parse_timestamp(expiry_at)
        except ValueError:
            return False

    def record_decryption_result(self, file_id: str, success: bool) -> bool:
        # decryption_reported marks this False as recipient-reported, not
        # lockout-stamped — the owner's status label depends on it (#465).
        cursor = self._conn().execute(
            "UPDATE files SET decryption_success = ?, "
            "extra = json_set(COALESCE(extra, '{}'), "
            "'$.decryption_reported', json('true')) "
            'WHERE id = ? AND decryption_success IS NULL',
            (1 if success else 0, file_id),
        )
        return cursor.rowcount > 0

    def claim_download_with_ticket(self, file_id: str,
                                   ticket_hex: Optional[str],
                                   ip_address: str,
                                   download_ttl_seconds: Optional[int] = None
                                   ) -> Dict[str, Any]:
        """
        Verify the bearer ticket a release minted and claim the blob in one
        BEGIN IMMEDIATE transaction, so the read-check-claim cycle
        serializes like attempt_key_release.

        The ticket is checked before any state is told apart: a missing
        drop, an unreleased share and a wrong or spent ticket all answer
        the same 'forbidden', so the response reveals nothing (#240).

        Returns a dict with ``status``:
          'forbidden'          — no matching live ticket: the drop is
                                 missing, its share was never released,
                                 or the ticket is wrong or already spent
          'already_downloaded' — downloaded_at already stamped (a racing
                                 claim won)
          'expired'            — ticket matched but the file is past
                                 expiry_at, or the release is at least
                                 download_ttl_seconds old (share row
                                 destroyed; ``path`` for blob cleanup)
          'ok'                 — ticket matched; downloaded_at stamped and
                                 ticket_hash consumed: it moves to the
                                 files row as spent_ticket_hash, which a
                                 failure report must match (#578)
        """
        conn = self._conn()
        destroyed = False
        conn.execute('BEGIN IMMEDIATE')
        try:
            row = conn.execute(
                'SELECT f.status AS file_status, f.expiry_at, f.path, '
                '       f.downloaded_at, k.released_at, k.ticket_hash '
                'FROM files f LEFT JOIN file_keys k ON k.file_id = f.id '
                'WHERE f.id = ?',
                (file_id,),
            ).fetchone()

            presented = (
                _ticket_digest(ticket_hex)
                if _is_valid_ticket(ticket_hex)
                else None
            )
            if (row is None or row['ticket_hash'] is None
                    or presented is None
                    or not secrets.compare_digest(
                        row['ticket_hash'], presented)):
                # Everyone without the winner's ticket gets one answer:
                # missing drop, unreleased share, wrong or spent ticket
                # are indistinguishable (#240).
                result: Dict[str, Any] = {'status': 'forbidden'}
            elif row['downloaded_at'] is not None:
                result = {'status': 'already_downloaded'}
            elif self._share_file_expired(row) or self._release_stale(
                    row['released_at'], download_ttl_seconds):
                # A release nobody downloaded in time is as dead as an
                # expired file: same flip, same share destruction.
                if row['file_status'] != 'expired':
                    conn.execute(
                        "UPDATE files SET status = 'expired' WHERE id = ?",
                        (file_id,))
                conn.execute(
                    'DELETE FROM file_keys WHERE file_id = ?', (file_id,))
                destroyed = True
                result = {'status': 'expired', 'path': row['path']}
            else:
                now = now_iso()
                cursor = conn.execute(
                    'UPDATE files SET downloaded_at = ?, '
                    'downloaded_by_ip = ?, spent_ticket_hash = ? '
                    'WHERE id = ? AND downloaded_at IS NULL',
                    (now, ip_address, row['ticket_hash'], file_id),
                )
                if cursor.rowcount:
                    conn.execute(
                        'UPDATE file_keys SET ticket_hash = NULL '
                        'WHERE file_id = ?',
                        (file_id,))
                    result = {'status': 'ok'}
                else:
                    result = {'status': 'already_downloaded'}
            conn.execute('COMMIT')
        except Exception:
            conn.execute('ROLLBACK')
            raise
        if destroyed:
            self._backend.checkpoint_wal()
        return result

    def expire_unclaimed_releases(self, older_than_seconds: int
                                  ) -> List[Dict[str, Any]]:
        cutoff_iso = to_utc_iso(
            utcnow() - timedelta(seconds=older_than_seconds))
        conn = self._conn()
        conn.execute('BEGIN IMMEDIATE')
        try:
            # Released, never downloaded, window closed: H is gone and the
            # ticket is no longer honoured, so the blob serves no one.
            # Malformed released_at counts as stale — fail closed.
            rows = conn.execute(
                'SELECT f.id, f.path FROM files f '
                'JOIN file_keys k ON k.file_id = f.id '
                'WHERE k.released_at IS NOT NULL '
                'AND f.downloaded_at IS NULL '
                "AND COALESCE(f.status, '') != 'expired' "
                'AND (k.released_at <= ? '
                '     OR NOT is_iso_timestamp(k.released_at))',
                (cutoff_iso,),
            ).fetchall()
            for row in rows:
                conn.execute(
                    "UPDATE files SET status = 'expired' WHERE id = ?",
                    (row['id'],))
                conn.execute(
                    'DELETE FROM file_keys WHERE file_id = ?', (row['id'],))
            conn.execute('COMMIT')
        except Exception:
            conn.execute('ROLLBACK')
            raise
        if rows:
            self._backend.checkpoint_wal()
        return [{'id': row['id'], 'path': row['path']} for row in rows]

    def purge_stale_key_shares(self, older_than_seconds: int) -> int:
        cutoff_iso = to_utc_iso(
            utcnow() - timedelta(seconds=older_than_seconds))
        # A pending share that never finished is dead weight: its H can
        # never be legitimately bound again, so failing closed is correct.
        cursor = self._conn().execute(
            'DELETE FROM file_keys WHERE v IS NULL AND released_at IS NULL '
            'AND (created_at < ? OR NOT is_iso_timestamp(created_at))',
            (cutoff_iso,),
        )
        return cursor.rowcount

    def delete_key_share(self, file_id: str) -> bool:
        cursor = self._conn().execute(
            'DELETE FROM file_keys WHERE file_id = ?', (file_id,)
        )
        return cursor.rowcount > 0

    def burn_key_share(self, file_id: str) -> bool:
        """delete_key_share + WAL checkpoint — used when H is destroyed."""
        removed = self.delete_key_share(file_id)
        if removed:
            self._backend.checkpoint_wal()
        return removed

    # -- dropzones -----------------------------------------------------

    @staticmethod
    def _dropzone_row_to_doc(row: sqlite3.Row) -> Dict[str, Any]:
        doc: Dict[str, Any] = {'doc_id': row['doc_id']}
        for column in DROPZONE_COLUMNS:
            value = row[column]
            if column in DROPZONE_BOOL_COLUMNS:
                doc[column] = None if value is None else bool(value)
            else:
                doc[column] = value
        if row['extra']:
            for key, value in json.loads(row['extra']).items():
                doc.setdefault(key, value)
        return doc

    @staticmethod
    def _submission_row_to_doc(row: sqlite3.Row) -> Dict[str, Any]:
        doc: Dict[str, Any] = {'doc_id': row['doc_id']}
        for column in DROPZONE_SUBMISSION_COLUMNS:
            value = row[column]
            if column in DROPZONE_SUBMISSION_BOOL_COLUMNS:
                doc[column] = None if value is None else bool(value)
            else:
                doc[column] = value
        if row['extra']:
            for key, value in json.loads(row['extra']).items():
                doc.setdefault(key, value)
        return doc

    @staticmethod
    def _insert_submission(conn: sqlite3.Connection,
                           submission: Mapping[str, Any]) -> None:
        known, extra = _split_doc(submission, DROPZONE_SUBMISSION_COLUMNS)
        names = [c for c in DROPZONE_SUBMISSION_COLUMNS if c in known]
        values = [
            _serialize_value(c, known[c],
                             DROPZONE_SUBMISSION_BOOL_COLUMNS,
                             DROPZONE_SUBMISSION_JSON_COLUMNS)
            for c in names
        ]
        if extra:
            names.append('extra')
            values.append(json.dumps(extra))
        placeholders = ', '.join('?' for _ in values)
        conn.execute(
            f'INSERT INTO dropzone_submissions ({", ".join(names)}) '
            f'VALUES ({placeholders})',
            tuple(values),
        )

    @staticmethod
    def _wipe_dropzone_secrets(conn: sqlite3.Connection,
                               dropzone_id: str,
                               mark_expired: bool = False) -> None:
        """NULL out v/ws/sv — the crypto-shredding half of expiry, burn
        and release. The zone row stays for bookkeeping."""
        if mark_expired:
            conn.execute(
                "UPDATE dropzones SET status = 'expired', v = NULL, "
                'ws = NULL, sv = NULL WHERE id = ?',
                (dropzone_id,))
        else:
            conn.execute(
                'UPDATE dropzones SET v = NULL, ws = NULL, sv = NULL '
                'WHERE id = ?',
                (dropzone_id,))

    @staticmethod
    def _dropzone_row_expired(row: sqlite3.Row,
                              status_key: str = 'zone_status') -> bool:
        """True when the zone row (or a join carrying it) is expired."""
        status = row[status_key] if status_key in row.keys() else row['status']
        if status == 'expired':
            return True
        expiry_at = row['expiry_at']
        if not expiry_at:
            return False
        try:
            return utcnow() >= parse_timestamp(expiry_at)
        except ValueError:
            return False

    def create_dropzone(self, doc: Mapping[str, Any]) -> bool:
        known, extra = _split_doc(doc, DROPZONE_COLUMNS)
        names = [c for c in DROPZONE_COLUMNS if c in known]
        values = [
            _serialize_value(c, known[c],
                             DROPZONE_BOOL_COLUMNS,
                             DROPZONE_JSON_COLUMNS)
            for c in names
        ]
        if extra:
            names.append('extra')
            values.append(json.dumps(extra))
        placeholders = ', '.join('?' for _ in values)
        try:
            self._conn().execute(
                f'INSERT INTO dropzones ({", ".join(names)}) '
                f'VALUES ({placeholders})',
                tuple(values),
            )
            return True
        except sqlite3.IntegrityError:
            return False

    def get_dropzone(self, dropzone_id: str) -> Optional[Dict[str, Any]]:
        row = self._conn().execute(
            'SELECT * FROM dropzones WHERE id = ?', (dropzone_id,),
        ).fetchone()
        return self._dropzone_row_to_doc(row) if row else None

    def list_dropzones(self, username: str) -> List[Dict[str, Any]]:
        rows = self._conn().execute(
            'SELECT * FROM dropzones WHERE created_by = ? ORDER BY doc_id',
            (username,),
        ).fetchall()
        return [self._dropzone_row_to_doc(row) for row in rows]

    def update_dropzone_fields(self, dropzone_id: str,
                               fields: Mapping[str, Any]) -> bool:
        assignments: List[str] = []
        values: List[Any] = []
        extra_updates: Dict[str, Any] = {}
        for key, value in fields.items():
            if key == 'doc_id':
                raise ValueError('doc_id cannot be updated')
            if key in DROPZONE_COLUMNS:
                assignments.append(f'"{key}" = ?')
                values.append(
                    _serialize_value(key, value,
                                     DROPZONE_BOOL_COLUMNS,
                                     DROPZONE_JSON_COLUMNS)
                )
            else:
                if not _SAFE_IDENTIFIER.match(key):
                    raise ValueError(
                        f'Cannot update non-identifier field {key!r}')
                extra_updates[key] = value
        if extra_updates:
            assignments.append(
                "extra = json_set(COALESCE(extra, '{}'), "
                + ', '.join(
                    f"'$.{key}', json(?)" for key in extra_updates
                )
                + ')'
            )
            values.extend(json.dumps(v) for v in extra_updates.values())
        if not assignments:
            return False
        cursor = self._conn().execute(
            f'UPDATE dropzones SET {", ".join(assignments)} WHERE id = ?',
            tuple(values) + (dropzone_id,),
        )
        return cursor.rowcount > 0

    def expire_dropzone_unconsumed(self, dropzone_id: str) -> bool:
        """Mark the zone expired and shred its secrets — but only while
        the link is still unconsumed. The conditional UPDATE makes the
        lazy expiry race-safe against a concurrent consume: a landed
        submission outlives the deadline either way."""
        cursor = self._conn().execute(
            "UPDATE dropzones SET status = 'expired', v = NULL, "
            'ws = NULL, sv = NULL WHERE id = ? AND link_consumed_at IS NULL',
            (dropzone_id,),
        )
        return cursor.rowcount > 0

    def get_dropzone_submission(self, dropzone_id: str
                                ) -> Optional[Dict[str, Any]]:
        row = self._conn().execute(
            'SELECT * FROM dropzone_submissions WHERE dropzone_id = ?',
            (dropzone_id,),
        ).fetchone()
        return self._submission_row_to_doc(row) if row else None

    def list_dropzone_submissions(self) -> List[Dict[str, Any]]:
        rows = self._conn().execute(
            'SELECT * FROM dropzone_submissions ORDER BY doc_id',
        ).fetchall()
        return [self._submission_row_to_doc(row) for row in rows]

    def consume_for_submission(self, dropzone_id: str, sv_hex: str,
                               submission: Mapping[str, Any]) -> Dict[str, Any]:
        conn = self._conn()
        destroyed = False
        conn.execute('BEGIN IMMEDIATE')
        try:
            zone = conn.execute(
                'SELECT * FROM dropzones WHERE id = ?', (dropzone_id,),
            ).fetchone()
            if zone is None:
                result: Dict[str, Any] = {'status': 'missing'}
            elif (not isinstance(sv_hex, str) or zone['sv'] is None
                    or not secrets.compare_digest(zone['sv'], sv_hex)):
                # sv first — no sv, no information: a bare dropzone_id
                # can't burn the link and can't tell a consumed or
                # expired zone apart from a wrong sv.
                result = {'status': 'bad_sv'}
            elif (self._dropzone_row_expired(zone, 'status')
                    and zone['link_consumed_at'] is None):
                # Expiry bounds the submit window only — a landed
                # submission never gets its secrets wiped here, and the
                # consumed answer below beats 'expired' for a late
                # re-submit anyway.
                self._wipe_dropzone_secrets(conn, dropzone_id,
                                            mark_expired=True)
                destroyed = True
                result = {'status': 'expired'}
            elif zone['link_consumed_at'] is not None:
                result = {'status': 'consumed'}
            else:
                conn.execute(
                    'UPDATE dropzones SET link_consumed_at = ? '
                    'WHERE id = ?',
                    (now_iso(), dropzone_id),
                )
                self._insert_submission(conn, submission)
                result = {'status': 'ok'}
            conn.execute('COMMIT')
        except Exception:
            conn.execute('ROLLBACK')
            raise
        if destroyed:
            self._backend.checkpoint_wal()
        return result

    def attempt_dropzone_release(self, dropzone_id: str, v_hex: str,
                                 max_attempts: int,
                                 burn_on_lockout: bool) -> Dict[str, Any]:
        """
        One full release attempt in a single BEGIN IMMEDIATE — the
        dropzone mirror of attempt_key_release.

        Returns a dict with ``status``:
          'missing'       — no zone row
          'released'      — released_at already set
          'expired'       — zone past expiry_at (secrets wiped, 'path'
                            carries a submission blob for cleanup)
          'locked'        — attempts exhausted (secrets wiped when
                            burn_on_lockout)
          'no_submission' — link not yet consumed: ws must not leave
                            before there is something to decrypt
          'ok'            — verifier matched; 'ws' handed out once,
                            v/ws/sv wiped
          'denied'        — miss; 'attempts'/'attempts_remaining'
        """
        conn = self._conn()
        destroyed = False
        conn.execute('BEGIN IMMEDIATE')
        try:
            row = conn.execute(
                'SELECT z.status AS zone_status, z.expiry_at, z.v, z.ws, '
                '       z.attempts, z.released_at, z.link_consumed_at, '
                '       s.path AS submission_path '
                'FROM dropzones z LEFT JOIN dropzone_submissions s '
                '    ON s.dropzone_id = z.id '
                'WHERE z.id = ?',
                (dropzone_id,),
            ).fetchone()

            if row is None:
                result: Dict[str, Any] = {'status': 'missing'}
            elif row['released_at'] is not None:
                result = {'status': 'released'}
            elif (self._dropzone_row_expired(row)
                    and row['submission_path'] is None):
                # Expiry bounds the submission window, not collection:
                # a landed submission stays collectable past it.
                self._wipe_dropzone_secrets(conn, dropzone_id,
                                            mark_expired=True)
                destroyed = True
                result = {'status': 'expired', 'path': row['submission_path']}
            elif row['attempts'] >= max_attempts:
                if burn_on_lockout:
                    self._wipe_dropzone_secrets(conn, dropzone_id)
                    destroyed = True
                result = {'status': 'locked'}
            elif (row['link_consumed_at'] is None
                    or row['submission_path'] is None):
                result = {'status': 'no_submission'}
            elif (row['v'] is not None
                    and secrets.compare_digest(row['v'], v_hex)):
                conn.execute(
                    'UPDATE dropzones SET released_at = ?, '
                    'v = NULL, ws = NULL, sv = NULL, ticket_hash = ? '
                    'WHERE id = ?',
                    (now_iso(), _ticket_digest(
                        _dz_collect_ticket(row['ws'])), dropzone_id),
                )
                # ws/v wiped with the claim, like H/V on a drop: a
                # post-release DB theft yields nothing crackable.
                result = {'status': 'ok', 'ws': row['ws']}
            else:
                conn.execute(
                    'UPDATE dropzones SET attempts = attempts + 1 '
                    'WHERE id = ?',
                    (dropzone_id,))
                attempts = row['attempts'] + 1
                if attempts >= max_attempts:
                    if burn_on_lockout:
                        self._wipe_dropzone_secrets(conn, dropzone_id)
                        destroyed = True
                    result = {'status': 'locked'}
                else:
                    result = {
                        'status': 'denied',
                        'attempts': attempts,
                        'attempts_remaining': max_attempts - attempts,
                    }
            conn.execute('COMMIT')
        except Exception:
            conn.execute('ROLLBACK')
            raise
        if destroyed:
            self._backend.checkpoint_wal()
        return result

    def collect_dropzone_submission(self, dropzone_id: str, ip_address: str,
                                    ticket_hex: Optional[str] = None,
                                    ttl_seconds: Optional[int] = None
                                    ) -> Dict[str, Any]:
        """
        Collect the released submission blob in one BEGIN IMMEDIATE —
        the dropzone mirror of claim_download_with_ticket. The session
        scopes ownership; the collect ticket (derived from wS at the
        winning release) proves the caller holds the released material,
        so a bare session URL can't burn the one-shot claim.

        Returns a dict with ``status``:
          'missing'            — no zone row
          'already_collected'  — collected_at already stamped
          'claimed'            — ticket missing or mismatched
          'expired'            — zone expired, or released at least
                                 ttl_seconds ago (secrets wiped,
                                 'path' for blob cleanup)
          'not_released'       — released_at never set
          'no_submission'      — released but no submission row (should
                                 not happen; fail closed)
          'ok'                 — 'path', 'wk', 'type', 'submission_id';
                                 collected_at/by_ip stamped
        """
        conn = self._conn()
        destroyed = False
        conn.execute('BEGIN IMMEDIATE')
        try:
            row = conn.execute(
                'SELECT z.status AS zone_status, z.expiry_at, '
                '       z.released_at, z.collected_at, z.ticket_hash, '
                '       s.id AS submission_id, s.path, s.wk, s.type '
                'FROM dropzones z LEFT JOIN dropzone_submissions s '
                '    ON s.dropzone_id = z.id '
                'WHERE z.id = ?',
                (dropzone_id,),
            ).fetchone()

            if row is None:
                result: Dict[str, Any] = {'status': 'missing'}
            elif row['collected_at'] is not None:
                result = {'status': 'already_collected'}
            elif ((self._dropzone_row_expired(row)
                    and row['submission_id'] is None)
                    or self._release_stale(row['released_at'],
                                           ttl_seconds)):
                self._wipe_dropzone_secrets(conn, dropzone_id,
                                            mark_expired=True)
                if row['submission_id'] is not None:
                    conn.execute(
                        'DELETE FROM dropzone_submissions WHERE id = ?',
                        (row['submission_id'],),
                    )
                destroyed = True
                result = {'status': 'expired', 'path': row['path']}
            elif row['released_at'] is None:
                result = {'status': 'not_released'}
            elif row['submission_id'] is None:
                result = {'status': 'no_submission'}
            elif (row['ticket_hash'] is None
                    or not _is_valid_ticket(ticket_hex)
                    or not secrets.compare_digest(
                        row['ticket_hash'], _ticket_digest(ticket_hex))):
                # Wrong or missing ticket — the claim stays live for
                # the real winner.
                result = {'status': 'claimed'}
            else:
                conn.execute(
                    'UPDATE dropzones SET collected_at = ?, '
                    'collected_by_ip = ?, ticket_hash = NULL '
                    'WHERE id = ?',
                    (now_iso(), ip_address, dropzone_id),
                )
                result = {
                    'status': 'ok',
                    'path': row['path'],
                    'wk': row['wk'],
                    'type': row['type'],
                    'submission_id': row['submission_id'],
                }
            conn.execute('COMMIT')
        except Exception:
            conn.execute('ROLLBACK')
            raise
        if destroyed:
            self._backend.checkpoint_wal()
        return result

    def delete_dropzone(self, dropzone_id: str) -> Optional[Dict[str, Any]]:
        conn = self._conn()
        conn.execute('BEGIN IMMEDIATE')
        try:
            zone = conn.execute(
                'SELECT doc_id FROM dropzones WHERE id = ?',
                (dropzone_id,),
            ).fetchone()
            if zone is None:
                result: Optional[Dict[str, Any]] = None
            else:
                sub = conn.execute(
                    'SELECT * FROM dropzone_submissions '
                    'WHERE dropzone_id = ?',
                    (dropzone_id,),
                ).fetchone()
                conn.execute(
                    'DELETE FROM dropzone_submissions WHERE dropzone_id = ?',
                    (dropzone_id,))
                conn.execute(
                    'DELETE FROM dropzones WHERE id = ?', (dropzone_id,))
                result = {
                    'existed': True,
                    'path': sub['path'] if sub else None,
                }
            conn.execute('COMMIT')
        except Exception:
            conn.execute('ROLLBACK')
            raise
        if result is not None:
            self._backend.checkpoint_wal()
        return result

    def purge_expired_dropzones(self) -> List[Dict[str, Any]]:
        now = now_iso()
        conn = self._conn()
        conn.execute('BEGIN IMMEDIATE')
        try:
            rows = conn.execute(
                "SELECT z.id FROM dropzones z "
                "WHERE COALESCE(z.status, '') != 'expired' "
                'AND NOT EXISTS ('
                '    SELECT 1 FROM dropzone_submissions s '
                '    WHERE s.dropzone_id = z.id) '
                'AND z.expiry_at IS NOT NULL '
                'AND (z.expiry_at <= ? '
                '     OR NOT is_iso_timestamp(z.expiry_at))',
                (now,),
            ).fetchall()
            for row in rows:
                self._wipe_dropzone_secrets(conn, row['id'],
                                            mark_expired=True)
            conn.execute('COMMIT')
        except Exception:
            conn.execute('ROLLBACK')
            raise
        if rows:
            self._backend.checkpoint_wal()
        return []

    def expire_uncollected_dropzone_releases(self, older_than_seconds: int
                                             ) -> List[Dict[str, Any]]:
        cutoff_iso = to_utc_iso(
            utcnow() - timedelta(seconds=older_than_seconds))
        conn = self._conn()
        conn.execute('BEGIN IMMEDIATE')
        try:
            rows = conn.execute(
                'SELECT z.id, s.path FROM dropzones z '
                'JOIN dropzone_submissions s ON s.dropzone_id = z.id '
                'WHERE z.released_at IS NOT NULL '
                'AND z.collected_at IS NULL '
                "AND COALESCE(z.status, '') != 'expired' "
                'AND (z.released_at <= ? '
                '     OR NOT is_iso_timestamp(z.released_at))',
                (cutoff_iso,),
            ).fetchall()
            for row in rows:
                self._wipe_dropzone_secrets(conn, row['id'],
                                            mark_expired=True)
                conn.execute(
                    'DELETE FROM dropzone_submissions WHERE dropzone_id = ?',
                    (row['id'],))
            conn.execute('COMMIT')
        except Exception:
            conn.execute('ROLLBACK')
            raise
        if rows:
            self._backend.checkpoint_wal()
        return [{'id': row['id'], 'path': row['path']} for row in rows]

    def record_dropzone_decryption(self, dropzone_id: str,
                                   success: bool) -> bool:
        cursor = self._conn().execute(
            'UPDATE dropzone_submissions SET decryption_success = ? '
            'WHERE dropzone_id = ? AND decryption_success IS NULL',
            (1 if success else 0, dropzone_id),
        )
        return cursor.rowcount > 0

    def claim_dropzone_notification_send(self, dropzone_id: str) -> bool:
        cursor = self._conn().execute(
            'UPDATE dropzones '
            'SET notification_claimed_at = ? '
            'WHERE id = ? '
            'AND notification_sent_at IS NULL '
            'AND notification_claimed_at IS NULL',
            (now_iso(), dropzone_id),
        )
        return cursor.rowcount > 0

    def truncate(self) -> None:
        super().truncate()
        self._conn().execute('DELETE FROM file_keys')
        self._conn().execute('DELETE FROM dropzone_submissions')
        self._conn().execute('DELETE FROM dropzones')


class SQLiteTokenStore(_SQLiteStoreBase, TokenStore):
    """TokenStore backed by the `api_tokens` table."""

    table = 'api_tokens'
    columns = TOKEN_COLUMNS
    bool_columns = TOKEN_BOOL_COLUMNS
    json_columns = TOKEN_JSON_COLUMNS

    def insert(self, doc: Mapping[str, Any], doc_id: Optional[int] = None) -> int:
        names, values = self._doc_to_insert(doc, doc_id)
        placeholders = ', '.join('?' for _ in values)
        cursor = self._conn().execute(
            f'INSERT INTO "{self.table}" ({", ".join(names)}) '
            f'VALUES ({placeholders})',
            tuple(values),
        )
        return cursor.lastrowid

    def get_by_id(self, doc_id: int) -> Optional[Dict[str, Any]]:
        if not _is_storable_integer(doc_id):
            return None
        rows = self._select('doc_id = ?', (doc_id,))
        return rows[0] if rows else None

    def get_by_token_hash(self, token_hash: str) -> Optional[Dict[str, Any]]:
        return self.get_by(token_hash=token_hash)

    def update_fields(self, doc_id: int, fields: Mapping[str, Any]) -> bool:
        if not _is_storable_integer(doc_id):
            return False
        return self._update_by_clause(fields, 'doc_id = ?', (doc_id,))

    def remove_by_id(self, doc_id: int) -> bool:
        if not _is_storable_integer(doc_id):
            return False
        cursor = self._conn().execute(
            f'DELETE FROM "{self.table}" WHERE doc_id = ?', (doc_id,)
        )
        return cursor.rowcount > 0

    def remove_by_ids(self, doc_ids: Iterable[int]) -> int:
        # Skip ids outside SQLite's INTEGER range: no row can have one, and
        # passing one to the query raises OverflowError.
        ids = [doc_id for doc_id in doc_ids if _is_storable_integer(doc_id)]
        if not ids:
            return 0
        removed = 0
        # Chunk to stay under SQLite's bound-variable limit.
        for offset in range(0, len(ids), _MAX_VARS_PER_STATEMENT):
            chunk = ids[offset:offset + _MAX_VARS_PER_STATEMENT]
            placeholders = ', '.join('?' for _ in chunk)
            cursor = self._conn().execute(
                f'DELETE FROM "{self.table}" WHERE doc_id IN ({placeholders})',
                tuple(chunk),
            )
            removed += cursor.rowcount
        return removed

    def remove_by_hash(self, token_hash: str) -> bool:
        cursor = self._conn().execute(
            f'DELETE FROM "{self.table}" WHERE token_hash = ?', (token_hash,)
        )
        return cursor.rowcount > 0

    def purge_expired(self, cutoff_iso: str) -> int:
        # expires_at and cutoff_iso are both UTC in the fixed-width stored
        # form (timestamps.to_utc_iso), so a plain text comparison holds.
        # Malformed expires_at values are deleted too — treating a garbage
        # expiry as expired is the desired fail-closed semantics for a
        # credential store (a token must never survive on corrupt data).
        cursor = self._conn().execute(
            f'DELETE FROM "{self.table}" '
            'WHERE expires_at IS NOT NULL '
            'AND (expires_at < ? OR NOT is_iso_timestamp(expires_at))',
            (cutoff_iso,),
        )
        return cursor.rowcount


class SQLiteBackend(Backend):
    """SQLite Backend: one file, per-thread connections, WAL mode."""

    def __init__(self, path: str):
        if not path:
            raise ValueError(
                'SQLite path must not be empty — "sqlite:///" alone would '
                'silently open a private throwaway database. Set a real '
                'DATABASE_URL like sqlite:///buzzdrop.db'
            )
        if path == ':memory:':
            raise ValueError(
                'In-memory SQLite (":memory:") is not supported: each '
                'thread-local connection would open a separate private '
                'database. Point DATABASE_URL at a file instead.'
            )
        if os.path.exists(path) and os.path.getsize(path) > 0:
            with open(path, 'rb') as handle:
                magic = handle.read(len(_SQLITE_MAGIC))
            if magic != _SQLITE_MAGIC:
                raise sqlite3.DatabaseError(
                    f'{path} exists but is not a SQLite database. If this is '
                    'a legacy TinyDB file, migrate it first: '
                    f'python migrate_db.py --source {path} '
                    '--target buzzdrop.db — then set '
                    'DATABASE_URL=sqlite:///buzzdrop.db'
                )
        self.path = os.path.abspath(path)
        self.url = f'sqlite:///{self.path}'
        # sqlite3 creates the file but not its directory (e.g. data/ on
        # a host's fresh disk), like UPLOAD_FOLDER's makedirs in app.py.
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self._local = threading.local()
        self._connections: List[sqlite3.Connection] = []
        # RLock: _connection may be re-entered while held
        self._lock = threading.RLock()
        self.closed = False
        self.files: FileStore = SQLiteFileStore(self)
        self.tokens: TokenStore = SQLiteTokenStore(self)
        self._ensure_schema()

    def _connection(self) -> sqlite3.Connection:
        if self.closed:
            raise RuntimeError(
                'SQLiteBackend is closed — obtain a fresh backend via '
                'create_backend()/get_backend() instead'
            )
        conn = getattr(self._local, 'conn', None)
        if conn is None:
            # autocommit; the busy timeout is set once via PRAGMA below —
            # keeping a single knob avoids divergent wait behaviour.
            conn = sqlite3.connect(self.path, isolation_level=None)
            conn.row_factory = sqlite3.Row
            # busy_timeout first: switching to WAL takes a lock, and a
            # second process opening a fresh file must wait for it, not
            # fail with "database is locked" (#386).
            conn.execute(f'PRAGMA busy_timeout={_BUSY_TIMEOUT_MS}')
            conn.execute('PRAGMA journal_mode=WAL')
            # Overwrite deleted pages — reduces (but does not eliminate,
            # see docs/true-one-time.md §10) H residue in the db file.
            conn.execute('PRAGMA secure_delete=ON')
            conn.create_function('is_iso_timestamp', 1, _is_iso_timestamp)
            self._local.conn = conn
            with self._lock:
                self._connections.append(conn)
        return conn

    def _ensure_schema(self) -> None:
        conn = self._connection()
        # Rebuild legacy doc-blob tables first — they can't be ALTERed
        # into shape because `doc NOT NULL` rejects every new insert.
        for table, ddl, cols, bools, jsons in (
            ('files', _FILES_DDL, FILE_COLUMNS,
             FILE_BOOL_COLUMNS, FILE_JSON_COLUMNS),
            ('api_tokens', _TOKENS_DDL, TOKEN_COLUMNS,
             TOKEN_BOOL_COLUMNS, TOKEN_JSON_COLUMNS),
        ):
            col_names = {row[1] for row in _table_columns(conn, table)}
            if 'doc' in col_names:
                _rebuild_legacy_doc_table(conn, table, ddl, cols,
                                          bools, jsons)
        conn.execute(_FILES_DDL)
        conn.execute(_TOKENS_DDL)
        conn.execute(_TOKENS_HASH_INDEX)
        conn.execute(_FILE_KEYS_DDL)
        conn.execute(_DROPZONES_DDL)
        conn.execute(_DROPZONE_SUBMISSIONS_DDL)
        # Additive migrations: CREATE TABLE IF NOT EXISTS won't touch an
        # existing table, so add any columns introduced since the user's
        # DB was created (nullable only — no constraints via ALTER).
        _add_missing_columns(conn, 'files', _FILE_MIGRATABLE_COLUMNS)
        _add_missing_columns(conn, 'api_tokens', _TOKEN_MIGRATABLE_COLUMNS)
        _guard_incompatible_columns(conn, 'files', FILE_COLUMNS)
        _guard_incompatible_columns(conn, 'api_tokens', TOKEN_COLUMNS)
        self._ensure_column(conn, 'dropzone_submissions', 'submitted_by_ip', 'TEXT')
        self._ensure_column(conn, 'dropzones', 'ticket_hash', 'TEXT')
        for table, column, decl in _MIGRATABLE_COLUMNS:
            self._ensure_column(conn, table, column, decl)

    @staticmethod
    def _ensure_column(conn, table: str, column: str, decl: str) -> None:
        """ALTER TABLE ADD COLUMN when an existing DB predates the column."""
        existing = {row['name'] for row in conn.execute(
            f'PRAGMA table_info("{table}")')}
        if column not in existing:
            conn.execute(f'ALTER TABLE "{table}" ADD COLUMN {column} {decl}')

    def ping(self) -> None:
        self._connection().execute('SELECT 1').fetchone()

    def checkpoint_wal(self) -> None:
        """
        Truncate the WAL after a destructive write that dropped H.

        secure_delete=ON overwrites pages in the main db file, but WAL
        frames keep stale copies until a checkpoint — truncate it so the
        released/burned share stops lingering in the sidecar file.
        """
        try:
            self._connection().execute('PRAGMA wal_checkpoint(TRUNCATE)')
        except sqlite3.Error:
            logging.getLogger(__name__).warning(
                'wal_checkpoint after key-share burn failed', exc_info=True)

    @contextmanager
    def transaction(self):
        """
        Run a block of store operations inside one transaction on the
        current thread's connection. Commits on success, rolls back on
        error. Used by migrate_db.py so an import is all-or-nothing.
        """
        conn = self._connection()
        conn.execute('BEGIN IMMEDIATE')
        try:
            yield
        except Exception:
            conn.execute('ROLLBACK')
            raise
        else:
            conn.execute('COMMIT')

    def close(self) -> None:
        with self._lock:
            connections, self._connections = self._connections, []
            self.closed = True
        for conn in connections:
            try:
                conn.close()
            except sqlite3.Error:
                pass
        self._local = threading.local()
