"""Activity must wait for a verified result before announcing a Review Undo."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import cast
from unittest.mock import Mock

import pytest

from beatneat.application.activity_feed import ActivityEntry, WriteDescription
from beatneat.application.home_overview import RecentChange
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.activity_wiring import ActivityController


def _activity() -> Mock:
    activity = Mock()
    activity._closed = False
    activity._plex_after.return_value = ("", None)
    # "With its repair" runs the chunk's operation. Its parent entry need not have one.
    now = datetime(2026, 1, 1, tzinfo=UTC)
    activity._undo_entry = ActivityEntry(
        "apply-1", "write", (), "Wrote 1 track · with its repair", "", now, now, source="review"
    )
    return activity


def test_queued_cancel_of_stopped_batch_undo_reports_nothing_undone() -> None:
    activity = _activity()
    activity.batch_undo.job.cancel_requested = True
    ActivityController._batch_undo_done(activity, {"cancelled": True})
    title, message = activity._window.shell.announce.call_args.args
    assert "cancelled" in title and message == "Nothing was undone."


def test_a_refused_undo_keeps_the_known_reason_in_the_notice() -> None:
    activity = _activity()
    reason = 'Nothing was undone for "Song.mp3" because its backup is gone.'
    ActivityController._on_tool_undo_failed(activity, "review.undo", reason)
    activity._window._show_operation_warning.assert_called_once_with("Undo refused", reason)
    activity.workspace.show_notice.assert_called_once_with(reason)


@pytest.mark.parametrize("lang", ["en", "de", "fr", "es"])
def test_interrupted_plex_undo_offers_the_choice_page_without_repeating_undo(lang):
    from beatneat.ui import messages_tools_plex as words

    activity = _activity()
    with using_catalog(load_catalog(lang)):
        ActivityController._on_tool_undo_failed(
            activity, "plex.playlists.recipes.undo", words.PLAYLIST_ADD_UNCONFIRMED.text
        )
        window = activity._window
        window._show_operation_failure.assert_called_once()
        call = window._show_operation_failure.call_args
        assert call.args[1] == words.PLAYLIST_ADD_UNCONFIRMED()
        if lang == "en":
            assert "Playlists" in call.args[1]
        else:
            assert call.args[1] != words.PLAYLIST_ADD_UNCONFIRMED.text
        activity.workspace.show_notice.assert_called_once_with(call.args[1])
        (action,) = call.kwargs["actions"]
        assert action.label == words.PLAYLIST_OPEN_CHOICES()
        window.tools_wiring.open_plex_playlists.assert_not_called()
        action.callback()
        window.tools_wiring.open_plex_playlists.assert_called_once_with()
        activity._undo_runner.start.assert_not_called()


def test_an_unrelated_undo_failure_has_no_playlist_shortcut():
    activity = _activity()
    ActivityController._on_tool_undo_failed(activity, "plex.playlists.recipes.undo", "Offline")
    activity._window._show_operation_failure.assert_not_called()
    assert activity._window._show_operation_warning.call_args.args[1] == "Offline"


@pytest.mark.parametrize("operation", ["review.undo", "review.bulk_undo"])
@pytest.mark.parametrize("paused", [False, True])
def test_cancelled_repair_undo_never_announces_a_restore(operation: str, paused: bool) -> None:
    activity = _activity()
    ActivityController._on_tool_undone(
        cast(ActivityController, activity),
        operation,
        {
            "cancelled": True,
            "desktop_cancelled": not paused,
            "desktop_paused_run_id": "id" if paused else None,
        },
    )
    activity._window.shell.announce.assert_not_called()
    activity._window.tools_wiring.after_tool_write.assert_not_called()
    activity._window.report_media_server_refresh.assert_not_called()
    activity.workspace.show_notice.assert_called_once_with(
        "Undo paused" if paused else "Undo cancelled"
    )
    activity.workspace.forget_detail.assert_called_once_with("apply-1")
    activity.mark_stale.assert_called_once()
    activity.update_undo_state.assert_called_once()


@pytest.mark.parametrize("operation", ["review.undo", "review.bulk_undo"])
def test_unknown_repair_undo_result_never_claims_nothing_changed(operation: str) -> None:
    activity = _activity()
    reason = "The background server could not be reached to confirm this Review request."
    ActivityController._on_tool_undo_failed(cast(ActivityController, activity), operation, reason)
    activity._window._show_operation_warning.assert_called_once_with(
        "The result of the Undo is not known", reason
    )
    activity.workspace.show_notice.assert_called_once_with(
        "BeatNeat can't tell whether the Undo worked. Look in Activity."
    )
    activity.workspace.forget_detail.assert_called_once_with("apply-1")
    activity.mark_stale.assert_called_once()
    activity.update_undo_state.assert_called_once()


def test_finished_repair_undo_announces_the_verified_files() -> None:
    activity = _activity()
    ActivityController._on_tool_undone(
        cast(ActivityController, activity), "review.bulk_undo", {"restored_count": 2}
    )
    activity._window.shell.announce.assert_called_once()
    assert "2 files came back" in activity._window.shell.announce.call_args.args[1]


def test_finished_repair_undo_uses_the_description_in_the_selected_language() -> None:
    activity = _activity()
    now = datetime(2026, 1, 1, tzinfo=UTC)
    activity._undo_entry = ActivityEntry(
        "apply-1",
        "write",
        (),
        "Recorded English title",
        "",
        now,
        now,
        count=2,
        source="review",
        change=RecentChange("batch", False, "bulk", ("apply-1",), 2, 0, now, now),
        description=WriteDescription(moved=0, unified_artist=None),
    )
    with using_catalog(load_catalog("de")):
        ActivityController._on_tool_undone(
            cast(ActivityController, activity), "review.bulk_undo", {"restored_count": 2}
        )
    activity._window.shell.announce.assert_called_once()
    title, detail = activity._window.shell.announce.call_args.args
    assert title == "Rückgängig gemacht: 2 Titel geschrieben"
    assert detail == "2 Dateien wurden aus ihren geprüften Sicherungen wiederhergestellt."
