# SPDX-License-Identifier: AGPL-3.0-only
"""Retention and erasure for the ledger. Never touches work items and never reopens replay."""
from datetime import timedelta
from uuid import UUID

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone
from plane.db.models import Issue

from .models import CaptureReceipt, OutboxDelivery, WorkEvent

MIN_EVENT_DAYS = 30


def _days(value, minimum):
    if type(value) is not int or not minimum <= value <= 3650:
        raise ValidationError(f"Days must be {minimum}–3650")
    return timezone.now() - timedelta(days=value)


@transaction.atomic
def minimize_receipts(*, deleted_days=30, apply=False):
    """Blank digests of hard-deleted items, and of items soft-deleted for deleted_days.

    A request digest can be guessed from a short title, so it should not outlive the task.
    The scoped item UUID stays, which keeps the original capture token permanently refused.
    """
    cutoff = _days(deleted_days, 0)
    kept = Issue._base_manager.filter(pk=OuterRef("pk")).filter(Q(deleted_at__isnull=True) | Q(deleted_at__gt=cutoff))
    rows = CaptureReceipt.objects.exclude(request_digest="").filter(~Exists(kept))
    return rows.update(request_digest="") if apply else rows.count()


@transaction.atomic
def prune_events(*, older_than_days, apply=False):
    """Delete delivered events past retention. Pending, leased and dead events are always kept."""
    rows = WorkEvent.objects.filter(recorded_at__lt=_days(older_than_days, MIN_EVENT_DAYS),
                                    delivery__status=OutboxDelivery.Status.DELIVERED)
    count = rows.count()
    if apply:
        rows.delete()
    return count


@transaction.atomic
def forget_actor(actor_id, *, apply=False):
    """Detach an account from its audit facts; the facts themselves remain."""
    if not isinstance(actor_id, UUID):
        raise ValidationError("Expected a UUID")
    rows = WorkEvent.objects.filter(actor_id=actor_id)
    return rows.update(actor_id=None) if apply else rows.count()
