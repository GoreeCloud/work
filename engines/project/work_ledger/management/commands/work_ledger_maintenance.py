# SPDX-License-Identifier: AGPL-3.0-only
from uuid import UUID

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from work_ledger import outbox, retention


class Command(BaseCommand):
    help = "Report ledger retention work, or perform it with --apply. Prints counts only."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true", help="change data; the default only counts")
        parser.add_argument("--deleted-days", type=int, default=30, help="grace before a deleted item's digest is blanked")
        parser.add_argument("--event-days", type=int, default=365, help="retention for delivered events (minimum 30)")
        parser.add_argument("--forget-actor", type=UUID, help="detach this account ID from its audit events")

    def handle(self, *args, **options):
        if not getattr(settings, "WORK_ITEM_CORE_FIXTURE_ENABLED", False):
            raise CommandError("Work core fixture is disabled")
        apply = options["apply"]
        try:
            results = {
                "receipts_minimized": retention.minimize_receipts(deleted_days=options["deleted_days"], apply=apply),
                "events_pruned": retention.prune_events(older_than_days=options["event_days"], apply=apply),
            }
            if options["forget_actor"]:
                results["events_detached"] = retention.forget_actor(options["forget_actor"], apply=apply)
        except ValidationError as error:
            raise CommandError("; ".join(error.messages)) from error
        self.stdout.write("mode=" + ("apply" if apply else "dry-run"))
        for name, value in {**results, **outbox.health()}.items():
            self.stdout.write(f"{name}={value}")
