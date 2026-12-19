"""
Configuration module for Buzzdrop application.
Centralizes all configuration settings from environment variables.
"""
import ipaddress
import os
import re
from typing import Optional, Set

from i18n import parse_languages
import proxy


def _env_bool(name: str, default: bool) -> bool:
    """
    Read a boolean environment variable. A set-but-unrecognized value
    (``=flase``) refuses to start rather than silently picking a side —
    for the security knobs the wrong side is usually the open one (#465).
    """
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    value = raw.strip().lower()
    if value in {'1', 'true', 'yes', 'on'}:
        return True
    if value in {'0', 'false', 'no', 'off'}:
        return False
    raise ValueError(f'{name} must be a boolean (true/false), got {raw!r}')


# Values copied verbatim from .env.example are not credentials.
_PLACEHOLDER_VALUES = {
    'changeme', 'change-me', 'change_me', 'placeholder', 'todo', 'xxx',
    'bucketname', 'bucket-name', 'accesskey', 'secretkey',
}


def _looks_like_placeholder(value: Optional[str]) -> bool:
    """Heuristic: does this config value look like a shipped placeholder?"""
    if not value:
        return False
    v = value.strip().lower()
    return (
        v in _PLACEHOLDER_VALUES
        or v.startswith('your')          # youraccesskey, your-secret-key, ...
        or v.startswith('<') and v.endswith('>')  # <access-key>
        or 'example' in v                # example-bucket, key@example.com
    )


# Production refuses shorter secrets; `openssl rand -hex 32` gives 64.
MIN_SECRET_LENGTH = 32
MIN_SESSION_LIFETIME_SECONDS = 60
MIN_CONTENT_LENGTH_BYTES = 1024
# Below this, every /upload/begin sweeps the shares of drops still being
# sent, the one another tab has just begun included (#550).
MIN_PENDING_SHARE_TTL_SECONDS = 1
# The highest TCP port number.
MAX_PORT = 65535
# The longest window, lifetime, interval or timeout a setting may name: one
# year. No sensible setting is longer, and longer ones are what break: a
# cutoff date before year 1 raises OverflowError in the startup sweep, and a
# wait past what a C timeout holds kills the sweep thread or the SMTP send
# (#550).
MAX_DURATION_SECONDS = 365 * 24 * 3600
# The settings MAX_DURATION_SECONDS bounds, all in seconds.
DURATION_SETTINGS = (
    'PERMANENT_SESSION_LIFETIME',
    'SMTP_TIMEOUT_SECONDS',
    'KEY_SHARE_PENDING_TTL_SECONDS',
    'KEY_RELEASE_DOWNLOAD_TTL_SECONDS',
    'DROPZONE_COLLECT_TTL_SECONDS',
    'EXPIRY_SWEEP_INTERVAL_SECONDS',
)
SECRET_HINT = "Generate one with: openssl rand -hex 32"


def is_production() -> bool:
    """Whether FLASK_ENV asks for production, the env the startup checks guard."""
    return os.getenv('FLASK_ENV', '').strip().lower() == 'production'


class Config:
    """Base configuration class."""
    
    # Flask settings
    SECRET_KEY = os.getenv('FLASK_SECRET_KEY')
    TOKEN_HASH_SECRET = os.getenv('TOKEN_HASH_SECRET')
    
    # Database — scheme selects the storage backend (sqlite:// only for now)
    DATABASE_URL = os.getenv('DATABASE_URL')
    # Deprecated: plain file path; used to build a sqlite:/// URL when
    # DATABASE_URL is not set.
    DATABASE_PATH = os.getenv('DATABASE_PATH', 'buzzdrop.db')
    
    # Session cookie hardening.
    # SESSION_COOKIE_SECURE defaults to True (production-safe); development
    # and testing default it to False because the app is commonly served
    # over plain HTTP there — set SESSION_COOKIE_SECURE=true to override.
    SESSION_COOKIE_SECURE = _env_bool('SESSION_COOKIE_SECURE', True)
    SESSION_COOKIE_HTTPONLY = _env_bool('SESSION_COOKIE_HTTPONLY', True)
    SESSION_COOKIE_SAMESITE = os.getenv('SESSION_COOKIE_SAMESITE', 'Lax')
    # Lifetime of permanent sessions, in seconds (default 8 hours).
    PERMANENT_SESSION_LIFETIME = int(os.getenv('PERMANENT_SESSION_LIFETIME', str(8 * 3600)))

    # Upload settings
    UPLOAD_FOLDER = os.getenv('UPLOAD_FOLDER', 'uploads')
    MAX_CONTENT_LENGTH = int(os.getenv('MAX_CONTENT_LENGTH', str(100 * 1024 * 1024)))
    # Flask's own limit on a form field (500,000 bytes by default) is off: a
    # note is one, and MAX_CONTENT_LENGTH already bounds the whole form (#527).
    MAX_FORM_MEMORY_SIZE = None
    ALLOWED_EXTENSIONS: Set[str] = set(
        os.getenv('ALLOWED_EXTENSIONS', 'txt,pdf,png,jpg,jpeg,gif,doc,docx,xls,xlsx').split(',')
    )
    
    # Auth backend: 'env' reads ADMIN_* and FLASK_USER_* (the
    # self-hosted default, no users table — auth/env_backend.py). A name
    # must be registered in auth._BACKENDS.
    AUTH_BACKEND = os.getenv('AUTH_BACKEND', 'env').strip().lower()

    # Storage backend
    STORAGE_BACKEND = os.getenv('STORAGE_BACKEND', 'local')  # 'local' or 's3'
    
    # S3 configuration (if using S3 backend)
    S3_BUCKET = os.getenv('S3_BUCKET')
    S3_ACCESS_KEY = os.getenv('S3_ACCESS_KEY')
    S3_SECRET_KEY = os.getenv('S3_SECRET_KEY')
    S3_REGION = os.getenv('S3_REGION', 'us-east-1')
    
    # Times are stored and compared in UTC (#250). DEFAULT_TIMEZONE is
    # only for text with no browser to localize it: notification emails.
    DEFAULT_TIMEZONE = os.getenv('DEFAULT_TIMEZONE', 'Europe/Warsaw')

    # Languages (#263): LANGUAGES lists the ones served, DEFAULT_LANGUAGE
    # answers a request whose cookie and Accept-Language match none of
    # them. Startup fails if the default isn't listed or a listed
    # language has no compiled catalog (i18n.validate_languages).
    DEFAULT_LANGUAGE = os.getenv('DEFAULT_LANGUAGE', 'en').strip()
    LANGUAGES = parse_languages(os.getenv('LANGUAGES', 'en,pl'))

    # Email notifications
    SMTP_HOST = os.getenv('SMTP_HOST')
    SMTP_PORT = int(os.getenv('SMTP_PORT', '587'))
    SMTP_USERNAME = os.getenv('SMTP_USERNAME')
    SMTP_PASSWORD = os.getenv('SMTP_PASSWORD')
    SMTP_FROM_EMAIL = os.getenv('SMTP_FROM_EMAIL')
    SMTP_USE_TLS = _env_bool('SMTP_USE_TLS', True)
    SMTP_USE_SSL = _env_bool('SMTP_USE_SSL', False)
    SMTP_TIMEOUT_SECONDS = int(os.getenv('SMTP_TIMEOUT_SECONDS', '10'))
    # Rate limiting
    RATE_LIMIT_ENABLED = _env_bool('RATE_LIMIT_ENABLED', True)
    RATE_LIMIT_HEADERS_ENABLED = _env_bool('RATE_LIMIT_HEADERS_ENABLED', True)
    RATE_LIMIT_STORAGE_URI = os.getenv('RATE_LIMIT_STORAGE_URI', 'memory://')
    # The real client IP behind a host's proxy: set one, never both
    # (proxy.py; the spoofing warning is in docs/dev/configuration.md).
    TRUSTED_PROXY_HOPS = int(os.getenv('TRUSTED_PROXY_HOPS', '0'))
    CLIENT_IP_HEADER = (os.getenv('CLIENT_IP_HEADER') or '').strip() or None
    # Optional: only these peers' forwarded headers are honored (proxy.py).
    # Empty = trust the header/XFF from any peer (legacy behavior).
    TRUSTED_PROXY_IPS = tuple(
        entry.strip()
        for entry in (os.getenv('TRUSTED_PROXY_IPS') or '').split(',')
        if entry.strip())
    LOGIN_RATE_LIMIT = os.getenv('LOGIN_RATE_LIMIT', '10 per minute')
    API_TOKEN_RATE_LIMIT = os.getenv('API_TOKEN_RATE_LIMIT', '10 per hour')
    # Two-phase upload: /upload/begin and /upload share this bucket —
    # one file costs 2 hits.
    UPLOAD_RATE_LIMIT = os.getenv('UPLOAD_RATE_LIMIT', '30 per hour')
    PUBLIC_FILE_RATE_LIMIT = os.getenv('PUBLIC_FILE_RATE_LIMIT', '60 per hour')
    # /report_decryption is unauthenticated — the receipt is the
    # credential — so cap it per file_id like /release.
    REPORT_DECRYPTION_RATE_LIMIT = os.getenv(
        'REPORT_DECRYPTION_RATE_LIMIT', '10 per minute')

    # Server-gated key release (docs/true-one-time.md §6) — the only
    # share format, no opt-out: uploads split the file key, the server
    # holds a random 32-byte share H and releases it exactly once,
    # after the recipient proves the password via a one-way verifier V.
    # Per-file_id rate limit on /release (rotating IPs don't help).
    KEY_RELEASE_RATE_LIMIT = os.getenv('KEY_RELEASE_RATE_LIMIT', '10 per minute')
    # Total failed verifier attempts a share tolerates before lockout.
    KEY_RELEASE_MAX_ATTEMPTS = int(os.getenv('KEY_RELEASE_MAX_ATTEMPTS', '1'))
    # What lockout does to the share: burn destroys H+V (the ciphertext
    # is mathematically dead — confidentiality over availability);
    # False keeps the row but permanently refuses releases — there is
    # currently no unlock path, so that also bricks the share in
    # practice. Strict by default per owner; kept as an option for a
    # future unlock path.
    KEY_RELEASE_BURN_ON_LOCKOUT = _env_bool('KEY_RELEASE_BURN_ON_LOCKOUT', True)
    # TTL for pending shares (/upload/begin done, /upload never finished).
    # Older unbound shares are purged at startup and on each begin call.
    KEY_SHARE_PENDING_TTL_SECONDS = int(
        os.getenv('KEY_SHARE_PENDING_TTL_SECONDS', '3600'))
    # How long a released share's download ticket stays valid, counted
    # from the winning /release. Past it the drop expires: /download
    # refuses the ticket, and the expiry sweep deletes the blob and the
    # share row — a release nobody downloaded leaves nothing behind.
    KEY_RELEASE_DOWNLOAD_TTL_SECONDS = int(
        os.getenv('KEY_RELEASE_DOWNLOAD_TTL_SECONDS', '600'))

    # Dropzones (docs/adr/0001): the one-shot reversed flow. Submit is a
    # public route gated on the link's submit verifier, so it is
    # rate-limited per dropzone_id like /release is per file_id.
    DROPZONE_SUBMIT_RATE_LIMIT = os.getenv(
        'DROPZONE_SUBMIT_RATE_LIMIT', '30 per hour')
    DROPZONE_RELEASE_RATE_LIMIT = os.getenv(
        'DROPZONE_RELEASE_RATE_LIMIT', '10 per minute')
    # Gentler than KEY_RELEASE_* on purpose: a locked dropzone strands a
    # submission the responder can never re-send (their link is dead),
    # so the default is more attempts and no burn.
    DROPZONE_MAX_ATTEMPTS = int(os.getenv('DROPZONE_MAX_ATTEMPTS', '3'))
    DROPZONE_BURN_ON_LOCKOUT = _env_bool('DROPZONE_BURN_ON_LOCKOUT', False)
    # How long a released submission stays collectable, counted from the
    # winning release. Past it the zone expires and the blob is swept.
    DROPZONE_COLLECT_TTL_SECONDS = int(
        os.getenv('DROPZONE_COLLECT_TTL_SECONDS', '600'))

    # Expired drops are always swept once at startup. This interval
    # (seconds) additionally re-sweeps on a daemon thread, so a drop
    # nobody ever opens still loses its ciphertext and key share.
    # 0 disables the periodic sweep.
    EXPIRY_SWEEP_INTERVAL_SECONDS = int(
        os.getenv('EXPIRY_SWEEP_INTERVAL_SECONDS', '300'))

    # AGPL-3.0 §13: users of a modified Buzzdrop served over the network
    # must be offered its source. The footer links here; a deployment
    # running changed code points this at its own repository. Every
    # repository link on the site uses it; an empty value falls back to
    # the default rather than rendering href="".
    SOURCE_CODE_URL = (os.getenv('SOURCE_CODE_URL', '').strip()
                       or 'https://github.com/buzzdrop/buzzdrop')

    # The Website, where the explainer lives (not this app). Every link to
    # it goes through website.website_url(), which adds the page's
    # language prefix and slug. Unlike SOURCE_CODE_URL, an empty value is
    # meant: it hides every link to the Website.
    WEBSITE_URL = os.getenv('WEBSITE_URL', 'https://buzzdrop.io').strip()

    # Set only by the Try it button configs. It changes text, never limits.
    EPHEMERAL_INSTANCE = _env_bool('EPHEMERAL_INSTANCE', False)

    @classmethod
    def validate(cls):
        """
        Validate required configuration values.
        
        Raises:
            ValueError: If required configuration is missing or invalid
        """
        production = is_production()

        # Check secret key in production
        if not cls.SECRET_KEY and production:
            raise ValueError(
                "FLASK_SECRET_KEY must be set in production environment. "
                + SECRET_HINT)

        # One secret must not protect both session cookies and token hashes:
        # require a dedicated TOKEN_HASH_SECRET in production. Outside
        # production a FLASK_SECRET_KEY fallback is tolerated (tokens.py).
        if production:
            if not cls.TOKEN_HASH_SECRET:
                raise ValueError(
                    "TOKEN_HASH_SECRET must be set in production — refusing to reuse "
                    "FLASK_SECRET_KEY for API token hashing. " + SECRET_HINT
                )
            # A guessable session key lets anyone forge a login (#379).
            for name, value in (('FLASK_SECRET_KEY', cls.SECRET_KEY),
                                ('TOKEN_HASH_SECRET', cls.TOKEN_HASH_SECRET)):
                if len(value) < MIN_SECRET_LENGTH:
                    raise ValueError(
                        f"{name} must be at least {MIN_SECRET_LENGTH} characters "
                        "in production. " + SECRET_HINT)
                if _looks_like_placeholder(value):
                    raise ValueError(
                        f"{name} looks like the .env.example placeholder. " + SECRET_HINT)
            if cls.TOKEN_HASH_SECRET == cls.SECRET_KEY:
                raise ValueError(
                    "TOKEN_HASH_SECRET must differ from FLASK_SECRET_KEY"
                )

        # Validate S3 configuration if using S3 backend
        if cls.STORAGE_BACKEND == 's3':
            if not all([cls.S3_BUCKET, cls.S3_ACCESS_KEY, cls.S3_SECRET_KEY]):
                raise ValueError(
                    "S3 configuration incomplete. Required: S3_BUCKET, S3_ACCESS_KEY, S3_SECRET_KEY"
                )
            for name, value in (
                ('S3_BUCKET', cls.S3_BUCKET),
                ('S3_ACCESS_KEY', cls.S3_ACCESS_KEY),
                ('S3_SECRET_KEY', cls.S3_SECRET_KEY),
            ):
                if _looks_like_placeholder(value):
                    raise ValueError(
                        f"{name} looks like a placeholder value — set real "
                        "credentials when STORAGE_BACKEND=s3"
                    )

        # Session cookie validation
        samesite = (cls.SESSION_COOKIE_SAMESITE or '').strip().lower()
        if samesite not in {'lax', 'strict', 'none'}:
            raise ValueError(
                "SESSION_COOKIE_SAMESITE must be one of: Lax, Strict, None"
            )
        if samesite == 'none' and not cls.SESSION_COOKIE_SECURE:
            raise ValueError(
                "SESSION_COOKIE_SAMESITE=None requires SESSION_COOKIE_SECURE=true"
            )
        if cls.PERMANENT_SESSION_LIFETIME < MIN_SESSION_LIFETIME_SECONDS:
            raise ValueError(
                f"PERMANENT_SESSION_LIFETIME must be at least {MIN_SESSION_LIFETIME_SECONDS} seconds")

        # Validate max content length
        if cls.MAX_CONTENT_LENGTH < MIN_CONTENT_LENGTH_BYTES:
            raise ValueError(
                f"MAX_CONTENT_LENGTH must be at least {MIN_CONTENT_LENGTH_BYTES} bytes")

        if cls.SMTP_PORT < 1:
            raise ValueError("SMTP_PORT must be greater than 0")
        if cls.SMTP_PORT > MAX_PORT:
            raise ValueError(f"SMTP_PORT must be at most {MAX_PORT}")

        if cls.SMTP_TIMEOUT_SECONDS < 1:
            raise ValueError("SMTP_TIMEOUT_SECONDS must be greater than 0")

        if cls.SMTP_USE_TLS and cls.SMTP_USE_SSL:
            raise ValueError("SMTP_USE_TLS and SMTP_USE_SSL cannot both be enabled")

        if cls.KEY_RELEASE_MAX_ATTEMPTS < 1:
            raise ValueError("KEY_RELEASE_MAX_ATTEMPTS must be at least 1")

        if cls.KEY_RELEASE_DOWNLOAD_TTL_SECONDS < 1:
            raise ValueError("KEY_RELEASE_DOWNLOAD_TTL_SECONDS must be at least 1")

        if cls.KEY_SHARE_PENDING_TTL_SECONDS < MIN_PENDING_SHARE_TTL_SECONDS:
            raise ValueError(
                f"KEY_SHARE_PENDING_TTL_SECONDS must be at least {MIN_PENDING_SHARE_TTL_SECONDS}")

        if cls.DROPZONE_MAX_ATTEMPTS < 1:
            raise ValueError("DROPZONE_MAX_ATTEMPTS must be at least 1")

        if cls.DROPZONE_COLLECT_TTL_SECONDS < 1:
            raise ValueError("DROPZONE_COLLECT_TTL_SECONDS must be at least 1")

        if cls.EXPIRY_SWEEP_INTERVAL_SECONDS < 0:
            raise ValueError("EXPIRY_SWEEP_INTERVAL_SECONDS must be 0 or greater")

        for name in DURATION_SETTINGS:
            if getattr(cls, name) > MAX_DURATION_SECONDS:
                raise ValueError(
                    f"{name} must be at most {MAX_DURATION_SECONDS} seconds (one year)")

        if cls.TRUSTED_PROXY_HOPS < 0:
            raise ValueError("TRUSTED_PROXY_HOPS must be 0 or greater")
        if cls.CLIENT_IP_HEADER:
            if cls.TRUSTED_PROXY_HOPS > 0:
                raise ValueError(
                    "Set TRUSTED_PROXY_HOPS or CLIENT_IP_HEADER, not both")
            if not re.fullmatch(r'[A-Za-z0-9-]+', cls.CLIENT_IP_HEADER):
                raise ValueError(
                    "CLIENT_IP_HEADER must be a header name, e.g. True-Client-IP")
            # X-Forwarded-For lists every hop, so it needs a hop count;
            # Forwarded is passed through as the client sent it.
            if cls.CLIENT_IP_HEADER.lower() == 'x-forwarded-for':
                raise ValueError(
                    "CLIENT_IP_HEADER can't be X-Forwarded-For: use TRUSTED_PROXY_HOPS")
            if cls.CLIENT_IP_HEADER.lower() == 'forwarded':
                raise ValueError(
                    "CLIENT_IP_HEADER can't be Forwarded: clients can set it")

        for entry in cls.TRUSTED_PROXY_IPS:
            try:
                ipaddress.ip_network(entry, strict=False)
            except ValueError:
                raise ValueError(
                    "TRUSTED_PROXY_IPS entries must be IPs or CIDRs, "
                    f"got {entry!r}")
        if cls.TRUSTED_PROXY_IPS and not (
                cls.TRUSTED_PROXY_HOPS or cls.CLIENT_IP_HEADER):
            raise ValueError(
                "TRUSTED_PROXY_IPS only applies together with "
                "TRUSTED_PROXY_HOPS or CLIENT_IP_HEADER")

        # Replaced by WEBSITE_URL (#371): a full page URL can't follow the
        # visitor's language, so refuse it rather than ignore it silently.
        if os.getenv('EXPLAINER_URL') is not None:
            raise ValueError(
                "EXPLAINER_URL was replaced by WEBSITE_URL (the Website's base URL, "
                "e.g. https://buzzdrop.io; empty hides its links)"
            )

    @classmethod
    def get_database_url(cls) -> str:
        """
        Resolve the effective DATABASE_URL.

        DATABASE_URL wins; otherwise the deprecated DATABASE_PATH is wrapped
        in a sqlite:/// URL.
        """
        if cls.DATABASE_URL:
            return cls.DATABASE_URL
        return f'sqlite:///{cls.DATABASE_PATH or "buzzdrop.db"}'

    @staticmethod
    def _sanitize_database_url(url: str) -> str:
        """Strip credentials from a DATABASE_URL before logging it."""
        try:
            from urllib.parse import urlsplit, urlunsplit
            parts = urlsplit(url)
        except ValueError:
            return url
        if not parts.password:
            return url
        netloc = parts.username or ''
        netloc += ':***'
        if parts.hostname:
            netloc += f'@{parts.hostname}'
        if parts.port:
            netloc += f':{parts.port}'
        return urlunsplit((parts.scheme, netloc, parts.path,
                           parts.query, parts.fragment))

    @classmethod
    def get_display_info(cls) -> dict:
        """
        Get configuration info suitable for logging/display.
        Sanitizes sensitive information.
        
        Returns:
            Dictionary with safe configuration values
        """
        return {
            'storage_backend': cls.STORAGE_BACKEND,
            'upload_folder': cls.UPLOAD_FOLDER if cls.STORAGE_BACKEND == 'local' else 'N/A',
            'database_url': cls._sanitize_database_url(cls.get_database_url()),
            'max_file_size_mb': cls.MAX_CONTENT_LENGTH / (1024 * 1024),
            'client_ip_from': proxy.describe(cls.TRUSTED_PROXY_HOPS, cls.CLIENT_IP_HEADER),
            'allowed_extensions': ', '.join(sorted(cls.ALLOWED_EXTENSIONS)),
            'rate_limit_enabled': cls.RATE_LIMIT_ENABLED,
            'login_rate_limit': cls.LOGIN_RATE_LIMIT,
            'api_token_rate_limit': cls.API_TOKEN_RATE_LIMIT,
            'upload_rate_limit': cls.UPLOAD_RATE_LIMIT,
            'public_file_rate_limit': cls.PUBLIC_FILE_RATE_LIMIT,
            'expiry_sweep_interval_seconds': cls.EXPIRY_SWEEP_INTERVAL_SECONDS,
            'report_decryption_rate_limit': cls.REPORT_DECRYPTION_RATE_LIMIT,
            's3_configured': bool(cls.S3_BUCKET) if cls.STORAGE_BACKEND == 's3' else False,
            's3_region': cls.S3_REGION if cls.STORAGE_BACKEND == 's3' else 'N/A',
            'email_notifications_configured': bool(cls.SMTP_HOST and cls.SMTP_FROM_EMAIL),
        }


class DevelopmentConfig(Config):
    """Development environment configuration."""
    DEBUG = True
    TESTING = False
    # Local dev usually runs over plain HTTP — allow cookies without TLS.
    # SESSION_COOKIE_SECURE env var still overrides when set explicitly.
    SESSION_COOKIE_SECURE = _env_bool('SESSION_COOKIE_SECURE', False)
    LOGIN_RATE_LIMIT = os.getenv('LOGIN_RATE_LIMIT', '100 per minute')
    API_TOKEN_RATE_LIMIT = os.getenv('API_TOKEN_RATE_LIMIT', '60 per hour')
    UPLOAD_RATE_LIMIT = os.getenv('UPLOAD_RATE_LIMIT', '120 per hour')
    PUBLIC_FILE_RATE_LIMIT = os.getenv('PUBLIC_FILE_RATE_LIMIT', '240 per hour')
    REPORT_DECRYPTION_RATE_LIMIT = os.getenv('REPORT_DECRYPTION_RATE_LIMIT', '100 per minute')


class TestingConfig(Config):
    """Testing environment configuration."""
    TESTING = True
    DEBUG = True
    # The test client speaks plain HTTP.
    SESSION_COOKIE_SECURE = _env_bool('SESSION_COOKIE_SECURE', False)
    # Tests will override DATABASE_URL in conftest.py
    LOGIN_RATE_LIMIT = os.getenv('LOGIN_RATE_LIMIT', '1000 per minute')
    API_TOKEN_RATE_LIMIT = os.getenv('API_TOKEN_RATE_LIMIT', '1000 per hour')
    UPLOAD_RATE_LIMIT = os.getenv('UPLOAD_RATE_LIMIT', '1000 per hour')
    PUBLIC_FILE_RATE_LIMIT = os.getenv('PUBLIC_FILE_RATE_LIMIT', '1000 per hour')
    KEY_RELEASE_RATE_LIMIT = os.getenv('KEY_RELEASE_RATE_LIMIT', '1000 per hour')
    REPORT_DECRYPTION_RATE_LIMIT = os.getenv('REPORT_DECRYPTION_RATE_LIMIT', '1000 per hour')


class ProductionConfig(Config):
    """Production environment configuration."""
    DEBUG = False
    TESTING = False
    LOGIN_RATE_LIMIT = os.getenv('LOGIN_RATE_LIMIT', '10 per minute')
    API_TOKEN_RATE_LIMIT = os.getenv('API_TOKEN_RATE_LIMIT', '10 per hour')
    UPLOAD_RATE_LIMIT = os.getenv('UPLOAD_RATE_LIMIT', '30 per hour')
    PUBLIC_FILE_RATE_LIMIT = os.getenv('PUBLIC_FILE_RATE_LIMIT', '60 per hour')
    REPORT_DECRYPTION_RATE_LIMIT = os.getenv('REPORT_DECRYPTION_RATE_LIMIT', '10 per minute')


# Security-relevant keys the routes read straight from app.config (e.g.
# current_app.config['KEY_RELEASE_MAX_ATTEMPTS'] in release_key). Validate()
# inspects the config class, but app.config is what from_object actually
# copied — a key missing there dies as a 500 on the first request that
# reads it, so startup checks the loaded config instead (#220).
REQUIRED_RUNTIME_KEYS = (
    # Rate limits the routes hand to the limiter mid-request.
    'LOGIN_RATE_LIMIT',
    'API_TOKEN_RATE_LIMIT',
    'UPLOAD_RATE_LIMIT',
    'PUBLIC_FILE_RATE_LIMIT',
    'REPORT_DECRYPTION_RATE_LIMIT',
    # One-time share release: attempts, lockout and the TTLs.
    'KEY_RELEASE_MAX_ATTEMPTS',
    'KEY_RELEASE_BURN_ON_LOCKOUT',
    'KEY_RELEASE_RATE_LIMIT',
    'KEY_RELEASE_DOWNLOAD_TTL_SECONDS',
    'KEY_SHARE_PENDING_TTL_SECONDS',
    # Dropzone submissions get the same treatment.
    'DROPZONE_SUBMIT_RATE_LIMIT',
    'DROPZONE_RELEASE_RATE_LIMIT',
    'DROPZONE_MAX_ATTEMPTS',
    'DROPZONE_BURN_ON_LOCKOUT',
    'DROPZONE_COLLECT_TTL_SECONDS',
)


def check_runtime_config(app_config) -> None:
    """Fail at startup if a security-relevant key never made it into the
    loaded app config.

    Raises:
        ValueError: naming every missing key.
    """
    missing = [key for key in REQUIRED_RUNTIME_KEYS if key not in app_config]
    if missing:
        raise ValueError(
            'Missing required config keys: ' + ', '.join(missing))


def get_config():
    """
    Get configuration based on FLASK_ENV environment variable.
    
    Returns:
        Config class appropriate for current environment
    """
    env = (os.getenv('FLASK_ENV', 'development').strip().lower()
           or 'development')

    config_map = {
        'development': DevelopmentConfig,
        'testing': TestingConfig,
        'production': ProductionConfig,
    }

    if env not in config_map:
        raise ValueError(
            f'Unknown FLASK_ENV {env!r} (expected development, testing or '
            'production) — refusing to guess, because guessing landed on '
            'the development config (#465)')

    return config_map[env]
