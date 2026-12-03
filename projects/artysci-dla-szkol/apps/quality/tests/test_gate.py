import copy
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from django.conf import settings as django_settings
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.profiles.generator_components import COMPONENTS, RECORDED_COMPONENTS, TEMPLATE
from apps.quality import bundle, comparison, gate
from apps.quality.reviewer import DIMENSIONS
from apps.quality.tests.test_comparison import make_package, make_report

REAL_BASE = Path(django_settings.BASE_DIR)
PACKAGE_SET = "set1"


def git(repo, *args):
    subprocess.run(  # noqa: S603
        ["git", "-C", str(repo), *args],  # noqa: S607
        check=True,
        capture_output=True,
    )


@pytest.fixture
def repo(tmp_path, settings):
    """A git repo laid out like the project (one `prefix/` folder), with the generator files."""
    root = tmp_path / "repo"
    project = root / "prefix"
    files = [f for c in COMPONENTS for f in c.files] + ["config/settings/base.py"]
    for name in files:
        (project / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REAL_BASE / name, project / name)
    root.mkdir(exist_ok=True)
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "t@example.invalid")
    git(root, "config", "user.name", "t")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "base")
    settings.BASE_DIR = project
    return root, project


def report_for(version, **kwargs):
    report = make_report(**kwargs)
    report["run"]["generator_components"] = {
        part["key"]: {"version": part["version"], "content_hash": part["content_hash"]}
        for part in version["components"]
    }
    return report


def test_bundle_lists_components_and_model_and_ignores_template():
    data = bundle.bundle()
    assert [p["key"] for p in data["components"]] == sorted(c.key for c in COMPONENTS)
    assert data["ai_model"] == "anthropic/claude-haiku-5.5"
    assert TEMPLATE not in COMPONENTS and TEMPLATE in RECORDED_COMPONENTS
    assert all("template" not in p["key"] for p in data["components"])


def test_unchanged_checkout_has_the_same_hash_as_its_ref(repo):
    assert bundle.bundle()["hash"] == bundle.bundle("HEAD")["hash"]
    assert gate.check("HEAD") == []


def test_instructions_change_changes_the_hash_and_template_change_does_not(repo):
    _, project = repo
    before = bundle.bundle()["hash"]
    template = project / TEMPLATE.files[0]
    template.parent.mkdir(parents=True, exist_ok=True)
    template.write_text("changed")
    assert bundle.bundle()["hash"] == before
    instructions = project / COMPONENTS[0].files[0]
    instructions.write_text(instructions.read_text() + "\nnew line\n")
    assert bundle.bundle()["hash"] != before
    assert bundle.bundle("HEAD")["hash"] == before


def test_default_model_change_changes_the_hash(repo):
    _, project = repo
    before = bundle.bundle()["hash"]
    path = project / "config/settings/base.py"
    path.write_text(path.read_text().replace("claude-haiku-5.5", "claude-sonnet-5.5"))
    changed = bundle.bundle()
    assert changed["hash"] != before
    assert changed["ai_model"] == "anthropic/claude-sonnet-5.5"


def test_unknown_ref_and_missing_model_line_raise(repo):
    with pytest.raises(bundle.BundleError):
        bundle.bundle("no-such-ref")
    with pytest.raises(bundle.BundleError):
        bundle.default_ai_model("X = 1")


def change_instructions(project):
    path = project / COMPONENTS[0].files[0]
    path.write_text(path.read_text() + "\nnew line\n")


def passing_record(base, current):
    baseline = report_for(base)
    candidate = report_for(current)
    return gate.build_record(candidate, current, baseline, base)


def test_gate_check_without_record_fails_with_the_missing_hash(repo, tmp_path):
    root, project = repo
    base = bundle.bundle("HEAD")
    change_instructions(project)
    problems = gate.check("HEAD", directory=tmp_path / "gates")
    current = bundle.bundle()
    assert any(current["hash"] in p and "no record" in p for p in problems)
    assert any(base["hash"] in p and "base version has no record" in p for p in problems)
    assert any("gate_record" in p for p in problems)


def test_gate_check_passes_with_a_passing_record_and_a_baseline_record(repo, tmp_path):
    _, project = repo
    base = bundle.bundle("HEAD")
    change_instructions(project)
    current = bundle.bundle()
    directory = tmp_path / "gates"
    gate.write_record(gate.build_record(report_for(base), base, None, None), directory)
    gate.write_record(passing_record(base, current), directory)
    assert gate.problems(current, base, directory, package_set=PACKAGE_SET) == []


def test_record_is_checked_against_base_package_set_and_numbers(repo, tmp_path):
    _, project = repo
    base = bundle.bundle("HEAD")
    change_instructions(project)
    current = bundle.bundle()
    directory = tmp_path / "gates"
    gate.write_record(gate.build_record(report_for(base), base, None, None), directory)
    record = passing_record(base, current)

    stale = {**record, "baseline_bundle_hash": "0" * 64}
    gate.write_record(stale, directory)
    assert any("compares with" in p for p in gate.problems(current, base, directory, PACKAGE_SET))

    gate.write_record(record, directory)
    other = gate.problems(current, base, directory, package_set="another")
    assert any("package set" in p for p in other)

    # a verdict edited by hand to "passed" while the numbers fail D13
    failing = copy.deepcopy(record)
    failing["candidate"]["packages"]["a"]["scores"] = dict.fromkeys(DIMENSIONS, 1)
    failing["verdict"] = {"passed": True, "reasons": []}
    gate.write_record(failing, directory)
    problems = gate.problems(current, base, directory, PACKAGE_SET)
    assert any("gate is not passed" in p for p in problems)

    # numbers pass but the stored verdict says otherwise
    inconsistent = {**record, "verdict": {"passed": False, "reasons": ["x"]}}
    gate.write_record(inconsistent, directory)
    assert any("does not match" in p for p in gate.problems(current, base, directory, PACKAGE_SET))


def test_baseline_record_is_not_enough_for_a_changed_version(repo, tmp_path):
    _, project = repo
    base = bundle.bundle("HEAD")
    change_instructions(project)
    current = bundle.bundle()
    directory = tmp_path / "gates"
    gate.write_record(gate.build_record(report_for(base), base, None, None), directory)
    gate.write_record(gate.build_record(report_for(current), current, None, None), directory)
    assert any(
        "not a gate record" in p for p in gate.problems(current, base, directory, PACKAGE_SET)
    )


def test_record_holds_no_profile_text_and_refuses_a_foreign_report(repo):
    _, project = repo
    base = bundle.bundle("HEAD")
    change_instructions(project)
    current = bundle.bundle()
    text = json.dumps(passing_record(base, current))
    assert "Tekst a" not in text
    foreign = report_for(base)  # made with the base components, not the checkout's
    with pytest.raises(gate.GateError, match="not made with"):
        gate.build_record(foreign, current, None, None)


def test_baseline_record_needs_a_clean_run(repo):
    base = bundle.bundle("HEAD")
    report = report_for(base, packages=[make_package("a", hard=[("r", "$.x")])])
    with pytest.raises(gate.GateError, match="not clean"):
        gate.build_record(report, base, None, None)


def test_commands(repo, tmp_path, capsys):
    _, project = repo
    call_command("generator_bundle")
    assert "bundle " in capsys.readouterr().out
    call_command("generator_bundle", "--json", "--ref", "HEAD")
    assert json.loads(capsys.readouterr().out)["hash"] == bundle.bundle()["hash"]
    call_command("gate_check", "--base", "HEAD")
    assert "ok" in capsys.readouterr().out
    change_instructions(project)
    with pytest.raises(CommandError, match="gate failed"):
        call_command("gate_check", "--base", "HEAD")
    with pytest.raises(CommandError):
        call_command("generator_bundle", "--ref", "no-such-ref")


def test_gate_record_command_writes_baseline_and_gate_records(repo, tmp_path, monkeypatch):
    _, project = repo
    monkeypatch.setattr(gate, "GATES_DIR", tmp_path / "gates")
    base = bundle.bundle("HEAD")
    change_instructions(project)
    current = bundle.bundle()
    base_path, cand_path = tmp_path / "base.json", tmp_path / "cand.json"
    base_path.write_text(json.dumps(report_for(base)))
    cand_path.write_text(json.dumps(report_for(current)))
    call_command("gate_record", "--baseline-only", str(cand_path))
    call_command("gate_record", str(base_path), str(cand_path), "--base", "HEAD")
    written = {p.name for p in (tmp_path / "gates").iterdir()}
    assert written == {f"{current['hash']}.json"}  # the baseline command wrote the checkout's hash
    record = json.loads((tmp_path / "gates" / f"{current['hash']}.json").read_text())
    assert record["kind"] == "gate" and record["verdict"]["passed"]
    with pytest.raises(CommandError):
        call_command("gate_record")


def test_judge_is_the_single_source_of_the_verdict():
    view = comparison.gate_view(make_report())
    assert comparison.judge(view, view)["passed"]
