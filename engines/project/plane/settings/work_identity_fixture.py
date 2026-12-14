# SPDX-License-Identifier: AGPL-3.0-only
"""Isolated hosted fixture settings; never admit a service."""
import os
from django.core.exceptions import ImproperlyConfigured
from plane.settings.test import *  # noqa: F403

db = DATABASES["default"]  # noqa: F405
if (
    os.environ.get("GITHUB_ACTIONS") != "true"
    or os.environ.get("WORK_IDENTITY_FIXTURE") != "1"
    or set(DATABASES) != {"default"}  # noqa: F405
    or db.get("ENGINE") != "django.db.backends.postgresql"
    or db.get("HOST") != "127.0.0.1"
    or db.get("NAME") != "work_fixture"
    or db.get("USER") != "work_fixture"
):
    raise ImproperlyConfigured("Work identity association requires the disposable hosted fixture")

INSTALLED_APPS = [*INSTALLED_APPS, "work_identity.apps.WorkIdentityConfig"]  # noqa: F405
ROOT_URLCONF = "work_identity.test_urls"
