"""Gate records and the CI check (US-11.4, D13, D14).

A record `apps/quality/gates/<bundle hash>.json` says "this generator version was measured against
that predecessor and the verdict was this". It holds the baseline and candidate bundle hashes, the
package set hash, the reviewer versions, per-package scores and hard-rule results (no profile
text) and the verdict. A first record with no predecessor has `kind: baseline`: the version
already in use, no verdict.

`check(base_ref)` is the deterministic CI step (no AI, no secrets): an unchanged bundle passes; a
changed one needs a record for the new hash whose baseline hash is the base branch's bundle hash,
whose package set hash is the current one, and whose numbers (not its stored verdict) pass D13.
"""

import json
from pathlib import Path

from apps.quality import bundle as bundle_module
from apps.quality import comparison, evaluation

GATES_DIR = Path(__file__).resolve().parent / "gates"
RECORD_FORMAT = "gate-record/1"
BASELINE, GATE = "baseline", "gate"


class GateError(Exception):
    pass


def record_path(bundle_hash: str, directory: Path | None = None) -> Path:
    return (directory or GATES_DIR) / f"{bundle_hash}.json"


def _reviewer_versions(report: dict) -> dict:
    return {k: v["version"] for k, v in sorted(report["run"]["reviewer_components"].items())}


def _check_report_matches(report: dict, version: dict, who: str) -> None:
    """A report counts for a bundle only when it was made with exactly its components."""
    made_with = {
        key: part["content_hash"] for key, part in report["run"]["generator_components"].items()
    }
    expected = {part["key"]: part["content_hash"] for part in version["components"]}
    if made_with != expected:
        raise GateError(
            f"the {who} report was not made with this version's components "
            f"(bundle {version['hash'][:12]}): evaluate that checkout again"
        )


def _common(report: dict, version: dict) -> dict:
    return {
        "format": RECORD_FORMAT,
        "bundle_hash": version["hash"],
        "ai_model": version["ai_model"],
        "components": version["components"],
        "package_set_hash": report["run"]["package_set_hash"],
        "reviewer_components": _reviewer_versions(report),
        "reviewer_model": report["run"]["reviewer_model"],
    }


def build_record(candidate: dict, version: dict, baseline: dict | None, base_version: dict | None):
    """The record for `candidate` (a report made with bundle `version`). Without `baseline`
    it is a `baseline` record (no verdict). Raises GateError or ComparisonRefused."""
    _check_report_matches(candidate, version, "candidate")
    record = _common(candidate, version)
    if baseline is None:
        view = comparison.gate_view(candidate)
        problems = comparison.judge(view, view)["conditions"][0]
        if not problems["passed"]:
            raise GateError("the baseline run is not clean: " + "; ".join(problems["details"]))
        return {
            **record,
            "kind": BASELINE,
            "baseline_bundle_hash": None,
            "baseline": None,
            "candidate": view,
            "verdict": None,
        }
    _check_report_matches(baseline, base_version, "baseline")
    comparison.check_comparable(baseline, candidate)
    result = comparison.compare(baseline, candidate)
    return {
        **record,
        "kind": GATE,
        "baseline_bundle_hash": base_version["hash"],
        "baseline": comparison.gate_view(baseline),
        "candidate": comparison.gate_view(candidate),
        "verdict": {"passed": result["gate"]["passed"], "reasons": result["gate"]["reasons"]},
    }


def write_record(record: dict, directory: Path | None = None) -> Path:
    path = record_path(record["bundle_hash"], directory)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


def _load(bundle_hash: str, directory: Path | None) -> dict | None:
    path = record_path(bundle_hash, directory)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return {"format": "unreadable"}


def current_package_set_hash() -> str:
    return evaluation.package_set_hash(evaluation.select_packages((), ""))


def problems(
    current: dict, base: dict, directory: Path | None = None, package_set: str = ""
) -> list[str]:
    """What is missing for the gate (empty = pass). `current` and `base` are bundles."""
    if current["hash"] == base["hash"]:
        return []
    out = []
    new_command = (
        "uv run python manage.py evaluate_testset --output candidate.json  (this checkout), "
        "the same on the base checkout with --output baseline.json, then "
        "`uv run python manage.py compare_versions baseline.json candidate.json --output out` and "
        "`uv run python manage.py gate_record baseline.json candidate.json --base <base ref>`"
    )
    record = _load(current["hash"], directory)
    if record is None:
        out.append(
            f"the generator changed (bundle {base['hash'][:12]} → {current['hash'][:12]}) and "
            f"there is no record apps/quality/gates/{current['hash']}.json. Run: {new_command}"
        )
    else:
        out += _record_problems(record, current, base, package_set or current_package_set_hash())
    base_record = _load(base["hash"], directory)
    if base_record is None:
        out.append(
            f"the base version has no record apps/quality/gates/{base['hash']}.json: add a "
            "`baseline` one from a run of the base checkout: "
            "`uv run python manage.py gate_record --baseline-only baseline.json`"
        )
    return out


def _record_problems(record: dict, current: dict, base: dict, package_set: str) -> list[str]:
    where = f"apps/quality/gates/{current['hash']}.json"
    if record.get("format") != RECORD_FORMAT or record.get("kind") != GATE:
        return [f"{where} is not a gate record (kind {record.get('kind')!r}): run gate_record"]
    out = []
    if record.get("bundle_hash") != current["hash"]:
        out.append(f"{where} is for another bundle hash")
    if record.get("baseline_bundle_hash") != base["hash"]:
        out.append(
            f"{where} compares with {str(record.get('baseline_bundle_hash'))[:12]}, but the base "
            f"branch is {base['hash'][:12]}: evaluate and compare against the current base"
        )
    if record.get("package_set_hash") != package_set:
        out.append(f"{where} was measured on another package set: the set changed, measure again")
    try:
        verdict = comparison.judge(record["baseline"], record["candidate"])
    except (KeyError, TypeError, AttributeError):
        return [*out, f"{where} has no usable per-package numbers"]
    if not verdict["passed"]:
        out.append(f"{where}: the gate is not passed: " + "; ".join(verdict["reasons"]))
    elif not (record.get("verdict") or {}).get("passed"):
        out.append(f"{where}: its stored verdict does not match its numbers: record it again")
    return out


def check(base_ref: str, directory: Path | None = None) -> list[str]:
    current = bundle_module.bundle()
    base = bundle_module.bundle(base_ref)
    if current["hash"] == base["hash"]:
        return []
    return problems(current, base, directory)
