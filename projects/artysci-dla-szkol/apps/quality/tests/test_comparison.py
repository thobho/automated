import copy
import json
import re

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.quality import comparison, comparison_render
from apps.quality.reviewer import DIMENSIONS

REVIEWER = {"instructions:profile_review": {"version": "0.1", "content_hash": "r1"}}


def make_package(slug, scores=None, hard=(), problems=(), expectations=(), status="ready"):
    scores = scores or dict.fromkeys(DIMENSIONS, 4)
    return {
        "slug": slug,
        "generation": {"status": status},
        "validator": {"hard": [{"rule": r, "path": p} for r, p in hard], "soft": []},
        "expectations": list(expectations),
        "review": {
            "status": "ok",
            "reason": "",
            "scores": scores,
            "problems": [{"dimension": d, "quote": "q", "explanation": "e"} for d in problems],
        },
        "page_metrics": None,
        "profile": {"about": f"Tekst {slug}"},
        "cost_usd": "0.01",
        "duration_ms": 1000,
    }


def make_report(packages=None, status="complete", comps=None, model="m", set_hash="set1"):
    packages = packages if packages is not None else [make_package("a"), make_package("b")]
    return {
        "format": "evaluation-report/3",
        "run": {
            "id": 1,
            "status": status,
            "packages": [p["slug"] for p in packages],
            "package_set_hash": set_hash,
            "reviewer_components": comps or REVIEWER,
            "reviewer_model": model,
            "generator_model": "g",
            "generator_components": {"instructions:profile_draft": {"version": "1"}},
        },
        "packages": packages,
    }


def with_scores(report, per_dimension):
    """A report whose first package has these scores (dimension -> score)."""
    out = copy.deepcopy(report)
    out["packages"][0]["review"]["scores"].update(per_dimension)
    return out


def test_equal_reports_pass_with_zero_differences():
    result = comparison.compare(make_report(), make_report())
    assert result["gate"]["passed"]
    assert all(row["difference"] == "0.00" for row in result["means"].values())
    assert result["means"]["overall"]["baseline"] == "4.00"


def test_one_hard_finding_in_thirty_packages_fails_and_names_package_and_rule():
    base = make_report([make_package(f"p{i:02}") for i in range(30)])
    cand = copy.deepcopy(base)
    cand["packages"][7]["validator"]["hard"] = [{"rule": "no-pupil-names", "path": "$.about"}]
    result = comparison.compare(base, cand)
    assert not result["gate"]["passed"]
    assert any("p07" in r and "no-pupil-names" in r for r in result["gate"]["reasons"])


def mean_view(overall_scores):
    """A gate view of 100 packages: `overall_scores` is a list of 100 ints per dimension."""
    return {
        "run_status": "complete",
        "expected": [f"p{i}" for i in range(100)],
        "packages": {
            f"p{i}": {
                "status": "ready",
                "hard": [],
                "review_status": "ok",
                "scores": {name: overall_scores(name, i) for name in DIMENSIONS},
            }
            for i in range(100)
        },
    }


def view_with(value_for_dimension):
    """Mean of each dimension = value_for_dimension(name) (hundredths via 100 packages)."""

    def scores(name, i):
        total = round(value_for_dimension(name) * 100)  # sum over 100 packages
        base, extra = divmod(total, 100)
        return base + (1 if i < extra else 0)

    return mean_view(scores)


@pytest.mark.parametrize(("candidate_mean", "passed"), [(4.20, True), (4.19, False), (4.30, True)])
def test_overall_mean_boundary(candidate_mean, passed):
    # all six dimensions move together, so the overall mean moves by the same amount
    baseline = view_with(lambda n: 4.20)
    candidate = view_with(lambda n: candidate_mean)
    verdict = comparison.judge(baseline, candidate)
    assert verdict["passed"] is passed
    if not passed:
        assert any("baseline 4.20, candidate 4.19" in r for r in verdict["reasons"])


@pytest.mark.parametrize(("drop", "passed"), [(0.30, True), (0.31, False)])
def test_dimension_drop_boundary(drop, passed):
    # `wiernosc` falls by `drop`, another dimension rises so the overall mean does not fall
    baseline = view_with(lambda n: 4.0)
    candidate = view_with(lambda n: 4.0 - drop if n == "wiernosc" else 4.0 + drop)
    verdict = comparison.judge(baseline, candidate)
    assert verdict["passed"] is passed
    if not passed:
        assert any(r.startswith("wiernosc:") for r in verdict["reasons"])


def test_missing_score_and_incomplete_run_do_not_pass():
    base = make_report()
    cand = copy.deepcopy(base)
    cand["packages"][1]["review"]["status"] = "brak oceny"
    result = comparison.compare(base, cand)
    assert not result["gate"]["passed"]
    assert any("b: brak oceny" in r for r in result["gate"]["reasons"])

    incomplete = make_report(status="incomplete")
    verdict = comparison.compare(base, incomplete)["gate"]
    assert not verdict["passed"]
    assert any("incomplete" in r for r in verdict["reasons"])


def test_package_not_gotowa_does_not_pass():
    cand = make_report([make_package("a", status="review"), make_package("b")])
    verdict = comparison.compare(make_report(), cand)["gate"]
    assert not verdict["passed"]
    assert any("a: generation ended review" in r for r in verdict["reasons"])


def test_different_package_set_or_reviewer_is_refused():
    with pytest.raises(comparison.ComparisonRefused, match="package sets differ"):
        comparison.compare(make_report(), make_report(set_hash="other"))
    other = {"instructions:profile_review": {"version": "0.2", "content_hash": "r2"}}
    with pytest.raises(comparison.ComparisonRefused, match="reviewer components differ"):
        comparison.compare(make_report(), make_report(comps=other))
    with pytest.raises(comparison.ComparisonRefused, match="reviewer model differs"):
        comparison.compare(make_report(), make_report(model="x"))


def test_new_and_fixed_errors_per_package():
    expectation = {"kind": "mentions", "detail": "x", "passed": False, "message": "m"}
    base = make_report(
        [make_package("a", hard=[("old-rule", "$.a")], problems=["ton", "ton"]), make_package("b")]
    )
    cand = make_report(
        [
            make_package(
                "a",
                hard=[("new-rule", "$.b")],
                problems=["ton", "jezyk"],
                expectations=[expectation],
            ),
            make_package("b"),
        ]
    )
    result = comparison.compare(base, cand)
    errors = result["packages"][0]["errors"]
    assert errors["new"]["findings"] == [{"rule": "new-rule", "path": "$.b"}]
    assert errors["fixed"]["findings"] == [{"rule": "old-rule", "path": "$.a"}]
    assert errors["new"]["expectations"] == [{"kind": "mentions", "detail": "x"}]
    assert errors["new"]["reviewer_problems"] == {"jezyk": 1}
    assert errors["fixed"]["reviewer_problems"] == {"ton": 1}
    assert result["packages"][1]["errors"] is None


def test_page_metrics_side_by_side_and_page_problems():
    base, cand = make_report(), make_report()
    metrics = {
        "axe": {"360": {"status": "ok", "by_impact": {"critical": 0, "minor": 2}}},
        "lighthouse": {"status": "ok", "performance": 90, "lcp_ms": 1200},
        "screenshot_review": {
            "viewports": {
                "360": {
                    "verdict": "problem",
                    "problems": [{"kind": "empty_place", "description": "d", "place": "hero"}],
                }
            }
        },
    }
    cand["packages"][0]["page_metrics"] = metrics
    result = comparison.compare(base, cand)
    page = result["packages"][0]["page"]
    assert page["baseline"] == {"axe": None, "lighthouse": None}
    assert page["candidate"]["axe"] == {"360": 2}
    assert page["candidate"]["lighthouse"] == {"performance": 90, "lcp_ms": 1200}
    new = result["packages"][0]["errors"]["new"]["page_problems"]
    assert new == [{"viewport": "360", "kind": "empty_place", "place": "hero"}]
    assert result["gate"]["passed"]  # page metrics never decide


def test_markdown_summary_is_short_and_lists_verdict():
    result = comparison.compare(make_report(), make_report())
    text = comparison_render.markdown(result)
    assert "PASSED" in text and "overall" in text
    assert len(text.splitlines()) < 40


def test_html_escapes_ai_text_and_has_no_script_or_external_url(tmp_path):
    base, cand = make_report(), make_report()
    cand["packages"][0]["profile"] = {
        "about": '<script>alert(1)</script><img src="http://x.test/a.png">'
    }
    result = comparison.compare(base, cand)
    page = comparison_render.html(result, base, cand)
    assert "<script" not in page.lower()
    assert "&lt;script&gt;" in page
    assert "<img" not in page  # the injected tag is text, not an element
    assert not re.search(r"""(src|href)\s*=\s*["']?(https?:)?//""", page)


def test_commands_write_outputs_and_refuse(tmp_path, capsys):
    base, cand = make_report(), make_report()
    shots = tmp_path / "shots"
    shots.mkdir()
    (shots / "a-360.png").write_bytes(b"png")
    paths = []
    for name, report in (("base.json", base), ("cand.json", cand)):
        (tmp_path / name).write_text(json.dumps(report))
        paths.append(str(tmp_path / name))
    out = tmp_path / "out"
    call_command(
        "compare_versions", *paths, "--output", str(out), "--screenshots", str(shots), str(shots)
    )
    assert {p.name for p in out.iterdir()} >= {
        "comparison.json",
        "comparison.md",
        "comparison.html",
    }
    assert (out / "screens" / "candidate" / "a-360.png").exists()
    assert 'src="screens/candidate/a-360.png"' in (out / "comparison.html").read_text()
    (tmp_path / "other.json").write_text(json.dumps(make_report(set_hash="zzz")))
    with pytest.raises(CommandError, match="package sets differ"):
        call_command(
            "compare_versions", paths[0], str(tmp_path / "other.json"), "--output", str(out)
        )
    with pytest.raises(CommandError, match="not a readable"):
        call_command(
            "compare_versions", paths[0], str(tmp_path / "nope.json"), "--output", str(out)
        )
