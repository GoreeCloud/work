# SPDX-License-Identifier: AGPL-3.0-only
import json
from collections import Counter
from uuid import UUID

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from plane.db.models import User

from work_core.task_files import TaskFilesError, read_folder
from work_core.task_import import TaskImportError, compare, import_plan


class Command(BaseCommand):
    help = "Read a copy of the Markdown Task Projects folder and bring it into a workspace. Never changes the files."

    def add_arguments(self, parser):
        actions = parser.add_subparsers(dest="action", required=True)
        for name, text in (("plan", "read the folder and report; no database"),
                           ("trial", "import, check that everything matches, then undo it"),
                           ("apply", "import, or bring in what changed since last time"),
                           ("compare", "list differences between the folder and the workspace")):
            action = actions.add_parser(name, help=text)
            action.add_argument("folder")
            action.add_argument("--decisions", help="JSON file settling what the task files leave open")
            if name == "plan":
                action.add_argument("--list", action="store_true", help="also show every task")
            else:
                action.add_argument("--user", type=UUID, required=True)
                action.add_argument("--workspace", type=UUID, required=True)

    def _lines(self, label, values):
        for value in values:
            self.stdout.write(f"{label}: {value}")

    def handle(self, *args, **options):
        if not getattr(settings, "WORK_ITEM_CORE_FIXTURE_ENABLED", False):
            raise CommandError("Work core fixture is disabled")
        try:
            decisions = None
            if options["decisions"]:
                with open(options["decisions"], encoding="utf-8") as file:
                    decisions = json.load(file)
            plan = read_folder(options["folder"], decisions)
        except (OSError, ValueError, TaskFilesError) as error:
            raise CommandError(str(error)) from error
        self.stdout.write(f"projects={len(plan.projects)} tasks={len(plan.tasks)}")
        if options["action"] == "plan":
            return self._report(plan, options["list"])
        actor = User.objects.filter(pk=options["user"]).first()
        try:
            if options["action"] == "compare":
                differences = compare(actor, options["workspace"], plan)
                self._lines("differs", differences)
                if differences:
                    raise CommandError(f"{len(differences)} differences")
                return self.stdout.write("matches")
            with transaction.atomic():
                result = import_plan(actor, options["workspace"], plan)
                if options["action"] == "trial":
                    transaction.set_rollback(True)
        except TaskImportError as error:
            self._lines("problem", error.reasons)
            raise CommandError("nothing was imported") from error
        except PermissionDenied as error:
            raise CommandError(str(error)) from error
        self.stdout.write(f"created={len(result.created)} updated={len(result.updated)} unchanged={len(result.unchanged)}")
        self._lines("changed in Work, left alone", result.kept)
        self._lines("no longer in the folder", result.missing)
        self.stdout.write("trial matched; nothing was kept" if options["action"] == "trial" else "imported and matched")

    def _report(self, plan, every):
        for name in ("status", "priority"):
            counts = Counter(getattr(task, name) or "undecided" for task in plan.tasks)
            self.stdout.write(f"{name}: " + ", ".join(f"{key}={counts[key]}" for key in sorted(counts)))
        if every:
            self._lines("task", (f"{task.id} | {task.status} | {task.priority} | {task.due or '-'} | {task.title}"
                                 for task in plan.tasks))
        self._lines("note", plan.notes)
        self._lines("problem", plan.problems)
        if plan.problems:
            raise CommandError(f"{len(plan.problems)} problems to settle before importing")
        self.stdout.write("ready to import")
