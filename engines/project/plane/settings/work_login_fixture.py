# SPDX-License-Identifier: AGPL-3.0-only
"""Work core plus Identity sign-in on the disposable test database only; never production settings."""
from .work_core_fixture import *  # noqa: F403

INSTALLED_APPS = [*INSTALLED_APPS, "work_identity.apps.WorkIdentityConfig"]  # noqa: F405
ROOT_URLCONF = "work_identity.login_urls"
_AUTH = "django.contrib.auth.middleware.AuthenticationMiddleware"
MIDDLEWARE = [*MIDDLEWARE]  # noqa: F405
MIDDLEWARE.insert(MIDDLEWARE.index(_AUTH) + 1, "work_identity.sessions.IdentitySessionMiddleware")
SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_FAILURE_VIEW = "work_identity.views.csrf_failure"
WORK_IDENTITY_LANDING = "/fixture/v1/sign-in/"  # Until Work has screens of its own.
# No issuer or client is configured here; tests supply synthetic ones.
WORK_IDENTITY = None
