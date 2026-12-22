# SPDX-License-Identifier: AGPL-3.0-only
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from work_ledger import recovery


class Command(BaseCommand):
    help = "Create, check or restore a complete Work backup. Archives are not encrypted."
    requires_migrations_checks = False
    requires_system_checks = []

    def add_arguments(self, parser):
        actions = parser.add_subparsers(dest="action", required=True)
        for name, text in (("create", "write a new backup folder"), ("verify", "check a folder without restoring it"),
                           ("restore", "load a folder into an empty database")):
            action = actions.add_parser(name, help=text)
            action.add_argument("folder")
            action.add_argument("--pg-bin", help="directory holding pg_dump and pg_restore")
            if name == "restore":
                action.add_argument("--keep-links", action="store_true",
                                    help="leave Identity links as they were at backup time, including any revoked since")

    def handle(self, *args, **options):
        if not getattr(settings, "WORK_ITEM_CORE_FIXTURE_ENABLED", False):
            raise CommandError("Work core fixture is disabled")
        action, folder, tools = options["action"], options["folder"], {"bin_dir": options["pg_bin"]}
        try:
            if action == "restore":
                for name, value in recovery.restore(folder, keep_links=options["keep_links"], **tools).items():
                    self.stdout.write(f"{name}={value}")
                self.stdout.write("restored and matched")
                return
            manifest = getattr(recovery, action)(folder, **tools)
        except recovery.RecoveryError as error:
            raise CommandError(str(error)) from error
        self.stdout.write(f"created_at={manifest['created_at']}")
        self.stdout.write(f"tables={len(manifest['tables'])} rows={sum(t['rows'] for t in manifest['tables'].values())}")
        self.stdout.write("created" if action == "create" else "intact")
