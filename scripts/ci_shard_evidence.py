"""Bind distributed pytest evidence to one GitHub Actions run attempt."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sqlite3
import xml.etree.ElementTree as ET
from contextlib import closing
from pathlib import Path

from coverage import CoverageData
from coverage.exceptions import CoverageException
from scripts.ci_test_plan import QT_COUNTS, TEST_SHARDS, shards_for_layout
from scripts.ci_test_timings import junit_nodeid

SHARDS = tuple(shard.name for shard in TEST_SHARDS)


def _run() -> dict[str, str]:
    run = {}
    for key in ("GITHUB_REPOSITORY_ID", "GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT", "GITHUB_SHA"):
        value = os.environ.get(key, "")
        if not re.fullmatch(r"[a-f0-9]{40}" if key == "GITHUB_SHA" else r"[1-9][0-9]*", value):
            raise ValueError(f"Missing or invalid {key}")
        run[key] = value
    return run


def _check_junit(path: Path) -> None:
    root = ET.parse(path).getroot()
    # Qt appends one testsuite per batch; check every batch, not just the first.
    if (
        root.tag != "testsuites"
        or len(root) == 0
        or root.find(".//failure") is not None
        or root.find(".//error") is not None
    ):
        raise ValueError(f"Empty or failed JUnit report: {path}")
    for suite in root:
        cases = suite.findall("testcase")
        if (
            suite.tag != "testsuite"
            or not cases
            or suite.get("tests") != str(len(cases))
            or suite.get("errors") != "0"
            or suite.get("failures") != "0"
            or not any(case.get("name") and case.find("skipped") is None for case in cases)
        ):
            raise ValueError(f"Invalid or failed JUnit suite: {path}")


def _check_coverage(path: Path) -> None:
    # CoverageData.read() initializes unrelated SQLite databases. Inspect read-only first.
    uri = path.absolute().as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.execute("SELECT version FROM coverage_schema").fetchone()
        if db.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise ValueError(f"Damaged coverage: {path}")
    data = CoverageData(basename=str(path))
    data.read()
    files = data.measured_files()
    if not data.has_arcs() or not any(data.arcs(name) for name in files):
        raise ValueError(f"Missing branch coverage: {path}")
    # Without path remapping, coverage combine would count one source tree twice.
    checkout = Path.cwd()
    root = checkout / "src" / "beatneat"
    for name in files:
        source = checkout / name
        if ".." in source.parts or not source.is_relative_to(root):
            raise ValueError(f"Coverage checkout mismatch in {path}: {name} outside {root}")


def _names(shard: str) -> tuple[str, str, str]:
    return f"junit-{shard}.xml", f".coverage.{shard}", f"evidence-{shard}.json"


def _manifest(folder: Path, shard: str, run: dict[str, str]) -> bytes:
    junit, coverage, _ = _names(shard)
    hashes = {}
    for name in (junit, coverage):
        path = folder / name
        if path.is_symlink() or not path.is_file() or not path.stat().st_size:
            raise ValueError(f"Missing or empty evidence: {path}")
        with path.open("rb") as stream:
            hashes[name] = hashlib.file_digest(stream, "sha256").hexdigest()
    _check_junit(folder / junit)
    _check_coverage(folder / coverage)
    manifest = {**run, "shard": shard, "sha256": hashes}
    return (json.dumps(manifest, sort_keys=True) + "\n").encode("utf-8")


def _verify_qt(folder: Path, layout: str = "private") -> None:
    # A clean exit and a checksum cannot prove that separate hosts collected
    # the same tests. Each batch records its entire deterministic assignment.
    reference = None
    seen: set[str] = set()
    observed: dict[str, dict[str, int]] = {}
    root = Path.cwd()
    for part in shards_for_layout(layout):
        if part.lane != "serial-qt":
            continue
        suites = ET.parse(folder / _names(part.name)[0]).getroot()
        plan = []
        for suite in suites:
            digest = suite.get("ci_assignment", "")
            counts = tuple(map(int, suite.get("ci_partition", "").split(",")))
            if (
                not re.fullmatch("[a-f0-9]{64}", digest)
                or len(counts) != part.shard_count
                or suite.get("ci_shard_index") != str(part.shard_index)
                or counts[part.shard_index] != len(suite.findall("testcase"))
            ):
                raise ValueError(f"Incomplete partition: {part.name}")
            plan.append((digest, counts))
            assignment = observed.setdefault(digest, {})
            for case in suite.findall("testcase"):
                node = junit_nodeid(case.get("classname", ""), case.get("name", ""), root)
                if node in seen:
                    raise ValueError(f"Repeated Qt case in {part.name}: {node}")
                seen.add(node)
                assignment[node] = part.shard_index
        if reference is not None and reference != plan:
            raise ValueError(f"Different Qt tests or assignments: {part.name}")
        reference = plan
    for digest, assignment in observed.items():
        payload = json.dumps(assignment, sort_keys=True).encode()
        if hashlib.sha256(payload).hexdigest() != digest:
            raise ValueError("Reported Qt cases differ from the collection assignment")


def _check_pairs(folder: Path, layout: str) -> None:
    """Require independent evidence of every planned group before coverage can combine."""
    expected = {name for part in shards_for_layout(layout) for name in _names(part.name)[:2]}
    actual = {p.name for p in folder.iterdir() if p.name.startswith(("junit-", ".coverage."))}
    if expected != actual:
        raise ValueError(
            f"Missing: {sorted(expected - actual)}; unexpected: {sorted(actual - expected)}"
        )
    for name in sorted(expected):
        path = folder / name
        if path.is_symlink() or not path.is_file() or not path.stat().st_size:
            raise ValueError(f"Missing or empty test file: {name}")
        if name.startswith("junit-"):
            _check_junit(path)
    _verify_qt(folder, layout)


def _verify(folder: Path, run: dict[str, str]) -> None:
    expected = {name for shard in SHARDS for name in _names(shard)}
    actual = {path.name for path in folder.iterdir()}
    if actual != expected:
        raise ValueError(
            f"Missing: {sorted(expected - actual)}; unexpected: {sorted(actual - expected)}"
        )
    for shard in SHARDS:
        sidecar = folder / _names(shard)[2]
        if sidecar.is_symlink() or not sidecar.is_file():
            raise ValueError(f"Invalid sidecar: {sidecar}")
        if sidecar.read_bytes() != _manifest(folder, shard, run):
            raise ValueError(f"Stale or corrupt evidence for {shard}; rerun all jobs")
    _verify_qt(folder)


def _collect(folder: Path, downloads: Path, missing: list[str], attempt: str) -> None:
    expected = {f"dual-{attempt}-{s}": s for s in missing if s in SHARDS}
    if len(expected) != len(missing) or {p.name for p in downloads.iterdir()} != set(expected):
        raise ValueError("Unexpected or incomplete downloads")
    sources = []
    for name, shard in expected.items():
        part = downloads / name
        if part.is_symlink() or {p.name for p in part.iterdir()} != set(_names(shard)):
            raise ValueError(f"Wrong files for {name}")
        for path in part.iterdir():
            if path.is_symlink() or not path.is_file() or (folder / path.name).exists():
                raise ValueError(f"Duplicate or invalid report: {path.name}")
            sources.append(path)
    for path in sources:
        with path.open("rb") as source, (folder / path.name).open("xb") as target:
            shutil.copyfileobj(source, target)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True, dest="command")
    commands.add_parser("seal").add_argument("shard", choices=SHARDS)
    check = commands.add_parser("check")
    check.add_argument("directory", type=Path)
    check.add_argument("--layout", choices=QT_COUNTS, required=True)
    verify = commands.add_parser("verify")
    verify.add_argument("directory", type=Path)
    verify.add_argument("--downloads", nargs="+", metavar="DIR_OR_SHARD")
    args = parser.parse_args(argv)
    try:
        if args.command == "check":
            _check_pairs(args.directory, args.layout)
            return 0
        run = _run()
        if args.command == "seal":
            payload = _manifest(Path.cwd(), args.shard, run)
            with Path(_names(args.shard)[2]).open("xb") as stream:
                stream.write(payload)
        else:
            if args.downloads:
                _collect(
                    args.directory,
                    Path(args.downloads[0]),
                    args.downloads[1:],
                    run["GITHUB_RUN_ATTEMPT"],
                )
            _verify(args.directory, run)
            print(f"Verified evidence for all {len(SHARDS)} shards in this run attempt.")
    except (ValueError, OSError, ET.ParseError, CoverageException, sqlite3.Error) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
