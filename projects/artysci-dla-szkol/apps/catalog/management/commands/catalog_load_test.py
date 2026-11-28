from django.core.management.base import BaseCommand, CommandError

from apps.catalog import fake, loadtest


class Command(BaseCommand):
    help = (
        "Load test of /artysci/: a seeded mix of filters, text search and pages. Prints count, "
        "p50, p95 and max; exits 1 when p95 reaches the threshold (dev/test settings only; fill "
        "the database first with catalog_fake_entries --count 10000)."
    )

    def add_arguments(self, parser):
        parser.add_argument("--threshold-ms", type=float, default=loadtest.DEFAULT_THRESHOLD_MS)
        parser.add_argument("--repeat", type=int, default=loadtest.DEFAULT_REPEAT)
        parser.add_argument("--seed", type=int, default=0)

    def handle(self, *args, **options):
        reason = fake.refusal_reason()
        if reason is not None:  # the requests write analytics events: never on a real database
            raise CommandError(reason.replace("catalog_fake_entries", "catalog_load_test"))
        report = loadtest.run(
            threshold_ms=options["threshold_ms"], repeat=options["repeat"], seed=options["seed"]
        )
        self.stdout.write(report.render())
        broken = loadtest.unexpected(report)
        if broken:
            raise CommandError(f"Unexpected status {broken[0].status} for {broken[0].url}")
        if not report.passed:
            raise CommandError(f"p95 {report.p95:.0f} ms is not below {report.threshold_ms:.0f} ms")
