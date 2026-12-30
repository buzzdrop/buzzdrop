import hashlib
import importlib.machinery
import importlib.util
import io
import os
import secrets
import sys
import tempfile
import time
import uuid
from datetime import datetime, timedelta, timezone
import dotenv
import pytest
from flask import Flask
from werkzeug.test import EnvironBuilder

# Run on a host clock that is neither UTC nor Warsaw time, so a timestamp
# written or compared in the host's zone shows up as a failure (#250).
os.environ['TZ'] = 'America/New_York'
time.tzset()

# Set required environment variables before loading app
os.environ['FLASK_SECRET_KEY'] = 'test-secret-key-for-testing-only'
# Tests run the env auth backend by default; a backend-specific test
# flips app.config['AUTH_BACKEND'].
os.environ['AUTH_BACKEND'] = 'env'
os.environ['FLASK_USER_1'] = 'testuser:password:false'
os.environ['FLASK_USER_2'] = 'adminuser:adminpass:true'
# No background expiry sweeps during tests — the sweep functions are
# exercised directly instead of racing a timer.
os.environ.setdefault('EXPIRY_SWEEP_INTERVAL_SECONDS', '0')
# Tests run in English unless one asks for another language (#268); the
# test client sends no Accept-Language.
os.environ['DEFAULT_LANGUAGE'] = 'en'
os.environ['LANGUAGES'] = 'en,pl'

# Load .env.example for all test runs, then disable app.py's load_dotenv:
# the developer's .env would bring back what is removed below (#449).
dotenv.load_dotenv(dotenv_path=os.path.join(os.path.dirname(os.path.dirname(__file__)), '.env.example'), override=False)
dotenv.load_dotenv = lambda *args, **kwargs: False
# Its first-admin lines are for a real install; the test users above are
# the only ones. A test that needs ADMIN_* sets it itself.
for _var in ('ADMIN_USERNAME', 'ADMIN_PASSWORD', 'ADMIN_EMAIL'):
    os.environ.pop(_var, None)

# Add parent directory to sys.path to allow direct import of 'app'
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

import timestamps
from timestamps import now_iso, to_utc_iso
from app import SHARE_PROTOCOL_VERSION, app as flask_app, get_backend, get_files_store, limiter # Import necessary items from your app
from auth import get_users
from db.sqlite_backend import MAX_SQLITE_INTEGER  # noqa: F401  (tests import it from here)


def pytest_addoption(parser):
    parser.addoption('--fail-on-skip', action='store_true',
                     help='fail the run when a test is skipped (CI, #530)')


@pytest.hookimpl(trylast=True)
def pytest_configure(config):
    if config.getoption('--fail-on-skip') and config.pluginmanager.get_plugin('terminalreporter') is None:
        raise pytest.UsageError('--fail-on-skip needs the terminal reporter (not -p no:terminal)')


def _refused_skips(config):
    """The skipped tests and modules, when --fail-on-skip refuses them."""
    if not config.getoption('--fail-on-skip'):
        return []
    return config.pluginmanager.get_plugin('terminalreporter').stats.get('skipped', [])


def pytest_sessionfinish(session, exitstatus):
    if exitstatus == pytest.ExitCode.OK and _refused_skips(session.config):
        session.exitstatus = pytest.ExitCode.TESTS_FAILED


def pytest_terminal_summary(terminalreporter, config):
    skips = _refused_skips(config)
    if skips:
        terminalreporter.section('skipped under --fail-on-skip', red=True)
        for report in skips:
            terminalreporter.line(f'{report.nodeid}: {report.longrepr[2]}')


@pytest.fixture(scope='session')
def app():
    """Create and configure a new app instance for each test session."""

    # Create a temporary folder for uploads, isolated for this test session
    temp_upload_folder = tempfile.mkdtemp()

    # Create a temporary file for the SQLite database
    db_fd, db_path = tempfile.mkstemp(suffix='.db')

    flask_app.config.update({
        'TESTING': True,
        'DATABASE_URL': f'sqlite:///{db_path}',
        'UPLOAD_FOLDER': temp_upload_folder,
        'WTF_CSRF_ENABLED': False, # Disable CSRF for easier testing of forms
    })

    # Environment variables for test users are already set at module level
    # Clear any other FLASK_USER_ variables that might interfere
    i = 3
    while os.getenv(f'FLASK_USER_{i}'):
        del os.environ[f'FLASK_USER_{i}']
        i += 1


    # Ensure the test upload folder exists
    os.makedirs(flask_app.config['UPLOAD_FOLDER'], exist_ok=True)

    # Initialize/re-initialize the backend for the test app context
    # This ensures that get_backend() and get_files_store() use the test database
    with flask_app.app_context():
        # Re-initialize backend with the test DATABASE_URL
        flask_app.backend = get_backend()
        files_store = get_files_store()
        files_store.truncate() # Clear the files table for a clean state

    yield flask_app

    # Teardown: clean up the temporary database and upload folder
    with flask_app.app_context():
        backend = getattr(flask_app, 'backend', None)
        if backend is not None:
            backend.close()
    os.close(db_fd)
    os.unlink(db_path)
    # WAL sidecars, if any
    for suffix in ('-wal', '-shm'):
        sidecar = db_path + suffix
        if os.path.exists(sidecar):
            os.unlink(sidecar)
    # Clean up the temporary upload folder and its contents
    for root, dirs, files in os.walk(temp_upload_folder, topdown=False):
        for name in files:
            os.remove(os.path.join(root, name))
        for name in dirs:
            os.rmdir(os.path.join(root, name))
    os.rmdir(temp_upload_folder)

    # Clean up environment variables set for the test
    del os.environ['FLASK_USER_1']
    del os.environ['FLASK_USER_2']


CSRF_TOKEN = 'test-csrf-token'


@pytest.fixture
def client(app):
    """
    A test client for the app — pre-seeded with a session CSRF token.

    Session-authed mutating routes (POST /upload, /upload/begin,
    /api/token, /delete, /view/<id>/confirm) require a matching token;
    send ``CSRF_TOKEN`` as the ``X-CSRF-Token`` header, a ``csrf_token``
    form field, or a JSON field. Tests proving a 403 must clear the
    token via ``client.session_transaction()`` first.
    """
    client = app.test_client()
    with client.session_transaction() as session:
        session['csrf_token'] = CSRF_TOKEN
    return client


@pytest.fixture
def csrf_headers(client):
    """XHR headers carrying the seeded session CSRF token."""
    return {
        'X-CSRF-Token': CSRF_TOKEN,
        'X-Requested-With': 'XMLHttpRequest',
    }


@pytest.fixture
def csrf_form_data(client):
    """Return form data containing a valid session-backed CSRF token."""
    def _csrf_form_data():
        with client.session_transaction() as session:
            csrf_token = session.get('csrf_token')
            if not csrf_token:
                csrf_token = 'test-csrf-token'
                session['csrf_token'] = csrf_token
        return {'csrf_token': csrf_token}

    return _csrf_form_data


@pytest.fixture(autouse=True)
def reset_rate_limiter():
    """Reset in-memory rate limit state between tests."""
    limiter.reset()
    yield
    limiter.reset()

@pytest.fixture(autouse=True)
def reset_user_cache():
    """Reset cached environment-backed users between tests."""
    get_users.cache_clear()
    yield
    get_users.cache_clear()

# The smallest step between two stored times: a limit is tested with one
# instant a TICK before it and one at it (tests/CLAUDE.md §Boundaries).
TICK = timedelta(microseconds=1)


# The first and last moments a time can name in UTC, each with the closest one
# outside it: written in a zone where it still fits, so it leaves the range
# only once converted (#526).
FIRST_MOMENT = datetime.min.replace(tzinfo=timezone.utc)
LAST_MOMENT = datetime.max.replace(tzinfo=timezone.utc)
MOMENTS_IN_RANGE = [
    FIRST_MOMENT.astimezone(timezone(timedelta(hours=1))).isoformat(),
    LAST_MOMENT.astimezone(timezone(timedelta(hours=-1))).isoformat(),
]
MOMENTS_OUT_OF_RANGE = [
    (datetime.min + timedelta(hours=1) - TICK).replace(
        tzinfo=timezone(timedelta(hours=1))).isoformat(),
    (datetime.max - timedelta(hours=1) + TICK).replace(
        tzinfo=timezone(timedelta(hours=-1))).isoformat(),
]


class StoppedClock:
    """The app's clock, standing still until a test moves it."""

    def __init__(self):
        self.now = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)

    def iso(self, offset=timedelta(0)):
        """The stored form of the moment ``offset`` from now."""
        return to_utc_iso(self.now + offset)

    def advance(self, step):
        self.now += step


@pytest.fixture
def clock(monkeypatch):
    """
    Stop ``timestamps.utcnow()``, which every stored time and every expiry
    check reads, so that a test can stand exactly at a limit. Sessions,
    cookies and rate limits keep the real time.
    """
    stopped = StoppedClock()

    class StoppedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return stopped.now.astimezone(tz)

    monkeypatch.setattr(timestamps, 'datetime', StoppedDatetime)
    return stopped


@pytest.fixture(scope='function')
def db_instance(app):
    """Provides a direct reference to the test backend, ensuring tables are clean per test function."""
    with app.app_context():
        backend = get_backend()
        backend.files.truncate()
        backend.tokens.truncate()
    return backend

@pytest.fixture(scope='function')
def files_store(db_instance):
    """Provides a direct reference to the files store of the test backend."""
    return db_instance.files

@pytest.fixture(scope='function')
def tokens_store(db_instance):
    """Provides a direct reference to the api_tokens store of the test backend."""
    return db_instance.tokens


def receipt_pair():
    """Return (receipt_hex, receipt_hash_hex) for a fresh fake receipt."""
    receipt = secrets.token_bytes(32)
    return receipt.hex(), hashlib.sha256(receipt).hexdigest()


@pytest.fixture
def key_release_settings(app):
    """Mutate key-release config and restore it afterwards."""
    keys = (
        'KEY_RELEASE_RATE_LIMIT',
        'KEY_RELEASE_MAX_ATTEMPTS',
        'KEY_RELEASE_BURN_ON_LOCKOUT',
        'KEY_RELEASE_DOWNLOAD_TTL_SECONDS',
    )
    original = {key: app.config.get(key) for key in keys}
    yield app.config
    app.config.update(original)


@pytest.fixture
def file_record(files_store):
    """
    Insert a files row directly, bypassing the upload routes.

    Returns a factory: _insert(file_id=None, **overrides) -> file_id.
    The defaults describe an active, unopened, non-expiring file drop
    uploaded by the test user whose blob is not in storage; ``overrides``
    replace or add columns (e.g. ``type='text'``, ``downloaded_at=...``).
    """
    def _insert(file_id=None, **overrides):
        file_id = file_id or str(uuid.uuid4())
        record = {
            'id': file_id,
            'original_name': 'secret.txt',
            'path': f'nonexistent/{file_id}',
            'created_at': now_iso(),
            'downloaded_at': None,
            'uploaded_by': 'testuser',
            'expiry_at': None,
            'status': 'active',
            'type': 'file',
        }
        record.update(overrides)
        files_store.insert(record)
        return file_id
    return _insert


@pytest.fixture
def key_share(files_store):
    """
    Create a pending key share directly in the store — the same
    state /upload/begin produces, without spending a rate-limited request.

    Returns a factory: _create(file_id=None, created_by='testuser')
    -> (file_id, h_hex). ``created_by`` defaults to the test user so
    owner binding lets the logged-in client finish the upload.
    """
    def _create(file_id=None, created_by='testuser'):
        file_id = file_id or str(uuid.uuid4())
        h_hex = secrets.token_hex(32)
        files_store.create_key_share(file_id, h_hex, created_by=created_by)
        return file_id, h_hex
    return _create


@pytest.fixture
def bound_share(files_store):
    """
    A bound, unreleased key share — the state /upload leaves, created
    directly in the store.

    Returns a factory: _create(file_id, h=None, v='cc'*32, salt='aa'*16)
    -> file_id. The salt is the envelope salt the view page needs.
    """
    def _create(file_id, h_hex=None, v_hex='cc' * 32, salt_hex='aa' * 16):
        files_store.create_key_share(
            file_id, h_hex or secrets.token_hex(32), created_by='testuser')
        files_store.bind_key_verifier(file_id, v_hex, salt_hex)
        return file_id
    return _create


def import_buzz():
    """Import cli/buzz as a module (file has no .py extension)."""
    buzz_path = os.path.abspath(
        os.path.join(os.path.dirname(__file__), '..', 'cli', 'buzz'))
    loader = importlib.machinery.SourceFileLoader('buzz', buzz_path)
    spec = importlib.util.spec_from_loader('buzz', loader)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def download_ticket(h_hex):
    """The ticket /download requires, derived as the client derives it —
    RFC 5869 HKDF-SHA256(ikm=H, salt=zero, info='buzzdrop-download-ticket')."""
    import hashlib
    import hmac
    prk = hmac.new(b'\x00' * 32, bytes.fromhex(h_hex), hashlib.sha256).digest()
    return hmac.new(prk, b'buzzdrop-download-ticket' + b'\x01',
                    hashlib.sha256).hexdigest()


@pytest.fixture
def claim_ticket(client):
    """
    Win /release for a bound share and return its download ticket —
    the bearer credential /download requires, derived from the released H.
    """
    from flask import url_for

    def _claim(file_id, verifier='cc' * 32):
        response = client.post(
            url_for('release_key', file_id=file_id), json={'v': verifier})
        assert response.status_code == 200, response.get_json()
        return download_ticket(response.get_json()['h'])
    return _claim


def ticket_headers(ticket):
    """The headers a page sends on the ticketed ciphertext fetch."""
    return {'X-Requested-With': 'XMLHttpRequest', 'X-Download-Ticket': ticket}


# The length of a note's base64 field one step past the limit Flask puts on a
# form field by default; the App's only limit is MAX_CONTENT_LENGTH (#527).
OVER_FLASKS_FIELD_LIMIT = Flask.default_config['MAX_FORM_MEMORY_SIZE'] + 4


def multipart_request(data):
    """
    A multipart form as ``client.post`` arguments, encoded once: its size is
    ``len(request['data'])``, what MAX_CONTENT_LENGTH is compared with. The
    content type is named because without a file part the default is a
    URL-encoded form.
    """
    builder = EnvironBuilder(method='POST', data=data, content_type='multipart/form-data')
    try:
        environ = builder.get_environ()
        return {'data': environ['wsgi.input'].read(),
                'content_type': environ['CONTENT_TYPE']}
    finally:
        builder.close()


def envelope(data=b'\x33' * 32):
    """A BKV3 envelope as the clients write one: magic, salt, IV, then the
    ciphertext of the shortest plaintext and the GCM tag, then ``data``.
    So it is ``data`` longer than ``MIN_BLOB_LENGTH``, the shortest blob
    /upload stores (#577, #590). The server reads only the magic and the
    salt and never decrypts, so the rest is example bytes."""
    from app import _ENVELOPE_MAGIC, _ENVELOPE_PREFIX_LENGTH, MIN_BLOB_LENGTH
    salt = b'\x11' * (_ENVELOPE_PREFIX_LENGTH - len(_ENVELOPE_MAGIC))
    sealed = b'\x22' * (MIN_BLOB_LENGTH - _ENVELOPE_PREFIX_LENGTH)
    return _ENVELOPE_MAGIC + salt + sealed + data


ENVELOPE = envelope()


# The server never checks dropzone crypto: a zone's salt/ws/v/sv are fixed
# hex dummies in the shapes the routes validate (32-hex salt, 64-hex
# material, 120-hex wrapped key — iv(12)‖AES-GCM(32B) = 60 bytes).
DROPZONE_SALT = 'aa' * 16
DROPZONE_WS = 'bb' * 60
DROPZONE_V = 'cc' * 32
DROPZONE_SV = 'dd' * 32


def dropzone_payload(**overrides):
    """A POST /api/dropzones body, with ``overrides`` on top."""
    return {'salt': DROPZONE_SALT, 'ws': DROPZONE_WS, 'v': DROPZONE_V,
            'sv': DROPZONE_SV, **overrides}


@pytest.fixture
def key_release_upload(client, key_share):
    """
    POST a complete two-phase key-release upload and return
    (file_id, h_hex, receipt_hex, response).

    ``data`` is merged into the multipart form; pass note fields for text
    notes. ``verifier`` defaults to a fixed valid hex string — the real
    V is only meaningful to crypto tests, not to route tests.
    """
    def _upload(data=None, filename='test.txt', content=ENVELOPE,
                headers=None, verifier='cc' * 32, xhr=True):
        file_id, h_hex = key_share()
        receipt_hex, receipt_hash = receipt_pair()
        form = dict(data or {})
        if 'file' not in form and 'note_text' not in form:
            form['file'] = (io.BytesIO(content), filename)
        form['file_id'] = file_id
        form['key_verifier'] = verifier
        form['receipt_hash'] = receipt_hash
        form.setdefault('protocol', SHARE_PROTOCOL_VERSION)
        form.setdefault('csrf_token', CSRF_TOKEN)
        if headers is None:
            headers = {'X-Requested-With': 'XMLHttpRequest'} if xhr else {}
        response = client.post(
            '/upload',
            data=form,
            content_type='multipart/form-data',
            headers=headers,
        )
        return file_id, h_hex, receipt_hex, response
    return _upload
