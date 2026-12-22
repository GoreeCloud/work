# SPDX-License-Identifier: AGPL-3.0-only
"""Transactional outbox: at-least-once, ordered per item, no network transport.

A consumer claims a lease, delivers, then acknowledges with the lease token. Consumers must
deduplicate on event_id. Nothing here contacts Relay, Mesh or any other service.
"""
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.db.models import Count, Exists, Min, OuterRef, Q
from django.utils import timezone

from .models import OutboxDelivery, WorkEvent

MAX_ATTEMPTS = 8
_BASE_DELAY = 30
_MAX_DELAY = 3600
_ERROR_CODE = re.compile(r"[a-z0-9_]{1,40}")
_Status = OutboxDelivery.Status
_OPEN = (_Status.PENDING, _Status.LEASED)


class LeaseLost(Exception):
    """The delivery was reclaimed, finished or never leased with this token."""


@dataclass(frozen=True)
class Delivery:
    lease_token: UUID
    attempt: int
    event_id: UUID
    kind: str
    actor_id: UUID | None
    workspace_id: UUID
    project_id: UUID
    source_workspace_id: UUID | None
    source_project_id: UUID | None
    item_id: UUID
    version: datetime
    changed_fields: tuple[str, ...]


def record(kind, *, actor_id, item, prior_version=None, source=None, changed_fields=()):
    """Append the audit fact and its delivery. Must share the item's transaction."""
    if not connection.in_atomic_block:
        raise RuntimeError("Work events must be recorded inside the item's transaction")
    event = WorkEvent.objects.create(
        kind=kind, actor_id=actor_id, workspace_id=item.workspace_id, project_id=item.project_id,
        source_workspace_id=source.workspace_id if source else None, source_project_id=source.pk if source else None,
        item_id=item.pk, prior_version=prior_version,
        version=item.updated_at, changed_fields=sorted(changed_fields))
    OutboxDelivery.objects.create(event=event)
    return event


@transaction.atomic
def claim(*, limit=20, lease_seconds=60):
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValidationError("Limit must be 1–100")
    if type(lease_seconds) is not int or not 5 <= lease_seconds <= 900:
        raise ValidationError("Lease must be 5–900 seconds")
    now = timezone.now()
    # An item's later events wait until its earlier ones are delivered or dead.
    earlier = OutboxDelivery.objects.filter(
        event__item_id=OuterRef("event__item_id"), event_id__lt=OuterRef("event_id"), status__in=_OPEN)
    rows = (OutboxDelivery.objects.select_for_update(skip_locked=True, of=("self",)).select_related("event")
            .filter(Q(status=_Status.PENDING, available_at__lte=now)
                    | Q(status=_Status.LEASED, lease_expires_at__lte=now))
            .filter(~Exists(earlier)).order_by("event_id")[:limit])
    claimed = []
    for row in rows:
        if row.attempts >= MAX_ATTEMPTS:
            # A consumer that keeps crashing never reports failure; stop retrying it here.
            _finish(row, _Status.DEAD, "lease_expired")
            continue
        row.status = _Status.LEASED
        row.attempts += 1
        row.lease_token = uuid4()
        row.lease_expires_at = now + timedelta(seconds=lease_seconds)
        row.save(update_fields=["status", "attempts", "lease_token", "lease_expires_at"])
        event = row.event
        claimed.append(Delivery(row.lease_token, row.attempts, event.event_id, event.kind, event.actor_id,
                                event.workspace_id, event.project_id, event.source_workspace_id,
                                event.source_project_id, event.item_id, event.version, tuple(event.changed_fields)))
    return tuple(claimed)


def _finish(row, status, error=""):
    row.status = status
    row.last_error = error
    row.lease_token = row.lease_expires_at = None
    row.delivered_at = timezone.now() if status == _Status.DELIVERED else None
    row.save(update_fields=["status", "last_error", "lease_token", "lease_expires_at", "delivered_at"])


def _leased(event_id, lease_token):
    row = OutboxDelivery.objects.select_for_update().filter(
        event__event_id=event_id, lease_token=lease_token, status=_Status.LEASED).first()
    if row is None:
        raise LeaseLost("Delivery lease is no longer held")
    return row


@transaction.atomic
def acknowledge(event_id, lease_token):
    _finish(_leased(event_id, lease_token), _Status.DELIVERED)


@transaction.atomic
def fail(event_id, lease_token, error_code):
    """Back off and retry, or stop after MAX_ATTEMPTS. Takes a short code, never a message or payload."""
    if not isinstance(error_code, str) or not _ERROR_CODE.fullmatch(error_code):
        raise ValidationError("Expected a short lowercase error code")
    row = _leased(event_id, lease_token)
    if row.attempts >= MAX_ATTEMPTS:
        return _finish(row, _Status.DEAD, error_code)
    row.available_at = timezone.now() + timedelta(seconds=min(_BASE_DELAY * 2 ** (row.attempts - 1), _MAX_DELAY))
    row.save(update_fields=["available_at"])
    _finish(row, _Status.PENDING, error_code)


@transaction.atomic
def revive(event_id):
    """Give one dead delivery a fresh set of attempts after its cause is fixed."""
    updated = OutboxDelivery.objects.filter(event__event_id=event_id, status=_Status.DEAD).update(
        status=_Status.PENDING, attempts=0, available_at=timezone.now(), last_error="")
    if updated != 1:
        raise LeaseLost("Delivery is not dead")


def health():
    """Aggregate counts only, safe for a status page."""
    counts = dict.fromkeys(_Status.values, 0)
    counts.update(OutboxDelivery.objects.values_list("status").annotate(total=Count("pk")))
    oldest = OutboxDelivery.objects.filter(status__in=_OPEN).aggregate(at=Min("event__recorded_at"))["at"]
    return {**counts, "oldest_open": oldest}
