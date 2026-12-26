# SPDX-License-Identifier: AGPL-3.0-only
from uuid import UUID

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from plane.db.models import Workspace

from work_ledger.models import PersonalSpace, SpaceArea


class Command(BaseCommand):
    help = "Show a shared workspace under Family or under Work. Changes no task and nobody's access."

    def add_arguments(self, parser):
        parser.add_argument("workspace", type=UUID)
        parser.add_argument("area", choices=SpaceArea.Area.values)

    def handle(self, *args, **options):
        if not getattr(settings, "WORK_ITEM_CORE_FIXTURE_ENABLED", False):
            raise CommandError("Work core fixture is disabled")
        workspace = Workspace.objects.filter(pk=options["workspace"]).first()
        if workspace is None:
            raise CommandError("No such workspace")
        if PersonalSpace.objects.filter(workspace=workspace).exists():
            raise CommandError("A personal space always belongs to its person")
        SpaceArea.objects.update_or_create(workspace=workspace, defaults={"area": options["area"]})
        self.stdout.write(f"area={options['area']}")
