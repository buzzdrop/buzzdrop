"""
Keeps docs/how-it-works.md, the technical account of the share flow, in step
with the code that defines it (#245). The reader-level explainer is on the
Website (WEBSITE_URL), which is built from this doc (#360).

The doc carries a fingerprint: a hash of the recorded protocol contract, the
browser crypto (drops and dropzone submissions), the CLI's crypto, upload and
passphrase code, the web app's passphrase length, the database schema, the
key-release and dropzone defaults, and the server code that releases, serves,
expires and deletes a drop or a dropzone submission. When any of
them changes, this test fails until someone
has re-read the doc against the change and pasted the new fingerprint, the
same way CI fails on stale fixtures.
"""
import ast
import hashlib
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / 'docs' / 'how-it-works.md'

FINGERPRINT = re.compile(r'<!-- how-it-works-fingerprint: sha256:([0-9a-f]{64}) -->')

# Whole files: any change to them can change what the flow does.
WHOLE_FILES = (
    'tests/js/fixtures/protocol-contract.json',
    'static/js/lib/crypto.js',
    'static/js/lib/dropzone-crypto.js',
)

# Functions whose behaviour a claim rests on.
FUNCTIONS = {
    # The CLI's crypto and its two upload requests; the rest of cli/buzz
    # (wordlist, progress bar, token setup) doesn't change the flow.
    'cli/buzz': (
        '_derive_master', '_hkdf', 'derive_key_release_keys', '_derive_file_key',
        '_payload_name_bytes', 'encrypt_file', 'server_limits', 'upload_begin',
        '_file_extension', '_sealed_file_name', 'upload', 'generate_passphrase',
        # Dropzone (docs/adr/0001): the secret/V/SV ladder and the BKD1
        # unwrap the doc's dropzone steps describe.
        'create_dropzone_secrets', '_unwrap_dropzone_key',
        'decrypt_dropzone_submission',
    ),
    # The routes behind each step: the pending sweep at begin, what upload
    # stores, the IP logged on release, the blob deleted after streaming,
    # the decryption report, manual delete and expiry.
    'app.py': (
        'api_limits', 'upload_begin', 'upload_file', 'release_key', 'download_file',
        'report_decryption', 'delete_file', 'check_and_handle_expiry',
        'sweep_expired_files',
        # The dropzone flow (docs/adr/0001): respond page, submit, the
        # owner API, release, collect, report, delete and expiry.
        'respond_dropzone', 'submit_dropzone', 'create_dropzone',
        'list_dropzones_route', 'get_dropzone_route', 'collect_dropzone',
        'release_dropzone',
        'collect_dropzone_submission', 'report_dropzone_decryption',
        'delete_dropzone', '_expire_dropzone',
        'send_submission_notification_email', '_is_valid_wrapped_key',
    ),
    # The transactions those routes run: what release wipes, what the
    # ticket claim stamps, what expiry and delete destroy. The dropzone
    # mirrors: submit consume, release, collect claim, expiry and delete.
    'db/sqlite_backend.py': (
        '_download_ticket', 'bind_key_verifier', 'attempt_key_release',
        'claim_download_with_ticket', 'record_decryption_result',
        'expire_unclaimed_releases', 'purge_stale_key_shares',
        'burn_key_share', 'delete',
        'consume_for_submission', 'attempt_dropzone_release',
        'collect_dropzone_submission', 'delete_dropzone',
        'purge_expired_dropzones', 'expire_uncollected_dropzone_releases',
        'record_dropzone_decryption', '_wipe_dropzone_secrets',
    ),
}

# Lines of other files the doc quotes: the web app's passphrase length.
QUOTED_LINES = {
    'static/js/lib/passphrase.js': (r'^export const PASSPHRASE_WORDS = .*$',),
}

# What the server stores, and the defaults the doc quotes.
MODULE_ASSIGNMENTS = {
    'db/sqlite_backend.py': (
        '_FILES_DDL', '_FILE_KEYS_DDL',
        '_DROPZONES_DDL', '_DROPZONE_SUBMISSIONS_DDL',
    ),
    'config.py': (
        'KEY_RELEASE_MAX_ATTEMPTS', 'KEY_RELEASE_BURN_ON_LOCKOUT',
        'KEY_RELEASE_DOWNLOAD_TTL_SECONDS', 'KEY_SHARE_PENDING_TTL_SECONDS',
        'EXPIRY_SWEEP_INTERVAL_SECONDS',
        'DROPZONE_SUBMIT_RATE_LIMIT', 'DROPZONE_RELEASE_RATE_LIMIT',
        'DROPZONE_MAX_ATTEMPTS', 'DROPZONE_BURN_ON_LOCKOUT',
        'DROPZONE_COLLECT_TTL_SECONDS',
    ),
    # The declared share-protocol version upload_begin and upload_file
    # enforce, and the one the CLI declares (#346): a bump changes what
    # they accept.
    'app.py': ('SHARE_PROTOCOL_VERSION',),
    'cli/buzz': ('PROTOCOL_VERSION',),
}


def _source_of(path, wanted, kinds):
    """The source of each top-level or class-level node named in ``wanted``."""
    source = (ROOT / path).read_text(encoding='utf-8')
    found = {}
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, kinds):
            continue
        if isinstance(node, ast.Assign):
            names = [t.id for t in node.targets if isinstance(t, ast.Name)]
        else:
            names = [node.name]
        for name in names:
            if name in wanted:
                assert name not in found, f'{path}: {name} is defined twice; fingerprint which one?'
                found[name] = ast.get_source_segment(source, node)
    missing = set(wanted) - set(found)
    assert not missing, f'{path}: no {sorted(missing)} to fingerprint; update {Path(__file__).name}'
    return [f'{path}:{name}\n{found[name]}' for name in wanted]


def compute_fingerprint():
    parts = [f'{path}\n{(ROOT / path).read_text(encoding="utf-8")}' for path in WHOLE_FILES]
    for path, names in FUNCTIONS.items():
        parts += _source_of(path, names, (ast.FunctionDef,))
    for path, names in MODULE_ASSIGNMENTS.items():
        parts += _source_of(path, names, (ast.Assign,))
    for path, patterns in QUOTED_LINES.items():
        text = (ROOT / path).read_text(encoding='utf-8')
        for pattern in patterns:
            match = re.search(pattern, text, re.M)
            assert match, f'{path}: nothing matches {pattern!r}; update {Path(__file__).name}'
            parts.append(f'{path}\n{match.group(0)}')
    return hashlib.sha256('\n\0\n'.join(parts).encode('utf-8')).hexdigest()


def test_explainer_is_in_step_with_the_flow():
    match = FINGERPRINT.search(DOC.read_text(encoding='utf-8'))
    assert match, f'{DOC.relative_to(ROOT)} has no how-it-works-fingerprint comment'

    current = compute_fingerprint()
    assert match.group(1) == current, (
        'The code behind the share flow changed since docs/how-it-works.md was '
        'last reviewed. Re-read docs/how-it-works.md against the change and '
        'fix whatever is no longer true; if a claim the Website\'s explainer '
        'makes has changed, open an issue in buzzdrop/website; then set the '
        f'fingerprint in the doc to sha256:{current}'
    )

