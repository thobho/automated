"""Version comparison and the quality gate (US-11.4, D13). Pure functions over two JSON reports
of `evaluation-report/3` (T43 and T44); no database, no network, no AI.

    result = compare(baseline_report, candidate_report)   # ComparisonRefused when not comparable
    result["gate"]["passed"]                              # the D13 verdict, every condition listed

The gate (D13, no other thresholds): every candidate package ended `gotowa` with no hard finding
and a score; the overall mean of the candidate is at least the baseline's (both rounded to 2
decimals); no dimension is lower by more than 0.3. The overall mean is the mean of the six
dimension means. Page metrics, expectations and cost are shown and do not decide.

`gate_view(report)` is the compact form (per-package scores and hard-rule results, no texts)
that `gate_record` stores; `judge(baseline_view, candidate_view)` recomputes the verdict from
those numbers alone, which is what `gate_check` does in CI.
"""

import json
from decimal import ROUND_HALF_UP, Decimal

from apps.quality.reviewer import DIMENSIONS

MAX_DROP = Decimal("0.3")  # D13: no dimension may fall by more than this
READY = "ready"
COMPLETE = "complete"
OK = "ok"


class ComparisonRefused(Exception):
    """The two reports are not comparable. The message says why."""


def _round2(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


# --- compact view and the verdict ---------------------------------------------------------------


def gate_view(report: dict) -> dict:
    """What the verdict needs from a report: the run state and, per package, the generation
    status, the hard findings (rule and path), the review status and the six scores."""
    packages = {}
    for item in report["packages"]:
        packages[item["slug"]] = {
            "status": item["generation"]["status"],
            "hard": [
                {"rule": f.get("rule", ""), "path": f.get("path", "")}
                for f in item["validator"].get("hard", [])
            ],
            "review_status": item["review"]["status"],
            "scores": {name: item["review"]["scores"].get(name) for name in DIMENSIONS},
        }
    return {
        "run_status": report["run"]["status"],
        "expected": sorted(report["run"]["packages"]),
        "packages": packages,
    }


def _means(view: dict) -> dict[str, Decimal | None]:
    out = {}
    for name in DIMENSIONS:
        values = [
            p["scores"][name]
            for p in view["packages"].values()
            if p["review_status"] == OK and p["scores"].get(name) is not None
        ]
        out[name] = Decimal(sum(values)) / len(values) if values else None
    return out


def _overall(means: dict) -> Decimal | None:
    values = list(means.values())
    return None if any(v is None for v in values) else sum(values) / len(values)


def _fmt(value) -> str:
    return "-" if value is None else f"{_round2(Decimal(value))}"


def _incomplete_reasons(view: dict, who: str) -> list[str]:
    reasons = []
    if view["run_status"] != COMPLETE:
        reasons.append(f"{who}: the run is incomplete (status {view['run_status']})")
    missing = sorted(set(view["expected"]) - set(view["packages"]))
    if missing:
        reasons.append(f"{who}: no result for {', '.join(missing)}")
    return reasons


def judge(baseline: dict, candidate: dict) -> dict:
    """The D13 verdict from two compact views: `{passed, conditions, reasons, means}`.
    Each condition is `{id, passed, text, details}`; `reasons` lists what failed."""
    conditions = []

    # 1. The candidate is complete and every package is clean.
    problems = _incomplete_reasons(candidate, "candidate") + _incomplete_reasons(
        baseline, "baseline"
    )
    for slug, package in sorted(candidate["packages"].items()):
        if package["status"] != READY:
            problems.append(f"{slug}: generation ended {package['status']}, not gotowa")
        for finding in package["hard"]:
            problems.append(f"{slug}: hard finding {finding['rule']} at {finding['path']}")
        if package["review_status"] != OK:
            problems.append(f"{slug}: brak oceny (no review score)")
    for slug, package in sorted(baseline["packages"].items()):
        if package["review_status"] != OK:
            problems.append(f"baseline {slug}: brak oceny (no review score)")
    conditions.append(
        {
            "id": "clean",
            "passed": not problems,
            "text": "every candidate package is gotowa, scored, with no hard finding",
            "details": problems or ["all packages clean"],
        }
    )

    base_means, cand_means = _means(baseline), _means(candidate)
    base_overall, cand_overall = _overall(base_means), _overall(cand_means)

    # 2. Overall mean not lower (compared after rounding to 2 decimals).
    if base_overall is None or cand_overall is None:
        overall_ok, overall_text = False, "no score in one of the versions"
    else:
        overall_ok = _round2(cand_overall) >= _round2(base_overall)
        overall_text = f"baseline {_fmt(base_overall)}, candidate {_fmt(cand_overall)}"
    conditions.append(
        {
            "id": "overall",
            "passed": overall_ok,
            "text": "overall mean of the candidate is at least the baseline's",
            "details": [overall_text],
        }
    )

    # 3. No dimension lower by more than 0.3.
    dim_details, dim_failed = [], []
    for name in DIMENSIONS:
        base, cand = base_means[name], cand_means[name]
        if base is None or cand is None:
            dim_failed.append(f"{name}: no score in one of the versions")
            continue
        drop = _round2(base) - _round2(cand)
        line = f"{name}: baseline {_fmt(base)}, candidate {_fmt(cand)}, drop {drop}"
        dim_details.append(line)
        if drop > MAX_DROP:
            dim_failed.append(f"{line} (more than {MAX_DROP})")
    conditions.append(
        {
            "id": "dimensions",
            "passed": not dim_failed,
            "text": f"no dimension is lower by more than {MAX_DROP}",
            "details": dim_failed or dim_details,
        }
    )

    reasons = [d for c in conditions if not c["passed"] for d in c["details"]]
    return {
        "passed": all(c["passed"] for c in conditions),
        "conditions": conditions,
        "reasons": reasons,
        "means": {
            "baseline": {
                "overall": _fmt(base_overall),
                **{n: _fmt(v) for n, v in base_means.items()},
            },
            "candidate": {
                "overall": _fmt(cand_overall),
                **{n: _fmt(v) for n, v in cand_means.items()},
            },
        },
    }


# --- comparing two reports ---------------------------------------------------------------------


def _reviewer_versions(report: dict) -> dict:
    return {
        key: part["version"] for key, part in sorted(report["run"]["reviewer_components"].items())
    }


def check_comparable(baseline: dict, candidate: dict) -> None:
    refusals = []
    for name, report in (("baseline", baseline), ("candidate", candidate)):
        if not str(report.get("format", "")).startswith("evaluation-report/"):
            refusals.append(f"{name} is not an evaluation report")
    if refusals:
        raise ComparisonRefused("; ".join(refusals))
    base_run, cand_run = baseline["run"], candidate["run"]
    if base_run["package_set_hash"] != cand_run["package_set_hash"]:
        refusals.append("the package sets differ (package set hash)")
    if baseline["run"]["reviewer_components"] != candidate["run"]["reviewer_components"]:
        refusals.append(
            f"the reviewer components differ ({_reviewer_versions(baseline)} vs "
            f"{_reviewer_versions(candidate)})"
        )
    if base_run["reviewer_model"] != cand_run["reviewer_model"]:
        refusals.append(
            f"the reviewer model differs ({base_run['reviewer_model']} vs "
            f"{cand_run['reviewer_model']})"
        )
    if refusals:
        raise ComparisonRefused("not comparable: " + "; ".join(refusals))


def _finding_keys(item: dict) -> set:
    return {(f.get("rule", ""), f.get("path", "")) for f in item["validator"].get("hard", [])}


def _expectation_keys(item: dict) -> set:
    return {
        (e["kind"], json.dumps(e.get("detail"), sort_keys=True, ensure_ascii=False))
        for e in item["expectations"]
        if not e["passed"]
    }


def _problem_counts(item: dict) -> dict[str, int]:
    counts: dict[str, int] = {}
    for problem in item["review"]["problems"]:
        counts[problem["dimension"]] = counts.get(problem["dimension"], 0) + 1
    return counts


def _page_problem_keys(item: dict) -> set:
    review = ((item.get("page_metrics") or {}).get("screenshot_review")) or {}
    return {
        (width, p["kind"], p["place"])
        for width, viewport in (review.get("viewports") or {}).items()
        for p in viewport["problems"]
    }


def _count_diff(base: dict, cand: dict) -> tuple[dict, dict]:
    new = {k: cand[k] - base.get(k, 0) for k in cand if cand[k] > base.get(k, 0)}
    fixed = {k: base[k] - cand.get(k, 0) for k in base if base[k] > cand.get(k, 0)}
    return new, fixed


def _set_diff(base: set, cand: set) -> tuple[list, list]:
    return sorted(cand - base), sorted(base - cand)


def package_errors(base: dict, cand: dict) -> dict:
    """New (only in the candidate) and fixed (only in the baseline) errors of one package."""
    new_f, fixed_f = _set_diff(_finding_keys(base), _finding_keys(cand))
    new_e, fixed_e = _set_diff(_expectation_keys(base), _expectation_keys(cand))
    new_p, fixed_p = _set_diff(_page_problem_keys(base), _page_problem_keys(cand))
    new_r, fixed_r = _count_diff(_problem_counts(base), _problem_counts(cand))
    return {
        "new": {
            "findings": [{"rule": r, "path": p} for r, p in new_f],
            "expectations": [{"kind": k, "detail": json.loads(d)} for k, d in new_e],
            "reviewer_problems": new_r,
            "page_problems": [{"viewport": w, "kind": k, "place": p} for w, k, p in new_p],
        },
        "fixed": {
            "findings": [{"rule": r, "path": p} for r, p in fixed_f],
            "expectations": [{"kind": k, "detail": json.loads(d)} for k, d in fixed_e],
            "reviewer_problems": fixed_r,
            "page_problems": [{"viewport": w, "kind": k, "place": p} for w, k, p in fixed_p],
        },
    }


def _page_numbers(item: dict) -> dict:
    metrics = item.get("page_metrics")
    if not metrics:
        return {"axe": None, "lighthouse": None}
    axe = {
        width: (sum(result["by_impact"].values()) if result.get("status") == OK else None)
        for width, result in (metrics.get("axe") or {}).items()
    }
    lighthouse = metrics.get("lighthouse") or {}
    return {
        "axe": axe,
        "lighthouse": (
            {"performance": lighthouse["performance"], "lcp_ms": lighthouse["lcp_ms"]}
            if lighthouse.get("status") == OK
            else None
        ),
    }


def _empty(errors: dict) -> bool:
    return not any(errors[side][kind] for side in ("new", "fixed") for kind in errors[side])


def _mean_table(base_view: dict, cand_view: dict) -> dict:
    base, cand = _means(base_view), _means(cand_view)
    table = {}
    for name, b, c in [(n, base[n], cand[n]) for n in DIMENSIONS] + [
        ("overall", _overall(base), _overall(cand))
    ]:
        diff = None if b is None or c is None else _round2(c) - _round2(b)
        table[name] = {
            "baseline": _fmt(b),
            "candidate": _fmt(c),
            "difference": f"{diff}" if diff is not None else "-",
        }
    return table


def compare(baseline: dict, candidate: dict) -> dict:
    """The comparison of two reports (see the module doc). Raises ComparisonRefused."""
    check_comparable(baseline, candidate)
    base_pkgs = {p["slug"]: p for p in baseline["packages"]}
    cand_pkgs = {p["slug"]: p for p in candidate["packages"]}
    base_view, cand_view = gate_view(baseline), gate_view(candidate)
    packages = []
    for slug in sorted(set(base_pkgs) | set(cand_pkgs)):
        base, cand = base_pkgs.get(slug), cand_pkgs.get(slug)
        entry = {"slug": slug, "in_baseline": base is not None, "in_candidate": cand is not None}
        if base and cand:
            errors = package_errors(base, cand)
            entry["errors"] = None if _empty(errors) else errors
            entry["scores"] = {
                "baseline": base["review"]["scores"],
                "candidate": cand["review"]["scores"],
            }
        entry["page"] = {
            "baseline": _page_numbers(base) if base else None,
            "candidate": _page_numbers(cand) if cand else None,
        }
        entry["cost_usd"] = {
            "baseline": base["cost_usd"] if base else None,
            "candidate": cand["cost_usd"] if cand else None,
        }
        entry["duration_ms"] = {
            "baseline": base["duration_ms"] if base else None,
            "candidate": cand["duration_ms"] if cand else None,
        }
        packages.append(entry)

    def total(report, field):
        return str(sum((Decimal(p[field]) for p in report["packages"]), Decimal(0)))

    return {
        "format": "version-comparison/1",
        "baseline": _run_info(baseline),
        "candidate": _run_info(candidate),
        "means": _mean_table(base_view, cand_view),
        "gate": judge(base_view, cand_view),
        "packages": packages,
        "totals": {
            "cost_usd": {
                "baseline": total(baseline, "cost_usd"),
                "candidate": total(candidate, "cost_usd"),
            },
            "duration_ms": {
                "baseline": sum(p["duration_ms"] for p in baseline["packages"]),
                "candidate": sum(p["duration_ms"] for p in candidate["packages"]),
            },
        },
    }


def _run_info(report: dict) -> dict:
    run = report["run"]
    return {
        "run_id": run["id"],
        "status": run["status"],
        "generator_components": {
            key: part["version"] for key, part in sorted(run["generator_components"].items())
        },
        "generator_model": run["generator_model"],
        "reviewer_model": run["reviewer_model"],
        "package_set_hash": run["package_set_hash"],
    }
