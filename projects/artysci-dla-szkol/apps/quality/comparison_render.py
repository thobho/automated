"""Output of a version comparison (US-11.4): `comparison.json`, a Markdown summary short enough
for a PR comment and a static HTML page with both versions of each package side by side.

All AI text is escaped; the page has no script, no style attribute and loads nothing from the
network (screenshots are copied next to it and referenced by a relative path).
"""

import json
import re
import shutil
from html import escape
from pathlib import Path

from apps.quality.reviewer import DIMENSIONS

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
WIDTHS = ("360", "1440")
PROFILE_FIELDS_LIMIT = 6000  # characters of profile text shown per version

CSS = (
    "body{font-family:system-ui,sans-serif;margin:1rem;line-height:1.4}"
    "table{border-collapse:collapse}td,th{border:1px solid #888;padding:.25rem .5rem;"
    "text-align:left;vertical-align:top}.pair{display:grid;grid-template-columns:1fr 1fr;"
    "gap:1rem}.col{min-width:0}pre{white-space:pre-wrap;word-break:break-word}"
    "img{max-width:100%;height:auto}.bad{color:#a00;font-weight:bold}.good{color:#060}"
)


def _verdict(gate: dict) -> str:
    return "PASSED" if gate["passed"] else "NOT PASSED"


def _error_lines(errors: dict) -> list[str]:
    lines = []
    for side, label in (("new", "new"), ("fixed", "fixed")):
        part = errors[side]
        for f in part["findings"]:
            lines.append(f"{label}: hard finding {f['rule']} at {f['path']}")
        for e in part["expectations"]:
            detail = json.dumps(e["detail"], ensure_ascii=False)
            lines.append(f"{label}: failed expectation {e['kind']} {detail}")
        if part["reviewer_problems"]:
            counts = ", ".join(f"{k} {v}" for k, v in sorted(part["reviewer_problems"].items()))
            lines.append(f"{label}: reviewer problems ({counts})")
        for p in part["page_problems"]:
            lines.append(f"{label}: page problem {p['kind']} at {p['viewport']} px ({p['place']})")
    return lines


def markdown(result: dict) -> str:
    gate = result["gate"]
    out = [f"## Generator comparison: {_verdict(gate)}", ""]
    base, cand = result["baseline"], result["candidate"]
    out.append(
        f"Baseline run {base['run_id']} ({base['generator_model']}) vs candidate run "
        f"{cand['run_id']} ({cand['generator_model']}); reviewer {cand['reviewer_model']}."
    )
    out += ["", "| | baseline | candidate | difference |", "|---|---|---|---|"]
    for name in (*DIMENSIONS, "overall"):
        row = result["means"][name]
        out.append(f"| {name} | {row['baseline']} | {row['candidate']} | {row['difference']} |")
    out += ["", "**Gate (D13)**"]
    for condition in gate["conditions"]:
        mark = "✅" if condition["passed"] else "❌"
        out.append(f"- {mark} {condition['text']}")
        if not condition["passed"]:
            out += [f"  - {line}" for line in condition["details"]]
    changed = [p for p in result["packages"] if p.get("errors")]
    if changed:
        out += ["", "**New and fixed errors**"]
        for package in changed:
            out.append(f"- `{package['slug']}`")
            out += [f"  - {line}" for line in _error_lines(package["errors"])]
    totals = result["totals"]
    out += [
        "",
        f"Cost: {totals['cost_usd']['baseline']} → {totals['cost_usd']['candidate']} USD; "
        f"time: {totals['duration_ms']['baseline'] // 1000} → "
        f"{totals['duration_ms']['candidate'] // 1000} s.",
    ]
    return "\n".join(out) + "\n"


def _profile_text(profile) -> str:
    text = json.dumps(profile, ensure_ascii=False, indent=2) if profile else "(no profile)"
    return text[:PROFILE_FIELDS_LIMIT]


def _shots(slug: str, side: str, shots: dict) -> str:
    if not SLUG_RE.match(slug):
        return ""
    return "".join(
        f'<img src="screens/{side}/{escape(slug)}-{w}.png" alt="{escape(slug)} {w} px">'
        for w in WIDTHS
        if (side, slug, w) in shots
    )


def html(result: dict, baseline: dict, candidate: dict, shots: dict | None = None) -> str:
    shots = shots or {}
    gate = result["gate"]
    css_class = "good" if gate["passed"] else "bad"
    parts = [
        '<!doctype html><html lang="pl"><head><meta charset="utf-8">',
        "<title>Generator comparison</title>",
        f"<style>{CSS}</style></head><body>",
        f'<h1>Generator comparison: <span class="{css_class}">{_verdict(gate)}</span></h1>',
        "<table><tr><th></th><th>baseline</th><th>candidate</th><th>difference</th></tr>",
    ]
    for name in (*DIMENSIONS, "overall"):
        row = result["means"][name]
        parts.append(
            f"<tr><td>{escape(name)}</td><td>{escape(row['baseline'])}</td>"
            f"<td>{escape(row['candidate'])}</td><td>{escape(row['difference'])}</td></tr>"
        )
    parts.append("</table><h2>Gate (D13)</h2><ul>")
    for c in gate["conditions"]:
        mark = "ok" if c["passed"] else "FAILED"
        details = "".join(f"<li>{escape(d)}</li>" for d in c["details"])
        parts.append(f"<li>{mark}: {escape(c['text'])}<ul>{details}</ul></li>")
    parts.append("</ul>")
    base_pkgs = {p["slug"]: p for p in baseline["packages"]}
    cand_pkgs = {p["slug"]: p for p in candidate["packages"]}
    for package in result["packages"]:
        slug = package["slug"]
        parts.append(f'<h2 id="{escape(slug)}">{escape(slug)}</h2>')
        if package.get("errors"):
            lines = "".join(f"<li>{escape(line)}</li>" for line in _error_lines(package["errors"]))
            parts.append(f"<ul>{lines}</ul>")
        parts.append('<div class="pair">')
        for side, label, source in (
            ("baseline", "baseline", base_pkgs),
            ("candidate", "candidate", cand_pkgs),
        ):
            item = source.get(slug)
            page = package["page"][side]
            body = "<p>no result</p>"
            if item:
                scores = ", ".join(
                    f"{escape(n)} {item['review']['scores'].get(n)}" for n in DIMENSIONS
                )
                metrics = escape(json.dumps(page, ensure_ascii=False))
                body = (
                    f"<p>{scores}</p><p>page metrics: {metrics}</p>"
                    f"{_shots(slug, side, shots)}"
                    f"<pre>{escape(_profile_text(item.get('profile')))}</pre>"
                )
            parts.append(f'<div class="col"><h3>{label}</h3>{body}</div>')
        parts.append("</div>")
    parts.append("</body></html>")
    return "".join(parts)


def find_shots(baseline_dir: Path | None, candidate_dir: Path | None, slugs) -> dict:
    found = {}
    for side, folder in (("baseline", baseline_dir), ("candidate", candidate_dir)):
        if folder is None:
            continue
        for slug in slugs:
            for width in WIDTHS:
                if SLUG_RE.match(slug) and (folder / f"{slug}-{width}.png").is_file():
                    found[(side, slug, width)] = folder / f"{slug}-{width}.png"
    return found


def write_all(
    output: Path, result: dict, baseline: dict, candidate: dict, shots: dict
) -> list[Path]:
    output.mkdir(parents=True, exist_ok=True)
    for (side, slug, width), source in shots.items():
        target = output / "screens" / side
        target.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target / f"{slug}-{width}.png")
    files = {
        "comparison.json": json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        "comparison.md": markdown(result),
        "comparison.html": html(result, baseline, candidate, shots),
    }
    for name, text in files.items():
        (output / name).write_text(text, encoding="utf-8")
    return [output / name for name in files]
