"""Public and private test groups must each supply complete coverage and Qt reports."""

from __future__ import annotations

import ast
import hashlib
import json
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

import pytest
from coverage import CoverageData
from scripts import ci_qt_batches, ci_shard_evidence, ci_test_plan
from scripts.ci_qt_batches import file_batches
from scripts.ci_test_timings import load_durations


@pytest.mark.parametrize(
    ("module", "function"),
    [
        (
            "test_v0910v_conversion_goes_on",
            "test_a_killed_conversion_goes_on_and_undoes_whatever_step_it_was_at",
        ),
        ("test_v0910v_conversion_goes_on", "test_a_killed_undo_is_finished_by_the_next_start"),
        (
            "test_v0911_sound_goes_on",
            "test_a_killed_write_goes_on_and_undoes_whatever_step_it_was_at",
        ),
        ("test_plex_playlist_listener_edits", "test_two_listener_edits_at_every_write"),
    ],
)
def test_repeated_recovery_checks_fit_their_individual_watchdogs(
    module: str, function: str
) -> None:
    # Check only these exhaustive loops. A slow application operation must not
    # acquire a bigger timeout automatically when the timing file changes.
    path = Path("tests/unit/automation") / f"{module}.py"
    times = load_durations(Path(".github/ci-public-durations.json"))
    peak = max(t for k, t in times.items() if k.startswith(f"{path.as_posix()}::{function}"))
    tree = ast.parse(path.read_text(encoding="utf-8"))
    case = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == function)
    limit = next(
        (
            ast.literal_eval(d.args[0])
            for d in case.decorator_list
            if isinstance(d, ast.Call) and ast.unparse(d.func) == "pytest.mark.timeout"
        ),
        180,
    )
    assert 2 * peak <= limit <= 480


def test_timed_public_cases_are_balanced_in_their_actual_batches() -> None:
    root = Path.cwd()
    times = load_durations(root / ".github/ci-public-durations.json")
    files = ci_test_plan.files_by_shard(ci_test_plan.plan(root), "public")
    by_file: dict[str, list[str]] = {}
    for node in times:
        by_file.setdefault(node.partition("::")[0], []).append(node)
    for shard in ci_test_plan.shards_for_layout("public"):
        if shard.shard_count == 1 or shard.shard_index:
            continue
        paths = files[shard.name]
        batches = file_batches(paths) if shard.lane == "serial-qt" else [paths]
        for batch in batches:
            cases = [node for path in batch for node in by_file.get(path, [])]
            split = ci_test_plan.timing_balanced_shards(cases, shard.shard_count, times)
            assert set(split) == set(cases)
            assert set(split.values()) == set(range(shard.shard_count))
            loads = [0.0] * shard.shard_count
            for node, group in split.items():
                loads[group] += max(0.001, times[node])
            # A whole case is indivisible, even if it dominates a batch.
            assert max(loads) - min(loads) <= max(times[node] for node in cases) + 0.001


@pytest.mark.parametrize(("layout", "count"), [("private", 5), ("public", 11)])
def test_every_group_has_one_assignment_even_for_untimed_files(
    layout: str, count: int, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["plan", "--layout", layout, "--list-shards"])
    assert ci_test_plan.main() == 0
    names = capsys.readouterr().out.splitlines()
    private = [part.name for part in ci_test_plan.TEST_SHARDS]
    expected = private[:7]
    if layout == "public":
        expected.insert(3, "unit-automation-3")
    assert names == expected + [f"qt-{i + 1}" for i in range(count)]
    files = ci_test_plan.plan(Path.cwd())["serial-qt"]
    groups = []
    for i in range(count):
        command = ["plan", "--layout", layout, "--lane", "serial-qt", "--selection", "--shard"]
        monkeypatch.setattr(sys, "argv", [*command, f"qt-{i + 1}"])
        assert ci_test_plan.main() == 0
        selected = json.loads(capsys.readouterr().out)
        assert selected["files"] == files
        assert selected["workers"] == 0
        assert selected["shard_index"] == i
        assert selected["shard_count"] == count
        groups.append(selected["shard_index"])
    monkeypatch.setattr(sys, "argv", [*command, f"qt-{count + 1}"])
    with pytest.raises(SystemExit):
        ci_test_plan.main()
    assert not capsys.readouterr().out
    for batch in file_batches(files):
        fresh = [f"{file}::test_new" for file in batch]
        timed = {f"{file}::test_existing": i % 9 for i, file in enumerate(batch)}
        ids = [*timed, *fresh]
        split = ci_test_plan.timing_balanced_shards(ids, count, timed)
        assert split == ci_test_plan.timing_balanced_shards(ids[::-1], count, timed)
        assert set(split[node] for node in fresh) == set(groups)
        assert Counter(key for i in groups for key in ids if split[key] == i) == Counter(ids)


@pytest.mark.parametrize(("layout", "count"), [("private", 5), ("public", 11)])
def test_quality_rejects_a_lost_group_and_a_duplicate_partition(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, layout: str, count: int
) -> None:
    monkeypatch.chdir(tmp_path)
    Path("test_example.py").touch()
    assignment = {f"test_example.py::test_item_{i}": i for i in range(count)}
    digest = hashlib.sha256(json.dumps(assignment, sort_keys=True).encode()).hexdigest()
    sizes = ",".join(["1"] * count)
    for part in ci_test_plan.shards_for_layout(layout):
        name = part.name
        i = part.shard_index if name.startswith("qt-") else 0
        (tmp_path / f".coverage.{name}").write_bytes(b"coverage")
        (tmp_path / f"junit-{name}.xml").write_text(
            f'<testsuites><testsuite tests="1" errors="0" failures="0" ci_assignment="{digest}" '
            f'ci_partition="{sizes}" ci_shard_index="{i}"><testcase classname="test_example" '
            f'name="test_item_{i}"/></testsuite></testsuites>',
            encoding="utf-8",
        )
    command = ["check", str(tmp_path), "--layout", layout]
    assert ci_shard_evidence.main(command) == 0
    with pytest.raises(SystemExit):
        ci_shard_evidence.main([*command[:-1], "private" if layout == "public" else "public"])
    last = tmp_path / f"junit-qt-{count}.xml"
    original = last.read_bytes()
    last.unlink()
    (tmp_path / f".coverage.qt-{count}").unlink()
    with pytest.raises(SystemExit):
        ci_shard_evidence.main(command)
    last.write_bytes((tmp_path / "junit-qt-1.xml").read_bytes())
    (tmp_path / f".coverage.qt-{count}").write_bytes(b"coverage")
    with pytest.raises(SystemExit):
        ci_shard_evidence.main(command)
    last.write_bytes(original)
    (tmp_path / ".coverage.unit").write_bytes(b"")
    with pytest.raises(SystemExit):
        ci_shard_evidence.main(command)


def test_hosted_batches_keep_the_assignment_for_the_final_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CI_DUAL_QT", "false")
    monkeypatch.setenv("COVERAGE_FILE", ".coverage.qt-8")
    Path("files.txt").write_text("tests/ui/test_example.py\n", encoding="utf-8")
    stamp = {"ci_shard_index": "7", "ci_partition": "1,1,1,1,1,1,1,1", "ci_assignment": "a" * 64}

    def complete(command: list[str], *, env: dict[str, str]) -> int:
        options = dict(arg.split("=", 1) for arg in command if "=" in arg)
        Path(options["--ci-qt-partition"]).write_text(json.dumps(stamp), encoding="utf-8")
        Path(options["--junitxml"]).write_text(
            "<testsuites><testsuite><testcase/></testsuite></testsuites>", encoding="utf-8"
        )
        data = CoverageData(basename=env["COVERAGE_FILE"])
        data.add_arcs({"example.py": [(-1, 1), (1, -1)]})
        data.write()
        return 0

    monkeypatch.setattr(ci_qt_batches.subprocess, "call", complete)
    args = ["@files.txt", "-p", "scripts.ci_shard_plugin", "--junitxml=out.xml"]
    assert ci_qt_batches.run(args) == 0
    assert ET.parse("out.xml").getroot()[0].attrib == stamp
