"""Public and private test groups must each supply complete coverage and Qt reports."""

from __future__ import annotations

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


@pytest.mark.parametrize(("layout", "count"), [("private", 5), ("public", 8)])
def test_every_group_has_one_assignment_even_for_untimed_files(
    layout: str, count: int, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["plan", "--layout", layout, "--list-shards"])
    assert ci_test_plan.main() == 0
    names = capsys.readouterr().out.splitlines()
    private = [part.name for part in ci_test_plan.TEST_SHARDS]
    assert names == private[:7] + [f"qt-{i + 1}" for i in range(count)]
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


@pytest.mark.parametrize(("layout", "count"), [("private", 5), ("public", 8)])
def test_quality_rejects_a_lost_group_and_a_duplicate_partition(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, layout: str, count: int
) -> None:
    monkeypatch.chdir(tmp_path)
    Path("test_example.py").touch()
    assignment = {f"test_example.py::test_item_{i}": i for i in range(count)}
    digest = hashlib.sha256(json.dumps(assignment, sort_keys=True).encode()).hexdigest()
    sizes = ",".join(["1"] * count)
    for name in [s.name for s in ci_test_plan.TEST_SHARDS[:7]] + [
        f"qt-{i + 1}" for i in range(count)
    ]:
        i = int(name[-1]) - 1 if name.startswith("qt-") else 0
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
