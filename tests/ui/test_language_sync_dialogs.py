"""Display-only Plex comparisons and playlist confirmations with synthetic evidence."""

from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtWidgets import QLabel
from pytestqt.qtbot import QtBot

from beatneat.messages import load_catalog, using_catalog
from beatneat.ui import plex_sync_controller as sync
from beatneat.ui.plex_playlists_dialog import PlexPlaylistsDialog
from beatneat.ui.plex_sync_confirm import sync_confirmation
from beatneat.ui.plex_sync_rows import sync_review

pytestmark = pytest.mark.parametrize("language", ["de", "fr", "es", "pseudo"])


def test_sync_confirmation_only_translates_built_in_fields(language: str) -> None:
    scope = {
        "comparisons": [
            {
                "source_path": "Album/Artist {id}.mp3",
                "status": "different",
                "differences": {
                    "title": ["present", "missing"],
                    "custom_tag": ["Track Match", "Unknown track"],
                },
            },
        ]
    }
    original = deepcopy(scope)

    def shown() -> list[tuple[str, str, str, str]]:
        rows = sync_confirmation(sync_review({"preview": scope})).rows
        return [(row.track, row.field, row.before, row.after) for row in rows]

    name = "Artist {id}.mp3"
    custom = (name, "Custom tag", "Unknown track", "Track Match")
    assert shown() == [(name, "Title", "missing", "present"), custom]
    with using_catalog(load_catalog(language)):
        title, other = shown()
    assert scope == original
    assert other == custom, "values and names without a caption stay literal"
    assert title[1] != "Title" and (title[0], *title[2:]) == (name, "missing", "present")


def test_sync_setup_explains_the_blocker_without_changing_it(language: str) -> None:
    reason = "Test the connection and select a Plex music library."
    view = Mock()
    stub = SimpleNamespace(
        clear_tool_preview=Mock(),
        _window=SimpleNamespace(_safe_mode=False, _plex_verified_configuration=None),
        plex_setup_blocker=Mock(return_value=reason),
    )
    with using_catalog(load_catalog(language)):
        assert sync.PlexSyncController.setup_reason(stub) != reason
        stub.plex_setup_blocker.return_value = "External detail {server}"
        assert sync.PlexSyncController.setup_reason(stub) == "External detail {server}"
        sync.PlexSyncController.preview_tool_scope(stub, view, False, ())
        view.show_setup_needed.assert_called_once_with()
        view.begin.assert_not_called()


def test_sync_result_keeps_counts_and_original_service_evidence(
    qtbot: QtBot, language: str
) -> None:
    window = Mock()
    window._close_after_scan = False
    window.review_apply_controller._queued_review_applies = []
    window.writer_lease_controller.tool_server_connected.return_value = False
    window.status_label = QLabel()
    qtbot.addWidget(window.status_label)
    paths = [f"Album/Track {number}.mp3" for number in range(16)]
    result = {
        "targeted_scan_count": 12,
        "sync_rows": [
            {"path": path, "state": "verified" if index < 9 else "attention"}
            for index, path in enumerate(paths)
        ],
        "item_refresh_count": 3,
        # The display counts chosen tracks verified after sending, not update requests.
        "metadata_update_count": 10,
        "verification": {
            "items": [
                {"source_path": path, "status": "synchronized" if index < 9 else "different"}
                for index, path in enumerate(paths)
            ]
        },
        "library_scan_fallback_count": 1,
        "attention_count": 7,
        "attention_items": [
            {"path": path, "message": "Track Match {evidence}"} for path in paths[9:]
        ],
        "failed_items": [{"path": path} for path in paths[-2:]],
        "failed_count": 2,
        "folder_art_attention": {"folder_count": 4, "track_count": 16},
    }
    original = deepcopy(result)
    form = Mock(review=None)
    form.table.rows.chosen = set(range(len(paths)))
    form.table.rows.review.tracks = [SimpleNamespace(path=path) for path in paths]
    stub = SimpleNamespace(
        _window=window,
        _checkpoint_closed=False,
        _plex_sync_phase="execute",
        _plex_sync_automatic=False,
        _plex_sync_paths=(),
        _plex_sync_roots=(),
        _plex_sync_folder_mode=False,
        _plex_sync_scan_required=False,
        _plex_sync_result=result,
        _plex_sync_error=None,
        _plex_sync_service=None,
        _tool_sync_form=form,
        _tool_comparison=None,
        _tool_sent=None,
        _sent_from=None,
        _tool_part=None,
        _tool_plan=None,
        _tool_settings_signature=None,
        _plex_sync_extras=None,
        _automatic_sync_paths=(),
        _automatic_sync_paused=False,
        _pending_automatic_plex_paths=(),
        _field_undos=(),
        _pending_former_paths=(),
        sync_job=Mock(cancel_requested=False, cancellation=None, thread=None),
    )
    with using_catalog(load_catalog(language)):
        sync.PlexSyncController._on_plex_sync_thread_finished(stub)
        expected = sync.counts_line(9, 12, 3, 1, still=7, failed=2)
    summary = window.status_label.text()
    form.show_result.assert_called_once()
    assert form.show_result.call_args.args == (summary,)
    assert form.show_result.call_args.kwargs["verified"] is True
    assert form.show_result.call_args.kwargs["result"] == original
    assert result == original
    assert all(str(count) in summary for count in (12, 3, 9, 1, 7, 2, 4, 16)), summary
    assert summary.startswith(expected)
    assert "Plex Sync verified" not in summary
    assert "mixed-album folders" not in summary
    title, detail = window.show_startup_notice.call_args.args
    assert title != "Plex synchronization needs attention"
    assert detail.endswith("• Track Match {evidence}")
    # Cancel an already-started update. The accepted request counts still matter.
    stub._tool_sync_form = form
    stub._plex_sync_phase = "execute"
    stub._plex_sync_result = {**result, "cancelled": True}
    with using_catalog(load_catalog(language)):
        sync.PlexSyncController._on_plex_sync_thread_finished(stub)
    cancelled = window.status_label.text()
    assert "12" in cancelled and "3" in cancelled and "already sent" not in cancelled
    assert form.show_result.call_args.args == (cancelled,)
    assert form.show_result.call_args.kwargs["verified"] is False
    # A changed comparison is refused before any Plex request.
    stub._tool_sync_form = form
    stub._plex_sync_phase = "execute"
    stub._plex_sync_error = "does not match the current exact preview"
    with using_catalog(load_catalog(language)):
        sync.PlexSyncController._on_plex_sync_thread_finished(stub)
    refusal = window.status_label.text()
    assert "nothing was sent" not in refusal and refusal != cancelled
    assert form.show_result.call_args.args == (refusal,)
    assert form.show_result.call_args.kwargs["verified"] is False
    assert form.show_result.call_args.kwargs["ending"] == "failed"


def test_file_recipe_note_is_consistent_before_declining(qtbot: QtBot, language: str) -> None:
    confirm = Mock(return_value=False)
    path = "Album/{key}/Station.m3u"
    note = "Navidrome picks up the playlist file at its next scan."
    report = {
        "status": "ready",
        "confirmation_id": "preview-{1}",
        "name": "Track Match",
        "file_path": path,
        "note": note,
        "before": [],
        "after": [],
    }
    with using_catalog(load_catalog(language)):
        view = PlexPlaylistsDialog(lambda: pytest.fail("Unexpected request"), confirm=confirm)
        view._first_read.stop()
        qtbot.addWidget(view)

        def shown(answer: dict[str, object]) -> str:
            view._live_timer.stop()
            view._looked("look", (None, view._look_revision, answer))
            return view.summary.note_label.text()

        view._fill_lists({"recipes": [], "targets": [], "changes": []})
        view.rules.pickers["musical_key"].setCurrentIndex(1)
        view.destination.set_value(playlist_key=None, file_path=path, name="Track Match")
        text = shown(report)
        spec = view._apply_spec(report, "")
        assert spec.steps[1] != note
        if language != "pseudo":
            assert "Navidrome" in spec.steps[1]
        assert path in text and spec.steps[1] in text
        assert report["note"] == note and "Station.m3u" in spec.title
        assert spec.rows[0].after == path
        assert "Extra detail {value}" in shown({**report, "note": "Extra detail {value}"})
        text = shown(
            {"status": "blocked", "reason": "The recipe matches more than 1,000,000 songs."}
        )
        assert "000" in text and "recipe matches" not in text
