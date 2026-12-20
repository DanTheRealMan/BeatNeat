"""Display-only Plex comparisons and playlist confirmations with synthetic evidence."""

from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtWidgets import QDialog, QLabel, QTableView, QWidget
from pytestqt.qtbot import QtBot

from beatneat.messages import load_catalog, using_catalog
from beatneat.ui import plex_sync_controller as sync
from beatneat.ui.plex_playlists_dialog import PlexPlaylistsDialog

pytestmark = pytest.mark.parametrize("language", ["de", "fr", "es", "pseudo"])


def test_sync_confirmation_only_translates_built_in_fields(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch, language: str
) -> None:
    window = QWidget()
    qtbot.addWidget(window)
    window._session_factory = None
    bind = Mock()
    monkeypatch.setattr(sync.table_widgets, "remember_table_layout", bind, raising=False)
    scope = {
        "comparisons": [
            {
                "source_path": "Album/Artist {id}.mp3",
                "status": "different",
                "differences": {
                    "title": ["present", "missing"],
                    "artwork": ["present", "missing"],
                    "custom_tag": ["Track Match", "Unknown track"],
                },
            },
            {"source_path": "Album/B.mp3", "status": "not_in_plex"},
        ]
    }
    original = deepcopy(scope)
    english = sync._plex_difference_rows(scope)
    assert english[0] == ("Artist {id}.mp3", "Title", "present", "missing")
    assert english[1] == ("Artist {id}.mp3", "Artwork", "present", "missing")
    assert english[-1] == ("B.mp3", "Track Match", "Present", "Pending automatic scan and match")
    shown = []

    def cancel(dialog: QDialog) -> int:
        table = dialog.findChild(QTableView, "plexComparisonTable")
        model = table.model()
        for i in range(model.rowCount()):
            shown.append(tuple(model.item(i, col).text() for col in range(4)))
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(QDialog, "exec", cancel)
    with using_catalog(load_catalog(language)):
        assert not sync.PlexSyncController._confirm_plex_sync_preview(
            SimpleNamespace(_window=window), scope, track_count=2
        )
    assert scope == original
    assert bind.call_args.kwargs["column_ids"][0] == "File"
    assert ("Artist {id}.mp3", "Custom Tag", "Track Match", "Unknown track") in shown
    matching = [row for row in shown if row[2:] == ("present", "missing")]
    assert len(matching) == 1  # Only tag values stay literal. Artwork states are captions.
    [title] = matching
    assert title[0] == "Artist {id}.mp3" and title[1] != "Title"
    assert not any(row[1] in ("Track Match", "Artwork") for row in shown)
    [missing] = [row for row in shown if row[0] == "B.mp3"]
    assert missing[2] != "Present" and missing[3] != "Pending automatic scan and match"


def test_sync_setup_explains_the_blocker_without_changing_it(language: str) -> None:
    reason = "Test the connection and select a Plex music library."
    view = Mock()
    stub = SimpleNamespace(
        clear_tool_preview=Mock(),
        _window=SimpleNamespace(_safe_mode=False),
        plex_setup_blocker=Mock(return_value=reason),
    )
    with using_catalog(load_catalog(language)):
        sync.PlexSyncController.preview_tool_scope(stub, view, False, ())
        assert view.show_setup_needed.call_args.args[0] != reason
        stub.plex_setup_blocker.return_value = "External detail {server}"
        sync.PlexSyncController.preview_tool_scope(stub, view, False, ())
        view.show_setup_needed.assert_called_with("External detail {server}")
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
    result = {
        "targeted_scan_count": 12,
        "item_refresh_count": 3,
        "metadata_update_count": 9,
        "library_scan_fallback_count": 1,
        "attention_count": 7,
        "attention_items": [{"message": "Track Match {evidence}"}],
        "failed_count": 2,
        "folder_art_attention": {"folder_count": 4, "track_count": 16},
    }
    original = deepcopy(result)
    form = Mock()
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
        _tool_settings_signature=None,
        _plex_sync_extras=None,
        _automatic_sync_paths=(),
        _automatic_sync_paused=False,
        _pending_automatic_plex_paths=(),
        _pending_former_paths=(),
        sync_job=Mock(cancel_requested=False, cancellation=None, thread=None),
    )
    with using_catalog(load_catalog(language)):
        sync.PlexSyncController._on_plex_sync_thread_finished(stub)
    summary = window.status_label.text()
    form.show_result.assert_called_once_with(summary, verified=True)
    assert result == original
    assert all(str(count) in summary for count in (12, 3, 9, 1, 7, 2, 4, 16))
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
    form.show_result.assert_called_with(cancelled, verified=False)
    # A changed comparison is refused before any Plex request.
    stub._tool_sync_form = form
    stub._plex_sync_phase = "execute"
    stub._plex_sync_error = "does not match the current exact preview"
    with using_catalog(load_catalog(language)):
        sync.PlexSyncController._on_plex_sync_thread_finished(stub)
    refusal = window.status_label.text()
    assert "nothing was sent" not in refusal and refusal != cancelled
    form.show_result.assert_called_with(refusal, verified=False)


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
        view._initial_read.stop()
        qtbot.addWidget(view)
        view._show_preview(report)
        view._apply()
        spec = confirm.call_args.args[1]
        assert spec.steps[1] != note
        if language != "pseudo":
            assert "Navidrome" in spec.steps[1]
        assert view.status.text() == path + "\n" + spec.steps[1]
        assert report["note"] == note and report["name"] in spec.summary
        assert spec.rows[0].after == path
        view._show_preview({**report, "note": "Extra detail {value}"})
        assert view.status.text().endswith("Extra detail {value}")
        view._show_preview(
            {"status": "blocked", "reason": "The recipe matches more than 500 tracks."}
        )
        assert "500" in view.status.text() and "recipe matches" not in view.status.text()
