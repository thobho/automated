from django.core.management.base import BaseCommand, CommandError

from apps.quality import bundle, gate


class Command(BaseCommand):
    help = (
        "CI check: compare the generator bundle hash of this checkout with a base ref. Unchanged "
        "passes; changed needs a passing gate record for the new hash (no AI, no secrets)."
    )

    def add_arguments(self, parser):
        parser.add_argument("--base", required=True, help="git ref of the base branch")

    def handle(self, *args, **options):
        try:
            problems = gate.check(options["base"])
        except bundle.BundleError as exc:
            raise CommandError(str(exc)) from None
        if problems:
            for line in problems:
                self.stderr.write(f"- {line}")
            raise CommandError("generator gate failed: the generator changed without a passed gate")
        self.stdout.write("generator gate: ok")
