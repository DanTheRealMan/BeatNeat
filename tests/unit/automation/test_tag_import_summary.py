"""Every spreadsheet tag import ends with a summary: imported, unchanged, skipped and refused
rows, each problem row's number, column and reason, a saved log and an Activity row."""

from __future__ import annotations

import csv
import logging
import os
from base64 import b64encode
from collections.abc import Iterator
from io import StringIO
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mutagen.id3 import ID3, TDRC, TIT2, TPE1

from beatneat.application.tag_import_summary import save_summary, summary_text
from beatneat.audio.synthetic_media import mpeg_frames
from beatneat.automation.api import create_api_app
from beatneat.automation.service import AutomationService
from beatneat.automation.tag_import import TAG_IMPORT_PREVIEW
from beatneat.config import AppPaths
from beatneat.db.models import InventoryRecordModel

_NAMES = ("One", "Two", "Three", "Four", "Gone")


@pytest.fixture
def library(tmp_path: Path) -> Iterator[tuple[AutomationService, dict[str, Path]]]:
    app = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    media = tmp_path / "Music"
    media.mkdir()
    paths = {name: media / f"{name}.mp3" for name in _NAMES}
    for path in paths.values():
        tag = ID3()
        tag.add(TIT2(encoding=3, text=["Before"]))
        tag.add(TPE1(encoding=3, text=["Example Artist"]))
        tag.add(TDRC(encoding=3, text=["1984"]))
        tag.save(path)
        with path.open("ab") as stream:
            stream.write(mpeg_frames(layer=3))
    app.add_root(media)
    app.scan(roots=[media])
    app.update_settings(
        {"backup_directory": str(tmp_path / "recovery"), "field_policy_date": "never_change"}
    )
    gone = app.get_inventory(paths["Gone"])["id"]
    with app.session_factory.begin() as session:
        record = session.get(InventoryRecordModel, gone)
        assert record is not None
        record.status = "unavailable"
    try:
        yield app, paths
    finally:
        app.close()


def _request(paths: dict[str, Path], missing: Path) -> dict[str, Any]:
    data = StringIO(newline="")
    csv.writer(data).writerows(
        (
            ("File", "Title", "Date"),
            (str(paths["One"]), "New One", ""),  # 2: imported
            (str(paths["Two"]), "", ""),  # 3: unchanged (blank cells keep)
            ("Unknown.mp3", "A title", ""),  # 4: skipped, not an absolute path
            (str(missing), "A title", ""),  # 5: skipped, unmatched
            (str(paths["Three"]), "First", ""),  # 6: skipped, duplicate
            (str(paths["Three"]), "Second", ""),  # 7: skipped, duplicate
            ("only one cell",),  # 8: skipped, malformed row
            (str(paths["Gone"]), "A title", ""),  # 9: skipped, unavailable
            (str(paths["Four"]), "Kept", "2001"),  # 10: refused by the date's field policy
        )
    )
    return {
        "csv_base64": b64encode(data.getvalue().encode("utf-8-sig")).decode("ascii"),
        "encoding": "utf-8-sig",
        "identity_column": "File",
        "identity_kind": "path",
        "field_columns": {"Title": "title", "Date": "date"},
    }


_EXPECTED_PROBLEMS = [
    (4, "File", "invalid_value", "skipped"),
    (5, "File", "unmatched", "skipped"),
    (6, "File", "duplicate", "skipped"),
    (7, "File", "duplicate", "skipped"),
    (8, None, "malformed_row", "skipped"),
    (9, "File", "unavailable", "skipped"),
    (10, "Date", "refused", "refused"),
]


def _problems(summary: dict[str, Any]) -> list[tuple[Any, ...]]:
    return [
        (item["row"], item["column"], item["problem"], item["outcome"])
        for item in summary["problems"]
    ]


def test_preview_and_apply_summarise_every_row_log_problems_and_record_activity(
    library: tuple[AutomationService, dict[str, Path]],
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    app, paths = library
    with caplog.at_level(logging.WARNING):
        preview = app.invoke(TAG_IMPORT_PREVIEW, _request(paths, tmp_path / "Missing.mp3"))
    summary = preview["import_summary"]
    assert preview["status"] == "ready"
    assert (summary["status"], summary["rows"], summary["ready"], summary["imported"]) == (
        "ready",
        9,
        1,
        0,
    )
    assert (summary["unchanged"], summary["skipped"], summary["refused"]) == (1, 6, 1)
    assert _problems(summary) == _EXPECTED_PROBLEMS
    reasons = {item["row"]: item["reason"] for item in summary["problems"]}
    assert reasons[4] == "This is not an absolute path."
    assert reasons[9] == "This track is in the Library but is unavailable or hidden."
    assert "field policy" in reasons[10] or "kept" in reasons[10]
    assert {item["problem_label"] for item in summary["problems"]} >= {
        "Unmatched",
        "Unavailable",
        "Duplicate",
        "Invalid value",
        "Malformed row",
        "Refused",
    }
    logged = [record.getMessage() for record in caplog.records]
    assert any("row 5, column File: Unmatched" in message for message in logged)
    assert any("row 10, column Date: Refused" in message for message in logged)
    assert "activity_operation_id" not in preview  # the import ends at Apply

    result = app.invoke("library.tags.apply", {"confirmation_id": preview["confirmation_id"]})
    final = result["import_summary"]
    assert (final["status"], final["imported"], final["unchanged"]) == ("imported", 1, 1)
    assert (final["skipped"], final["refused"]) == (6, 1)
    assert _problems(final) == _EXPECTED_PROBLEMS
    assert result["activity_operation_id"] == final["activity_operation_id"]
    assert ID3(paths["One"])["TIT2"].text == ["New One"]
    assert ID3(paths["Four"])["TIT2"].text == ["Before"]

    rows = app.invoke("history.activity", {"filter": "tools"})["entries"]
    row = next(item for item in rows if item["title"] == "Imported tags from a spreadsheet")
    assert "1 imported, 1 unchanged, 6 skipped, 1 refused" in row["detail"]
    listed = {track["title"]: track for track in row["tracks"]}
    assert listed["Row 5 · File"]["detail"].startswith("Unmatched.")
    assert listed["Row 8"]["detail"].startswith("Malformed row.")
    assert listed["Row 10 · Date"]["path"] is None


def test_the_summary_saves_as_a_csv_report_and_a_text_log(
    library: tuple[AutomationService, dict[str, Path]], tmp_path: Path
) -> None:
    app, paths = library
    preview = app.invoke(TAG_IMPORT_PREVIEW, _request(paths, tmp_path / "Missing.mp3"))
    summary = {**preview["import_summary"], "source": "edits.csv"}

    report = save_summary(tmp_path / "summary.csv", summary)
    with report.open(encoding="utf-8-sig", newline="") as handle:
        lines = list(csv.reader(handle))
    assert lines[0] == ["Spreadsheet", "edits.csv"]
    assert ["Rows", "9"] in lines and ["Skipped", "6"] in lines and ["Refused", "1"] in lines
    header = lines.index(["Row", "Column", "Problem", "Outcome", "Reason"])
    problems = lines[header + 1 :]
    assert [line[:4] for line in problems][:2] == [
        ["4", "File", "Invalid value", "Skipped"],
        ["5", "File", "Unmatched", "Skipped"],
    ]
    assert problems[4][:3] == ["8", "", "Malformed row"]

    log = save_summary(tmp_path / "summary.txt", summary)
    text = log.read_text(encoding="utf-8")
    assert text == summary_text(summary)
    assert "Spreadsheet: edits.csv" in text
    assert "Rows: 9 · 1 ready, 1 unchanged, 6 skipped, 1 refused" in text
    assert "Row 10 · Date · Refused (refused):" in text
    assert "Row 8 · Malformed row (skipped):" in text


def test_an_import_with_nothing_to_write_ends_at_its_preview_in_activity(
    library: tuple[AutomationService, dict[str, Path]], tmp_path: Path
) -> None:
    app, paths = library
    data = StringIO(newline="")
    csv.writer(data).writerows((("File", "Title"), (str(paths["Two"]), ""), ("Unknown.mp3", "x")))
    preview = app.invoke(
        TAG_IMPORT_PREVIEW,
        {
            "csv_base64": b64encode(data.getvalue().encode("utf-8")).decode("ascii"),
            "encoding": "utf-8-sig",
            "identity_column": "File",
            "identity_kind": "path",
            "field_columns": {"Title": "title"},
        },
    )
    summary = preview["import_summary"]
    assert (summary["status"], summary["unchanged"], summary["skipped"]) == (
        "nothing_imported",
        1,
        1,
    )
    assert preview["activity_operation_id"]
    rows = app.invoke("history.activity", {"filter": "tools"})["entries"]
    assert any(row["title"] == "A spreadsheet tag import found nothing to write" for row in rows)


def test_a_failed_write_is_summarised_as_not_written(
    library: tuple[AutomationService, dict[str, Path]], tmp_path: Path
) -> None:
    app, paths = library
    preview = app.invoke(TAG_IMPORT_PREVIEW, _request(paths, tmp_path / "Missing.mp3"))
    changed = paths["One"]
    identity = changed.stat()
    data = changed.read_bytes()
    changed.write_bytes(data.replace(b"Before", b"Other!", 1))
    os.utime(changed, ns=(identity.st_atime_ns, identity.st_mtime_ns))
    with pytest.raises(ValueError, match=r"changed|new tag preview"):
        app.invoke("library.tags.apply", {"confirmation_id": preview["confirmation_id"]})
    rows = app.invoke("history.activity", {"filter": "tools"})["entries"]
    row = next(item for item in rows if item["title"] == "A spreadsheet tag import was not written")
    assert "0 imported, 1 unchanged, 6 skipped, 2 refused" in row["detail"]
    assert any(track["title"] == "Row 2" for track in row["tracks"])


@pytest.mark.allow_loopback
def test_the_http_api_returns_the_same_summary(
    library: tuple[AutomationService, dict[str, Path]], tmp_path: Path
) -> None:
    app, paths = library
    token = "synthetic-import-summary"
    headers = {"Authorization": f"Bearer {token}"}
    with TestClient(create_api_app(app, api_token=token)) as client:
        response = client.post(
            "/v1/library/tags/import/preview",
            json=_request(paths, tmp_path / "Missing.mp3"),
            headers=headers,
        )
        assert response.status_code == 200, response.json()
        preview = response.json()
        response = client.post(
            "/v1/library/tags/apply",
            json={"confirmation_id": preview["confirmation_id"]},
            headers=headers,
        )
        assert response.status_code == 200, response.json()
    summary = response.json()["import_summary"]
    assert set(summary) >= {
        "status",
        "rows",
        "imported",
        "unchanged",
        "skipped",
        "refused",
        "problems",
    }
    assert set(summary["problems"][0]) == {
        "row",
        "column",
        "problem",
        "problem_label",
        "outcome",
        "reason",
    }
    assert _problems(summary) == _EXPECTED_PROBLEMS
