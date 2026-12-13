# SPDX-License-Identifier: AGPL-3.0-only
from unittest.mock import patch
import importlib
import pytest
from django.core.exceptions import ImproperlyConfigured
from plane.license.bgtasks.telemetry_metrics import push_instance_metrics
from plane.license.management.commands.register_instance import Command


def test_upstream_telemetry_is_noop():
    with patch('requests.sessions.Session.request', side_effect=AssertionError('unexpected outbound request')):
        assert push_instance_metrics.run() is None
        assert Command().check_for_latest_version('fixture-version') == 'fixture-version'


def test_production_settings_fail_closed():
    with pytest.raises(ImproperlyConfigured, match='test-only'):
        importlib.import_module('plane.settings.production')
