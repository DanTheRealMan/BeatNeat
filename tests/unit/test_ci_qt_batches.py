"""Serial Qt CI: process resets must not change the set of cases or lose evidence."""

from __future__ import annotations

import json
import os
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

import pytest
from coverage import CoverageData
from scripts import ci_qt_batches
from scripts.ci_test_plan import timing_balanced_shards
from scripts.ci_test_timings import junit_durations


def test_five_jobs_cover_every_case_once_even_at_a_file_boundary() -> None:
    files = [f"tests/ui/test_{i}.py" for i in range(193)]
    parts = ci_qt_batches.file_batches(files)
    assert [file for part in parts for file in part] == files
    assert len(parts) == 3
    assert min(map(len, parts)) >= 64
    ids = {f"{file}::test_x[{i}]": i for file in files for i in range(6)}
    seen: Counter[str] = Counter()
    for index in range(5):
        for part in ci_qt_batches.file_batches(files):
            cases = [key for key in ids if key.partition("::")[0] in part]
            assignment = timing_balanced_shards(cases, 5, ids)
            seen.update(case for case in cases if assignment[case] == index)
    assert seen == Counter(ids.keys())


@pytest.mark.parametrize("files", [[], [""], ["a", "a"], ["-k"], ["tests/unit/test_other.py"]])
def test_bad_file_plan_cannot_turn_green(files: list[str]) -> None:
    with pytest.raises(ValueError):
        ci_qt_batches.file_batches(files)


@pytest.fixture
def child_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    # Real child pytest runs, no Qt or network. Keep this tiny synthetic project's
    # coverage separate from that of the unit worker running the test.
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).resolve().parents[2]))
    monkeypatch.setenv("COVERAGE_FILE", ".coverage.qt-1")
    for key in list(os.environ):
        if key.startswith(("COV_CORE_", "PYTEST_XDIST_")) or key in {
            "COVERAGE_PROCESS_CONFIG",
            "COVERAGE_PROCESS_START",
            "PYTEST_ADDOPTS",
        }:
            monkeypatch.delenv(key)
    Path("pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    Path("tiny.py").write_text(
        "def value(flag):\n    if flag:\n        return 1\n    return 0\n", encoding="utf-8"
    )
    folder = Path("tests/ui")
    folder.mkdir(parents=True)
    return folder


def test_collection_error_keeps_previous_results_and_stops_before_next_file(
    child_project: Path,
) -> None:
    modules = {
        "first": "from tiny import value\ndef test_ok(): assert value(True) == 1\n",
        "broken": "raise RuntimeError('cannot load second batch')\n",
        "third": "from pathlib import Path\nPath('unexpected').touch()\n",
    }
    files = []
    for name, source in modules.items():
        module = child_project / f"test_{name}.py"
        module.write_text(source, encoding="utf-8")
        files.append(module.as_posix())
    Path("files.txt").write_text("\n".join(files), encoding="utf-8")
    args = ["@files.txt", "--junitxml=summary.xml", "--cov=tiny", "--cov-branch", "--cov-report="]
    assert ci_qt_batches.run(args, batch_size=1) == 2
    assert not Path("unexpected").exists()
    summary = ET.parse("summary.xml")
    assert summary.find(".//testcase[@name='test_ok']") is not None
    error = summary.find(".//error")
    assert error is not None and "cannot load second batch" in (error.text or "")


def test_separate_processes_preserve_early_failure_timings_and_branch_union(
    tmp_path: Path, child_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CI_DUAL_QT", "true")
    files = []
    durations = {}
    for name, value in (("early", True), ("later", False)):
        module = child_project / f"test_{name}.py"
        # The longer test belongs to shard zero. We run shard one in both batches.
        durations[f"{module.as_posix()}::test_other"] = 10
        durations[f"{module.as_posix()}::test_{name}"] = 1
        module.write_text(
            "import os\nfrom pathlib import Path\nfrom tiny import value\n\n"
            "def test_other(): raise AssertionError('wrong shard')\n\n"
            f"def test_{name}():\n"
            f"    Path('{name}').write_text(str(os.getpid()))\n"
            f"    assert value({value}) == 0\n",
            encoding="utf-8",
        )
        files.append(module.as_posix())
    Path("times.json").write_text(
        json.dumps({"schema_version": 1, "tests": durations}), encoding="utf-8"
    )
    Path("files.txt").write_text("\n".join(files), encoding="utf-8")
    args = [
        "@files.txt",
        "-q",
        "-p",
        "scripts.ci_shard_plugin",
        "--ci-shard-index=1",
        "--ci-shard-count=2",
        "--ci-shard-durations=times.json",
        "--ci-current-test-file=active",
        "--timeout=180",
        "--timeout-method=thread",
        "--basetemp=lane",
        "--cov=tiny",
        "--cov-branch",
        "--cov-report=",
        "--junitxml=summary.xml",
    ]
    assert ci_qt_batches.run(args, batch_size=1) == 1
    assert Path("early").read_text() != Path("later").read_text()
    document = ET.parse("summary.xml")
    assert [case.get("name") for case in document.iter("testcase")] == ["test_early", "test_later"]
    suites = document.findall("testsuite")
    assert [s.get("ci_shard_index") for s in suites] == ["1", "1"]
    assert [s.get("ci_partition") for s in suites] == ["1,1", "1,1"]
    assert len({s.get("ci_assignment") for s in suites}) == 2
    assert len(list(document.iter("failure"))) == 1
    assert len(junit_durations([Path("summary.xml")], tmp_path)) == 2
    data = CoverageData(basename=".coverage.qt-1")
    data.read()
    assert {(2, 3), (2, 4)} <= set(data.arcs(str(tmp_path / "tiny.py")) or [])
    assert Path("active-main.txt").read_text() == ""
    with pytest.raises(FileExistsError):
        ci_qt_batches.run(args, batch_size=1)


def test_missing_evidence_stops_lane_and_preserves_last_test(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("COVERAGE_FILE", ".coverage.qt-1")
    Path("files.txt").write_text("tests/ui/test_1.py\ntests/ui/test_2.py", encoding="utf-8")
    runs = []

    def interrupted(cmd: list[str], **kwargs: object) -> int:
        assert cmd[:3] == [sys.executable, "-m", "pytest"]
        runs.append(cmd)
        Path("active-main.txt").write_text("last_test", encoding="utf-8")
        return 1

    monkeypatch.setattr(ci_qt_batches.subprocess, "call", interrupted)
    args = ["@files.txt", "--junitxml=summary.xml", "--ci-current-test-file=active"]
    with pytest.raises(FileNotFoundError):
        ci_qt_batches.run(args, batch_size=1)
    assert len(runs) == 1
    assert Path("active-main.txt").read_text() == "last_test"
    assert not Path(".coverage.qt-1").exists()


def test_success_without_coverage_is_not_a_pass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("COVERAGE_FILE", ".coverage.qt-1")
    Path("files.txt").write_text("tests/ui/test_a.py", encoding="utf-8")

    def incomplete(cmd: list[str], **kwargs: object) -> int:
        report = next(arg.split("=", 1)[1] for arg in cmd if arg.startswith("--junitxml="))
        Path(report).write_text(
            "<testsuites><testsuite><testcase/></testsuite></testsuites>", encoding="utf-8"
        )
        return 0

    monkeypatch.setattr(ci_qt_batches.subprocess, "call", incomplete)
    with pytest.raises(ValueError, match="Missing branch coverage"):
        ci_qt_batches.run(["@files.txt", "--junitxml=summary.xml"])
    assert not Path(".coverage.qt-1").exists()
