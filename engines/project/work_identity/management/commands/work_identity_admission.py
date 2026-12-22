# SPDX-License-Identifier: AGPL-3.0-only
from uuid import UUID

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from work_identity import admission


class Command(BaseCommand):
    help = "Allow or stop one Work account signing in with one Identity subject."

    def add_arguments(self, parser):
        actions = parser.add_subparsers(dest="action", required=True)
        admit = actions.add_parser("admit")
        admit.add_argument("--user", type=UUID, required=True)
        admit.add_argument("--issuer", required=True)
        admit.add_argument("--subject", required=True)
        actions.add_parser("revoke").add_argument("--user", type=UUID, required=True)

    def handle(self, *args, **options):
        if not getattr(settings, "WORK_IDENTITY_FIXTURE_ENABLED", False):
            raise CommandError("Work Identity fixture is disabled")
        try:
            if options["action"] == "admit":
                admission.admit(options["user"], options["issuer"], options["subject"])
                self.stdout.write("admitted")
            else:
                self.stdout.write(f"revoked, sessions ended: {admission.revoke(options['user'])}")
        except ValidationError as error:
            raise CommandError("; ".join(error.messages)) from error
