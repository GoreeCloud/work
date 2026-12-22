# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# GoreeCloud Work: upstream instance telemetry is intentionally disabled.
from celery import shared_task

@shared_task
def push_instance_metrics():
    """Compatibility task; never collect or export instance metrics."""
    return None
