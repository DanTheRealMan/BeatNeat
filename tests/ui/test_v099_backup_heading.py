"""0.9.9: the comparison's page says "Nothing is missing" only after a complete comparison."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from tests.ui.tool_pages import idle, open_page

from beatneat.application import backup_comparison as comparison
from beatneat.ui import review_messages as words
from beatneat.ui.backup_compare_tool import _NOTES, BackupCompareTool

_CALM = "Nothing is missing from the Library"


def _result(**values: Any) -> dict[str, Any]:
    rows = values.pop("rows", [])
    by_class: dict[str, int] = {}
    for row in rows:
        by_class[row["class"]] = by_class.get(row["class"], 0) + 1
    counts = {"unchanged": values.get("listed", 9), **{key: by_class[key] for key in by_class}}
    return {
        "status": "completed",
        "stopped": False,
        "listed": 9,
        "counts": counts,
        "by_class": by_class,
        "rows": rows,
        "rows_total": len(rows),
        "mirrors": [{"library_root": "L", "mirror_root": "M", "files": 9, "skipped": None}],
        "manifest_check": None,
        **values,
    }


def _finding(klass: str, kind: str = "missing", **values: Any) -> dict[str, Any]:
    return {
        "index": 0,
        "class": klass,
        "kind": kind,
        "library_path": "C:\\Music\\Artist\\Album\\01 Song.mp3",
        "note": "",
        **values,
    }


class _Service:
    def __init__(self, *results: dict[str, Any]) -> None:
        self.results = list(results)

    def backup_compare_audit(self, *, is_cancelled: Callable[[], bool], **_o: Any) -> Any:
        return self.results.pop(0)


_UNREAD = _finding(
    "not_compared", "unreadable", note=comparison.UNREAD_FOLDER_NOTE, problem="Access is denied"
)
_SKIPPED = [{"library_root": "L", "mirror_root": "M", "files": 0, "skipped": "mirror_unreachable"}]


@pytest.mark.parametrize(
    ("result", "heading"),
    [
        pytest.param(_result(), _CALM, id="complete"),
        pytest.param(
            _result(rows=[_UNREAD]), "Some files could not be compared.", id="unread folder"
        ),
        pytest.param(_result(mirrors=_SKIPPED, listed=0), "Not checked", id="no backup answered"),
        pytest.param(
            _result(mirrors=[*_result()["mirrors"], *_SKIPPED]),
            "Some files could not be compared.",
            id="one of two backups answered",
        ),
        pytest.param(_result(listed=0), "Not checked", id="an empty backup folder"),
        pytest.param(
            _result(rows=[_UNREAD, _finding("unexpected")]),
            "1 file missing, changed or empty, 0 restorable · Some files could not be compared.",
            id="lost and unread",
        ),
    ],
)
def test_the_heading_is_only_calm_after_a_complete_comparison(
    qtbot: Any, result: dict[str, Any], heading: str
) -> None:
    page, _specs = open_page(qtbot, _Service(result), BackupCompareTool())
    seen: list[tuple[int, str]] = []
    page.audited.connect(lambda _key, found, headline: seen.append((found, headline)))
    page.audit_button.click()
    idle(qtbot, page, lambda: bool(seen))
    assert page.headline_label.text() == heading
    # The hub marks a tool with 0 found OK.
    assert seen == [(0, heading)] if heading == _CALM else seen[0][0] > 0 and heading == seen[0][1]


def test_a_stopped_comparison_is_not_calm(qtbot: Any) -> None:
    stopped = _result(stopped=True, status="stopped", next_offset=3)
    page, _specs = open_page(qtbot, _Service(stopped), BackupCompareTool())
    page.audit_button.click()
    idle(qtbot, page, lambda: page.audit_run.state != "running")
    assert _CALM not in page.headline_label.text()
    outcome = BackupCompareTool().audit(_Service(stopped), lambda *_a: None, lambda: False)
    assert outcome.headline == "Some files could not be compared." and outcome.found == 1


def test_a_lost_song_without_a_recovery_copy_is_found(qtbot: Any) -> None:
    outcome = BackupCompareTool().audit(
        _Service(_result(rows=[_finding("before_first_scan")])), lambda *_a: None, lambda: False
    )
    assert outcome.found == 1
    assert BackupCompareTool().found_in(outcome.rows) == 1


def test_what_was_not_read_says_so_in_its_row(qtbot: Any) -> None:
    page, _specs = open_page(qtbot, _Service(_result(rows=[_UNREAD])), BackupCompareTool())
    page.audit_button.click()
    idle(qtbot, page, lambda: len(page.rows) == 1)
    (row,) = page.rows
    assert row.cells[1:3] == ("Left out", "Not checked") and not row.selectable
    assert row.why == "The album folder could not be checked."
    assert "Access is denied" in row.tooltip


def test_every_note_has_words_that_are_translated() -> None:
    for note in (
        comparison.EMPTY_NOTE,
        comparison.CHANGED_SINCE_NOTE,
        comparison.SMALLER_NOTE,
        comparison.KEPT_CHANGED_NOTE,
        comparison.UNREAD_FOLDER_NOTE,
        comparison.UNREAD_FILE_NOTE,
    ):
        assert _NOTES[note].text == note
    assert words.TOOL_META_LEFT_OUT.text == comparison.CLASS_LABELS["not_compared"]
