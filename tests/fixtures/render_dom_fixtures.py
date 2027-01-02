"""
Render the DOM-test fixtures from the real Jinja templates.

Each fixture is the full HTML a browser receives from a real route,
requested through Flask's ``test_client`` against seeded, deterministic
state (docs/frontend-test-strategy.md §4). Output goes to
``tests/js/fixtures/html/<template>--<state>.html`` and is committed; CI
reruns this script and fails if the output changes (the drift check).

Determinism comes from the source: fixed users, file IDs, timestamps
and session CSRF token, and expiry dates far in the past or future so
the current time never changes a branch. Times are stored as the app
stores them, UTC with microseconds (timestamps.to_utc_iso). Only the SRI/asset hashes are
rewritten afterwards, and ``<script src>`` tags and the import map are
stripped (tests import the page modules themselves, and the map would
churn whenever a JS file changes; JSON config blocks are kept).

Usage: python tests/fixtures/render_dom_fixtures.py   (or: pnpm fixtures)
"""
import re
import sys
import tempfile

from fixture_env import CSRF_TOKEN, PASSWORDS, ROOT

OUT_DIR = ROOT / 'tests' / 'js' / 'fixtures' / 'html'

from app import app as flask_app, get_backend, limiter  # noqa: E402

CREATED_AT = '2025-01-01T11:00:00.000000+00:00'
FUTURE = '2099-01-01T00:00:00.000000+00:00'
PAST = '2000-01-01T00:00:00.000000+00:00'
RECEIPT_HASH = 'ab' * 32


def _file(file_id, name, **fields):
    record = {
        'id': file_id,
        # The stored name is a neutral label (#246): a file's list title
        # is its memo, or its sent time when the sender left none — so
        # most listed rows below carry their old name as private_note.
        'original_name': name,
        'path': f'uploads/{file_id}',
        'uploaded_by': 'testuser',
        'created_at': CREATED_AT,
        'downloaded_at': None,
        'expiry_at': None,
        'status': 'active',
        'type': 'file',
        'receipt_hash': RECEIPT_HASH,
    }
    record.update(fields)
    return record


# testuser's one dropzone, awaiting its submission, so the index page renders
# a zone row with its Delete (#320). The secrets are placeholders: no
# scenario collects it.
LISTED_DROPZONE = {
    'id': '00000000-0000-4000-8000-0000000000d1',
    'salt': '11' * 16,
    'ws': '22' * 48,
    'v': '33' * 32,
    'sv': '44' * 32,
    'attempts': 0,
    'expiry_at': None,
    'created_by': 'testuser',
    'created_at': '2025-01-05T11:00:00.000000+00:00',
    'status': 'active',
    'memo': 'Tax documents',
}

# The zone behind the respond and collect fixtures, and one its requester's wrong
# passwords locked (DROPZONE_MAX_ATTEMPTS is 3). The JS page drivers substitute
# the id and salt of the zone they put on the protocol fake.
OPEN_DROPZONE = {**LISTED_DROPZONE, 'id': '00000000-0000-4000-8000-0000000000d2', 'memo': None}
LOCKED_DROPZONE = {**OPEN_DROPZONE, 'id': '00000000-0000-4000-8000-0000000000d3', 'attempts': 3}


# One row per status the index list renders, each uploaded on its own day
# (newest first here, as the list sorts them), plus a file shared with
# testuser by another account.
LISTED_FILES = [
    _file('00000000-0000-4000-8000-000000000006', 'Secret Note', type='text',
          created_at='2025-01-06T20:35:00.000000+00:00'),
    _file('00000000-0000-4000-8000-000000000001', 'File',
          private_note='report.pdf',
          created_at='2025-01-05T11:00:00.000000+00:00', expiry_at=FUTURE),
    _file('00000000-0000-4000-8000-000000000002', 'Secret Note', type='text',
          created_at='2025-01-04T11:00:00.000000+00:00', private_note='For the auditor'),
    _file('00000000-0000-4000-8000-000000000003', 'File',
          private_note='photo.png',
          created_at='2025-01-03T11:00:00.000000+00:00', downloaded_at='2025-01-06T08:30:00.000000+00:00',
          downloaded_by_ip='203.0.113.7', decryption_success=True),
    _file('00000000-0000-4000-8000-000000000004', 'File',
          private_note='old.txt',
          created_at='2025-01-02T11:00:00.000000+00:00', expiry_at=PAST, status='expired'),
    # Key-release lockout: the browser fetches the blob before it asks for
    # the key, so a locked-out drop was downloaded but never decrypted. No
    # memo: this row titles itself "File · HH:MM" (#246).
    _file('00000000-0000-4000-8000-000000000007', 'File',
          downloaded_at='2025-01-05T07:00:00.000000+00:00', downloaded_by_ip='203.0.113.9',
          decryption_success=False),
    _file('00000000-0000-4000-8000-000000000005', 'File',
          uploaded_by='adminuser', shared_with=['testuser']),
]
# Two existing tokens so the /users token table renders a row that was used
# and one that never was, and one with a label and one without (#368).
API_TOKENS = [{
    'token_hash': 'cd' * 32,
    'username': 'testuser',
    'created_at': CREATED_AT,
    'last_used_at': None,
    'expires_at': FUTURE,
}, {
    'token_hash': 'ce' * 32,
    'username': 'testuser',
    'label': 'backup job',
    'created_at': '2025-01-03T11:00:00.000000+00:00',
    'last_used_at': '2025-01-06T08:30:00.000000+00:00',
    'expires_at': FUTURE,
}]
SHARE_FILE = _file('00000000-0000-4000-8000-0000000000f1', 'File')
SHARE_TEXT = _file('00000000-0000-4000-8000-0000000000f2', 'Secret Note', type='text')
# The bound share behind each view fixture — the salt it carries lands in
# view-config-json; the JS page drivers substitute the real share's salt.
SHARE_V = 'cc' * 32
SHARE_SALT = 'aa' * 16

SCRIPT_SRC_TAG = re.compile(r'[ \t]*<script\b[^>]*\bsrc=[^>]*>\s*</script>[ \t]*\n?')
IMPORT_MAP_TAG = re.compile(r'[ \t]*<script type="importmap">.*?</script>[ \t]*\n?', re.DOTALL)
SRI_HASH = re.compile(r'sha384-[A-Za-z0-9+/=%]+')


def _reset(files, tokens=()):
    limiter.reset()
    with flask_app.app_context():
        backend = get_backend()
        backend.files.truncate()
        backend.tokens.truncate()
        for record in files:
            backend.files.insert(dict(record))
        for doc_id, token in enumerate(tokens, start=1):
            backend.tokens.insert(dict(token), doc_id=doc_id)


def _client(username=None, language=None):
    """A test client, signed in as `username` if given. `language` is the
    browser's Accept-Language at sign-in, so the login flash is in it."""
    client = flask_app.test_client()
    with client.session_transaction() as session:
        session['csrf_token'] = CSRF_TOKEN
    if username:
        response = client.post('/login', data={
            'username': username, 'password': PASSWORDS[username],
            'csrf_token': CSRF_TOKEN},
            headers={'Accept-Language': language} if language else {})
        assert response.status_code == 302, f'login failed for {username}'
    with client.session_transaction() as session:
        session['csrf_token'] = CSRF_TOKEN
    return client


def _requester_client():
    """testuser, past the page that shows the login flash: the collect page
    is reached from the drop list, not straight from the login form."""
    client = _client('testuser')
    client.get('/drops/new')
    return client


def _clean(html):
    html = SCRIPT_SRC_TAG.sub('', html)
    html = IMPORT_MAP_TAG.sub('', html)
    return SRI_HASH.sub('sha384-FIXTURE', html)


def _render(name, client, method, path, data=None, status=200, language=None):
    headers = {'Accept-Language': language} if language else {}
    response = client.open(path, method=method, data=data, headers=headers)
    assert response.status_code == status, f'{name}: {method} {path} -> {response.status_code}'
    return name, _clean(response.get_data(as_text=True))


def render_all():
    fixtures = []

    _reset([])
    fixtures.append(_render('index--empty', _client('testuser'), 'GET', '/drops/new'))
    fixtures.append(_render('index--admin', _client('adminuser'), 'GET', '/drops/new'))
    fixtures.append(_render('index--notification-email', _client('notifyuser'), 'GET', '/drops/new'))
    # Polish (#268): one fixture per translated page, chosen the way a
    # browser does, by Accept-Language.
    fixtures.append(_render('index--empty.pl', _client('testuser', language='pl'), 'GET', '/drops/new', language='pl'))

    _reset(LISTED_FILES)
    with flask_app.app_context():
        get_backend().files.create_dropzone(dict(LISTED_DROPZONE))
    fixtures.append(_render('index--files', _client('testuser'), 'GET', '/drops/new'))
    fixtures.append(_render('index--files.pl', _client('testuser', language='pl'), 'GET', '/drops/new', language='pl'))

    _reset([])
    with flask_app.app_context():
        store = get_backend().files
        store.create_dropzone(dict(OPEN_DROPZONE))
        store.create_dropzone(dict(LOCKED_DROPZONE))
    for language in (None, 'pl'):
        suffix = f'.{language}' if language else ''
        fixtures.append(_render(f'respond--open{suffix}', _client(), 'GET',
                                f"/dropzone/{OPEN_DROPZONE['id']}", language=language))
        fixtures.append(_render(f'collect--open{suffix}', _requester_client(), 'GET',
                                f"/dropzones/{OPEN_DROPZONE['id']}/collect", language=language))
    fixtures.append(_render('collect--locked', _requester_client(), 'GET',
                            f"/dropzones/{LOCKED_DROPZONE['id']}/collect"))

    fixtures.append(_render('login--default', _client(), 'GET', '/login'))
    fixtures.append(_render('login--default.pl', _client(), 'GET', '/login', language='pl'))
    fixtures.append(_render('login--refused', _client(), 'POST', '/login', data={
        'username': 'testuser', 'password': 'nope', 'csrf_token': CSRF_TOKEN}))
    fixtures.append(_render('error--gone.pl', _client(), 'GET', f"/view/{SHARE_FILE['id']}",
                            status=404, language='pl'))

    _reset([], API_TOKENS)
    fixtures.append(_render('users--admin', _client('adminuser'), 'GET', '/users'))
    fixtures.append(_render('users--admin.pl', _client('adminuser', language='pl'), 'GET', '/users', language='pl'))

    for kind, record in (('file', SHARE_FILE), ('text', SHARE_TEXT)):
        _reset([record])
        with flask_app.app_context():
            files = get_backend().files
            files.create_key_share(record['id'], 'bb' * 32, created_by='testuser')
            files.bind_key_verifier(record['id'], SHARE_V, SHARE_SALT)
        view_path = f"/view/{record['id']}"
        for language in (None, 'pl'):
            suffix = f'.{language}' if language else ''
            fixtures.append(_render(f'confirm_download--{kind}{suffix}', _client(), 'GET', view_path,
                                    language=language))
            fixtures.append(_render(f'view--{kind}{suffix}', _client(), 'POST', f'{view_path}/confirm',
                                    data={'csrf_token': CSRF_TOKEN}, language=language))
        fixtures.append(_render(f'success--{kind}', _client('testuser'), 'GET',
                                f"/success/{record['id']}"))
        fixtures.append(_render(f'success--{kind}.pl', _client('testuser', language='pl'), 'GET',
                                f"/success/{record['id']}", language='pl'))
    return fixtures


def main():
    with tempfile.TemporaryDirectory() as tmp:
        flask_app.config.update({
            'TESTING': True,
            'DATABASE_URL': f'sqlite:///{tmp}/fixtures.db',
            'UPLOAD_FOLDER': tmp,
        })
        with flask_app.app_context():
            flask_app.backend = get_backend()
        try:
            fixtures = render_all()
            if fixtures != render_all():
                sys.exit('render_dom_fixtures: output differs between two runs')
        finally:
            with flask_app.app_context():
                flask_app.backend.close()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for stale in OUT_DIR.glob('*.html'):
        stale.unlink()
    for name, html in fixtures:
        (OUT_DIR / f'{name}.html').write_text(html, encoding='utf-8')
    print(f'Wrote {len(fixtures)} fixtures to {OUT_DIR.relative_to(ROOT)}')


if __name__ == '__main__':
    main()
