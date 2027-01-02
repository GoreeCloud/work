# SPDX-License-Identifier: AGPL-3.0-only
from uuid import uuid4

from django.conf import settings
from django.db import models
from django.utils import timezone


class CaptureReceipt(models.Model):
    # Deliberately no cascading foreign key: an item deletion must not allow replay.
    item_id = models.UUIDField(primary_key=True, editable=False)
    # Emptied once the item is gone: a blank digest still blocks replay but holds nothing derived from content.
    request_digest = models.CharField(max_length=64, blank=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)


class WorkEvent(models.Model):
    """Append-only audit fact, written in the same transaction as the item change.

    Holds identifiers, revisions and changed field *names* only, never task content.
    A database trigger rejects every update except clearing actor_id for erasure.
    """

    class Kind(models.TextChoices):
        CAPTURED = "item.captured"
        EDITED = "item.edited"
        PROMOTED = "item.promoted"
        IMPORTED = "item.imported"

    event_id = models.UUIDField(default=uuid4, unique=True, editable=False)
    kind = models.CharField(max_length=32, choices=Kind.choices)
    actor_id = models.UUIDField(null=True, db_index=True)
    workspace_id = models.UUIDField()
    project_id = models.UUIDField()
    source_workspace_id = models.UUIDField(null=True)
    source_project_id = models.UUIDField(null=True)
    item_id = models.UUIDField()
    prior_version = models.DateTimeField(null=True)
    version = models.DateTimeField()
    changed_fields = models.JSONField(default=list)
    recorded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["item_id", "id"], name="work_event_item_idx")]


class OutboxDelivery(models.Model):
    """Mutable delivery state for one event; kept apart from the immutable fact."""

    class Status(models.TextChoices):
        PENDING = "pending"
        LEASED = "leased"
        DELIVERED = "delivered"
        DEAD = "dead"

    event = models.OneToOneField(WorkEvent, on_delete=models.CASCADE, primary_key=True, related_name="delivery")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    attempts = models.PositiveSmallIntegerField(default=0)
    available_at = models.DateTimeField(default=timezone.now)
    lease_token = models.UUIDField(null=True)
    lease_expires_at = models.DateTimeField(null=True)
    delivered_at = models.DateTimeField(null=True)
    last_error = models.CharField(max_length=40, blank=True)

    class Meta:
        indexes = [models.Index(fields=["status", "available_at"], name="work_outbox_due_idx")]


class PersonalSpace(models.Model):
    """One private workspace and inbox per person. Work refuses everyone else, whatever memberships say."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, primary_key=True,
                                related_name="work_personal_space")
    workspace = models.OneToOneField("db.Workspace", on_delete=models.CASCADE, related_name="+")
    inbox = models.OneToOneField("db.Project", on_delete=models.CASCADE, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)


class SpaceArea(models.Model):
    """Whether a shared workspace belongs to family or to work. A personal space needs no row: it is always "you"."""

    class Area(models.TextChoices):
        FAMILY = "family"
        WORK = "work"

    workspace = models.OneToOneField("db.Workspace", on_delete=models.CASCADE, primary_key=True, related_name="+")
    area = models.CharField(max_length=6, choices=Area.choices)


class RateWindow(models.Model):
    """Request count for one subject in one window. The key is an HMAC, so no address or account is readable."""

    key = models.CharField(max_length=64, primary_key=True)
    window_start = models.BigIntegerField()
    expires_at = models.BigIntegerField(db_index=True)
    count = models.PositiveIntegerField()


class ImportedRecord(models.Model):
    """Which project or item came from which file, and what both looked like then. Holds no task text."""

    workspace_id = models.UUIDField()
    path = models.CharField(max_length=500)
    target_id = models.UUIDField()  # No foreign key: a deleted item must not be imported again.
    fingerprint = models.CharField(max_length=64)
    version = models.DateTimeField()
    imported_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["workspace_id", "path"], name="work_import_path_unique")]


class Preference(models.Model):
    """What one person chose for themselves. How Work looks is kept in the browser instead, one choice per device."""

    class Screenshots(models.TextChoices):
        BLOCK = "block"
        UNTIL_LEAVING = "leave"
        ALWAYS = "always"

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, primary_key=True,
                                related_name="work_preference")
    guide_step = models.PositiveSmallIntegerField(default=1)
    guide_ended_at = models.DateTimeField(null=True)
    next_tip = models.PositiveSmallIntegerField(default=1)  # One past the last tip means: seen them all.
    tips_on = models.BooleanField(default=True)
    time_zone = models.CharField(max_length=64, blank=True)  # Blank follows the device.
    screenshots = models.CharField(max_length=6, choices=Screenshots.choices, default=Screenshots.ALWAYS)


class PersonalArea(models.Model):
    """One person's own answer to "family or work?" for a shared workspace. It outranks SpaceArea, for them alone."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    workspace = models.ForeignKey("db.Workspace", on_delete=models.CASCADE, related_name="+")
    area = models.CharField(max_length=6, choices=SpaceArea.Area.choices)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "workspace"], name="work_personal_area_unique")]


class ProblemReport(models.Model):
    """What a person wrote about a fault. Only the operator's command reads it; no address in Work does."""

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+")
    wrong = models.CharField(max_length=200)
    before = models.TextField(max_length=4000, blank=True)
    details = models.JSONField(default=dict)  # Version, browser and screen size, or nothing at all.
    created_at = models.DateTimeField(auto_now_add=True)
