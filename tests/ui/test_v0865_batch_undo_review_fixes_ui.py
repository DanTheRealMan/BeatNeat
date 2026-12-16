"""0.8.65 review: Activity's "Undo everything this batch wrote…", its row and its confirmation.

The first test is the reviewer's probe (written against f828c78d7, where it failed), renamed to
say what it proves now. The others cover the review's other points on screen: the row's button
and its disabled state, a row with nothing to put back, the repairs and the notice's title.
Invented names only.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from beatneat.application import stopped_batch_undo as batch_undo
from beatneat.application.activity_feed import ActivityEntry
from beatneat.ui.activity_wiring import batch_undo_notice_title, batch_undo_spec
from beatneat.ui.activity_workspace import ActivityCallbacks, ActivityRow, UndoState


def test_the_confirmation_names_every_file_it_will_put_back_or_says_how_many_it_omits() -> None:
    """A batch has up to 256 files. The confirmation lists the first 200 and puts back all of
    them: a late stop of a large batch undoes files the owner was never shown by name, and
    nothing on the confirmation says the list is cut."""

    files = [
        {
            "member_index": index,
            "member_position": index + 1,
            "member_operation_id": f"{index:032x}",
            "name": f"Invented Folder/song-{index}.mp3",
            "source": f"/music/Invented Folder/song-{index}.mp3",
            "target": f"/music/Renamed/song-{index}.mp3",
            "refused_reason": None,
        }
        for index in reversed(range(230))
    ]
    preview = {"files": files, "left_out": [], "confirmation_id": "c" * 64, "offered": True}

    spec = batch_undo_spec("Bulk Apply stopped", preview)

    assert spec.confirm_label == "Put back 230 files"
    named = {row.title for row in spec.rows} if hasattr(spec.rows[0], "title") else set()
    listed = len(spec.rows)
    everything_else = " ".join(
        (spec.summary, spec.extra_details, *spec.problems, *spec.unchanged)
    ).casefold()
    says_it_is_cut = "more" in everything_else or "first 200" in everything_else
    assert listed == 230 or says_it_is_cut, (listed, len(named))


def _stopped_row(*, blocked: str | None = None) -> ActivityEntry:
    now = datetime.now(UTC)
    return ActivityEntry(
        key="workflow:stopped",
        kind="stopped",
        filters=("file_changes",),
        title="Bulk Apply stopped",
        detail="Bulk Apply stopped at file 3 of 4: the writer refused the file.",
        at=now,
        first_at=now,
        outcome="failed",
        journal="workflow",
        batch_undo_operation_id="d" * 32,
        batch_undo_blocked=blocked,
    )


def _callbacks() -> ActivityCallbacks:
    return ActivityCallbacks(
        refresh=lambda: None,
        undo=lambda _entry: None,
        revoke=lambda _entry: None,
        resume_scan=lambda _entry: None,
        load_detail=lambda _entry: None,
        open_journal=lambda _tab: None,
        settle_interrupted=lambda: None,
        open_interrupted_in_review=lambda: None,
    )


def test_the_button_says_the_owners_words_and_is_disabled_with_the_reason(qtbot: Any) -> None:
    blocked = UndoState(
        lambda _entry: False, enabled=False, blocked_reason="Undo waits for the running Undo."
    )
    row = ActivityRow(_stopped_row(), _callbacks(), blocked)
    qtbot.addWidget(row)

    button = row.action_button
    assert button is not None and button.text() == "Undo everything this batch wrote…"
    assert not button.isEnabled()
    assert button.toolTip() == "Undo waits for the running Undo."

    row.apply_undo(UndoState(lambda _entry: False))

    assert row.action_button is not None and row.action_button.isEnabled()


def test_a_row_with_nothing_to_put_back_offers_no_button(qtbot: Any) -> None:
    """With the backup setting that keeps no file backups, no file can be put back: the row
    offers nothing, and its words say why (the feed adds the reason to them). Before, it
    offered the button and the preview called every file "changed since"."""

    row = ActivityRow(
        _stopped_row(blocked=batch_undo.NO_BACKUPS), _callbacks(), UndoState(lambda _e: False)
    )
    qtbot.addWidget(row)

    assert row.action_button is None


def _preview(*, repairs_note: str | None, no_backup: bool = False) -> dict[str, Any]:
    files = [
        {
            "member_index": index,
            "member_position": index + 1,
            "member_operation_id": f"{index:032x}",
            "name": f"Invented Folder/song-{index}.mp3",
            "source": f"/music/Invented Folder/song-{index}.mp3",
            "target": f"/music/Renamed/song-{index}.mp3",
            "refused_reason": batch_undo.NO_BACKUP if no_backup and index == 0 else None,
            "refused_kind": "no_backup" if no_backup and index == 0 else None,
            "repair_count": 1 if index == 1 else 0,
        }
        for index in reversed(range(3))
    ]
    return {
        "files": files,
        "left_out": [],
        "confirmation_id": "c" * 128,
        "offered": True,
        "repairs_note": repairs_note,
    }


def test_the_confirmation_says_what_stays_without_the_repairs_and_undoes_them_with() -> None:
    note = "1 file keeps the repair Apply ran before the Bulk Apply wrote its tags: ..."

    kept = batch_undo_spec("Bulk Apply stopped", _preview(repairs_note=note))
    undone = batch_undo_spec("Bulk Apply stopped", _preview(repairs_note=note), with_repairs=True)

    assert kept.title == "Undo everything this batch wrote"
    assert kept.unchanged == (note,) and kept.confirm_label == "Put back 3 files"
    assert undone.unchanged == () and undone.confirm_label == "Put back 3 files and their repairs"
    assert "and undo the repairs" in undone.summary
    repaired = next(row for row in undone.rows if row.track.endswith("song-1.mp3"))
    assert repaired.after == "its original, and its repair undone"


def test_the_confirmation_names_a_file_without_a_backup_as_such() -> None:
    spec = batch_undo_spec("Bulk Apply stopped", _preview(repairs_note=None, no_backup=True))

    without = next(row for row in spec.rows if row.track.endswith("song-0.mp3"))
    assert without.after == "left as it is: no backup to go back to"
    assert spec.confirm_label == "Put back 2 files"


def test_the_notice_title_says_what_the_run_did() -> None:
    """Before, it read "Undone: ..." also when nothing was put back or the run was paused."""

    assert batch_undo_notice_title({"undone_count": 2}) == (
        "Put back: the files the stopped Bulk Apply wrote"
    )
    assert batch_undo_notice_title({"undone_count": 0}) == (
        "Nothing put back: the files the stopped Bulk Apply wrote"
    )
    assert batch_undo_notice_title({"undone_count": 1, "cancelled": True}, paused=True) == (
        "Undo paused: the files the stopped Bulk Apply wrote"
    )
    assert batch_undo_notice_title({"undone_count": 1, "cancelled": True}) == (
        "Undo cancelled: the files the stopped Bulk Apply wrote"
    )
