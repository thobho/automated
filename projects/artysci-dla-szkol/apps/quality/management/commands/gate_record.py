from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.quality import bundle, comparison, gate
from apps.quality.management.commands.compare_versions import load_report


class Command(BaseCommand):
    help = (
        "Write apps/quality/gates/<bundle hash>.json for the version in this checkout from its "
        "evaluation report: `gate_record baseline.json candidate.json --base origin/main`, or "
        "`gate_record --baseline-only report.json` for the version already in use (no verdict). "
        "No profile texts are stored."
    )

    def add_arguments(self, parser):
        parser.add_argument("baseline", nargs="?", type=Path, help="report of the base version")
        parser.add_argument("candidate", nargs="?", type=Path, help="report of this checkout")
        parser.add_argument("--base", default="origin/main", help="git ref of the base version")
        parser.add_argument("--baseline-only", type=Path, metavar="REPORT")

    def handle(self, *args, **options):
        try:
            version = bundle.bundle()
            if options["baseline_only"]:
                record = gate.build_record(
                    load_report(options["baseline_only"]), version, None, None
                )
            elif options["baseline"] and options["candidate"]:
                record = gate.build_record(
                    load_report(options["candidate"]),
                    version,
                    load_report(options["baseline"]),
                    bundle.bundle(options["base"]),
                )
            else:
                raise CommandError("give <baseline.json> <candidate.json> or --baseline-only")
        except (gate.GateError, bundle.BundleError, comparison.ComparisonRefused) as exc:
            raise CommandError(str(exc)) from None
        path = gate.write_record(record)
        verdict = record["verdict"]
        if verdict is None:
            state = "baseline (no verdict)"
        elif verdict["passed"]:
            state = "PASSED"
        else:
            state = "NOT PASSED: " + "; ".join(verdict["reasons"])
        self.stdout.write(f"{path}: {state}")
