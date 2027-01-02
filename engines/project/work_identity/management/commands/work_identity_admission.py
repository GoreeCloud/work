# SPDX-License-Identifier: AGPL-3.0-only
from uuid import UUID

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from work_identity import admission
from work_identity.models import IdentityAssociation


class Command(BaseCommand):
    help = "Say who may sign in to Work. Nobody else can, and a sign-in never makes an account."

    def add_arguments(self, parser):
        actions = parser.add_subparsers(dest="action", required=True)
        welcome = actions.add_parser("welcome", help="make the account of someone Identity knows, and let them in")
        welcome.add_argument("--name", required=True)
        welcome.add_argument("--issuer", required=True)
        welcome.add_argument("--subject", required=True)
        welcome.add_argument("--workspace", default="", help="join this workspace, or start it")
        welcome.add_argument("--time-zone", default="UTC")
        actions.add_parser("people", help="show everyone who has an account")
        admit = actions.add_parser("admit")
        admit.add_argument("--user", type=UUID, required=True)
        admit.add_argument("--issuer", required=True)
        admit.add_argument("--subject", required=True)
        actions.add_parser("revoke").add_argument("--user", type=UUID, required=True)

    def handle(self, *args, **options):
        if not getattr(settings, "WORK_IDENTITY_FIXTURE_ENABLED", False):
            raise CommandError("Work Identity fixture is disabled")
        try:
            if options["action"] == "welcome":
                person = admission.welcome(options["name"], options["issuer"], options["subject"],
                                           workspace=options["workspace"], time_zone=options["time_zone"])
                self.stdout.write(f"welcome {person.pk}")
            elif options["action"] == "people":
                for link in IdentityAssociation.objects.select_related("user").order_by("user__display_name"):
                    self.stdout.write(f"{link.user_id} {'may sign in' if link.enabled else 'stopped'} {link.user.display_name}")
            elif options["action"] == "admit":
                admission.admit(options["user"], options["issuer"], options["subject"])
                self.stdout.write("admitted")
            else:
                self.stdout.write(f"revoked, sessions ended: {admission.revoke(options['user'])}")
        except ValidationError as error:
            raise CommandError("; ".join(error.messages)) from error
