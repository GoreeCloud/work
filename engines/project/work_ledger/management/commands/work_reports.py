# SPDX-License-Identifier: AGPL-3.0-only
from uuid import UUID

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from work_ledger.models import ProblemReport


def plain(text):
    """What a person typed must not be able to steer the operator's terminal."""
    return "".join(ch if ch.isprintable() or ch == "\n" else "�" for ch in text)


class Command(BaseCommand):
    help = "List, read or delete the problem reports that people sent. This command is the only way to read them."

    def add_arguments(self, parser):
        parser.add_argument("action", choices=("list", "show", "delete"))
        parser.add_argument("report", type=UUID, nargs="?")

    def handle(self, *args, **options):
        if not getattr(settings, "WORK_ITEM_CORE_FIXTURE_ENABLED", False):
            raise CommandError("Work core fixture is disabled")
        reports = ProblemReport.objects.select_related("user").order_by("created_at")
        if options["action"] == "list":
            for report in reports:
                self.stdout.write(f"{report.pk}  {report.created_at:%Y-%m-%d %H:%M}  {plain(report.wrong)}")
            self.stdout.write(f"reports={len(reports)}")
            return
        report = reports.filter(pk=options["report"]).first()
        if report is None:
            raise CommandError("No such report")
        if options["action"] == "delete":
            report.delete()
            self.stdout.write("deleted=1")
            return
        who = (report.user.display_name or report.user.email) if report.user else "someone who is gone"
        self.stdout.write(plain(f"From: {who}\nSent: {report.created_at:%Y-%m-%d %H:%M} UTC\nWhat went wrong: {report.wrong}\n"
                                f"Before it happened: {report.before or '-'}"))
        for name, value in report.details.items():
            self.stdout.write(plain(f"{name.capitalize()}: {value}"))
