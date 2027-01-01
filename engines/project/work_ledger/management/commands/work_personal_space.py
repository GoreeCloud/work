# SPDX-License-Identifier: AGPL-3.0-only
from uuid import UUID

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import IntegrityError

from work_core.personal import replace_space, restore_space, space_state


class Command(BaseCommand):
    help = "Show, restore or replace one person's deleted personal space. Prints counts and dates only."

    def add_arguments(self, parser):
        parser.add_argument("action", choices=("status", "restore", "replace"))
        parser.add_argument("--user", type=UUID, required=True, help="account ID")
        parser.add_argument("--apply", action="store_true", help="change data; the default only shows what would happen")

    def handle(self, *args, **options):
        user, action = get_user_model().objects.filter(pk=options["user"]).first(), options["action"]
        try:
            if user is None:
                raise ValidationError("No such account")
            state = space_state(user)
            if action != "status" and options["apply"]:
                count = (restore_space if action == "restore" else replace_space)(user)
                self.stdout.write("mode=apply")
                self.stdout.write(f"{'items_restored' if action == 'restore' else 'items_left_deleted'}={count}")
                state = space_state(user)
            elif action != "status":
                self.stdout.write("mode=dry-run")
        except (ValidationError, PermissionDenied) as error:
            raise CommandError("; ".join(getattr(error, "messages", [str(error)]))) from error
        except IntegrityError:
            raise CommandError("Something newer is in the way, so nothing was changed") from None
        self.stdout.write(f"state={state.state}")
        if state.deleted_at:
            self.stdout.write(f"deleted_at={state.deleted_at.isoformat()}")
            self.stdout.write(f"gone_for_good_at={state.gone_for_good_at.isoformat()}")
            self.stdout.write(f"items={state.items}")
