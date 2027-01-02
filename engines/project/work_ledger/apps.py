# SPDX-License-Identifier: AGPL-3.0-only
from django.apps import AppConfig

class WorkLedgerConfig(AppConfig):
    name = "work_ledger"

    def ready(self):
        from django.db.models.signals import pre_delete
        from plane.db.models import Issue
        pre_delete.connect(_forget_history, sender=Issue, dispatch_uid="work-forget-history")


def _forget_history(sender, instance, using, **_):
    """An item that is deleted for good takes its history along. The engine leaves those rows behind, and the database then refuses."""
    from plane.db.models import IssueActivity
    IssueActivity.all_objects.using(using).filter(issue_id=instance.pk).delete()
