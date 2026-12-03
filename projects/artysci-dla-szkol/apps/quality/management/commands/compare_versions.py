import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.quality import comparison, comparison_render


def load_report(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise CommandError(f"{path}: not a readable JSON report ({exc})") from None


class Command(BaseCommand):
    help = (
        "Compare two evaluation reports (baseline, candidate) of the whole test set: score "
        "differences, new and fixed errors, page metrics, the D13 gate verdict. Writes "
        "comparison.json, comparison.md and comparison.html to --output. No AI, no network."
    )

    def add_arguments(self, parser):
        parser.add_argument("baseline", type=Path)
        parser.add_argument("candidate", type=Path)
        parser.add_argument("--output", type=Path, required=True)
        parser.add_argument(
            "--screenshots",
            nargs=2,
            type=Path,
            metavar=("BASELINE_DIR", "CANDIDATE_DIR"),
            help="folders with <slug>-<width>.png (from measure_testset_pages)",
        )

    def handle(self, *args, **options):
        baseline, candidate = load_report(options["baseline"]), load_report(options["candidate"])
        try:
            result = comparison.compare(baseline, candidate)
        except comparison.ComparisonRefused as exc:
            raise CommandError(str(exc)) from None
        shots = {}
        if options["screenshots"]:
            slugs = [p["slug"] for p in result["packages"]]
            shots = comparison_render.find_shots(*options["screenshots"], slugs)
        files = comparison_render.write_all(options["output"], result, baseline, candidate, shots)
        self.stdout.write(comparison_render.markdown(result))
        self.stdout.write("written: " + ", ".join(str(f) for f in files))
