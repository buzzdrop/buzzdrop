import math
import os
import secrets
import smtplib
import threading
import uuid
from datetime import timedelta
from email.message import EmailMessage
from email.utils import parseaddr
from io import BytesIO
from urllib.parse import urlsplit
from flask import (
    Flask,
    g,
    make_response,
    request,
    render_template,
    send_from_directory,
    redirect,
    url_for,
    flash,
    session,
    current_app,
    has_app_context,
)
from werkzeug.exceptions import HTTPException, InternalServerError, NotFound, RequestEntityTooLarge
from flask_limiter import Limiter
from typing import NamedTuple, Optional
from db import create_backend
from dotenv import load_dotenv
import base64
import hashlib
import json

# Load environment variables FIRST, before any other imports that read env vars
env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), '.env')
load_dotenv(dotenv_path=env_path)

# Import new modules AFTER loading .env
from config import get_config, is_production, check_runtime_config
from storage import get_storage_backend, print_backend_info, StorageError
from auth.session import SessionInterface
from auth import login_required, json_login_required, admin_required, api_auth_required, bearer_token, get_users, get_current_user, get_auth_backend, start_session, logout_user
from timestamps import (
    ExpiryOutOfRange, ExpiryPassed, now_iso, parse_timestamp, parse_upcoming_expiry, to_utc_iso, utcnow,
)
from utils import (
    format_file_timestamps,
    format_timestamp,
    iso_twin,
    enhance_file_display,
    status_labels,
    allowed_file,
    get_client_ip,
    cleanup_orphaned_files,
)
from models import FileRepository
import i18n
from i18n import gettext as _, pgettext
import proxy
import website

app = Flask(__name__)

# Load configuration
config_class = get_config()
app.config.from_object(config_class)

# A key from_object never copied (or a subclass never defined) would die
# as a 500 on the first request that reads it — fail now (#220).
check_runtime_config(app.config)

# Handle SECRET_KEY: outside production, generate a temporary one. In
# production config_class.validate() below refuses to start without it.
if not app.config.get('SECRET_KEY') and not is_production():
    app.config['SECRET_KEY'] = secrets.token_hex(32)
    import logging
    logging.warning("Using temporary session key. Set FLASK_SECRET_KEY in .env for production!")

# Validate remaining configuration (S3 settings, etc.)
# Note: Validation errors are intentionally fatal - the app should not start with invalid config
config_class.validate()
get_auth_backend().validate(is_production())

app.secret_key = app.config['SECRET_KEY']
app.session_interface = SessionInterface()
# The real client IP and scheme behind a host's proxy (proxy.py).
app.wsgi_app = proxy.wrap(
    app.wsgi_app, app.config['TRUSTED_PROXY_HOPS'],
    app.config['CLIENT_IP_HEADER'], app.config['TRUSTED_PROXY_IPS'])
if (app.config['TRUSTED_PROXY_HOPS'] or app.config['CLIENT_IP_HEADER']) \
        and not app.config['TRUSTED_PROXY_IPS']:
    app.logger.warning(
        'Forwarded-IP headers are trusted from ANY peer: set '
        'TRUSTED_PROXY_IPS to an ingress allowlist, or make sure the '
        'origin is only reachable through the proxy '
        '(docs/dev/edge-hardening.md).')
i18n.init_app(app)
website.init_app(app)
# English for API clients; translated where it is flashed.
RATE_LIMIT_EXCEEDED_MESSAGE = i18n.gettext_noop('Too many requests. Please try again later.')

limiter = Limiter(
    key_func=get_client_ip,
    app=app,
    default_limits=[],
    headers_enabled=app.config.get('RATE_LIMIT_HEADERS_ENABLED', True),
    storage_uri=app.config.get('RATE_LIMIT_STORAGE_URI', 'memory://'),
    enabled=app.config.get('RATE_LIMIT_ENABLED', True),
)


# The JSON `error` for each way an expiry can be refused, on /upload and
# /api/dropzones alike. Both carry the code `invalid_expiry`.
EXPIRY_NOT_A_MOMENT = ('Expiry must be an ISO 8601 time with a time zone, '
                       'e.g. 2026-12-31T23:59+01:00')
EXPIRY_OUT_OF_RANGE = 'Expiry must fall in years 1 to 9999 in UTC'
# A drop or dropzone that expires before it is sent is born dead (#573).
EXPIRY_PASSED = 'Expiry must be a moment that has not yet come'


def _read_expiry(raw):
    """An expiry field as /upload and /api/dropzones take it: the moment in
    UTC ISO form and no refusal, or None and the JSON `error` to refuse it
    with (code `invalid_expiry`)."""
    if not isinstance(raw, str):
        return None, EXPIRY_NOT_A_MOMENT
    try:
        return parse_upcoming_expiry(raw), None
    except ExpiryOutOfRange:
        return None, EXPIRY_OUT_OF_RANGE
    except ExpiryPassed:
        return None, EXPIRY_PASSED
    except ValueError:
        return None, EXPIRY_NOT_A_MOMENT


# The longest memo, a drop's (`private_note`) and a dropzone's alike (#571),
# in Unicode code points. A longer one is refused, not cut.
MEMO_MAX_LENGTH = 200


def _normalize_memo(raw: str) -> str | None:
    """A memo as it is counted and stored: no spaces around it, and each
    line break as LF, since a multipart form sends it as CRLF and the page
    counts it as one character. None when nothing is left."""
    return raw.replace('\r\n', '\n').strip() or None


# What /upload flashes for each refusal `code` when the request isn't the
# page's XHR (#305). The JSON `error` stays English for API clients, while
# these follow the glossary (CONTEXT.md) and match the composer's
# `refusals` in templates/_composer_strings.html. A code missing here
# falls back to the generic refusal, as the composer's does. `%(max)s` is
# MEMO_MAX_LENGTH, which `_fail` fills in. These stay toasts (#474): the
# composer sends by XHR and shows its refusals inline, and without JS its
# form has no submit button or text field, so only a hand-made form post gets a flash.
_DROP_NOT_ACCEPTED = i18n.gettext_noop('The server would not accept the drop. Please try again.')
UPLOAD_REFUSAL_FLASHES = {
    'invalid_upload': _DROP_NOT_ACCEPTED,
    'share_unavailable': _DROP_NOT_ACCEPTED,
    'share_not_owned': _DROP_NOT_ACCEPTED,
    'invalid_expiry': i18n.gettext_noop('Choose a valid expiry time.'),
    'invalid_memo': i18n.gettext_noop('A memo can be at most %(max)s characters.'),
    'type_not_allowed': i18n.gettext_noop('That file type is not allowed.'),
    'upload_failed': i18n.gettext_noop('Could not send the drop. Please try again.'),
    'notifications_unconfigured': i18n.gettext_noop('Open notifications are not configured on this server.'),
    'account_email_missing': i18n.gettext_noop('Configure an account email before enabling open notifications.'),
    'account_email_invalid': i18n.gettext_noop('Your configured account email is invalid.'),
    'notification_email_mismatch': i18n.gettext_noop(
        'Open notifications can only be sent to your configured account email.'),
}


class NotificationPreferenceError(Exception):
    """
    Safe validation error for uploader notification inputs. ``error`` is
    the English JSON ``error``; a flash is worded from ``code``
    (``UPLOAD_REFUSAL_FLASHES``).
    """

    def __init__(self, error: str, code: str):
        super().__init__(error)
        self.error = error
        self.code = code


def _get_csrf_token():
    token = session.get('csrf_token')
    if not token:
        token = secrets.token_urlsafe(32)
        session['csrf_token'] = token
    return token


def _is_valid_csrf_token() -> bool:
    submitted_token = request.headers.get('X-CSRF-Token')
    if submitted_token is None:
        submitted_token = request.form.get('csrf_token')
    if submitted_token is None and request.is_json:
        body = request.get_json(silent=True)
        if isinstance(body, dict):
            submitted_token = body.get('csrf_token')

    # The session's token is URL-safe ASCII; anything else can't match it,
    # and compare_digest raises on it rather than answer False (#549).
    if not (isinstance(submitted_token, str) and submitted_token.isascii()):
        return False
    session_token = session.get('csrf_token')
    return bool(submitted_token and session_token and secrets.compare_digest(submitted_token, session_token))


def _session_csrf_required() -> bool:
    """
    CSRF gate for routes that accept session OR Bearer auth.

    A ``Bearer`` Authorization header exempts the request outright: a
    cross-site form/fetch cannot set it, so Bearer API clients are
    CSRF-immune by construction. Any *other* Authorization scheme
    (Basic, garbage) is not API auth — the request still falls back
    to session auth, so it must present the session token (header,
    form field, or JSON field) like any session request.
    """
    auth = request.headers.get('Authorization', '').lower()
    if auth.startswith('bearer '):
        return True
    return _is_valid_csrf_token()


def _parse_positive_integer(value):
    if isinstance(value, bool):
        raise ValueError
    if isinstance(value, int):
        parsed_value = value
    elif isinstance(value, float):
        if not math.isfinite(value) or not value.is_integer():
            raise ValueError
        parsed_value = int(value)
    elif isinstance(value, str):
        stripped_value = value.strip()
        if not stripped_value or not stripped_value.isdigit():
            raise ValueError
        parsed_value = int(stripped_value)
    else:
        raise ValueError

    if parsed_value < 1:
        raise ValueError
    return parsed_value


def _notifications_configured() -> bool:
    return bool(current_app.config.get('SMTP_HOST') and current_app.config.get('SMTP_FROM_EMAIL'))


def _notification_requested() -> bool:
    return (request.form.get('notify_on_open') or '').strip().lower() in {'1', 'true', 'yes', 'on'}


def _is_valid_notification_email(email_address: str) -> bool:
    parsed = parseaddr(email_address)[1]
    if parsed != email_address or '@' not in parsed or ' ' in parsed:
        return False
    local_part, _, domain = parsed.rpartition('@')
    return bool(local_part and '.' in domain)


def _notification_email_for(username: str, requested_email: str) -> str:
    """The account email a notification may go to, or a raised
    NotificationPreferenceError. Email is bound to the configured
    account address — a client can't aim notifications elsewhere. The
    errors name no kind of notification: an open notification (/upload)
    and a submission notification (/api/dropzones) share them (#575)."""
    if not _notifications_configured():
        raise NotificationPreferenceError('Notifications are not configured on this server',
                                         'notifications_unconfigured')

    configured_email = (get_users().get(username, {}).get('email') or '').strip()

    if not configured_email:
        raise NotificationPreferenceError('Configure an account email before enabling notifications',
                                         'account_email_missing')

    if not _is_valid_notification_email(configured_email):
        raise NotificationPreferenceError('Your configured account email is invalid',
                                         'account_email_invalid')

    if requested_email and requested_email != configured_email:
        raise NotificationPreferenceError('Notifications can only be sent to your configured account email',
                                         'notification_email_mismatch')

    return configured_email


def _get_notification_preferences(username: str) -> tuple[bool, str | None]:
    if not _notification_requested():
        return False, None
    return True, _notification_email_for(
        username, (request.form.get('notification_email') or '').strip())


def _send_email(recipient: str, subject: str, body: str):
    message = EmailMessage()
    message['Subject'] = subject
    message['From'] = current_app.config['SMTP_FROM_EMAIL']
    message['To'] = recipient
    message.set_content(body)

    smtp_class = smtplib.SMTP_SSL if current_app.config.get('SMTP_USE_SSL') else smtplib.SMTP
    with smtp_class(
        current_app.config['SMTP_HOST'],
        current_app.config['SMTP_PORT'],
        timeout=current_app.config.get('SMTP_TIMEOUT_SECONDS', 10),
    ) as server:
        if current_app.config.get('SMTP_USE_TLS') and not current_app.config.get('SMTP_USE_SSL'):
            server.starttls()
        if current_app.config.get('SMTP_USERNAME'):
            server.login(
                current_app.config['SMTP_USERNAME'],
                current_app.config.get('SMTP_PASSWORD', ''),
            )
        server.send_message(message)


def _open_notification_text(file_info: dict):
    """The drop-opened email's subject and body, in the current language."""
    opening = [_('Your drop was opened.')]
    decryption_success = file_info.get('decryption_success')
    if decryption_success is True:
        # Translators: the drop-opened email's "Decryption status" value.
        decryption_status = pgettext('decryption status', 'successful')
    elif decryption_success is False:
        # Translators: the drop-opened email's "Decryption status" value.
        decryption_status = pgettext('decryption status', 'failed')
        opening = [
            _('Your drop was opened, but it could not be decrypted.'),
            # Translators: in the drop-opened email, after a decryption that failed.
            _('It arrived damaged or incomplete, and its link no longer works. '
              'If the recipient still needs it, send the drop again.'),
        ]
    else:
        # Translators: the drop-opened email's "Decryption status" value: the
        # recipient's browser never said whether decryption worked.
        decryption_status = pgettext('decryption status', 'not reported')

    is_note = file_info.get('type') == 'text'
    # Email subjects are not private (notification previews, provider
    # logs) — and the server has no filename to leak anywhere now (#246).
    subject = _('Buzzdrop note opened') if is_note else _('Buzzdrop file opened')
    opened_at = parse_timestamp(file_info.get('downloaded_at')) or utcnow()
    lines = [
        *opening,
        '',
        _('Type: %(type)s', type=_('Note') if is_note else _('File')),
    ]
    # The sender's own memo is the one plain-text field the server holds
    # (#264), and this email goes only to the sender — so it can say which
    # drop was opened. The drop's name stays out: it rides inside the
    # ciphertext (#246).
    memo = (file_info.get('private_note') or '').strip()
    if memo:
        lines.append(_('Memo: %(memo)s', memo=memo))
    lines += [
        # An email has no browser to localize it: DEFAULT_TIMEZONE, named.
        # Translators: %(time)s is when the drop was opened, e.g. "6 sty 2025, 21:35 CET".
        _('Opened at: %(time)s', time=i18n.format_full_time(
            opened_at, current_app.config['DEFAULT_TIMEZONE'], i18n.current_language())),
        _('Decryption status: %(status)s', status=decryption_status),
        '',
        _('Buzzdrop intentionally omits recipient-sensitive details from this notification.'),
    ]
    return subject, '\n'.join(lines)


def send_open_notification_email(file_info: dict) -> bool:
    if (
        not file_info.get('notify_on_open')
        or not file_info.get('notification_email')
        or file_info.get('notification_sent_at')
    ):
        return False

    # Written in the sender's language, the one their upload was served
    # in, unless the server no longer serves it (#293). Rendered before the
    # claim, so a failure here can't leave the send claimed.
    with i18n.in_language(i18n.served_language(file_info.get('language'))):
        subject, body = _open_notification_text(file_info)

    if not file_repo.claim_notification_send(file_info['id']):
        return False

    try:
        _send_email(file_info['notification_email'], subject, body)
    except Exception:
        file_repo.clear_notification_claim(file_info['id'])
        file_info['notification_claimed_at'] = None
        raise

    file_repo.mark_notification_sent(file_info['id'])
    file_info['notification_claimed_at'] = None
    file_info['notification_sent_at'] = now_iso()
    return True


def _submission_notification_text(zone: dict):
    """The submission-landed email's subject and body, in the current
    language. The responder's identity stays out of it — the server
    never had it."""
    subject = _('Buzzdrop submission received')
    received_at = parse_timestamp(zone.get('link_consumed_at')) or utcnow()
    lines = [
        _('A submission landed in your dropzone.'),
        '',
        # An email has no browser to localize it: DEFAULT_TIMEZONE, named.
        # Translators: %(time)s is when the submission landed.
        _('Received at: %(time)s', time=i18n.format_full_time(
            received_at, current_app.config['DEFAULT_TIMEZONE'], i18n.current_language())),
        '',
        _('Buzzdrop intentionally omits responder-sensitive details from this notification.'),
    ]
    return subject, '\n'.join(lines)


def send_submission_notification_email(zone: dict) -> bool:
    """Email the requester that a submission landed — the dropzone mirror
    of send_open_notification_email, fired at submit (not collection)."""
    if (
        not zone
        or not zone.get('notify_on_submission')
        or not zone.get('notification_email')
        or zone.get('notification_sent_at')
    ):
        return False

    with i18n.in_language(i18n.served_language(zone.get('language'))):
        subject, body = _submission_notification_text(zone)

    if not file_repo.claim_dropzone_notification_send(zone['id']):
        return False

    try:
        _send_email(zone['notification_email'], subject, body)
    except Exception:
        file_repo.clear_dropzone_notification_claim(zone['id'])
        raise

    file_repo.mark_dropzone_notification_sent(zone['id'])
    return True

# Stored times as text in UTC, and as the offset-aware ISO twin the token
# table's <time datetime> carries for the page script to show in the viewer's zone.
app.add_template_filter(format_timestamp, 'timestamp')
app.add_template_filter(iso_twin, 'timestamp_iso')

# The recipient's pages, the dead-link page included: their language
# is their browser's, and reloading one could lose the drop, so they offer
# no language menu (#287). The respond page keeps its menu — its script
# carries the #s fragment through the switch itself.
RECIPIENT_ENDPOINTS = ('view_file', 'confirm_view_file')


def _language_return_path():
    """
    Where a language choice goes back to: this page, or the home page when
    this one can't be fetched again by a GET (a POST-only route, such as
    /upload rendering the success page without JS).
    """
    if request.url_rule is not None and 'GET' not in request.url_rule.methods:
        return url_for('index')
    query = request.query_string.decode('latin-1')
    return request.script_root + request.path + (f'?{query}' if query else '')


@app.context_processor
def language_processor():
    # Rendering a template is what makes a response depend on the language.
    language = i18n.current_language()
    g.page_language = language
    menu = None
    if request.endpoint not in RECIPIENT_ENDPOINTS:
        menu = i18n.language_menu(language, _language_return_path())
    return {'page_language': language, 'og_locale': i18n.og_locale(language), 'language_menu': menu}


# How long a flash toast stays (templates/_flash_toasts.html); an error longer,
# as it has to be read.
SUCCESS_TOAST_MS = 6000
ERROR_TOAST_MS = 10000


@app.context_processor
def toast_processor():
    return {'success_toast_ms': SUCCESS_TOAST_MS, 'error_toast_ms': ERROR_TOAST_MS}


@app.context_processor
def csrf_token_processor():
    return {'csrf_token': _get_csrf_token}


# --- SRI HASH HELPER ---
def _sri_digest(filepath):
    """SHA-384 SRI value ('sha384-<base64>') of a file's bytes."""
    with open(filepath, 'rb') as f:
        hashed = hashlib.sha384(f.read()).digest()
    return 'sha384-' + base64.b64encode(hashed).decode()


def _module_import_map():
    """
    Import map JSON pinning every ES module under static/js (issue #166).

    A <script integrity> attribute covers only the entry file; modules it
    imports are fetched by the module loader, which takes their expected
    hash from the import map's "integrity" section instead. Rendered
    inline by base.html, so the exact string is kept on g and its SHA-256
    is added to the CSP by set_security_headers.
    """
    js_dir = os.path.join(app.static_folder, 'js')
    integrity = {}
    for dirpath, _dirnames, filenames in os.walk(js_dir):
        for name in filenames:
            if not name.endswith('.js'):
                continue
            filepath = os.path.join(dirpath, name)
            filename = os.path.relpath(filepath, app.static_folder).replace(os.sep, '/')
            integrity[url_for('static', filename=filename)] = _sri_digest(filepath)
    g.import_map = json.dumps({'integrity': integrity}, sort_keys=True, separators=(',', ':'))
    return g.import_map


@app.context_processor
def sri_hash_processor():
    """Context processor to generate SRI hashes for static files."""
    def sri_hash(filename):
        """
        Generate SHA-384 SRI hash for a static file.
        
        Args:
            filename: Relative path to the static file (e.g., 'js/pages/index/entry.js')
            
        Returns:
            str: SRI hash in format 'sha384-<base64-hash>' or empty string if file not found
        """
        try:
            return _sri_digest(os.path.join(app.static_folder, filename))
        except FileNotFoundError:
            # In case the file doesn't exist, raise error in development or log warning in production
            import logging
            env = os.getenv('FLASK_ENV', 'production')
            if env == 'development':
                raise FileNotFoundError(f"SRI hash requested for missing static file: {filename}")
            else:
                logging.warning(f"SRI hash requested for missing static file: {filename}")
                return ""
    return dict(sri_hash=sri_hash, module_import_map=_module_import_map)

# Ensure upload directory exists (for local storage)
if app.config['STORAGE_BACKEND'] == 'local':
    os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)

# Initialize the storage backend (sqlite:// today, swappable via DATABASE_URL)
backend = create_backend(config_class.get_database_url())
app.backend = backend

# Initialize storage backend
storage = get_storage_backend(app.config)
print_backend_info(storage)

# Initialize file repository
file_repo = FileRepository()

def _resolve_database_url() -> str:
    """
    Resolve the effective, canonicalized DATABASE_URL for the current app
    context.

    Bare paths are wrapped in sqlite:/// and SQLite paths are absolutized so
    the result compares equal to Backend.url — otherwise every call would
    mint a fresh backend and leak the old one's connections.
    """
    configured = (
        current_app.config if has_app_context() else app.config
    )
    url = configured.get('DATABASE_URL')
    if not url:
        # Deprecated fallback: plain file path → sqlite:///
        url = f"sqlite:///{configured.get('DATABASE_PATH') or 'buzzdrop.db'}"

    if url.startswith('sqlite:///'):
        path = url[len('sqlite:///'):]
        url = f'sqlite:///{os.path.abspath(path)}'
    elif '://' not in url:
        url = f'sqlite:///{os.path.abspath(url)}'
    return url


def get_backend():
    """
    Return the storage Backend for the current app context.

    A new backend is created when the app's cached instance is missing,
    closed, or was opened against a different DATABASE_URL (e.g. test
    scenarios that point the app at a temporary database file). A displaced
    backend is closed so its connections are not leaked.

    Returns:
        Backend: Active backend exposing .files/.tokens stores
    """
    url = _resolve_database_url()
    if has_app_context():
        backend = getattr(current_app, 'backend', None)
        if backend is None or backend.url != url or getattr(backend, 'closed', False):
            if backend is not None:
                backend.close()
            backend = create_backend(url)
            current_app.backend = backend
    else:
        backend = getattr(app, 'backend', None)
        if backend is None or backend.url != url or getattr(backend, 'closed', False):
            if backend is not None:
                backend.close()
            backend = create_backend(url)
            app.backend = backend
    return backend


def get_files_store():
    """Return the files store respecting the current app configuration."""
    return get_backend().files

# Clean up orphaned files on startup (local storage only). Submission
# blobs are tracked files too — without them the sweep would eat live
# dropzone submissions.
if app.config['STORAGE_BACKEND'] == 'local':
    files_store = get_files_store()
    tracked_files = set(
        file_info['path'].split(os.sep)[-1] for file_info in files_store.all()
    )
    tracked_files.update(
        sub['path'].split(os.sep)[-1]
        for sub in files_store.list_dropzone_submissions()
        if sub.get('path')
    )
    cleanup_orphaned_files(
        app.config['UPLOAD_FOLDER'], tracked_files,
        min_age_seconds=app.config['KEY_SHARE_PENDING_TTL_SECONDS'])

# Sweep pending key shares abandoned mid-handshake (begin but no finish).
file_repo.purge_stale_key_shares(
    app.config['KEY_SHARE_PENDING_TTL_SECONDS'])

@app.route('/favicon.ico')
def favicon():
    """Serve the site favicon."""
    return send_from_directory(
        os.path.join(app.root_path, 'static'),
        'favicon.ico',
        mimetype='image/vnd.microsoft.icon'
    )

@app.route(proxy.HEALTH_PATH)
def healthz():
    """
    Liveness for the image's HEALTHCHECK and hosts' health checks (#386).

    Unauthenticated and not rate-limited, so it says nothing but whether
    the database answers.
    """
    try:
        get_backend().ping()
    except Exception:
        app.logger.exception('Health check: the database did not answer')
        return make_response('unavailable\n', 503, {'Content-Type': 'text/plain; charset=utf-8'})
    return make_response('ok\n', 200, {'Content-Type': 'text/plain; charset=utf-8'})

def check_and_handle_expiry(file_info):
    """Check if the given file has expired and handle cleanup."""
    if not file_info:
        return False

    expiry_at = file_info.get('expiry_at')
    status = file_info.get('status')
    if not expiry_at or status == 'expired':
        return status == 'expired'

    try:
        expiry_dt = parse_timestamp(expiry_at)
    except ValueError:
        return False

    if utcnow() >= expiry_dt:
        # Remove file from storage
        try:
            storage.delete(file_info['path'])
        except Exception:
            pass

        # An expired share is dead: destroy the key share (H) along with
        # the blob — nothing may be released for an expired file.
        file_repo.burn_key_share(file_info['id'])

        # Mark as expired in database
        file_repo.mark_expired(file_info['id'])
        file_info['status'] = 'expired'
        return True

    return False


def _expire_dropzone(zone):
    """
    check_and_handle_expiry for dropzones: a zone past expiry_at is
    marked expired, its secret columns wiped and its submission blob
    deleted. Returns True when the zone is expired after the call.
    """
    if zone.get('status') == 'expired':
        return True
    expiry_at = zone.get('expiry_at')
    if not expiry_at:
        return False
    try:
        if utcnow() < parse_timestamp(expiry_at):
            return False
    except ValueError:
        return False
    # Conditional wipe: a consume racing this check wins — a landed
    # submission outlives the request link's deadline either way, and
    # an expired-but-consumed zone is not gone for its requester.
    if not file_repo.expire_dropzone_unconsumed(zone['id']):
        zone = file_repo.get_dropzone(zone['id'])
        return zone is None or zone.get('link_consumed_at') is None
    zone['status'] = 'expired'
    return True


def sweep_expired_files() -> int:
    """
    Expire every active drop whose expiry_at has passed: delete the
    stored blob (local or S3 — check_and_handle_expiry goes through the
    storage abstraction), burn the key share, and mark the record
    expired. Drops released but not downloaded within
    KEY_RELEASE_DOWNLOAD_TTL_SECONDS of the release go the same way.

    Expiry must not depend on someone touching the link — this runs
    once at startup and, when EXPIRY_SWEEP_INTERVAL_SECONDS > 0, again
    on a timer.

    Returns:
        Number of drops expired by this pass.
    """
    expired_count = 0
    for file_info in file_repo.get_all_active():
        try:
            if check_and_handle_expiry(file_info):
                expired_count += 1
        except Exception:
            # One bad row must not stop the sweep — keep going.
            app.logger.exception(
                'Expiry sweep failed for file %s', file_info.get('id'))
    # Released but never downloaded within the window: the ticket is no
    # longer honoured and H is gone, so the blob serves no one.
    for stale in file_repo.expire_unclaimed_releases(
            app.config['KEY_RELEASE_DOWNLOAD_TTL_SECONDS']):
        try:
            storage.delete(stale['path'])
        except Exception:
            app.logger.exception(
                'Expiry sweep could not delete the blob of unclaimed '
                'release %s', stale['id'])
        expired_count += 1
    # Dropzones go the same way: past expiry_at, or released and never
    # collected within DROPZONE_COLLECT_TTL_SECONDS.
    file_repo.purge_expired_dropzones()
    for stale in file_repo.expire_uncollected_dropzone_releases(
            app.config['DROPZONE_COLLECT_TTL_SECONDS']):
        try:
            storage.delete(stale['path'])
        except Exception:
            app.logger.exception(
                'Expiry sweep could not delete the blob of uncollected '
                'dropzone %s', stale['id'])
        expired_count += 1
    return expired_count


# Startup sweep — drops that expired while the app was down must be
# destroyed even if nobody ever opens them (same pattern as the
# pending-share purge above).
_startup_expired_count = sweep_expired_files()
if _startup_expired_count:
    app.logger.info(
        'Startup expiry sweep removed %d expired drop(s)',
        _startup_expired_count)


def _expiry_sweep_loop(interval_seconds: float,
                       stop_event: threading.Event) -> None:
    while not stop_event.wait(interval_seconds):
        try:
            removed = sweep_expired_files()
            if removed:
                app.logger.info(
                    'Periodic expiry sweep removed %d drop(s)', removed)
        except Exception:
            app.logger.exception('Periodic expiry sweep failed')


def start_expiry_sweep_thread(interval_seconds: float):
    """
    Spawn the periodic expiry sweeper as a daemon thread.

    The sweep is idempotent, so it is safe under WSGI deployments with
    several workers and under the dev reloader — every process sweeps
    the same database and repeated passes converge. Daemon threads die
    with their process, so production code never stops them; the
    thread's ``sweep_stop`` event exists for tests that need a clean
    shutdown. An interval <= 0 disables the periodic sweep (the
    startup sweep above already ran).

    Returns:
        The started Thread, or None when disabled.
    """
    if interval_seconds <= 0:
        return None
    stop_event = threading.Event()
    thread = threading.Thread(
        target=_expiry_sweep_loop,
        args=(interval_seconds, stop_event),
        name='buzzdrop-expiry-sweep',
        daemon=True,
    )
    thread.sweep_stop = stop_event
    thread.start()
    return thread


_expiry_sweep_thread = start_expiry_sweep_thread(
    app.config.get('EXPIRY_SWEEP_INTERVAL_SECONDS', 0))


@app.errorhandler(RequestEntityTooLarge)
def handle_large_file(error):
    """Return a user-friendly message when the uploaded file exceeds the limit."""
    if _is_api_request():
        return {'error': 'File too large', 'code': 'file_too_large'}, 413
    # A note can be too large too. Back on the index page, so the flash shows
    # at once rather than a bare English body.
    flash(_('Drop too large'))
    return redirect(url_for('index'))


def _is_api_request():
    """True when the client expects JSON rather than an HTML page. A JSON
    body counts too: no page navigation sends one, while the browser's
    receipt reports are plain fetches without X-Requested-With (#255)."""
    return (
        request.path.startswith('/api/')
        or bearer_token() is not None
        or request.headers.get('X-Requested-With') == 'XMLHttpRequest'
        or request.is_json
    )


@app.errorhandler(429)
def handle_rate_limit(error):
    """Return consistent rate-limit responses for HTML, AJAX, and API clients."""
    message = getattr(error, 'description', RATE_LIMIT_EXCEEDED_MESSAGE)

    if _is_api_request():
        return {'error': message, 'code': 'rate_limited'}, 429

    if request.endpoint == 'login':
        return render_template('login.html', login_error=_(RATE_LIMIT_EXCEEDED_MESSAGE)), 429

    return _error_page(429, '429', _('Slow down'), _(RATE_LIMIT_EXCEEDED_MESSAGE))


def _error_page(status, eyebrow, heading, message, detail=None):
    """A dead-end page in the card style, rendered from templates/error.html."""
    return render_template('error.html', eyebrow=eyebrow, heading=heading,
                           message=message, detail=detail), status


@app.errorhandler(NotFound)
def handle_not_found(error):
    """A themed 404 page instead of Werkzeug's default (JSON for API clients)."""
    if _is_api_request():
        return {'error': 'Not found', 'code': 'not_found'}, 404
    return _error_page(404, '404', _('Page not found'),
                       _("There's nothing at this address."))


@app.errorhandler(InternalServerError)
def handle_server_error(error):
    """A themed 500 page instead of Werkzeug's default (JSON for API clients)."""
    if _is_api_request():
        return {'error': 'Internal server error', 'code': 'server_error'}, 500
    return _error_page(500, '500', _('Something went wrong'),
                       _('The server hit an error. Please try again in a moment.'))


# The JSON `code` of handle_http_error, fixed per status so it stays stable
# whatever Werkzeug names the error. Any status not listed is `http_error`.
HTTP_ERROR_CODES = {
    400: 'bad_request',
    401: 'unauthorized',
    403: 'forbidden',
    405: 'method_not_allowed',
    406: 'not_acceptable',
    408: 'request_timeout',
    409: 'conflict',
    410: 'gone',
    411: 'length_required',
    412: 'precondition_failed',
    414: 'uri_too_long',
    415: 'unsupported_media_type',
    416: 'range_not_satisfiable',
    422: 'unprocessable_entity',
    431: 'request_header_fields_too_large',
    501: 'not_implemented',
    502: 'bad_gateway',
    503: 'service_unavailable',
    504: 'gateway_timeout',
}


@app.errorhandler(HTTPException)
def handle_http_error(error):
    """Every other HTTP error (400, 405, …) as the themed page instead of
    Werkzeug's default, so it keeps the footer's source link (#255). JSON for
    API clients, with the error's own headers (a 405's Allow) kept."""
    headers = [(name, value) for name, value in error.get_headers()
               if name.lower() != 'content-type']
    if _is_api_request():
        code = HTTP_ERROR_CODES.get(error.code, 'http_error')
        return {'error': error.name, 'code': code}, error.code, headers
    body, status = _error_page(error.code, str(error.code), _("This request didn't go through"),
                               _('Go back and try again.'))
    return body, status, headers


# Refusals that several share routes give, each with one fixed body (#577).
# The uniform ones (#240: /download's 403, /release's 404) stay uniform:
# a fixed code reveals no more than the fixed status does.
_FORBIDDEN = {'error': 'Forbidden', 'code': 'forbidden'}
_NOT_FOUND = {'error': 'Not found', 'code': 'not_found'}
_INVALID_REQUEST = {'error': 'Invalid request', 'code': 'invalid_request'}
_INVALID_RECEIPT = {'error': 'Invalid receipt', 'code': 'invalid_receipt'}
_INVALID_TICKET = {'error': 'Invalid ticket', 'code': 'invalid_ticket'}
_RELEASED = {'error': 'Already released', 'code': 'released'}
# The attempt that locks a share or a dropzone. Unlike the rate limit's 429
# (`rate_limited`), waiting won't lift it.
_LOCKED = {'error': 'Too many attempts', 'code': 'locked'}


# Every release and report route reads its body before it looks up the drop
# or the dropzone, so a malformed request is a 400 whatever the id names,
# and it can't tell an id that exists from one that doesn't (#577).
def _release_proof():
    """The canonical V of a release request's JSON body, else None."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return None
    v_hex = data.get('v')
    if isinstance(v_hex, str):
        v_hex = v_hex.strip().lower()
    return v_hex if _is_valid_key_material(v_hex) else None


class DecryptionReport(NamedTuple):
    success: bool
    proof_hex: str  # the receipt of a success, the ticket of a failure


def _decryption_report() -> Optional[DecryptionReport]:
    """
    The report in the JSON body, else None.

    Each outcome has its own proof: a success the receipt, which only a
    decryption gives, and a failure the download ticket (#578).
    """
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not isinstance(data.get('success'), bool):
        return None
    proof_hex = data.get('receipt' if data['success'] else 'ticket')
    if isinstance(proof_hex, str):
        proof_hex = proof_hex.strip().lower()
    if not _is_valid_key_material(proof_hex):
        return None
    return DecryptionReport(data['success'], proof_hex)


def _proof_matches(proof_hex: str, stored_hash: Optional[str]) -> bool:
    """Whether ``proof_hex`` is what the stored SHA-256 was made from."""
    if not stored_hash:
        return False
    return secrets.compare_digest(
        stored_hash, hashlib.sha256(bytes.fromhex(proof_hex)).hexdigest())


def _openable_drop(file_id):
    """The drop's record while its link can still be opened, else None."""
    file_info = file_repo.get_by_id(file_id)
    if (not file_info or file_info['downloaded_at'] is not None
            or check_and_handle_expiry(file_info)):
        return None
    share = file_repo.get_key_share(file_id)
    # A released, burned or never-bound share leads nowhere — the same
    # dead link as every other gone drop (a ciphertext without H is dead).
    if (not share or share.get('released_at') is not None
            or share.get('v') is None):
        return None
    return file_info


# The share-protocol version the app speaks (#346). A client must declare
# its own on /upload/begin and /upload; a missing or mismatched
# declaration is refused before a share mints. BKV3 is the only one —
# bump it when the format changes; the envelope magic derives from it.
SHARE_PROTOCOL_VERSION = 'BKV3'

_ENVELOPE_MAGIC = SHARE_PROTOCOL_VERSION.encode()
_ENVELOPE_SALT_LENGTH = 16
# What /view reads off a stored blob: the magic, then the salt.
_ENVELOPE_PREFIX_LENGTH = len(_ENVELOPE_MAGIC) + _ENVELOPE_SALT_LENGTH
# H, V, the receipt and the receipt hash are 32 bytes each.
_KEY_MATERIAL_LENGTH = 32
# The rest of a BKV3 blob, which the server never reads: AES-GCM's IV, then
# the ciphertext of the 'BKP-FIL2' plaintext (its header, the receipt, the
# name's length prefix, the name and the data), then the GCM tag. The sizes
# are lib/crypto.js's and lib/bkp.js's, and the CLI's.
_GCM_IV_LENGTH = 12
_GCM_TAG_LENGTH = 16
_PAYLOAD_HEADER = b'BKP-FIL2'
_PAYLOAD_NAME_LENGTH_BYTES = 2
_MIN_PLAINTEXT_LENGTH = (len(_PAYLOAD_HEADER) + _KEY_MATERIAL_LENGTH
                         + _PAYLOAD_NAME_LENGTH_BYTES)
# The shortest blob anyone could open — no name, no data. It is the
# browser's MIN_BLOB_LENGTH: every client writes at least this much, and
# /upload refuses anything shorter, which no one could ever open (#590).
MIN_BLOB_LENGTH = (_ENVELOPE_PREFIX_LENGTH + _GCM_IV_LENGTH + _GCM_TAG_LENGTH
                   + _MIN_PLAINTEXT_LENGTH)
_NOT_AN_ENVELOPE = 'Not a BKV3 envelope'


def _declared_protocol_mismatch() -> bool:
    """True unless the request declares the share-protocol version this
    app speaks — an absent ``protocol`` field counts as a mismatch (#346),
    so an old client can't skip the check by staying silent."""
    return request.form.get('protocol') != SHARE_PROTOCOL_VERSION


def _envelope_salt(prefix: bytes) -> Optional[str]:
    """The BKV3 envelope salt as hex, or None when the prefix isn't one."""
    if len(prefix) >= _ENVELOPE_PREFIX_LENGTH and \
            prefix[:len(_ENVELOPE_MAGIC)] == _ENVELOPE_MAGIC:
        return prefix[len(_ENVELOPE_MAGIC):_ENVELOPE_PREFIX_LENGTH].hex()
    return None


def _openable_envelope_salt(head: bytes) -> Optional[str]:
    """The salt of an uploaded blob's first ``MIN_BLOB_LENGTH`` bytes, or
    None when the blob isn't a BKV3 envelope anyone could open: no magic,
    or too short to hold the salt, IV, tag and shortest plaintext (#577,
    #590)."""
    if len(head) < MIN_BLOB_LENGTH:
        return None
    return _envelope_salt(head)


def _drop_gone():
    """
    The /view page for a drop link that leads nowhere. It is the same whether
    the drop was already opened, expired or never existed, so the page
    reveals nothing about which — just as /release answers a uniform 404
    and /download without a ticket answers a uniform 403 (#240).
    """
    # Worded to be true even for a drop that never existed, so it never
    # says one was there (CONTEXT.md, Dead link).
    detail = None
    if app.config['EPHEMERAL_INSTANCE']:
        detail = _('The drop may have been lost when this instance restarted.')
    return _error_page(404, _('Dead link'), _("There's no drop at this link"),
                       _('Ask the sender for a new one.'), detail=detail)


def _dropzone_gone():
    """
    _drop_gone for a request link: the responder's page for a dropzone
    that was consumed, expired or never existed, the same for each.
    """
    detail = None
    if app.config['EPHEMERAL_INSTANCE']:
        detail = _('The dropzone may have been lost when this instance restarted.')
    return _error_page(404, _('Dead link'), _("There's no dropzone at this link"),
                       _('Ask the requester for a new link.'), detail=detail)


# The signed-in page's four views (#491): creating and tracking apart, each
# with its own address. One template renders them all, showing the view the
# address names; the page script switches between them in place, so what is
# typed in the composer survives a look at a list.
# Each view, by its endpoint, names the half (#410) it belongs to.
SIGNED_IN_VIEWS = {
    'new_drop': 'send',
    'drop_list': 'send',
    'new_dropzone': 'collect',
    'dropzone_list': 'collect',
}


@app.route('/')
def index():
    """
    The front door. Signed in, it is the new-drop view; #410's ?mode=collect
    links still land on the new-dropzone view. There is no anonymous landing
    page (#359): a plain / sends a visitor straight to the login page.
    """
    if not get_current_user() and not request.query_string:
        return redirect(url_for('login'))
    target = 'new_dropzone' if request.args.get('mode') == 'collect' else 'new_drop'
    args = request.args.to_dict(flat=False)
    args.pop('mode', None)
    return redirect(url_for(target, **args))


@app.route('/drops/new')
def new_drop():
    return _signed_in_page('new_drop')


@app.route('/drops')
def drop_list():
    return _signed_in_page('drop_list')


@app.route('/dropzones/new')
def new_dropzone():
    return _signed_in_page('new_dropzone')


@app.route('/dropzones')
def dropzone_list():
    return _signed_in_page('dropzone_list')


def _signed_in_page(view):
    """Render the signed-in page on `view`, one of SIGNED_IN_VIEWS."""
    current_user = get_current_user()
    if current_user:
        username = current_user['username']
        # Get files uploaded by the current user, newest upload first: the
        # list's default sort, so it reads right before the page script runs.
        # created_at is a naive ISO timestamp, which sorts as text.
        user_files = sorted(file_repo.get_user_files(username),
                            key=lambda f: f.get('created_at') or '', reverse=True)
        
        # Check expiry and format for display
        for f in user_files:
            check_and_handle_expiry(f)
            enhance_file_display(f, translate=_)

        # Get files shared with the current user
        shared_files = file_repo.get_shared_files(username)

        # The user's dropzones: salt rides along because collection
        # derives V from it (it is not secret-critical — like the view
        # page's envelope salt), plus each zone's submission kind.
        user_dropzones = []
        for zone in file_repo.list_dropzones(username):
            _expire_dropzone(zone)
            sub = file_repo.get_dropzone_submission(zone['id'])
            user_dropzones.append({
                'id': zone['id'],
                'created_at': zone.get('created_at'),
                'salt': zone.get('salt'),
                'status': zone.get('status', 'active'),
                'expiry_at': zone.get('expiry_at'),
                'memo': zone.get('memo'),
                'link_consumed_at': zone.get('link_consumed_at'),
                'collected_at': zone.get('collected_at'),
                'attempts_remaining': max(
                    0, current_app.config['DROPZONE_MAX_ATTEMPTS']
                    - (zone.get('attempts') or 0)),
                'submission_type': sub.get('type') if sub else None,
                'submitted_by_ip': sub.get('submitted_by_ip') if sub else None,
            })

        response = make_response(render_template(
            'index.html',
            user_files=user_files,
            shared_files=shared_files,
            user_dropzones=user_dropzones,
            allowed_extensions=sorted(current_app.config.get('ALLOWED_EXTENSIONS')),
            max_content_length=current_app.config.get('MAX_CONTENT_LENGTH'),
            memo_max_length=MEMO_MAX_LENGTH,
            configured_notification_email=current_user.get('email'),
            status_labels=status_labels(_),
            # Send or Collect (#410), then new or list within it (#491).
            page_mode=SIGNED_IN_VIEWS[view],
            page_view=view,
        ))
        response.headers['Cache-Control'] = 'no-store'
        return response
    
    # A visitor signs in first. Flashes live in the session, so they render
    # there after the hop. The view's address rides along as next, so signing
    # in lands on the view the link named.
    query = request.query_string.decode('latin-1')
    return redirect(url_for('login', next=f'{request.script_root}{request.path}' + (f'?{query}' if query else '')))


# The most drops one status poll may ask about.
MAX_STATUS_IDS = 50


@app.route('/api/user/files/status', methods=['GET'])
@json_login_required
def user_file_statuses():
    requested_ids = list(dict.fromkeys(request.args.getlist('id')))
    if len(requested_ids) > MAX_STATUS_IDS:
        return {'error': 'Too many file IDs', 'code': 'too_many_ids'}, 400

    current_user = get_current_user()
    files = file_repo.get_user_files_by_ids(current_user['username'], requested_ids)
    statuses = []
    for file_info in files:
        check_and_handle_expiry(file_info)
        enhance_file_display(file_info)
        statuses.append({
            'id': file_info['id'],
            'status': file_info.get('status', 'active'),
            'status_key': file_info['status_key'],
            'status_display': file_info['status_display'],
            'downloaded_at': file_info.get('downloaded_at'),
            'downloaded_at_iso': file_info['downloaded_at_iso'],
            'downloaded_by_ip': file_info.get('downloaded_by_ip'),
        })

    response = make_response({'files': statuses})
    response.headers['Cache-Control'] = 'no-store'
    return response

@app.route('/login', methods=['GET', 'POST'])
@limiter.limit(
    lambda: current_app.config['LOGIN_RATE_LIMIT'],
    methods=['POST'],
    error_message=RATE_LIMIT_EXCEEDED_MESSAGE,
)
def login():
    # An active session skips the form — the mirror of / sending anonymous
    # visitors here (#404). The backend owns the rest of the interaction —
    # the env form or a backend's own sign-in page (auth/CLAUDE.md).
    if get_current_user():
        return redirect(_local_path(request.args.get('next')) or url_for('index'))
    # Login CSRF (#465): a cross-site form must not sign the visitor in
    # under somebody else's account. The anonymous session already
    # carries the token the login template renders.
    if request.method == 'POST' and not _session_csrf_required():
        flash(_('Invalid request'))
        return redirect(url_for('login', next=request.args.get('next')))
    return get_auth_backend().login(request)

@app.route('/auth/session', methods=['POST'])
@limiter.limit(
    lambda: current_app.config['LOGIN_RATE_LIMIT'],
    methods=['POST'],
    error_message=RATE_LIMIT_EXCEEDED_MESSAGE,
)
def auth_session():
    """
    The credential→profile exchange a backend may expose (e.g. an IdP
    token bridge). The request carries whatever the backend's
    sign-in produced; exchange() verifies it and the route starts an
    ordinary session. There is no CSRF gate — there is no session to
    ride yet — so instead the X-Requested-With header is required,
    which a cross-site form cannot send.
    """
    backend = get_auth_backend()
    if not backend.supports_exchange:
        return {'error': 'Not found', 'code': 'not_found'}, 404
    if request.headers.get('X-Requested-With') != 'XMLHttpRequest':
        return {'error': 'Invalid request', 'code': 'invalid_request'}, 400

    profile = backend.exchange(request)
    if not profile:
        return {'error': 'Sign-in failed', 'code': 'auth_failed'}, 401
    start_session(profile)
    return {'ok': True, 'redirect': url_for('index')}

@app.route('/logout', methods=['POST'])
def logout():
    # Logout mutates session state — POST only, gated by the session CSRF
    # token (Bearer Authorization exempts the check as on other routes).
    if not _session_csrf_required():
        flash(_('Invalid request'))
        return redirect(url_for('index'))
    logout_user()
    flash(_('Logged out successfully'), 'success')
    # The backend names whatever the login page needs after logout
    # (e.g. a sign-out hint for a hosted IdP).
    return redirect(url_for('login', **get_auth_backend().after_logout()))


def _local_path(target):
    """``target`` when it is a path on this site, else None (no open redirect)."""
    if (not target or not target.startswith('/') or target.startswith('//')
            or '\\' in target or any(ord(char) < 0x20 or ord(char) == 0x7f for char in target)):
        return None
    parts = urlsplit(target)
    if parts.scheme or parts.netloc:
        return None
    return target


@app.route('/language', methods=['POST'])
def set_language():
    """
    Remember the visitor's language choice in the ``lang`` cookie — the
    only place it is set (#263) — and go back to ``next``, a local path.
    Works without JS: the switcher is a plain form.
    """
    response = redirect(_local_path(request.form.get('next')) or url_for('index'), 303)
    if not _is_valid_csrf_token():
        flash(_('Invalid request'))
        return response
    language = request.form.get('lang')
    if language in app.config['LANGUAGES']:
        response.set_cookie(
            i18n.LANGUAGE_COOKIE, language,
            max_age=i18n.LANGUAGE_COOKIE_MAX_AGE,
            secure=app.config['SESSION_COOKIE_SECURE'],
            httponly=True,
            samesite='Lax',
        )
    return response


@app.route('/users', methods=['GET'])
@admin_required
def manage_users():
    from tokens import TOKEN_LABEL_MAX_LENGTH, list_api_tokens

    users = get_users()
    tokens_by_user = {username: [] for username in users}
    for token in list_api_tokens():
        tokens_by_user.setdefault(token['username'], []).append(token)
    return render_template('users.html', users=users, tokens_by_user=tokens_by_user,
                           token_label_max_length=TOKEN_LABEL_MAX_LENGTH)


@app.route('/api/token', methods=['POST'])
@limiter.limit(
    lambda: current_app.config['API_TOKEN_RATE_LIMIT'],
    methods=['POST'],
    error_message=RATE_LIMIT_EXCEEDED_MESSAGE,
)
@json_login_required
def create_api_token():
    """
    Generate an API token.

    - Any logged-in user may generate a token for themselves (omit ``username``
      or pass their own username).
    - Admins may generate a token for any existing user by passing
      ``{"username": "targetuser"}``.

    Request JSON: {"username": "<existing_username>", "expires_in_days": 30,
                   "label": "<optional name, e.g. backup job>"}
    Response JSON: {"token": "<raw_token>", "expires_at": "<ISO timestamp>"}
    ← shown once, store securely
    """
    from tokens import (
        DEFAULT_TOKEN_EXPIRY_DAYS, MAX_TOKEN_EXPIRY_DAYS, InvalidTokenLabel,
        generate_api_token,
    )
    if not _session_csrf_required():
        return {'error': 'CSRF validation failed', 'code': 'csrf_failed'}, 403
    data = request.get_json(silent=True)
    if data is None and not request.get_data():
        data = {}
    current_user = get_current_user()
    current_username = current_user['username']
    # A body that isn't a JSON object, or a username that isn't a string,
    # can't name the token's owner.
    requested_username = (
        (data.get('username') or current_username) if isinstance(data, dict) else None
    )
    if not isinstance(requested_username, str):
        return {'error': 'Invalid request', 'code': 'invalid_request'}, 400
    requested_expiry_days = data.get('expires_in_days', DEFAULT_TOKEN_EXPIRY_DAYS)

    users = get_users()
    is_current_admin = current_user.get('is_admin', False)

    if requested_username != current_username and not is_current_admin:
        return {'error': 'Admin access required to generate tokens for other users',
                'code': 'admin_required'}, 403

    if requested_username not in users:
        return {'error': 'Unknown user', 'code': 'unknown_user'}, 404

    try:
        requested_expiry_days = _parse_positive_integer(requested_expiry_days)
    except ValueError:
        return {'error': 'expires_in_days must be a positive integer',
                'code': 'invalid_expiry_days'}, 400

    if requested_expiry_days > MAX_TOKEN_EXPIRY_DAYS:
        return {'error': f'expires_in_days can be at most {MAX_TOKEN_EXPIRY_DAYS}',
                'code': 'invalid_expiry_days'}, 400

    expires_at = utcnow() + timedelta(days=requested_expiry_days)
    try:
        raw_token = generate_api_token(requested_username, expires_at=expires_at,
                                       label=data.get('label'))
    except InvalidTokenLabel as exc:
        return {'error': str(exc), 'code': 'invalid_label'}, 400
    return {'token': raw_token, 'expires_at': to_utc_iso(expires_at)}, 201


@app.route('/api/tokens', methods=['GET'])
@login_required
def list_api_tokens_route():
    from tokens import list_api_tokens

    users = get_users()
    current_user = get_current_user()
    current_username = current_user['username']
    requested_username = request.args.get('username') or current_username

    if requested_username != current_username and not current_user.get('is_admin', False):
        return {'error': 'Admin access required to list tokens for other users',
                'code': 'admin_required'}, 403

    if requested_username not in users:
        return {'error': 'Unknown user', 'code': 'unknown_user'}, 404

    return {'tokens': list_api_tokens(requested_username)}, 200


@app.route('/api/tokens/<int:token_id>/revoke', methods=['POST'])
@login_required
def revoke_api_token_route(token_id):
    from tokens import get_api_token, revoke_api_token_by_id

    wants_json = (
        request.headers.get('X-Requested-With') == 'XMLHttpRequest'
        or request.is_json
    )

    current_user = get_current_user()
    current_username = current_user['username']

    token = get_api_token(token_id)

    if not token:
        if wants_json:
            return {'error': 'Token not found', 'code': 'not_found'}, 404
        flash(_('API token not found'))
        return redirect(url_for('manage_users' if current_user.get('is_admin', False) else 'index'))

    if token['username'] != current_username and not current_user.get('is_admin', False):
        if wants_json:
            return {'error': 'Admin access required to revoke tokens for other users',
                    'code': 'admin_required'}, 403
        flash(_('Admin access required'))
        return redirect(url_for('index'))

    if not _is_valid_csrf_token():
        if wants_json:
            return {'error': 'CSRF validation failed', 'code': 'csrf_failed'}, 403
        flash(_('Invalid request'))
        return redirect(url_for('manage_users' if current_user.get('is_admin', False) else 'index'))

    revoke_api_token_by_id(token_id)

    if wants_json:
        return {'status': 'revoked'}, 200

    flash(_('API token revoked'), 'success')
    return redirect(url_for('manage_users' if current_user.get('is_admin', False) else 'index'))


@app.after_request
def language_headers(response):
    """A page rendered in a language says which, and that it varies by it."""
    language = g.get('page_language')
    if language is not None:
        response.headers['Content-Language'] = language
        response.vary.update(('Accept-Language', 'Cookie'))
    return response


@app.after_request
def no_store_key_release_responses(response):
    """H-carrying endpoints must never be cached by browsers/proxies."""
    if request.endpoint in {'upload_begin', 'release_key',
                            'release_dropzone'}:
        response.headers['Cache-Control'] = 'no-store'
    return response


# Baseline CSP: same-origin everything, no inline script. All markup ships
# scripts as static files under SRI (see sri_hash_processor); the only
# non-static <script> blocks are type="application/json" data islands,
# which CSP does not treat as script, and base.html's import map, which
# set_security_headers allows by its SHA-256 on the pages that render it
# (see _module_import_map). Inline *styles* are still used on a
# few elements, so style-src keeps 'unsafe-inline'.
CSP_DIRECTIVES = [
    "default-src 'self'",
    "script-src 'self'",
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data:",
    "font-src 'self'",
    "connect-src 'self'",
    "object-src 'none'",
    "base-uri 'none'",
    "form-action 'self'",
    "frame-ancestors 'none'",
]


def _content_security_policy(script_hashes=(), extra=None):
    """
    The baseline CSP, with script-src extended by inline-block hashes and
    any per-response ``extra`` sources — a dict of directive name to a
    source list, set as g.csp_extra (e.g. a sign-in backend whose page
    loads a hosted script). A directive absent
    from the baseline is appended.
    """
    extra = dict(extra or {})
    lines = []
    for directive in CSP_DIRECTIVES:
        name = directive.split(' ', 1)[0]
        sources = list(extra.pop(name, ()))
        if name == 'script-src':
            sources.extend(f"'sha256-{digest}'" for digest in script_hashes)
        lines.append(directive + ''.join(f' {s}' for s in sources))
    lines.extend(f"{name} {' '.join(sources)}" for name, sources in extra.items())
    return "; ".join(lines)

# How long a browser keeps to HTTPS for this host: a year.
HSTS_MAX_AGE_SECONDS = 365 * 24 * 3600

PERMISSIONS_POLICY = ", ".join([
    "accelerometer=()",
    "camera=()",
    "geolocation=()",
    "gyroscope=()",
    "magnetometer=()",
    "microphone=()",
    "payment=()",
    "usb=()",
    "interest-cohort=()",
])


@app.after_request
def set_security_headers(response):
    """
    Emit baseline security headers on every response.

    - CSP + X-Frame-Options kill framing (/login credential phishing,
      /view/<id> one-click-confirm clickjacking).
    - Referrer-Policy keeps share links out of Referer headers.
    - HSTS is sent unconditionally: browsers ignore it over plain HTTP,
      and request.is_secure is only reliable behind a TLS-terminating
      proxy when TRUSTED_PROXY_HOPS or CLIENT_IP_HEADER is set (proxy.py).
    """
    script_hashes = []
    import_map = g.get('import_map')
    if import_map is not None:
        script_hashes.append(base64.b64encode(
            hashlib.sha256(import_map.encode('utf-8')).digest()).decode())
    response.headers['Content-Security-Policy'] = _content_security_policy(
        script_hashes, extra=g.get('csp_extra'))
    response.headers['X-Frame-Options'] = 'DENY'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['Referrer-Policy'] = 'no-referrer'
    response.headers['Strict-Transport-Security'] = (
        f'max-age={HSTS_MAX_AGE_SECONDS}; includeSubDomains')
    response.headers['Permissions-Policy'] = PERMISSIONS_POLICY
    return response


@app.route('/api/limits', methods=['GET'])
@api_auth_required
def api_limits():
    """The limits the browser pages render, for CLI and API clients (#569).

    ``max_request_bytes`` caps the whole multipart request, not the file
    itself. The memo and label lengths describe the server-side fields
    in Unicode code points; they let clients stop before a create call
    instead of learning the limit from a refusal.
    """
    from tokens import TOKEN_LABEL_MAX_LENGTH
    return {
        'allowed_extensions': sorted(current_app.config['ALLOWED_EXTENSIONS']),
        'max_request_bytes': current_app.config['MAX_CONTENT_LENGTH'],
        'memo_max_length': MEMO_MAX_LENGTH,
        'token_label_max_length': TOKEN_LABEL_MAX_LENGTH,
    }


_KEY_MATERIAL_HEX_LENGTH = 2 * _KEY_MATERIAL_LENGTH  # two hex characters to a byte


def _is_valid_key_material(value) -> bool:
    """Key material (H, V, receipt hash) travels as lowercase hex."""
    return (
        isinstance(value, str)
        and len(value) == _KEY_MATERIAL_HEX_LENGTH
        and all(c in '0123456789abcdef' for c in value)
    )


@app.route('/upload/begin', methods=['POST'])
@limiter.limit(
    lambda: current_app.config['UPLOAD_RATE_LIMIT'],
    methods=['POST'],
    error_message=RATE_LIMIT_EXCEEDED_MESSAGE,
)
@api_auth_required
def upload_begin():
    """
    Phase 1 of a key-release upload (docs/true-one-time.md §6.3): mint a
    file_id and the random server share H so the client can derive
    file_key = HKDF(Kp ‖ H) before encrypting. The pending share is
    bound to the uploader's username and completed by /upload carrying
    ``file_id`` + ``key_verifier`` + ``receipt_hash``.
    """
    if not _session_csrf_required():
        return {'error': 'CSRF validation failed', 'code': 'csrf_failed'}, 403

    # A client must declare the share-protocol version it speaks; a
    # missing or unknown one is refused before a share mints, so an
    # outdated client fails fast instead of sending a drop the current
    # app can't serve (#346). The refusal names the version spoken, so
    # the client can say which side is older.
    if _declared_protocol_mismatch():
        return {'error': 'Unsupported share protocol version',
                'code': 'protocol_mismatch',
                'protocol': SHARE_PROTOCOL_VERSION}, 400

    # Pending shares that never finished are dead weight — sweep them on
    # the same path that creates them.
    file_repo.purge_stale_key_shares(
        current_app.config['KEY_SHARE_PENDING_TTL_SECONDS'])

    file_id, h_hex = file_repo.create_key_share(created_by=g.username)
    return {'file_id': file_id, 'h': h_hex,
            'protocol': SHARE_PROTOCOL_VERSION}


@app.route('/upload', methods=['POST'])
@limiter.limit(
    lambda: current_app.config['UPLOAD_RATE_LIMIT'],
    methods=['POST'],
    error_message=RATE_LIMIT_EXCEEDED_MESSAGE,
)
@api_auth_required
def upload_file():
    # Check if this is a text note upload
    note_text = request.form.get('note_text')
    upload_type = request.form.get('type', 'file')
    private_note = _normalize_memo(request.form.get('private_note') or '')
    # The page's XHR and an API client both read JSON; only a plain form
    # post gets a flash and a redirect (#577).
    wants_json = (request.headers.get('X-Requested-With') == 'XMLHttpRequest'
                  or bearer_token() is not None)

    if not _session_csrf_required():
        if wants_json:
            return {'error': 'CSRF validation failed', 'code': 'csrf_failed'}, 403
        flash(_('Invalid request'))
        return redirect(url_for('index'))

    # Every upload is two-phase: the client must have run /upload/begin
    # and sends back the minted file_id, the password verifier V, and the
    # receipt hash (SHA-256 of the in-ciphertext decryption receipt).
    file_id = (request.form.get('file_id') or '').strip() or None
    key_verifier = (request.form.get('key_verifier') or '').strip().lower() or None
    receipt_hash = (request.form.get('receipt_hash') or '').strip().lower() or None

    # `error` stays English for API clients; the flash is worded from
    # `code` (#305).
    def _fail(error, code, status=400, **fields):
        if wants_json:
            return {'error': error, 'code': code, **fields}, status
        flash(_(UPLOAD_REFUSAL_FLASHES.get(code, _DROP_NOT_ACCEPTED), max=MEMO_MAX_LENGTH))
        return redirect(url_for('index'))

    # Same check as /upload/begin (#346): a client whose declared (or
    # missing) protocol version isn't ours stops before the share binds.
    if _declared_protocol_mismatch():
        return _fail('Unsupported share protocol version', 'protocol_mismatch',
                     protocol=SHARE_PROTOCOL_VERSION)

    # Before the bind, so the same share can be sent with a shorter one.
    if private_note and len(private_note) > MEMO_MAX_LENGTH:
        return _fail('Memo too long', 'invalid_memo')

    # The language the drop-opened email is written in (#293): the page's,
    # or the default for a Bearer client, which has no page language.
    if bearer_token() is not None:
        language = current_app.config['DEFAULT_LANGUAGE']
    else:
        language = i18n.current_language()

    try:
        notify_on_open, notification_email = _get_notification_preferences(g.username)
    except NotificationPreferenceError as exc:
        return _fail(exc.error, exc.code)

    if (
        not file_id
        or not _is_valid_key_material(key_verifier)
        or not _is_valid_key_material(receipt_hash)
    ):
        return _fail('Invalid key-release upload', 'invalid_upload')
    share = file_repo.get_key_share(file_id)
    if (
        share is None
        or share.get('v') is not None
        or share.get('released_at') is not None
        or file_repo.get_by_id(file_id) is not None
    ):
        return _fail('Unknown or already finalized key-release upload',
                     'share_unavailable', 409)
    # Owner binding: only the account that ran /upload/begin may finish
    # it — a leaked pending file_id must not let someone else claim it.
    if share.get('created_by') != g.username:
        return _fail('Key-release share belongs to another user', 'share_not_owned', 403)

    # From here on, the ID /upload/begin minted and stored, not the request's
    # copy of it: it names the blob on disk and goes into the share link.
    unique_id = share['file_id']

    # An expiry names an exact moment (the browser sends toISOString()); a
    # wall-clock time alone would be read in the server's zone (#250).
    # Checked before the share is bound, so a refused upload can retry.
    expiry_raw = request.form.get('expiry')
    expiry_iso = None
    if expiry_raw:
        expiry_iso, refusal = _read_expiry(expiry_raw)
        if refusal:
            return _fail(refusal, 'invalid_expiry')

    if upload_type == 'text' and note_text:
        # Handle text note upload
        # Decode base64 encrypted data. Strictly: a lax decode drops what
        # isn't base64 and would store what is left, even nothing (#549).
        try:
            text_bytes = base64.b64decode(note_text, validate=True)
        except ValueError:  # binascii.Error, or a letter that isn't ASCII
            return _fail('Note is not valid base64', 'invalid_upload')

        # The envelope salt rides on the share row so /view can hand it to
        # the client before it has proved the password (V needs the salt).
        # A note that isn't a BKV3 envelope, or is too short to be a whole
        # one, could never be opened (#577, #590).
        salt_hex = _openable_envelope_salt(text_bytes[:MIN_BLOB_LENGTH])
        if salt_hex is None:
            return _fail(_NOT_AN_ENVELOPE, 'invalid_upload')

        # Binding V atomically claims the pending share — a racing second
        # finish loses here, before any blob or record is written.
        if not file_repo.bind_key_verifier(unique_id, key_verifier, salt_hex):
            return _fail('Key-release upload was finalized elsewhere',
                         'share_unavailable', 409)

        # Compensation: a bound share with no file record is dangling —
        # if save/create fails after the bind, destroy the share so the
        # failed finish can't be replayed or sit orphaned holding H.
        file_path = None
        try:
            file_path = storage.save(unique_id, text_bytes)
            file_repo.create({
                'original_name': 'Secret Note',
                'path': file_path,
                'uploaded_by': g.username,
                'expiry_at': expiry_iso,
                'type': 'text',
                'private_note': private_note,
                'notify_on_open': notify_on_open,
                'notification_email': notification_email,
                'receipt_hash': receipt_hash,
                'language': language,
            }, file_id=unique_id)
        except Exception:
            if file_path is not None:
                try:
                    storage.delete(file_path)
                except Exception:
                    pass
            file_repo.burn_key_share(unique_id)
            return _fail('Upload failed', 'upload_failed', 500)

        share_link = url_for('view_file', file_id=unique_id, _external=True)
        if wants_json:
            return {
                'file_id': unique_id,
                'share_link': share_link,
                'type': 'text'
            }
        return render_template('success.html', share_link=share_link, file_type='text')

    # Handle regular file upload
    if 'file' not in request.files:
        return _fail('No file part', 'invalid_upload')

    file = request.files['file']
    if file.filename == '':
        return _fail('No selected file', 'invalid_upload')
    
    # The multipart filename is ignored beyond its extension: the client
    # sends a neutral "drop.<ext>" and the real name rides inside the
    # ciphertext, so nothing here may store it (#246).
    if file and allowed_file(file.filename):
        # The envelope salt rides on the share row so /view can hand it to
        # the client before it has proved the password (V needs the salt).
        # A file that isn't a BKV3 envelope, or is too short to be a whole
        # one, could never be opened (#577, #590).
        try:
            head = file.stream.read(MIN_BLOB_LENGTH)
            file.stream.seek(0)
        except Exception:
            return _fail('Could not read the file', 'invalid_upload')
        salt_hex = _openable_envelope_salt(head)
        if salt_hex is None:
            return _fail(_NOT_AN_ENVELOPE, 'invalid_upload')

        # Binding V atomically claims the pending share — a racing second
        # finish loses here, before any blob or record is written.
        if not file_repo.bind_key_verifier(unique_id, key_verifier, salt_hex):
            return _fail('Key-release upload was finalized elsewhere',
                         'share_unavailable', 409)

        # Compensation: a bound share with no file record is dangling —
        # if save/create fails after the bind, destroy the share so the
        # failed finish can't be replayed or sit orphaned holding H.
        file_path = None
        try:
            file_path = storage.save(unique_id, file)
            file_repo.create({
                # A neutral label, like a note's "Secret Note": the list
                # titles the drop by its memo or its sent time instead.
                'original_name': 'File',
                'path': file_path,
                'uploaded_by': g.username,
                'expiry_at': expiry_iso,
                'type': 'file',
                'private_note': private_note,
                'notify_on_open': notify_on_open,
                'notification_email': notification_email,
                'receipt_hash': receipt_hash,
                'language': language,
            }, file_id=unique_id)
        except Exception:
            if file_path is not None:
                try:
                    storage.delete(file_path)
                except Exception:
                    pass
            file_repo.burn_key_share(unique_id)
            return _fail('Upload failed', 'upload_failed', 500)

        share_link = url_for('view_file', file_id=unique_id, _external=True)
        if wants_json:
            return {
                'file_id': unique_id,
                'share_link': share_link,
                'type': 'file'
            }
        return render_template('success.html', share_link=share_link, file_type='file')
    
    return _fail('File type not allowed', 'type_not_allowed')

# Remove confirm_download route, logic moves to /view/<file_id> and /view/<file_id>/confirm

@app.route('/download/<file_id>', methods=['GET'])
@limiter.shared_limit(
    lambda: current_app.config['PUBLIC_FILE_RATE_LIMIT'],
    'public_file_access',
    methods=['GET'],
    error_message=RATE_LIMIT_EXCEEDED_MESSAGE,
)
def download_file(file_id):
    """
    Serve the ciphertext once, to the caller that won /release.

    The ticket is a bearer credential derived from H (HKDF-SHA256, info
    'buzzdrop-download-ticket'): the release stores only its digest and
    never sends it — the winner recomputes it from the H it got. The blob
    is no longer the one-time claim, so fetching it early protects
    nothing. The ticket is consumed with the claim, before the body
    streams, and the blob is deleted after it: a transfer that breaks off
    is not resumable — deliberately, no retry surface. Only the release
    winner holds a ticket, so everyone else gets one uniform 403 —
    whether the drop is live, dead or imaginary reveals nothing (#240).
    """
    # Flask routes HEAD here as a GET: a probe would burn the one-shot
    # ticket and deliver nothing (#465).
    if request.method == 'HEAD':
        return {'error': 'Method not allowed', 'code': 'method_not_allowed'}, 405
    ticket = request.headers.get('X-Download-Ticket')
    if isinstance(ticket, str):
        ticket = ticket.strip().lower()
    if not ticket:
        return _FORBIDDEN, 403

    # Verify the ticket and claim the blob in one transaction — exactly
    # one concurrent requester wins, and the ticket is consumed with the
    # claim. Only the page script ever holds a ticket, so every outcome
    # below is plain JSON.
    result = file_repo.claim_download_with_ticket(
        file_id, ticket, get_client_ip(),
        current_app.config['KEY_RELEASE_DOWNLOAD_TTL_SECONDS'])
    status = result['status']

    # A missing drop, an unreleased share and a wrong or spent ticket are
    # one 'forbidden' — the same answer the no-ticket gate above gives.
    if status == 'forbidden':
        return _FORBIDDEN, 403
    if status == 'already_downloaded':
        return {'error': 'This file has already been downloaded', 'code': 'downloaded'}, 410
    if status == 'expired':
        if result.get('path'):
            try:
                storage.delete(result['path'])
            except Exception:
                pass
        # `code` lets the page tell an expired drop from an opened one —
        # the same convention /release uses (#338); the uniform 403 above
        # deliberately carries none (#240).
        return {'error': 'File has expired', 'code': 'expired'}, 410

    file_info = file_repo.get_by_id(file_id)

    # Stream file from storage
    def generate():
        try:
            for chunk in storage.retrieve(file_info['path']):
                yield chunk
        except Exception:
            # The claim is already consumed — surface the loss loudly.
            current_app.logger.error(
                'Storage retrieve failed for claimed file %s', file_id)
            raise
        finally:
            try:
                storage.delete(file_info['path'])
            except Exception:
                pass

    headers = {
        # Neutral name: the real one travels inside the ciphertext and the
        # page saves the decrypted blob under it, so the server never
        # renders the filename to whoever holds only the link (#246).
        'Content-Disposition': 'attachment; filename="download"'
    }
    try:
        # Lets the client report real download progress.
        headers['Content-Length'] = str(storage.size(file_info['path']))
    except StorageError:
        current_app.logger.warning(
            'Could not stat claimed file %s — download progress disabled',
            file_id)

    response = current_app.response_class(
        generate(),
        headers=headers,
        mimetype='application/octet-stream'
    )
    return response


@app.route('/delete/<file_id>', methods=['POST'])
@login_required
def delete_file(file_id):
    """Delete a file entry and remove the file if it still exists."""
    current_user = get_current_user()
    current_username = current_user['username']
    file_info = file_repo.get_by_id(file_id)

    if not _is_valid_csrf_token():
        flash(_('Invalid request'))
        return redirect(url_for('index'))

    # The same for a stranger's drop as for one that never existed.
    if not file_info or file_info.get('uploaded_by') != current_username:
        flash(_("There's no such drop"))
        return redirect(url_for('index'))

    # Remove the file from storage if it hasn't been downloaded yet
    if not file_info.get('downloaded_at'):
        try:
            storage.delete(file_info['path'])
        except Exception:
            pass

    file_repo.delete(file_id)
    flash(_('Drop deleted'), 'success')
    # Back to the list as it was: its search, filter and page come in the query.
    query = request.query_string.decode('ascii', 'ignore')
    return redirect(url_for('drop_list') + (f'?{query}' if query else ''))


@app.route('/success/<file_id>')
@login_required
def upload_success(file_id):
    file_info = file_repo.get_by_id(file_id)
    # The same for a stranger's drop as for one that never existed.
    if not file_info or file_info.get('uploaded_by') != get_current_user()['username']:
        flash(_("There's no such drop"))
        return redirect(url_for('index'))
    # A drop already opened or expired has no live link to celebrate (#233).
    # It is the sender's own, so say which, as their list does.
    if file_info.get('downloaded_at') is not None:
        flash(_('This drop has already been opened.'))
        return redirect(url_for('index'))
    if check_and_handle_expiry(file_info):
        flash(_('This drop has expired.'))
        return redirect(url_for('index'))
    share_link = url_for('view_file', file_id=file_id, _external=True)
    return render_template('success.html', share_link=share_link,
                           file_type=file_info.get('type'))


@app.route('/view/<file_id>', methods=['GET'])
@limiter.shared_limit(
    lambda: current_app.config['PUBLIC_FILE_RATE_LIMIT'],
    'public_file_access',
    methods=['GET'],
    error_message=RATE_LIMIT_EXCEEDED_MESSAGE,
)
def view_file(file_id):
    file_info = _openable_drop(file_id)
    if not file_info:
        return _drop_gone()
    file_type = file_info.get('type', 'file')
    return render_template('confirm_download.html', file_id=file_id, file_type=file_type)

@app.route('/view/<file_id>/confirm', methods=['POST'])
@limiter.shared_limit(
    lambda: current_app.config['PUBLIC_FILE_RATE_LIMIT'],
    'public_file_access',
    methods=['POST'],
    error_message=RATE_LIMIT_EXCEEDED_MESSAGE,
)
def confirm_view_file(file_id):
    file_info = _openable_drop(file_id)
    if not file_info:
        return _drop_gone()
    if not _is_valid_csrf_token():
        flash(_('Invalid request'))
        return redirect(url_for('view_file', file_id=file_id))
    # The client needs the envelope salt before it can prove the password
    # (V derives from it) — the ciphertext only comes after. The salt is
    # read off the share row bound at upload; shares uploaded before that
    # existed fall back to the blob's envelope prefix in storage.
    share = file_repo.get_key_share(file_id)
    salt = (share or {}).get('salt')
    if salt is None:
        try:
            salt = _envelope_salt(
                storage.read_prefix(file_info['path'], _ENVELOPE_PREFIX_LENGTH))
        except StorageError:
            salt = None
    file_type = file_info.get('type', 'file')
    return render_template('view.html', file_id=file_id, file_type=file_type,
                           salt=salt,
                           max_attempts=current_app.config['KEY_RELEASE_MAX_ATTEMPTS'])


def _release_rate_limit_key() -> str:
    """Rate-limit /release per file_id — rotating IPs must not reset it."""
    return f"release:{request.view_args.get('file_id') or get_client_ip()}"


@app.route('/release/<file_id>', methods=['POST'])
@limiter.limit(
    lambda: current_app.config['KEY_RELEASE_RATE_LIMIT'],
    key_func=_release_rate_limit_key,
    methods=['POST'],
    error_message=RATE_LIMIT_EXCEEDED_MESSAGE,
)
def release_key(file_id):
    """
    Server-gated key release (docs/true-one-time.md §6.4): the client proves
    password knowledge by presenting verifier V'. The whole attempt —
    read state, constant-time compare, claim-or-count — runs inside ONE
    transaction in FileStore.attempt_key_release, so racing requests
    serialize: exactly one can release H, and a racing correct-V can
    never be pre-empted (or burned) by a wrong-V request that lost.
    """
    v_hex = _release_proof()
    if v_hex is None:
        return _INVALID_REQUEST, 400

    client_ip = get_client_ip()
    result = file_repo.attempt_key_release(
        file_id,
        v_hex,
        current_app.config['KEY_RELEASE_MAX_ATTEMPTS'],
        current_app.config['KEY_RELEASE_BURN_ON_LOCKOUT'],
    )
    status = result['status']

    if status == 'ok':
        current_app.logger.info(
            'Key-release share %s released (ip=%s)', file_id, client_ip)
        # The ticket itself isn't sent: the client derives it from H
        # (HKDF), and the server keeps only its digest on the share row.
        return {'h': result['h']}
    if status == 'denied':
        current_app.logger.warning(
            'Failed key-release attempt on %s (attempts=%s, ip=%s)',
            file_id, result.get('attempts'), client_ip)
        return {
            'error': 'Incorrect password',
            'code': 'incorrect_password',
            'attempts_remaining': result['attempts_remaining'],
        }, 403
    if status == 'locked':
        current_app.logger.warning(
            'Key-release share %s locked (attempts exhausted, ip=%s)',
            file_id, client_ip)
        return _LOCKED, 429
    if status == 'released':
        return _RELEASED, 410
    if status == 'expired':
        # Share row is already gone; finish the cleanup by dropping the
        # stored blob too.
        if result.get('path'):
            try:
                storage.delete(result['path'])
            except Exception:
                pass
        # The code tells the page an expired drop from one already opened,
        # which answers 410 too.
        return {'error': 'File has expired', 'code': 'expired'}, 410
    # missing_file / missing_share / pending — nothing to release.
    return _NOT_FOUND, 404


def _report_rate_limit_key() -> str:
    """Rate-limit /report_decryption per file_id, same as /release."""
    return f"report:{request.view_args.get('file_id') or get_client_ip()}"


@app.route('/report_decryption/<file_id>', methods=['POST'])
@limiter.limit(
    lambda: current_app.config['REPORT_DECRYPTION_RATE_LIMIT'],
    key_func=_report_rate_limit_key,
    methods=['POST'],
    error_message=RATE_LIMIT_EXCEEDED_MESSAGE,
)
def report_decryption(file_id):
    """
    Record whether the downloaded file was decrypted successfully.

    A success is proven by the 32-byte receipt that was encrypted INSIDE
    the ciphertext, a failure by the ticket that downloaded it (#578),
    which only the release winner could derive. The server stores only
    their SHA-256 hashes, so neither can be forged from the link/UUID
    alone. The endpoint is unauthenticated (the proof is the credential),
    so it is rate-limited per file_id like /release.
    """
    report = _decryption_report()
    if report is None:
        return _INVALID_REQUEST, 400
    success, proof_hex = report

    file_info = file_repo.get_by_id(file_id)
    if not file_info:
        return _NOT_FOUND, 404

    if success:
        if not _proof_matches(proof_hex, file_info.get('receipt_hash')):
            return _INVALID_RECEIPT, 403
    # Set only by the download, so a drop nobody fetched can't have failed.
    elif not _proof_matches(proof_hex, file_info.get('spent_ticket_hash')):
        return _INVALID_TICKET, 403

    if file_repo.record_decryption_result(file_id, success):
        file_info['decryption_success'] = success

    latest_file_info = file_repo.get_by_id(file_id) or file_info

    if not latest_file_info.get('notification_sent_at'):
        try:
            send_open_notification_email(latest_file_info)
        except Exception as exc:
            current_app.logger.warning(
                'Failed to send open notification for %s: %s',
                file_id,
                exc,
            )
    return {'status': 'recorded'}


# --- Dropzones: the reversed one-shot flow (docs/adr/0001) ---

_BKD1_MAGIC = b'BKD1'
_DROPZONE_SALT_LENGTH = 32  # hex chars — 16 random bytes at zone creation
# A wrapped key is iv(12) ‖ AES-GCM(32-byte key) = 60 bytes = 120 hex.
_WRAPPED_KEY_HEX_LENGTH = 120


def _is_valid_wrapped_key(value) -> bool:
    return (
        isinstance(value, str)
        and len(value) == _WRAPPED_KEY_HEX_LENGTH
        and all(c in '0123456789abcdef' for c in value)
    )


def _is_valid_salt_hex(value) -> bool:
    return (
        isinstance(value, str)
        and len(value) == _DROPZONE_SALT_LENGTH
        and all(c in '0123456789abcdef' for c in value)
    )


def _dropzone_rate_limit_key(prefix: str) -> str:
    """Rate-limit dropzone routes per dropzone_id, like /release per file_id."""
    return f"{prefix}:{request.view_args.get('dropzone_id') or get_client_ip()}"


@app.route('/dropzone/<dropzone_id>', methods=['GET'])
@limiter.shared_limit(
    lambda: current_app.config['PUBLIC_FILE_RATE_LIMIT'],
    'public_file_access',
    methods=['GET'],
    error_message=RATE_LIMIT_EXCEEDED_MESSAGE,
)
def respond_dropzone(dropzone_id):
    """The responder's page. A live, unconsumed, unexpired zone renders
    the submit UI; everything else gets one uniform dead-link page
    (_dropzone_gone) — the page reveals nothing about which."""
    zone = file_repo.get_dropzone(dropzone_id)
    if (not zone or zone.get('link_consumed_at') is not None
            or zone.get('sv') is None
            or _expire_dropzone(zone)):
        return _dropzone_gone()
    return render_template(
        'respond.html',
        dropzone_id=dropzone_id,
        allowed_extensions=sorted(current_app.config.get('ALLOWED_EXTENSIONS')),
        max_content_length=current_app.config.get('MAX_CONTENT_LENGTH'),
    )


# What /dropzone/<id>/submit answers for each refusal of the atomic
# consume, keyed by its status. JSON `error` stays English; `code` is
# what the respond page maps to its own text.
class SubmitRefusal(NamedTuple):
    error: str
    code: str
    status: int


SUBMIT_REFUSALS = {
    'missing': SubmitRefusal('Dropzone not found', 'not_found', 404),
    'bad_sv': SubmitRefusal('This request link is not valid', 'invalid_link', 403),
    'consumed': SubmitRefusal('This request link was already used', 'consumed', 410),
    'expired': SubmitRefusal('This dropzone has expired', 'expired', 410),
}


@app.route('/dropzone/<dropzone_id>/submit', methods=['POST'])
@limiter.limit(
    lambda: current_app.config['DROPZONE_SUBMIT_RATE_LIMIT'],
    key_func=lambda: _dropzone_rate_limit_key('dzsubmit'),
    methods=['POST'],
    error_message=RATE_LIMIT_EXCEEDED_MESSAGE,
)
def submit_dropzone(dropzone_id):
    """
    The responder's one shot. The submission is a BKD1 blob encrypted
    under a fresh random K wrapped under the link's s — the server sees
    ciphertext and can derive neither key. sv (HKDF of s) is the proof
    of link possession: the store checks it constant-time BEFORE the
    link is consumed, inside one transaction, so a bare dropzone_id from
    logs can't burn the zone and racing submissions get one winner.
    """
    def _fail(error, code, status=400):
        return {'error': error, 'code': code}, status

    sv = (request.form.get('sv') or '').strip().lower()
    wk = (request.form.get('wk') or '').strip().lower()
    receipt_hash = (request.form.get('receipt_hash') or '').strip().lower()
    sub_type = request.form.get('type', 'file')

    if (
        sub_type not in ('file', 'text')
        or not _is_valid_key_material(sv)
        or not _is_valid_wrapped_key(wk)
        or not _is_valid_key_material(receipt_hash)
    ):
        return _fail('Invalid submission', 'invalid_submission')

    submission_id = str(uuid.uuid4())
    blob_source = None
    if sub_type == 'text':
        note_text = request.form.get('note_text')
        if not note_text:
            return _fail('Invalid submission', 'invalid_submission')
        try:
            # Strictly, as /upload decodes a note (#549, #577).
            blob_source = base64.b64decode(note_text, validate=True)
        except ValueError:  # binascii.Error, or a letter that isn't ASCII
            return _fail('Invalid submission', 'invalid_submission')
        head = blob_source[:len(_BKD1_MAGIC)]
    else:
        file = request.files.get('file')
        if file is None:
            return _fail('No file part', 'invalid_submission')
        try:
            head = file.stream.read(len(_BKD1_MAGIC))
            file.stream.seek(0)
        except Exception:
            return _fail('Invalid submission', 'invalid_submission')
        blob_source = file

    if head != _BKD1_MAGIC:
        return _fail('Invalid submission', 'invalid_submission')

    # Advisory sv check before touching storage: the atomic consume
    # below stays authoritative, but a bare dropzone_id shouldn't be
    # able to make the server write and delete blobs for free. sv runs
    # before the consumed check, like in the store — otherwise polling
    # a bare id would reveal when the real submission landed.
    zone = file_repo.get_dropzone(dropzone_id)
    if not zone:
        refusal = SUBMIT_REFUSALS['missing']
        return _fail(refusal.error, refusal.code, refusal.status)
    if (zone.get('sv') is None
            or not secrets.compare_digest(zone['sv'], sv)):
        refusal = SUBMIT_REFUSALS['bad_sv']
        return _fail(refusal.error, refusal.code, refusal.status)
    if zone.get('link_consumed_at') is not None:
        refusal = SUBMIT_REFUSALS['consumed']
        return _fail(refusal.error, refusal.code, refusal.status)

    # The blob lands before the row that names it; a refused consume
    # deletes it again — sv is what actually gates the zone.
    try:
        file_path = storage.save(submission_id, blob_source)
    except Exception:
        return _fail('Submission failed', 'submit_failed', 500)

    result = file_repo.consume_for_submission(dropzone_id, sv, {
        'id': submission_id,
        'dropzone_id': dropzone_id,
        'path': file_path,
        'type': sub_type,
        'wk': wk,
        'receipt_hash': receipt_hash,
        'submitted_by_ip': get_client_ip(),
        'created_at': now_iso(),
    })
    status = result['status']

    if status != 'ok':
        try:
            storage.delete(file_path)
        except Exception:
            pass
        refusal = SUBMIT_REFUSALS[status]
        return _fail(refusal.error, refusal.code, refusal.status)

    zone = file_repo.get_dropzone(dropzone_id)
    try:
        send_submission_notification_email(zone)
    except Exception as exc:
        current_app.logger.warning(
            'Failed to send submission notification for %s: %s',
            dropzone_id, exc)
    return {'status': 'submitted'}


def _has_lone_surrogate(value: str) -> bool:
    """Whether ``value`` holds a surrogate that is no letter, as JSON's
    ``\\ud800`` can spell: UTF-8 can't carry it, nor the database store it."""
    try:
        value.encode('utf-8')
    except UnicodeEncodeError:
        return True
    return False


@app.route('/api/dropzones', methods=['POST'])
@limiter.limit(
    lambda: current_app.config['UPLOAD_RATE_LIMIT'],
    methods=['POST'],
    error_message=RATE_LIMIT_EXCEEDED_MESSAGE,
)
@api_auth_required
def create_dropzone():
    """
    Register a dropzone (docs/adr/0001). The browser/CLI derived all
    secrets client-side: salt, wS (s wrapped under the password key),
    V (password verifier), SV (submit verifier). The server stores them
    and returns the id — the request link '/dropzone/<id>#s=<s>' is
    assembled client-side; s never arrives here.
    """
    if not _session_csrf_required():
        return {'error': 'CSRF validation failed', 'code': 'csrf_failed'}, 403

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return {'error': 'Invalid request', 'code': 'invalid_dropzone'}, 400

    def _hex_field(name):
        value = data.get(name)
        return value.strip().lower() if isinstance(value, str) else None

    salt = _hex_field('salt')
    ws = _hex_field('ws')
    v = _hex_field('v')
    sv = _hex_field('sv')
    if not (
        _is_valid_salt_hex(salt)
        and _is_valid_wrapped_key(ws)
        and _is_valid_key_material(v)
        and _is_valid_key_material(sv)
    ):
        return {'error': 'Invalid dropzone', 'code': 'invalid_dropzone'}, 400

    expiry_raw = data.get('expiry')
    expiry_iso = None
    if expiry_raw:
        expiry_iso, refusal = _read_expiry(expiry_raw)
        if refusal:
            return {'error': refusal, 'code': 'invalid_expiry'}, 400

    notification_email = None
    if data.get('notify_on_submission') is True:
        try:
            notification_email = _notification_email_for(
                g.username, str(data.get('notification_email') or '').strip())
        except NotificationPreferenceError as exc:
            return {'error': exc.error, 'code': exc.code}, 400

    language = (
        current_app.config['DEFAULT_LANGUAGE']
        if bearer_token() is not None
        else i18n.current_language()
    )
    memo_raw = data.get('memo')
    memo = None
    if memo_raw is not None:
        if _has_lone_surrogate(str(memo_raw)):  # #549
            return {'error': 'Invalid dropzone', 'code': 'invalid_dropzone'}, 400
        memo = _normalize_memo(str(memo_raw))
        if memo and len(memo) > MEMO_MAX_LENGTH:
            return {'error': 'Memo too long', 'code': 'invalid_memo'}, 400

    dropzone_id = file_repo.create_dropzone({
        'salt': salt,
        'ws': ws,
        'v': v,
        'sv': sv,
        'expiry_at': expiry_iso,
        'created_by': g.username,
        'notify_on_submission': bool(data.get('notify_on_submission')),
        'notification_email': notification_email,
        'language': language,
        'memo': memo,
    })
    return {'dropzone_id': dropzone_id}


@app.route('/api/dropzones', methods=['GET'])
@api_auth_required
def list_dropzones_route():
    """The requester's zones for the index section and the CLI."""
    zones = file_repo.list_dropzones(g.username)
    out = []
    for zone in zones:
        _expire_dropzone(zone)
        sub = file_repo.get_dropzone_submission(zone['id'])
        out.append({
            'id': zone['id'],
            'status': zone.get('status', 'active'),
            'created_at': zone.get('created_at'),
            'expiry_at': zone.get('expiry_at'),
            'link_consumed_at': zone.get('link_consumed_at'),
            'released_at': zone.get('released_at'),
            'collected_at': zone.get('collected_at'),
            'attempts_remaining': max(
                0, current_app.config['DROPZONE_MAX_ATTEMPTS']
                - (zone.get('attempts') or 0)),
            'memo': zone.get('memo'),
            'submission': (
                {
                    'type': sub.get('type'),
                    'created_at': sub.get('created_at'),
                    'submitted_by_ip': sub.get('submitted_by_ip'),
                    'decryption_success': sub.get('decryption_success'),
                }
                if sub else None
            ),
        })
    return {'dropzones': out}


@app.route('/api/dropzones/<dropzone_id>', methods=['GET'])
@api_auth_required
def get_dropzone_route(dropzone_id):
    """What a client needs before attempting collection: the zone's salt
    (V derives from it) and submission metadata — same role as the salt
    the view page renders into its config."""
    zone = file_repo.get_dropzone(dropzone_id)
    if not zone or zone.get('created_by') != g.username:
        return _NOT_FOUND, 404
    _expire_dropzone(zone)
    sub = file_repo.get_dropzone_submission(dropzone_id)
    return {
        'id': zone['id'],
        'status': zone.get('status', 'active'),
        'salt': zone.get('salt'),
        'link_consumed_at': zone.get('link_consumed_at'),
        'released_at': zone.get('released_at'),
        'collected_at': zone.get('collected_at'),
        'attempts_remaining': max(
            0, current_app.config['DROPZONE_MAX_ATTEMPTS']
            - (zone.get('attempts') or 0)),
        'memo': zone.get('memo'),
        'submission': (
            {'type': sub.get('type'), 'wk': sub.get('wk'),
             'created_at': sub.get('created_at'),
             'submitted_by_ip': sub.get('submitted_by_ip')}
            if sub else None
        ),
    }


@app.route('/dropzones/<dropzone_id>/collect', methods=['GET'])
@login_required
def collect_dropzone(dropzone_id):
    """The requester's collect page — the dropzone mirror of /view: an
    interactive page where the password is proven, then the browser
    releases wS, fetches the submission ciphertext and decrypts it.

    A stranger's zone and a missing one get the same page, so it reveals
    nothing about whose a zone is. The requester's own zone that was
    already collected (once collected_at is set there is nothing to
    collect) or expired with nothing submitted is named for what it is,
    as their list of dropzones does. A zone still awaiting a submission
    renders — its release answers no_submission and the page says so."""
    zone = file_repo.get_dropzone(dropzone_id)
    current_user = get_current_user()
    if not zone or zone.get('created_by') != current_user['username']:
        return _error_page(404, _('Dead link'), _("There's no such dropzone"),
                           _('Check your list of dropzones.'))
    if zone.get('collected_at') is not None:
        return _error_page(410, _('Dropzone'), _('This submission was already collected.'),
                           _('Each submission can be collected once.'))
    if _expire_dropzone(zone):
        return _error_page(410, _('Dropzone'), _('This dropzone has expired.'),
                           _('Nothing was submitted before it expired.'))
    max_attempts = current_app.config['DROPZONE_MAX_ATTEMPTS']
    attempts_remaining = max(0, max_attempts - (zone.get('attempts') or 0))
    return render_template(
        'collect.html',
        dropzone_id=dropzone_id,
        salt=zone.get('salt'),
        max_attempts=attempts_remaining,
        locked=attempts_remaining == 0,
    )


@app.route('/dropzones/<dropzone_id>/release', methods=['POST'])
@limiter.limit(
    lambda: current_app.config['DROPZONE_RELEASE_RATE_LIMIT'],
    key_func=lambda: _dropzone_rate_limit_key('dzrelease'),
    methods=['POST'],
    error_message=RATE_LIMIT_EXCEEDED_MESSAGE,
)
@api_auth_required
def release_dropzone(dropzone_id):
    """
    Password-first collection (docs/adr/0001): the requester proves V;
    the store hands wS out exactly once inside one transaction — the
    dropzone mirror of /release, minus the download ticket (the winner
    here is an authenticated session, not an anonymous link holder).
    """
    if not _session_csrf_required():
        return {'error': 'CSRF validation failed', 'code': 'csrf_failed'}, 403

    v_hex = _release_proof()
    if v_hex is None:
        return _INVALID_REQUEST, 400

    zone = file_repo.get_dropzone(dropzone_id)
    if not zone or zone.get('created_by') != g.username:
        return _NOT_FOUND, 404

    result = file_repo.attempt_dropzone_release(
        dropzone_id,
        v_hex,
        current_app.config['DROPZONE_MAX_ATTEMPTS'],
        current_app.config['DROPZONE_BURN_ON_LOCKOUT'],
    )
    status = result['status']

    if status == 'ok':
        current_app.logger.info(
            'Dropzone %s released (ip=%s)', dropzone_id, get_client_ip())
        return {'ws': result['ws']}
    if status == 'denied':
        return {
            'error': 'Incorrect password',
            'code': 'incorrect_password',
            'attempts_remaining': result['attempts_remaining'],
        }, 403
    if status == 'locked':
        return _LOCKED, 429
    if status == 'released':
        return _RELEASED, 410
    if status == 'no_submission':
        return {'error': 'No submission yet', 'code': 'no_submission'}, 409
    if status == 'expired':
        if result.get('path'):
            try:
                storage.delete(result['path'])
            except Exception:
                pass
        return {'error': 'Dropzone has expired', 'code': 'expired'}, 410
    return _NOT_FOUND, 404


@app.route('/dropzones/<dropzone_id>/submission', methods=['GET'])
@api_auth_required
def collect_dropzone_submission(dropzone_id):
    """
    Serve the submission ciphertext once, to the owning requester who
    won the release. The blob's claim is consumed before the body
    streams — like /download, a broken-off transfer cannot resume. The
    session scopes ownership; the X-Collect-Ticket header carries the
    ticket derived from wS at the winning release, so the URL alone
    can't burn the one-shot claim.
    """
    zone = file_repo.get_dropzone(dropzone_id)
    if not zone or zone.get('created_by') != g.username:
        return _NOT_FOUND, 404

    result = file_repo.collect_dropzone_submission(
        dropzone_id, get_client_ip(),
        request.headers.get('X-Collect-Ticket'),
        current_app.config['DROPZONE_COLLECT_TTL_SECONDS'])
    status = result['status']

    if status == 'not_released':
        return _FORBIDDEN, 403
    if status == 'claimed':
        return {'error': 'Invalid collect ticket', 'code': 'claimed'}, 410
    if status == 'expired' and result.get('path'):
        try:
            storage.delete(result['path'])
        except Exception:
            pass
    if status in ('missing', 'no_submission'):
        return _NOT_FOUND, 404
    if status == 'already_collected':
        return {'error': 'Submission already collected', 'code': 'collected'}, 410
    if status == 'expired':
        return {'error': 'Dropzone has expired', 'code': 'expired'}, 410

    def generate():
        try:
            for chunk in storage.retrieve(result['path']):
                yield chunk
        except Exception:
            current_app.logger.error(
                'Storage retrieve failed for claimed submission %s',
                dropzone_id)
            raise
        finally:
            try:
                storage.delete(result['path'])
            except Exception:
                pass

    headers = {'Content-Disposition': 'attachment; filename="download"'}
    try:
        headers['Content-Length'] = str(storage.size(result['path']))
    except StorageError:
        current_app.logger.warning(
            'Could not stat claimed submission %s — progress disabled',
            dropzone_id)

    return current_app.response_class(
        generate(), headers=headers, mimetype='application/octet-stream')


@app.route('/dropzones/<dropzone_id>/report', methods=['POST'])
@limiter.limit(
    lambda: current_app.config['REPORT_DECRYPTION_RATE_LIMIT'],
    key_func=lambda: _dropzone_rate_limit_key('dzreport'),
    methods=['POST'],
    error_message=RATE_LIMIT_EXCEEDED_MESSAGE,
)
def report_dropzone_decryption(dropzone_id):
    """
    Proof-of-decryption for a submission — the dropzone mirror of
    /report_decryption: the receipt lived inside the ciphertext, so a
    valid report can't be forged from the zone id alone. A failure isn't
    recorded: the requester, who would read it, is the one it happened
    to (#578).
    """
    report = _decryption_report()
    if report is None or not report.success:
        return _INVALID_REQUEST, 400

    sub = file_repo.get_dropzone_submission(dropzone_id)
    if not sub:
        return _NOT_FOUND, 404

    if not _proof_matches(report.proof_hex, sub.get('receipt_hash')):
        return _INVALID_RECEIPT, 403

    file_repo.record_dropzone_decryption(dropzone_id)
    return {'status': 'recorded'}


@app.route('/dropzones/<dropzone_id>/delete', methods=['POST'])
@api_auth_required
def delete_dropzone(dropzone_id):
    """Delete a dropzone, its submission row and the blob."""
    if not _session_csrf_required():
        return {'error': 'CSRF validation failed', 'code': 'csrf_failed'}, 403

    zone = file_repo.get_dropzone(dropzone_id)
    if not zone or zone.get('created_by') != g.username:
        return _NOT_FOUND, 404

    result = file_repo.delete_dropzone(dropzone_id)
    if result and result.get('path'):
        try:
            storage.delete(result['path'])
        except Exception:
            pass
    return {'status': 'deleted'}


# Print configuration info on startup
config_info = config_class.get_display_info()
print("\n[Configuration]")
for key, value in config_info.items():
    print(f"  {key}: {value}")

if __name__ == '__main__':
    app.run()