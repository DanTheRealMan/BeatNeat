"""The notices and result rows say and act on the work that produced them."""

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtCore import Qt
from tests.ui.test_v0864_preview_reservations_ui import _window

from beatneat.ui import filename_rename_controller as rename
from beatneat.ui.activity_wiring import batch_undo_notice_title, batch_undo_spec
from beatneat.ui.review_selection_controller import _written_proposal_hint
from beatneat.ui.tempo_key_page import TempoKeyPage


def test_group_notice_names_the_number_of_songs_put_back() -> None:
    for count, expected in [(1, "1 song put back"), (3, "3 songs put back")]:
        assert (
            batch_undo_notice_title({"operation_id": "activity-group", "undone_count": count})
            == expected
        )


@pytest.mark.parametrize(
    ("kind", "reason"),
    [
        ("song_missing", "song missing"),
        ("song_unreachable", "song could not be reached"),
        ("backup_unreachable", "backup could not be reached"),
    ],
)
def test_undo_confirmation_does_not_call_an_away_song_changed(kind: str, reason: str) -> None:
    preview = {
        "operation_id": "activity-group",
        "files": [
            {"name": "Here.mp3"},
            {"name": "Away.mp3", "refused_reason": reason, "refused_kind": kind},
        ],
    }
    spec = batch_undo_spec("Review", preview)
    assert reason in spec.rows[1].after
    assert "changed since" not in spec.rows[1].after
    assert spec.confirm_label == "Put back 1 file"


def test_only_an_undone_approval_needs_the_research_hint() -> None:
    song = SimpleNamespace(candidate_status="applied", apply_undone=False)
    assert _written_proposal_hint(song) == "Applied"
    song.apply_undone = True
    assert "Research again" in _written_proposal_hint(song)


def test_measurement_results_sort_by_the_visible_name_then_folder(qtbot: Any) -> None:
    page = TempoKeyPage(lambda: pytest.fail("Only saved results should be needed"))
    qtbot.addWidget(page)
    paths = ["/songs/A/Dusk.mp3", "/songs/Y/Dawn.mp3", "/songs/B/Dawn.mp3"]
    page._show_results(
        {
            "total": 3,
            "suggestion_count": 0,
            "items": [{"path": path, "status": "decode_failed"} for path in paths],
        }
    )
    table = page.results
    table.sortItems(0, Qt.SortOrder.AscendingOrder)
    assert [table.item(row, 0).text() for row in range(3)] == [paths[2], paths[1], paths[0]]
    assert table.item(0, 0).toolTip() == paths[2]


def test_a_rename_notice_never_switches_to_the_newest_rename(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, song, _ = _window(qtbot, tmp_path, naming_template="{artist} - {title}.mp3")
    controller = window.filename_rename_controller
    actions = []

    def notice(*args: Any, **kwargs: Any) -> None:
        if args and str(args[0]).startswith("Renamed"):
            actions.append(kwargs["undo"])

    monkeypatch.setattr(window.shell, "announce", notice)
    monkeypatch.setattr(rename, "confirm_write", lambda *_args, **_kwargs: True)
    controller._rename((song,), "Library")
    qtbot.waitUntil(lambda: bool(actions) and controller.mutation_job.thread is None, timeout=30000)
    receipt = controller._last_filename_receipt
    assert receipt is not None
    asked = []
    monkeypatch.setattr(
        rename.FilenameRenameEventStore,
        "latest_undoable_apply",
        lambda _: pytest.fail("The notice already knows which rename to undo"),
    )
    monkeypatch.setattr(
        rename, "confirm_write", lambda _parent, spec, **_options: asked.append(spec) or False
    )
    actions[0]()
    assert len(asked) == 1 and str(song) in asked[0].changes[0]
    assert receipt.plan.members[0].target_path.exists()
