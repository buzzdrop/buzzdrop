"""Unit tests for configuration validation and session cookie hardening."""
import os
import re
import runpy
import subprocess
import sys

import pytest

import config
from config import Config, DevelopmentConfig, ProductionConfig, _looks_like_placeholder


@pytest.fixture
def s3_config(monkeypatch):
    """Config patched to STORAGE_BACKEND=s3 with real-looking credentials."""
    monkeypatch.setattr(Config, 'STORAGE_BACKEND', 's3')
    monkeypatch.setattr(Config, 'S3_BUCKET', 'real-bucket')
    monkeypatch.setattr(Config, 'S3_ACCESS_KEY', 'AKIAIOSFODNN7X71REAL')
    monkeypatch.setattr(Config, 'S3_SECRET_KEY', 'wJalrXUtnFEMI-K7MDENG-bPxRfiCY-real')


def test_session_cookie_defaults(app):
    assert app.config['SESSION_COOKIE_HTTPONLY'] is True
    assert app.config['SESSION_COOKIE_SAMESITE'] == 'Lax'
    assert app.config['PERMANENT_SESSION_LIFETIME'] == 8 * 3600


def test_session_cookie_secure_env_split():
    # Development defaults to non-Secure (plain HTTP dev); production
    # and the base config default to Secure.
    assert Config.SESSION_COOKIE_SECURE is True
    assert DevelopmentConfig.SESSION_COOKIE_SECURE is False
    assert ProductionConfig.SESSION_COOKIE_SECURE is True


def test_max_content_length_aligned_with_env_example(app):
    # .env.example ships MAX_CONTENT_LENGTH=104857600 — the code default
    # must match (100 MB).
    assert app.config['MAX_CONTENT_LENGTH'] == 100 * 1024 * 1024


def test_validate_requires_token_hash_secret_in_production(monkeypatch):
    monkeypatch.setenv('FLASK_ENV', 'production')
    monkeypatch.setattr(Config, 'SECRET_KEY', 'session-secret')
    monkeypatch.setattr(Config, 'TOKEN_HASH_SECRET', None)

    with pytest.raises(ValueError, match='TOKEN_HASH_SECRET must be set in production'):
        Config.validate()


def test_validate_rejects_token_hash_secret_equal_to_secret_key(monkeypatch):
    monkeypatch.setenv('FLASK_ENV', 'production')
    monkeypatch.setattr(Config, 'SECRET_KEY', 'shared-secret-of-at-least-32-chars')
    monkeypatch.setattr(Config, 'TOKEN_HASH_SECRET', 'shared-secret-of-at-least-32-chars')

    with pytest.raises(ValueError, match='must differ from FLASK_SECRET_KEY'):
        Config.validate()


SESSION_SECRET = 'session-secret-of-at-least-32-chars'
TOKEN_SECRET = 'token-hash-secret-of-at-least-32-chars'


def test_validate_allows_distinct_token_hash_secret_in_production(monkeypatch):
    monkeypatch.setenv('FLASK_ENV', 'production')
    monkeypatch.setattr(Config, 'SECRET_KEY', SESSION_SECRET)
    monkeypatch.setattr(Config, 'TOKEN_HASH_SECRET', TOKEN_SECRET)

    Config.validate()


@pytest.mark.parametrize('name, attr', [
    ('FLASK_SECRET_KEY', 'SECRET_KEY'),
    ('TOKEN_HASH_SECRET', 'TOKEN_HASH_SECRET'),
])
def test_validate_rejects_a_secret_shorter_than_the_minimum_in_production(monkeypatch, name, attr):
    monkeypatch.setenv('FLASK_ENV', 'production')
    monkeypatch.setattr(Config, 'SECRET_KEY', SESSION_SECRET)
    monkeypatch.setattr(Config, 'TOKEN_HASH_SECRET', TOKEN_SECRET)
    monkeypatch.setattr(Config, attr, 'x' * (config.MIN_SECRET_LENGTH - 1))

    with pytest.raises(ValueError, match=f'{name} must be at least {config.MIN_SECRET_LENGTH} characters.*openssl rand -hex 32'):
        Config.validate()


def test_validate_names_the_length_before_equal_short_secrets(monkeypatch):
    monkeypatch.setenv('FLASK_ENV', 'production')
    monkeypatch.setattr(Config, 'SECRET_KEY', 'shared-secret')
    monkeypatch.setattr(Config, 'TOKEN_HASH_SECRET', 'shared-secret')

    with pytest.raises(ValueError, match=f'FLASK_SECRET_KEY must be at least {config.MIN_SECRET_LENGTH} characters'):
        Config.validate()


def test_validate_accepts_secrets_of_exactly_the_minimum_in_production(monkeypatch):
    monkeypatch.setenv('FLASK_ENV', 'production')
    monkeypatch.setattr(Config, 'SECRET_KEY', 'a' * config.MIN_SECRET_LENGTH)
    monkeypatch.setattr(Config, 'TOKEN_HASH_SECRET', 'b' * config.MIN_SECRET_LENGTH)

    Config.validate()


def test_validate_rejects_the_env_example_secret_in_production(monkeypatch):
    monkeypatch.setenv('FLASK_ENV', 'production')
    monkeypatch.setattr(Config, 'SECRET_KEY', 'your-secret-key-here-change-this-in-production')
    monkeypatch.setattr(Config, 'TOKEN_HASH_SECRET', TOKEN_SECRET)

    with pytest.raises(ValueError, match='FLASK_SECRET_KEY looks like the .env.example placeholder'):
        Config.validate()


def test_validate_allows_short_secrets_outside_production(monkeypatch):
    monkeypatch.setenv('FLASK_ENV', 'development')
    monkeypatch.setattr(Config, 'SECRET_KEY', 'short')
    monkeypatch.setattr(Config, 'TOKEN_HASH_SECRET', 'short-too')

    Config.validate()


def test_validate_allows_token_secret_fallback_outside_production(monkeypatch):
    monkeypatch.setenv('FLASK_ENV', 'development')
    monkeypatch.setattr(Config, 'SECRET_KEY', 'session-secret')
    monkeypatch.setattr(Config, 'TOKEN_HASH_SECRET', None)

    Config.validate()


@pytest.mark.parametrize('placeholder', [
    'youraccesskey', 'your-access-key', 'changeme', 'change-me',
    '<access-key>', 'my-example-bucket', 'bucketname',
])
def test_validate_rejects_placeholder_s3_values(s3_config, monkeypatch, placeholder):
    monkeypatch.setattr(Config, 'S3_ACCESS_KEY', placeholder)

    with pytest.raises(ValueError, match='placeholder'):
        Config.validate()


def test_validate_accepts_real_s3_credentials(s3_config):
    Config.validate()


def test_validate_still_requires_all_s3_vars(s3_config, monkeypatch):
    monkeypatch.setattr(Config, 'S3_SECRET_KEY', None)

    with pytest.raises(ValueError, match='S3 configuration incomplete'):
        Config.validate()


def test_validate_rejects_samesite_none_without_secure(monkeypatch):
    monkeypatch.setattr(Config, 'SESSION_COOKIE_SAMESITE', 'None')
    monkeypatch.setattr(Config, 'SESSION_COOKIE_SECURE', False)

    with pytest.raises(ValueError, match='SESSION_COOKIE_SAMESITE'):
        Config.validate()


def test_validate_rejects_invalid_samesite(monkeypatch):
    monkeypatch.setattr(Config, 'SESSION_COOKIE_SAMESITE', 'bogus')

    with pytest.raises(ValueError, match='SESSION_COOKIE_SAMESITE'):
        Config.validate()


@pytest.mark.parametrize('value,expected', [
    ('youraccesskey', True),
    ('YOUR-SECRET', True),
    ('changeme', True),
    ('<key>', True),
    ('bucketname', True),
    ('example-creds', True),
    ('AKIAIOSFODNN7X7REAL', False),
    ('prod-buzzdrop-uploads', False),
    (None, False),
    ('', False),
])
def test_looks_like_placeholder(value, expected):
    assert _looks_like_placeholder(value) is expected


@pytest.mark.parametrize('value', ['', '   '])
def test_empty_source_code_url_falls_back_to_the_upstream_repository(value):
    # Config reads the environment at import time, so import it afresh in a
    # child process; an empty value must not render the footer link as href="".
    env = {**os.environ, 'SOURCE_CODE_URL': value}
    result = subprocess.run(
        [sys.executable, '-c', 'from config import Config; print(Config.SOURCE_CODE_URL)'],
        env=env, capture_output=True, text=True, check=True,
        cwd=os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
    assert result.stdout.strip() == 'https://github.com/buzzdrop/buzzdrop'


@pytest.mark.parametrize('env_value, expected', [(None, 'False'), ('false', 'False'), ('true', 'True')])
def test_ephemeral_instance_is_off_unless_set(env_value, expected):
    env = {k: v for k, v in os.environ.items() if k != 'EPHEMERAL_INSTANCE'}
    if env_value is not None:
        env['EPHEMERAL_INSTANCE'] = env_value
    result = subprocess.run(
        [sys.executable, '-c', 'from config import Config; print(Config.EPHEMERAL_INSTANCE)'],
        env=env, capture_output=True, text=True, check=True,
        cwd=os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
    assert result.stdout.strip() == expected


@pytest.mark.parametrize('value', ['https://buzzdrop.io/how-it-works/', ''])
def test_validate_refuses_the_replaced_explainer_url(monkeypatch, value):
    # EXPLAINER_URL gave way to WEBSITE_URL (#371); a deployment still
    # setting it must hear so, not lose its setting silently.
    monkeypatch.setenv('EXPLAINER_URL', value)
    with pytest.raises(ValueError, match='WEBSITE_URL'):
        Config.validate()


# --- client IP behind a proxy (proxy.py, #422) ----------------------------

def test_validate_refuses_both_settings(monkeypatch):
    monkeypatch.setattr(Config, 'TRUSTED_PROXY_HOPS', 1)
    monkeypatch.setattr(Config, 'CLIENT_IP_HEADER', 'True-Client-IP')

    with pytest.raises(ValueError, match='TRUSTED_PROXY_HOPS or CLIENT_IP_HEADER, not both'):
        Config.validate()


@pytest.mark.parametrize('header, message', [
    ('X-Forwarded-For', 'use TRUSTED_PROXY_HOPS'),
    ('forwarded', 'clients can set it'),
    ('True Client IP', 'must be a header name'),
])
def test_validate_refuses_a_header_that_cannot_be_trusted(monkeypatch, header, message):
    monkeypatch.setattr(Config, 'CLIENT_IP_HEADER', header)

    with pytest.raises(ValueError, match=message):
        Config.validate()


def test_a_production_secret_needs_32_characters():
    """A shorter one is easier to guess, and a guessed one forges logins (#379)."""
    assert config.MIN_SECRET_LENGTH == 32


# --- the lowest value each number may have ----------------------------------

MINIMUMS = [
    ('PERMANENT_SESSION_LIFETIME', config.MIN_SESSION_LIFETIME_SECONDS,
     f'must be at least {config.MIN_SESSION_LIFETIME_SECONDS} seconds'),
    ('MAX_CONTENT_LENGTH', config.MIN_CONTENT_LENGTH_BYTES,
     f'must be at least {config.MIN_CONTENT_LENGTH_BYTES} bytes'),
    ('SMTP_PORT', 1, 'must be greater than 0'),
    ('SMTP_TIMEOUT_SECONDS', 1, 'must be greater than 0'),
    ('KEY_RELEASE_MAX_ATTEMPTS', 1, 'must be at least 1'),
    ('KEY_RELEASE_DOWNLOAD_TTL_SECONDS', 1, 'must be at least 1'),
    ('KEY_SHARE_PENDING_TTL_SECONDS', config.MIN_PENDING_SHARE_TTL_SECONDS,
     f'must be at least {config.MIN_PENDING_SHARE_TTL_SECONDS}'),
    ('DROPZONE_MAX_ATTEMPTS', 1, 'must be at least 1'),
    ('DROPZONE_COLLECT_TTL_SECONDS', 1, 'must be at least 1'),
    ('EXPIRY_SWEEP_INTERVAL_SECONDS', 0, 'must be 0 or greater'),
    ('TRUSTED_PROXY_HOPS', 0, 'must be 0 or greater'),
]


@pytest.mark.parametrize('name, minimum, message', MINIMUMS)
def test_validate_accepts_a_number_at_its_minimum(monkeypatch, name, minimum, message):
    monkeypatch.setattr(Config, name, minimum)

    Config.validate()


@pytest.mark.parametrize('name, minimum, message', MINIMUMS)
def test_validate_refuses_a_number_below_its_minimum(monkeypatch, name, minimum, message):
    monkeypatch.setattr(Config, name, minimum - 1)

    with pytest.raises(ValueError, match=f'{name} {message}'):
        Config.validate()


# --- the highest value each number may have (#550) --------------------------

DURATION_MAXIMUM_MESSAGE = f'must be at most {config.MAX_DURATION_SECONDS} seconds'

MAXIMUMS = [
    ('SMTP_PORT', config.MAX_PORT, f'must be at most {config.MAX_PORT}'),
    ('PERMANENT_SESSION_LIFETIME', config.MAX_DURATION_SECONDS, DURATION_MAXIMUM_MESSAGE),
    ('SMTP_TIMEOUT_SECONDS', config.MAX_DURATION_SECONDS, DURATION_MAXIMUM_MESSAGE),
    ('KEY_SHARE_PENDING_TTL_SECONDS', config.MAX_DURATION_SECONDS, DURATION_MAXIMUM_MESSAGE),
    ('KEY_RELEASE_DOWNLOAD_TTL_SECONDS', config.MAX_DURATION_SECONDS, DURATION_MAXIMUM_MESSAGE),
    ('DROPZONE_COLLECT_TTL_SECONDS', config.MAX_DURATION_SECONDS, DURATION_MAXIMUM_MESSAGE),
    ('EXPIRY_SWEEP_INTERVAL_SECONDS', config.MAX_DURATION_SECONDS, DURATION_MAXIMUM_MESSAGE),
]


@pytest.mark.parametrize('name, maximum, message', MAXIMUMS)
def test_validate_accepts_a_number_at_its_maximum(monkeypatch, name, maximum, message):
    monkeypatch.setattr(Config, name, maximum)

    Config.validate()


@pytest.mark.parametrize('name, maximum, message', MAXIMUMS)
def test_validate_refuses_a_number_above_its_maximum(monkeypatch, name, maximum, message):
    monkeypatch.setattr(Config, name, maximum + 1)

    with pytest.raises(ValueError, match=f'{name} {message}'):
        Config.validate()


@pytest.mark.parametrize('name', [name for name, _, _ in MAXIMUMS])
def test_validate_refuses_a_number_that_overflows(monkeypatch, name):
    """The value from #550: it overflowed the startup sweep's dates, a C timeout or a port."""
    monkeypatch.setattr(Config, name, 10 ** 12)

    with pytest.raises(ValueError, match=f'{name} must be at most'):
        Config.validate()


def test_validate_accepts_a_client_ip_header_with_no_hops(monkeypatch):
    """One hop is already too many beside it (test_validate_refuses_both_settings)."""
    monkeypatch.setattr(Config, 'TRUSTED_PROXY_HOPS', 0)
    monkeypatch.setattr(Config, 'CLIENT_IP_HEADER', 'True-Client-IP')

    Config.validate()


def test_runtime_config_check_passes_on_the_shipped_config(app):
    # Every key the routes read mid-request is present after from_object.
    from config import check_runtime_config, REQUIRED_RUNTIME_KEYS
    check_runtime_config(app.config)
    for key in REQUIRED_RUNTIME_KEYS:
        assert key in app.config


def test_runtime_config_check_names_missing_keys():
    # A config class (or a test app) missing a key the routes read would
    # die as a 500 on first use; the startup check names it instead (#220).
    from config import check_runtime_config, REQUIRED_RUNTIME_KEYS
    loaded = {key: True for key in REQUIRED_RUNTIME_KEYS}
    del loaded['KEY_RELEASE_BURN_ON_LOCKOUT']

    with pytest.raises(ValueError, match='KEY_RELEASE_BURN_ON_LOCKOUT'):
        check_runtime_config(loaded)


def test_env_bool_refuses_a_typo(monkeypatch):
    from config import _env_bool
    monkeypatch.setenv('SOME_FLAG', 'flase')

    with pytest.raises(ValueError, match='SOME_FLAG must be a boolean'):
        _env_bool('SOME_FLAG', True)


def test_env_bool_blank_means_default(monkeypatch):
    from config import _env_bool
    monkeypatch.setenv('SOME_FLAG', '  ')

    assert _env_bool('SOME_FLAG', True) is True
    assert _env_bool('SOME_FLAG', False) is False


def test_get_config_refuses_an_unknown_flask_env(monkeypatch):
    from config import get_config
    monkeypatch.setenv('FLASK_ENV', 'staging')

    with pytest.raises(ValueError, match='Unknown FLASK_ENV'):
        get_config()


def test_get_config_strips_whitespace(monkeypatch):
    from config import get_config, ProductionConfig
    monkeypatch.setenv('FLASK_ENV', ' production ')

    assert get_config() is ProductionConfig


NUMBERS_FROM_THE_ENVIRONMENT = [
    'PERMANENT_SESSION_LIFETIME', 'MAX_CONTENT_LENGTH', 'SMTP_PORT', 'SMTP_TIMEOUT_SECONDS',
    'TRUSTED_PROXY_HOPS', 'KEY_RELEASE_MAX_ATTEMPTS', 'KEY_SHARE_PENDING_TTL_SECONDS',
    'KEY_RELEASE_DOWNLOAD_TTL_SECONDS', 'DROPZONE_MAX_ATTEMPTS', 'DROPZONE_COLLECT_TTL_SECONDS',
    'EXPIRY_SWEEP_INTERVAL_SECONDS',
]


def _fresh_config():
    """config.py run again: it reads the environment when it loads."""
    return runpy.run_path(config.__file__)['Config']


@pytest.mark.parametrize('name', NUMBERS_FROM_THE_ENVIRONMENT)
def test_a_number_is_read_from_the_environment(monkeypatch, name):
    monkeypatch.setenv(name, ' 4321 ')
    assert getattr(_fresh_config(), name) == 4321


@pytest.mark.parametrize('name', NUMBERS_FROM_THE_ENVIRONMENT)
@pytest.mark.parametrize('value', ['', 'ten', '1.5', '1e3', 'inf', 'nan'])
def test_a_setting_that_is_not_a_whole_number_stops_the_start(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ValueError, match='invalid literal for int'):
        _fresh_config()


def test_every_number_from_the_environment_is_tested():
    """Finds only `int(os.getenv('NAME'...` written inline: a number read
    another way, such as through a helper, needs its row added by hand."""
    with open(config.__file__, encoding='utf-8') as source:
        found = re.findall(r"int\(\s*os\.getenv\('(\w+)'", source.read())
    assert sorted(found) == sorted(NUMBERS_FROM_THE_ENVIRONMENT)


def test_the_highest_port_is_65535():
    """TCP ports are 16-bit: a higher one fails the first email, a lower one refuses a real port."""
    assert config.MAX_PORT == 65535
