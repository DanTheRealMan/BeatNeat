"""Distributed shards must belong to one run attempt, including the combined report."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from coverage import CoverageData
from scripts import ci_shard_evidence
from scripts.ci_test_plan import TEST_SHARDS

RUN = {
    "GITHUB_REPOSITORY_ID": "21",
    "GITHUB_RUN_ID": "145",
    "GITHUB_RUN_ATTEMPT": "2",
    "GITHUB_SHA": "a" * 40,
}
SUITE = (
    '<testsuite tests="1" failures="0" errors="0" skipped="0">'
    '<testcase classname="tests.test_tiny" name="test_pass" time="0.010"/>'
    "</testsuite>"
)


@pytest.fixture
def checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    for key, value in RUN.items():
        monkeypatch.setenv(key, value)
    Path("tests").mkdir()
    Path("tests/test_tiny.py").touch()
    return tmp_path


def _qt_suite(index: int, batch: str) -> str:
    assignment = {f"tests/test_tiny.py::test_{batch}_{i}": i for i in range(5)}
    digest = hashlib.sha256(json.dumps(assignment, sort_keys=True).encode()).hexdigest()
    return SUITE.replace("test_pass", f"test_{batch}_{index}").replace(
        "<testsuite ",
        f'<testsuite ci_assignment="{digest}" ci_partition="1,1,1,1,1" ci_shard_index="{index}" ',
    )


def _pair(shard: str, *, relative: bool = False) -> None:
    suites = SUITE
    if shard.startswith("qt-"):
        index = int(shard[-1]) - 1
        suites = _qt_suite(index, "first") + _qt_suite(index, "last")
    Path(f"junit-{shard}.xml").write_text(f"<testsuites>{suites}</testsuites>", encoding="utf-8")
    source = Path("src/beatneat/tiny.py")
    data = CoverageData(basename=f".coverage.{shard}")
    data.add_arcs({str(source if relative else source.absolute()): [(-1, 1), (1, -1)]})
    data.write()


@pytest.fixture
def flat(checkout: Path) -> Path:
    folder = checkout / "download"
    folder.mkdir()
    for shard in TEST_SHARDS:
        _pair(shard.name)
        assert ci_shard_evidence.main(["seal", shard.name]) == 0
    for path in checkout.iterdir():
        if path.is_file():
            path.rename(folder / path.name)
    return folder


def test_verify_accepts_a_complete_attempt_and_preserves_files(flat: Path) -> None:
    before = {path.name: path.read_bytes() for path in flat.iterdir()}
    assert ci_shard_evidence.main(["verify", str(flat)]) == 0
    assert {path.name: path.read_bytes() for path in flat.iterdir()} == before
    assert json.loads(before["evidence-unit.json"]) == {
        **RUN,
        "shard": "unit",
        "sha256": {
            name: hashlib.sha256(before[name]).hexdigest()
            for name in ("junit-unit.xml", ".coverage.unit")
        },
    }


@pytest.mark.parametrize("key", RUN)
def test_verify_rejects_evidence_from_another_run(
    flat: Path, monkeypatch: pytest.MonkeyPatch, key: str
) -> None:
    monkeypatch.setenv(key, "b" * 40 if key == "GITHUB_SHA" else "3")
    with pytest.raises(SystemExit):
        ci_shard_evidence.main(["verify", str(flat)])


@pytest.mark.parametrize(
    "change",
    [
        ('ci_assignment="', 'ci_assignment="c'),
        ('index="3"', 'index="2"'),
        ("1,1,1,1,1", "1,1,1,2,1"),
        ("test_first_3", "test_first_2"),
        ("test_first_3", "test_unplanned"),
        ("test_last_3", "test_first_3"),
    ],
)
def test_different_qt_partitions_cannot_pass_even_when_sealed(
    flat: Path, change: tuple[str, str]
) -> None:
    xml = flat / "junit-qt-4.xml"
    xml.write_text(xml.read_text().replace(*change))
    (flat / "evidence-qt-4.json").unlink()
    for path in (xml, flat / ".coverage.qt-4"):
        path.rename(path.name)
    with pytest.raises(SystemExit):
        ci_shard_evidence.main(["seal", "qt-4"])
        for path in Path.cwd().iterdir():
            if path.is_file():
                path.rename(flat / path.name)
        ci_shard_evidence.main(["verify", str(flat)])


def test_verify_rejects_absolute_coverage_from_a_different_checkout(
    flat: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = flat.parent / "runner-b"
    other.mkdir()
    monkeypatch.chdir(other)
    with pytest.raises(SystemExit):
        ci_shard_evidence.main(["verify", str(flat)])


@pytest.mark.parametrize("name", ["junit-qt-5.xml", ".coverage.qt-5", "evidence-qt-5.json"])
def test_verify_rejects_modified_or_missing_files(flat: Path, name: str) -> None:
    path = flat / name
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(SystemExit):
        ci_shard_evidence.main(["verify", str(flat)])
    path.unlink()
    with pytest.raises(SystemExit):
        ci_shard_evidence.main(["verify", str(flat)])


def test_verify_rejects_unexpected_sidecars_or_directories(flat: Path) -> None:
    stale = flat / "evidence-old.json"
    stale.touch()
    with pytest.raises(SystemExit):
        ci_shard_evidence.main(["verify", str(flat)])
    stale.unlink()
    (flat / "old").mkdir()
    with pytest.raises(SystemExit):
        ci_shard_evidence.main(["verify", str(flat)])


@pytest.mark.parametrize("fault", ["", "wrong", "stale", "duplicate", "extra", "absent"])
def test_separate_downloads_never_overwrite_existing_reports(flat: Path, fault: str) -> None:
    downloads = flat.parent / "downloads"
    downloads.mkdir()
    for shard in ("qt-1", "qt-3", "qt-5"):
        part = downloads / f"dual-2-{shard}"
        part.mkdir()
        for name in (f"junit-{shard}.xml", f".coverage.{shard}", f"evidence-{shard}.json"):
            (flat / name).rename(part / name)
    if fault == "wrong":
        part.rename(downloads / "dual-2-qt-4")
    elif fault == "stale":
        part.rename(downloads / "dual-1-qt-5")
    elif fault == "duplicate":
        (flat / "junit-qt-5.xml").write_bytes(b"keep")
    elif fault == "extra":
        (part / ".coverage.unit").touch()
    elif fault == "absent":
        (part / ".coverage.qt-5").unlink()
    args = ["verify", str(flat), "--downloads", str(downloads), "qt-1", "qt-3", "qt-5"]
    if fault:
        with pytest.raises(SystemExit):
            ci_shard_evidence.main(args)
        if fault == "duplicate":
            assert (flat / "junit-qt-5.xml").read_bytes() == b"keep"
    else:
        assert ci_shard_evidence.main(args) == 0
        assert len(list(flat.iterdir())) == 36


def test_seal_needs_a_known_shard_a_fresh_manifest_and_run_context(
    checkout: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _pair("unit", relative=True)
    _pair("other")
    with pytest.raises(SystemExit):
        ci_shard_evidence.main(["seal", "other"])
    monkeypatch.delenv("GITHUB_RUN_ATTEMPT")
    with pytest.raises(SystemExit):
        ci_shard_evidence.main(["seal", "unit"])
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "3")
    assert ci_shard_evidence.main(["seal", "unit"]) == 0
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "4")
    with pytest.raises(SystemExit):
        ci_shard_evidence.main(["seal", "unit"])
    assert json.loads((checkout / "evidence-unit.json").read_bytes())["GITHUB_RUN_ATTEMPT"] == "3"


@pytest.mark.parametrize(
    "suite",
    [
        "",
        "<broken>",
        "<testsuite/>",
        SUITE.replace('tests="1"', 'tests="2"'),
        SUITE.replace('failures="0"', 'failures="1"'),
        SUITE.replace('errors="0"', 'errors="1"'),
        SUITE.replace("/>", "><failure/></testcase>"),
        SUITE.replace("/>", "><error/></testcase>"),
    ],
)
def test_seal_rejects_bad_junit(checkout: Path, suite: str) -> None:
    _pair("unit")
    Path("junit-unit.xml").write_text(f"<testsuites>{suite}</testsuites>", encoding="utf-8")
    with pytest.raises(SystemExit):
        ci_shard_evidence.main(["seal", "unit"])
    assert not (checkout / "evidence-unit.json").exists()


@pytest.mark.parametrize("kind", ["missing", "empty", "corrupt", "lines", "no arcs"])
def test_seal_needs_real_branch_data(checkout: Path, kind: str) -> None:
    Path("junit-unit.xml").write_text(f"<testsuites>{SUITE}</testsuites>", encoding="utf-8")
    path = checkout / ".coverage.unit"
    if kind == "empty":
        path.touch()
    elif kind == "corrupt":
        path.write_bytes(b"bad data")
    elif kind in ("lines", "no arcs"):
        data = CoverageData(basename=str(path))
        if kind == "lines":
            data.add_lines({"src/beatneat/tiny.py": {1}})
        else:
            data.add_arcs({"src/beatneat/tiny.py": []})
        data.write()
    with pytest.raises(SystemExit):
        ci_shard_evidence.main(["seal", "unit"])
    assert not (checkout / "evidence-unit.json").exists()


def test_noncoverage_database_is_never_initialized_in_place(checkout: Path) -> None:
    path = checkout / ".coverage.unit"
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE unrelated (row integer)")
    original = path.read_bytes()
    Path("junit-unit.xml").write_text(f"<testsuites>{SUITE}</testsuites>", encoding="utf-8")
    with pytest.raises(SystemExit):
        ci_shard_evidence.main(["seal", "unit"])
    assert path.read_bytes() == original


def test_no_test_uses_subtests() -> None:
    """pytest adds each subtest to a report's total but names no case for it, and the closing
    check refuses a lane whose total and cases differ. A message or a parameter says the same."""

    here = Path(__file__).resolve()
    used = re.compile(r"\.subTest\(|\bsubtests\b")
    found = [
        path.name
        for path in here.parents[1].rglob("test_*.py")
        if path != here and used.search(path.read_text(encoding="utf-8"))
    ]
    assert not found
