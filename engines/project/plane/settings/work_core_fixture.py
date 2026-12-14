# SPDX-License-Identifier: AGPL-3.0-only
"""Disposable test database only; never production settings."""
import os
from django.core.exceptions import ImproperlyConfigured
from .test import *  # noqa: F403

db = DATABASES['default']  # noqa: F405
if (os.environ.get('WORK_CORE_FIXTURE') != '1'
    or set(DATABASES) != {'default'}  # noqa: F405
    or db.get('ENGINE') != 'django.db.backends.postgresql'
    or db.get('HOST') != '127.0.0.1'
    or db.get('NAME') != 'work_fixture'
    or db.get('USER') != 'work_fixture'):
    raise ImproperlyConfigured('Work core requires a disposable local fixture')
INSTALLED_APPS = [*INSTALLED_APPS, 'work_ledger.apps.WorkLedgerConfig']  # noqa: F405

ROOT_URLCONF = "work_core.test_urls"
