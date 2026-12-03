import os

from django.core.management.base import BaseCommand, CommandError

from apps.accounts import testdata


class Command(BaseCommand):
    help = (
        "Delete test accounts left in a dev database (e2e-*, limit*, nNN, fake-* at "
        "example.invalid) with their artists, pages, inquiries and files, then rebuild the "
        "catalog. Seed, demo, testset and admin accounts are never touched. Refuses on prod."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run", action="store_true", help="Print the counts and delete nothing."
        )

    def handle(self, *args, **options):
        if os.environ.get("DJANGO_SETTINGS_MODULE") == "config.settings.prod":
            raise CommandError("purge_test_data refuses to run under config.settings.prod.")
        report = testdata.purge_test_data(dry_run=options["dry_run"])
        for line in report.lines():
            self.stdout.write(line)
