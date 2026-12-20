"""Activity confirmations translate the action, keeping every file and refusal intact."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from PySide6.QtCore import QLocale

from beatneat.application.activity_feed import ActivityEntry, ActivityTrack
from beatneat.application.saved_covers import SavedCover
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui import review_messages as words
from beatneat.ui.activity_wiring import (
    batch_undo_notice_title,
    batch_undo_spec,
    saved_covers_spec,
    tool_undo_spec,
)
from beatneat.ui.apply_summary import row_kind
from beatneat.ui.review_items import mixed_backup_note, saved_cover_backup_words


@pytest.mark.parametrize(
    ("lang", "scope", "position"),
    [("de", "1 von 2", "Titelnummer"), ("fr", "sur 2", "piste"), ("es", "1 de 2", "pista")],
)
def test_mixed_apply_names_only_the_retained_originals_and_covers(
    lang: str, scope: str, position: str
) -> None:
    with using_catalog(load_catalog(lang)):
        assert scope in mixed_backup_note(1, 2)
        assert scope in saved_cover_backup_words(1, 2)
        assert position in words.APPLY_REMOVE_FIELDS(fields=words.APPLY_REMOVE_TRACK())
        original = "Undo {elapsed} · 1 of 2.mp3"
        text = words.APPLY_RETAINED_STATUS(elapsed="1,2", path=original)
        assert original in text and "1,2" in text and "verified backup" not in text


@pytest.mark.parametrize("lang", ["de", "fr", "es"])
def test_translated_batch_lists_each_file_and_preserves_refusals(lang: str) -> None:
    preview = {
        "operation_id": "activity-batch",
        "files": [
            {"name": "Undo.mp3", "source": "A/Undo.mp3", "repair_count": 2},
            {
                "name": "Undo {n}.mp3",
                "source": "B/Undo {n}.mp3",
                "refused_reason": "source changed {n}",
                "refused_kind": "no_backup",
            },
        ],
        "repairs_note": "recorded details",
    }
    english = batch_undo_spec("Set {n}", preview, with_repairs=True)
    with using_catalog(load_catalog(lang)):
        shown = batch_undo_spec("Set {n}", preview, with_repairs=True)
        assert shown.title != english.title and shown.summary != english.summary
        assert shown.confirm_label != english.confirm_label and "1" in shown.confirm_label
        assert shown.rows[0].track == "Undo.mp3" and shown.rows[0].tooltip == "A/Undo.mp3"
        assert shown.rows[1].track == "Undo {n}.mp3"
        assert shown.rows[1].after != english.rows[1].after
        assert shown.problems == english.problems == ("Undo {n}.mp3: source changed {n}",)
        assert shown.scope == "Set {n}" and shown.kind == "write"
        assert shown.unchanged == ()
        assert batch_undo_spec("Set {n}", preview).unchanged == ("recorded details",)
        notice = batch_undo_notice_title({**preview, "undone_count": 12345}, paused=True)
        assert QLocale(lang).toString(12345) in notice and "Undo paused" not in notice


@pytest.mark.parametrize("lang", ["de", "fr", "es"])
def test_single_track_undo_and_saved_cover_show_the_exact_path(lang: str) -> None:
    now = datetime.now(UTC)
    filename = "Restore {n}.mp3"
    path = Path("Example") / filename
    entry = ActivityEntry(
        "file",
        "write",
        (),
        "Title {n}",
        str(path),
        now,
        now,
        tracks=(ActivityTrack(filename, "kept {n}", str(path)),),
    )
    saved = SavedCover("decision", 12, path, "candidate", "b" * 64, {})
    ordinary = tool_undo_spec(entry), saved_covers_spec((saved,), True)
    with using_catalog(load_catalog(lang)):
        translated = tool_undo_spec(entry), saved_covers_spec((saved,), True)
        for spec, english in zip(translated, ordinary, strict=True):
            assert spec.summary != english.summary and "1" in spec.summary
            assert spec.confirm_label != english.confirm_label
            assert spec.steps != english.steps
            assert spec.rows[0].track == filename and spec.rows[0].tooltip == str(path)
            assert spec.kind == "write"
            assert row_kind(spec.rows[0]) == row_kind(english.rows[0])
        assert translated[0].rows[0].after == "kept {n}"
        assert row_kind(translated[1].rows[0]) == "covers"
        assert translated[1].reversibility != ordinary[1].reversibility
        assert saved_covers_spec((saved,), False).reversibility != translated[1].reversibility


def test_one_file_undo_has_one_verified_backup() -> None:
    from unittest.mock import Mock

    from beatneat.ui.activity_wiring import ActivityController

    controller = Mock()
    controller._closed = False
    controller._undo_entry = None
    ActivityController._on_tool_undone(controller, "review.undo", {"restored_count": 1})
    assert controller._window.shell.announce.call_args.args[1] == (
        "1 file came back from its verified backup."
    )


def test_one_file_batch_undo_names_its_repairs() -> None:
    group = {"operation_id": "activity-x", "files": [{"name": "One.mp3", "repair_count": 1}]}
    spec = batch_undo_spec("A", group, with_repairs=True)
    assert spec.confirm_label == "Put back 1 file and its repairs"
    assert spec.summary.endswith("undo the repairs Apply ran before its tags.")


def test_one_song_trim_restores_one_original() -> None:
    from beatneat.application.activity_feed import TOOL_UNDO_OPERATIONS

    now = datetime.now(UTC)
    entry = ActivityEntry(
        "file",
        "tool",
        (),
        "Title",
        "Detail",
        now,
        now,
        undo_operation=TOOL_UNDO_OPERATIONS["audio_trim_run"],
    )
    spec = tool_undo_spec(entry)
    assert spec.summary.startswith(
        "The original file of 1 song comes back from the backup folder, byte for byte, "
        "and the trimmed file goes there."
    )
