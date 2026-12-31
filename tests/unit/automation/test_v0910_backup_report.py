"""0.9.10: a comparison report is written and read a finding at a time."""

from __future__ import annotations

import gzip
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from beatneat.automation.integrity_operations import SCHEMA, IntegrityOperations

REPORT = "a" * 32


def _operations(folder: Path) -> IntegrityOperations:
    return IntegrityOperations(
        cast(Any, SimpleNamespace(paths=SimpleNamespace(data_dir=str(folder))))
    )


def _finding(number: int) -> dict[str, Any]:
    return {
        "index": number,
        "class": "unexpected",
        "kind": "missing",
        "library_path": f'M:\\Music\\],"findings":[\n{number}.mp3',
    }


def _document(count: int) -> dict[str, Any]:
    return {
        "schema": SCHEMA,
        "report_id": REPORT,
        "listed": count,
        "counts": {"unexpected": count},
        "findings": [_finding(number) for number in range(count)],
    }


@pytest.mark.parametrize("count", [0, 1, 25])
def test_a_report_is_one_json_document_and_comes_back_whole(tmp_path: Path, count: int) -> None:
    operations, document = _operations(tmp_path), _document(count)
    path = operations._store(f"report-{REPORT}", document)
    with gzip.open(path, "rt", encoding="ascii") as handle:
        assert json.load(handle) == document
    assert operations._read(f"report-{REPORT}") == document
    assert operations.report_rows(REPORT, 0, 10) == document["findings"][:10]
    assert operations.report_rows(REPORT, 20, 40) == document["findings"][20:40]


def test_a_report_of_an_earlier_version_is_still_read(tmp_path: Path) -> None:
    operations, document = _operations(tmp_path), _document(5)
    with gzip.open(operations._folder() / f"report-{REPORT}.json.gz", "wb") as handle:
        handle.write(json.dumps(document, sort_keys=True, separators=(",", ":")).encode("ascii"))
    assert operations._read(f"report-{REPORT}") == document
    assert operations.report_rows(REPORT, 1, 3) == document["findings"][1:3]
    page = operations.backup_compare_audit(report_id=REPORT, limit=2, offset=4)
    assert page["rows"] == document["findings"][4:] and page["rows_total"] == 5


@pytest.mark.parametrize("keep", [0.0, 0.5, 0.98])
def test_a_damaged_report_is_no_report(tmp_path: Path, keep: float) -> None:
    operations = _operations(tmp_path)
    path = operations._store(f"report-{REPORT}", _document(400))
    lines = gzip.decompress(path.read_bytes()).decode("ascii").splitlines(keepends=True)
    path.write_bytes(gzip.compress("".join(lines[: int(len(lines) * keep)]).encode("ascii")))
    assert operations._read(f"report-{REPORT}") is None
    with pytest.raises(ValueError, match="compare again"):
        operations.backup_compare_audit(report_id=REPORT)
    path.write_bytes(path.read_bytes()[:-20])
    assert operations._read(f"report-{REPORT}") is None


_MIRROR = {"skipped": None, "files": 100, "matched": 98}


@pytest.mark.parametrize(
    ("classes", "mirrors", "listed", "clear"),
    [
        ([], [_MIRROR], 100, True),
        (["poorer_duplicate"] * 2, [_MIRROR], 100, True),
        (["removed_by_app"], [_MIRROR], 100, False),
        (["unexpected"], [_MIRROR], 100, False),
        (["not_compared"], [_MIRROR], 100, False),
        (["before_first_scan"], [_MIRROR], 100, False),
        ([], [], 0, False),
        ([], [_MIRROR, {"skipped": "mirror_unreachable", "files": 0}], 100, False),
        ([], [_MIRROR, {"skipped": None, "files": 0}], 100, False),
        ([], [{**_MIRROR, "matched": 9}], 100, False),
    ],
)
def test_a_report_is_clear_only_when_every_song_was_found(
    tmp_path: Path, classes: list[str], mirrors: list[dict[str, Any]], listed: int, clear: bool
) -> None:
    """A song that BeatNeat removed is counted apart, and is no part of the all-clear."""

    operations, document = _operations(tmp_path), _document(len(classes))
    for finding, klass in zip(document["findings"], classes, strict=True):
        finding["class"] = klass
    operations._store(f"report-{REPORT}", {**document, "mirrors": mirrors, "listed": listed})
    page = operations.backup_compare_audit(report_id=REPORT, limit=1)
    assert page["clear"] is clear
    assert page["removed_in_app"] == classes.count("removed_by_app")
