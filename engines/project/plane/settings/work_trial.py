# SPDX-License-Identifier: AGPL-3.0-only
"""One private trial of Work, for people its owner let in. Not a release: production settings still refuse to start.

Everything comes from the trial's own folder and a few named settings. Anything missing or unsafe stops the start,
so a half-made installation never runs. Nothing here reaches out except to Identity.
"""
import ipaddress
import os
import re
import stat
from pathlib import Path
from urllib.parse import urlsplit

from django.core.exceptions import ImproperlyConfigured


def _refuse(why):
    raise ImproperlyConfigured(f"Work trial: {why}")


def _given(name):
    return os.environ.get(name, "").strip() or _refuse(f"{name} is missing")


def _https(name):
    value = _given(name)
    parts = urlsplit(value)
    if parts.scheme != "https" or not parts.hostname or parts.username is not None or parts.query or parts.fragment or value.endswith("/"):
        _refuse(f"{name} must be an https address without a slash at the end")
    return value


def _private(name):
    """A file in the trial's folder that only its owner can read."""
    path = _SECRETS / name
    try:
        kind = path.lstat()
    except OSError:
        _refuse(f"the file {name} is missing")
    if not stat.S_ISREG(kind.st_mode) or kind.st_mode & 0o077:
        _refuse(f"the file {name} must be readable only by its owner")
    return path


def _secret(name, shortest):
    value = _private(name).read_text(encoding="utf-8").strip()
    return value if len(value) >= shortest else _refuse(f"the file {name} is too short")


def _proxies():
    try:
        networks = [str(ipaddress.ip_network(part.strip())) for part in _given("WORK_PROXIES").split(",")]
    except ValueError:
        _refuse("WORK_PROXIES must be networks")
    return networks


if os.environ.get("WORK_TRIAL") != "private":
    _refuse("these settings are only for a private trial")
_SECRETS = Path(_given("WORK_SECRETS"))
_HOST = _given("WORK_HOST")
if not re.fullmatch(r"(?=.{4,253}\Z)[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+", _HOST):
    _refuse("WORK_HOST must be one full host name")
_SOCKET = _given("WORK_DATABASE")
if not _SOCKET.startswith("/"):
    _refuse("WORK_DATABASE must be the folder of the database's socket")

from .common import *  # noqa: E402,F403

DEBUG = False
SECRET_KEY = _secret("secret_key", 50)
ALLOWED_HOSTS = [_HOST]
# A socket in a folder that only the two containers share: the database has no network at all.
DATABASES = {"default": {"ENGINE": "django.db.backends.postgresql", "HOST": _SOCKET, "PORT": "", "NAME": "work", "USER": "work",
                         "PASSWORD": _secret("database_password", 32), "CONN_MAX_AGE": 60, "CONN_HEALTH_CHECKS": True}}
DATABASE_ROUTERS = []

INSTALLED_APPS = [*INSTALLED_APPS, "work_ledger.apps.WorkLedgerConfig", "work_identity.apps.WorkIdentityConfig"]  # noqa: F405
ROOT_URLCONF = "work_identity.trial_urls"
# Only what Work's own pages need. The imported request logs would keep addresses and devices; the trial keeps none.
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "plane.authentication.middleware.session.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "work_identity.sessions.IdentitySessionMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "crum.CurrentRequestUserMiddleware",
    "plane.middleware.request_body_size.RequestBodySizeLimitMiddleware",
]

# The web server in front speaks HTTPS and is the only one that can reach Work.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT, SECURE_HSTS_SECONDS = True, 31536000
SECURE_REFERRER_POLICY = "same-origin"
WORK_TRUSTED_PROXIES = _proxies()
CORS_ALLOWED_ORIGINS, CORS_ALLOW_ALL_ORIGINS, CORS_ALLOW_CREDENTIALS = [], False, False
CSRF_TRUSTED_ORIGINS = [f"https://{_HOST}"]
CSRF_FAILURE_VIEW = "work_identity.views.csrf_failure"
# A browser accepts these names only over HTTPS and only from this exact address.
SESSION_COOKIE_NAME, CSRF_COOKIE_NAME = "__Host-work", "__Host-work-form"
SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = SESSION_COOKIE_HTTPONLY = CSRF_COOKIE_HTTPONLY = True
SESSION_COOKIE_DOMAIN = CSRF_COOKIE_DOMAIN = None
SESSION_COOKIE_SAMESITE = CSRF_COOKIE_SAMESITE = "Lax"

# No cache server, queue, mail or file store: the trial uses none of them, and none can be reached by mistake.
CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
CELERY_BROKER_URL = "memory://"
CELERY_TASK_ALWAYS_EAGER = True
EMAIL_BACKEND = "django.core.mail.backends.dummy.EmailBackend"
STORAGES = {"default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
            "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}}
REDIS_URL, REDIS_SSL = "redis://127.0.0.1:1/0", False  # The engine makes a client when it loads. Nothing listens there.

LOGGING = {
    "version": 1, "disable_existing_loggers": False,
    "formatters": {"short": {"format": "%(asctime)s %(levelname)s %(name)s: %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "short"}},
    "root": {"level": "WARNING", "handlers": ["console"]},
    "loggers": {"django": {"level": "WARNING", "handlers": ["console"], "propagate": False}},
}

WORK_IDENTITY = {"issuer": _https("WORK_IDENTITY_ISSUER"), "client_id": _given("WORK_IDENTITY_CLIENT"),
                 "client_key": str(_private("client.key")), "redirect_uri": f"https://{_HOST}/session/callback/"}
WORK_IDENTITY_LANDING = "/your-work/"
if os.environ.get("WORK_IDENTITY_ACCOUNT_URL"):
    WORK_IDENTITY_ACCOUNT_URL = _https("WORK_IDENTITY_ACCOUNT_URL") + "/"
# The features' own switches, still named after the tests. They turn on here, after every check above.
WORK_ITEM_CORE_FIXTURE_ENABLED = WORK_IDENTITY_FIXTURE_ENABLED = True
