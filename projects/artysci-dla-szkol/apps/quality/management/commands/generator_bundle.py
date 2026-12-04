import json

from django.core.management.base import BaseCommand, CommandError

from apps.quality import bundle


class Command(BaseCommand):
    help = (
        "Print the generator version: one hash over the generator components (instructions, "
        "schema, validator) and the pinned default AI_MODEL, with its parts. --ref hashes the "
        "same files as they are in a git ref."
    )

    def add_arguments(self, parser):
        parser.add_argument("--ref", help="a git ref (e.g. origin/main) instead of the checkout")
        parser.add_argument("--json", action="store_true", help="print JSON")

    def handle(self, *args, **options):
        try:
            data = bundle.bundle(options["ref"])
        except bundle.BundleError as exc:
            raise CommandError(str(exc)) from None
        if options["json"]:
            self.stdout.write(json.dumps(data, indent=2))
            return
        self.stdout.write(f"bundle {data['hash']}")
        for part in data["components"]:
            self.stdout.write(f"  {part['key']} v{part['version']} {part['content_hash'][:12]}")
        self.stdout.write(f"  ai_model {data['ai_model']}")
