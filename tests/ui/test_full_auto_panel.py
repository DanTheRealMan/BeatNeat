"""Behavior tests for the live Full Auto operator surface."""

from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget

from beatneat.ui import full_auto_controller
from beatneat.ui.background_workers import FullAutoWorker, ScanCancellationToken
from beatneat.ui.full_auto_controller import FullAutoController
from beatneat.ui.full_auto_panel import FullAutoDecisionPanel
from beatneat.ui.write_confirmation import StructuredWriteDialog


@pytest.mark.parametrize("accept", [False, True])
def test_desktop_full_auto_companion_confirmation_shows_both_exact_paths(
    qtbot, tmp_path, monkeypatch, accept
):
    source = tmp_path / "incoming" / "Synthetic Source.mp3"
    target = tmp_path / "library" / "Synthetic Target.mp3"
    before, after = str(source.with_suffix(".lrc")), str(target.with_suffix(".lrc"))
    source_image, target_image = (
        str(source.with_name("Folder.jpg")),
        str(target.with_name("Folder.jpg")),
    )
    execution = []
    service = SimpleNamespace(
        preview_full_auto=lambda _paths: {
            "confirmation_id": "exact-outer-id",
            "preview": {
                "companion_moves": [
                    {
                        "path": str(source),
                        "target_path": str(target),
                        "companions": [
                            {"source": {"path": before}, "target_path": after},
                            {
                                "source": {"path": source_image},
                                "target_path": target_image,
                                "copy": True,
                            },
                        ],
                    }
                ]
            },
        },
        execute_full_auto=lambda paths, **options: (
            execution.append((paths, options["confirmation_id"])) or {"applied_count": 1}
        ),
    )
    window = QWidget()
    qtbot.addWidget(window)
    controller = FullAutoController(window)
    worker = FullAutoWorker(service, (source,), ScanCancellationToken())
    controller.job.worker = worker
    worker.companion_preview.connect(controller._on_companion_preview)
    seen = []

    def check_dialog(parent, spec, **_options):
        dialog = StructuredWriteDialog(spec, parent)
        qtbot.addWidget(dialog)
        table = dialog.panel.table
        seen.append((table.item(0, 2).text(), table.item(0, 3).text()))
        assert table.item(0, 1).text() == "Companion file"
        assert table.item(1, 1).text() == "Copy album image"
        assert table.item(1, 2).text() == source_image
        assert table.item(1, 3).text() == target_image
        assert execution == []
        return accept

    monkeypatch.setattr(full_auto_controller, "confirm_write", check_dialog)
    finished = []
    worker.finished.connect(finished.append)
    worker.run()

    assert seen == [(before, after)]
    assert execution == [([source], "exact-outer-id")] if accept else not execution
    assert bool(finished[0].get("companion_confirmation_cancelled")) is not accept


def test_full_auto_mixed_album_dialog_includes_track_leaving_shared_images(
    qtbot, tmp_path, monkeypatch
):
    source = str(tmp_path / "one.mp3")
    target = str(tmp_path / "artist" / "one.mp3")
    preview = {
        "album_undo_groups": [[{"source": {"path": "a.mp3"}, "target_path": "b.mp3"}]],
        "companion_moves": [
            {
                "path": source,
                "target_path": target,
                "retains_album_companions": True,
                "companions": [],
            }
        ],
    }
    service = SimpleNamespace(
        preview_full_auto=lambda _paths: {"confirmation_id": "exact", "preview": preview}
    )
    window = QWidget()
    qtbot.addWidget(window)
    controller = FullAutoController(window)
    worker = FullAutoWorker(service, (Path(source),), ScanCancellationToken())
    controller.job.worker = worker
    worker.companion_preview.connect(controller._on_companion_preview)
    seen = []

    def check(parent, spec, **_options):
        dialog = StructuredWriteDialog(spec, parent)
        qtbot.addWidget(dialog)
        table = dialog.panel.table
        seen.extend(
            (table.item(row, 2).text(), table.item(row, 3).text())
            for row in range(table.rowCount())
        )
        return False

    monkeypatch.setattr(full_auto_controller, "confirm_write", check)
    worker.run()
    assert (source, target) in seen


def test_finished_panel_shows_new_destinations_without_authorizing_them(qtbot, tmp_path):
    panel = FullAutoDecisionPanel()
    qtbot.addWidget(panel)
    path = tmp_path / "original.mp3"
    target = tmp_path / "new.mp3"
    panel.begin((path,))
    item = {
        "path": str(path),
        "outcome": "companion_review_required",
        "path_change_hold": "Run Full Auto again to confirm these paths.",
        "companion_review": {
            "target_path": str(target),
            "companions": [
                {
                    "source": {"path": str(path.with_suffix(".lrc"))},
                    "target_path": str(target.with_suffix(".lrc")),
                }
            ],
        },
    }
    panel.set_finished({"count": 1, "companion_review_count": 1, "items": [item]})
    assert panel.state_badge.text() == "Attention"
    assert panel.queue_model.item(0, 5).text() == "Attention"
    assert "Full Auto" in panel.detail_evidence.text()
    for name in (path, target, path.with_suffix(".lrc"), target.with_suffix(".lrc")):
        assert str(name) in panel.companion_paths.toPlainText()
        assert str(name) in panel.detail_evidence.toolTip()


def test_cue_hold_is_visible_before_and_after_full_auto(qtbot, tmp_path, monkeypatch):
    path = tmp_path / "one.mp3"
    reason = "Album.cue names this file. Moving or renaming the song would break the cue sheet."
    preview = {"cue_sheet_holds": [{"path": str(path), "reason": reason}]}
    service = SimpleNamespace(
        preview_full_auto=lambda _paths: {"confirmation_id": "exact", "preview": preview}
    )
    window = QWidget()
    qtbot.addWidget(window)
    controller = FullAutoController(window)
    worker = FullAutoWorker(service, (path,), ScanCancellationToken())
    controller.job.worker = worker
    worker.companion_preview.connect(controller._on_companion_preview)
    seen = []

    def check(_parent, spec, **_options):
        seen.append(spec.extra_details)
        return False

    monkeypatch.setattr(full_auto_controller, "confirm_write", check)
    worker.run()
    assert seen and reason in seen[0] and str(path) in seen[0]
    panel = FullAutoDecisionPanel()
    qtbot.addWidget(panel)
    panel.begin((path,))
    item = {"path": str(path), "path_change_hold": reason, "cue_sheet_hold": reason}
    panel.set_finished({"count": 1, "cue_sheet_hold_count": 1, "items": [item]})
    assert panel.state_badge.text() == "Attention"
    assert panel.queue_model.item(0, 5).text() == "Attention"
    assert "Album.cue" in panel.detail_evidence.text()


def test_finished_panel_keeps_applied_write_and_exposes_plex_attention(qtbot, tmp_path):
    panel = FullAutoDecisionPanel()
    qtbot.addWidget(panel)
    path = tmp_path / "Song.mp3"
    panel.begin((path,))
    item = {
        "path": str(path),
        "outcome": "applied",
        "applied": True,
        "filename_operation_id": "committed-name",
        "decision_state": "applied",
        "requires_attention": True,
        "plex_review_required": True,
        "plex_review_message": "File changes committed; verify remaining Plex differences.",
    }
    panel.set_finished({"count": 1, "applied_count": 1, "items": [item]})
    assert panel.state_badge.text() == "Attention"
    assert panel.queue_model.item(0, 5).text() == "Attention"
    assert "1 applied" in panel.summary_label.text()
    assert "1 applied track" in panel.summary_label.text()
    assert "Plex" in panel.detail_evidence.text()
    assert panel.selected_event()["filename_operation_id"] == "committed-name"


def test_finished_panel_retains_applied_position_attention(qtbot, tmp_path):
    panel = FullAutoDecisionPanel()
    qtbot.addWidget(panel)
    path = tmp_path / "song.mp3"
    panel.begin((path,))
    item = {
        "path": str(path),
        "outcome": "applied",
        "requires_attention": True,
        "metadata_operation_id": "verified-write",
        "decision_state": "applied",
        "release_position_review_required": True,
        "release_position_review": {
            "message": "Album changed; verify retained track/disc numbering."
        },
    }
    panel.apply_event({**item, "event": "track_completed"})
    assert panel.queue_model.item(0, 5).text() == "Attention"
    assert "numbering" in panel.queue_model.item(0, 3).text()
    assert "verify retained" in panel.detail_evidence.text()
    panel.set_finished({"count": 1, "applied_count": 1, "items": [item]})
    assert panel.state_badge.text() == "Attention"
    assert "1 numbering review" in panel.summary_label.text()
    assert panel.selected_event()["metadata_operation_id"] == "verified-write"


def test_finished_panel_counts_album_changes_that_kept_the_old_cover(qtbot, tmp_path):
    panel = FullAutoDecisionPanel()
    qtbot.addWidget(panel)
    path = tmp_path / "song.mp3"
    panel.begin((path,))
    item = {
        "path": str(path),
        "outcome": "applied",
        "applied": True,
        "requires_attention": True,
        "metadata_operation_id": "verified-write",
        "artwork_stale": True,
        "artwork_stale_reason": "no_safe_candidate",
    }
    panel.set_finished({"count": 1, "applied_count": 1, "artwork_stale_count": 1, "items": [item]})
    assert panel.state_badge.text() == "Attention"
    assert "1 kept the previous album's cover" in panel.summary_label.text()


def test_finished_panel_counts_lookalike_punctuation_repairs(qtbot, tmp_path):
    panel = FullAutoDecisionPanel()
    qtbot.addWidget(panel)
    path = tmp_path / "song.mp3"
    panel.begin((path,))
    item = {
        "path": str(path),
        "outcome": "applied",
        "applied": True,
        "metadata_operation_id": "verified-write",
        "lookalike_punctuation_repaired": 3,
    }
    panel.set_finished(
        {"count": 1, "applied_count": 1, "lookalike_punctuation_repaired": 3, "items": [item]}
    )
    # A repair is a completed write, not a reason for attention (0.7.20).
    assert panel.state_badge.text() == "Completed"
    assert "3 look-alike punctuation tags repaired" in panel.summary_label.text()


def test_finished_panel_uses_final_partial_plex_outcome(qtbot, tmp_path):
    panel = FullAutoDecisionPanel()
    qtbot.addWidget(panel)
    path = tmp_path / "song.mp3"
    panel.begin((path,))
    panel.apply_event({"event": "track_completed", "path": str(path), "outcome": "no_changes"})
    panel.set_finished(
        {
            "count": 1,
            "no_change_count": 1,
            "items": [
                {
                    "path": str(path),
                    "outcome": "no_changes_plex_partially_synchronized",
                    "requires_attention": True,
                }
            ],
        }
    )
    assert panel.queue_model.item(0, 5).text() == "Attention"
    assert "Plex partly synchronized" in panel.queue_model.item(0, 3).text()
    assert "1 partial Plex repair" in panel.summary_label.text()
    assert panel.state_badge.text() == "Attention"


def test_full_auto_panel_shows_decisions_then_enables_paused_undo(
    qtbot: object, tmp_path: Path
) -> None:
    panel = FullAutoDecisionPanel()
    qtbot.addWidget(panel)  # type: ignore[attr-defined]
    paths = (tmp_path / "first.mp3", tmp_path / "second.mp3")
    panel.begin(paths)

    assert panel.isVisible()
    assert panel.state_badge.text() == "Preparing"
    assert panel.queue_model.rowCount() == 2

    proposed = {
        "event": "decision_proposed",
        "path": str(paths[0].absolute()),
        "current": {"title": "Old", "artist": "Artist", "album": "Old Album"},
        "proposed": {"title": "New", "artist": "Artist", "album": "Original Album"},
        "confidence": 0.94,
        "provider": "MusicBrainz",
        "reason": "Duration and recording evidence agree",
        "decision_state": "proposed",
        "completed": 0,
        "total": 2,
    }
    panel.apply_event(proposed)
    assert panel._chosen_labels["title"].text() == "New"
    assert panel._chosen_labels["title"].property("decisionState") == "proposed"
    assert set(panel._chosen_labels) >= {
        "album_artist",
        "composer",
        "producer",
        "publisher",
    }

    applied = dict(proposed)
    applied.update(
        {
            "event": "track_completed",
            "decision_state": "applied",
            "metadata_operation_id": "metadata-operation",
            "artwork_operation_ids": ["artwork-operation"],
            "completed": 1,
        }
    )
    panel.apply_event(applied)
    panel.apply_event({"event": "batch_paused"})

    assert panel.state_badge.text() == "Paused"
    assert panel._chosen_labels["title"].property("decisionState") == "approved"
    assert panel.undo_button.isEnabled()
    assert panel.continue_button.isEnabled()


def test_full_auto_panel_can_end_a_paused_server_run(qtbot: object, tmp_path: Path) -> None:
    panel = FullAutoDecisionPanel()
    qtbot.addWidget(panel)  # type: ignore[attr-defined]
    panel.begin((tmp_path / "track.mp3",))
    panel.set_paused(waiting_on_server=True)

    # 0.8.61: Cancel (asked by the controller) instead of Stop.
    assert panel.cancel_button.isEnabled()
    assert panel.cancel_button.text() == "Cancel…"
    assert not hasattr(panel, "stop_button")
    with qtbot.waitSignal(panel.cancel_requested, timeout=1000):  # type: ignore[attr-defined]
        qtbot.mouseClick(panel.cancel_button, Qt.MouseButton.LeftButton)  # type: ignore[attr-defined]


def test_full_auto_panel_emits_pause_undo_continue_and_setup_actions(
    qtbot: object, tmp_path: Path
) -> None:
    panel = FullAutoDecisionPanel()
    qtbot.addWidget(panel)  # type: ignore[attr-defined]
    path = tmp_path / "track.mp3"
    panel.begin((path,))

    with qtbot.waitSignal(panel.pause_requested, timeout=1000):  # type: ignore[attr-defined]
        qtbot.mouseClick(panel.pause_button, Qt.MouseButton.LeftButton)  # type: ignore[attr-defined]

    panel.apply_event(
        {
            "event": "track_completed",
            "path": str(path.absolute()),
            "current": {"title": "Old"},
            "proposed": {"title": "New"},
            "metadata_operation_id": "metadata-operation",
            "artwork_operation_ids": [],
            "decision_state": "applied",
        }
    )
    panel.set_paused()
    with qtbot.waitSignal(panel.undo_requested, timeout=1000) as undo:  # type: ignore[attr-defined]
        qtbot.mouseClick(panel.undo_button, Qt.MouseButton.LeftButton)  # type: ignore[attr-defined]
    assert undo.args == [str(path.absolute())]
    with qtbot.waitSignal(panel.continue_requested, timeout=1000):  # type: ignore[attr-defined]
        qtbot.mouseClick(panel.continue_button, Qt.MouseButton.LeftButton)  # type: ignore[attr-defined]

    panel.show_blocked("Enable Full Auto Processing.", setup_available=True)
    assert panel.setup_button.isVisible()
    with qtbot.waitSignal(panel.setup_requested, timeout=1000):  # type: ignore[attr-defined]
        qtbot.mouseClick(panel.setup_button, Qt.MouseButton.LeftButton)  # type: ignore[attr-defined]


def test_full_auto_panel_offers_undo_for_the_selected_completed_album(
    qtbot: object, tmp_path: Path
) -> None:
    panel = FullAutoDecisionPanel()
    qtbot.addWidget(panel)  # type: ignore[attr-defined]
    first, second, other = (tmp_path / name for name in ("one.mp3", "two.mp3", "other.mp3"))
    panel.begin((first, second, other))
    assert not panel.album_undo_button.isVisible()
    panel.set_finished(
        {
            "count": 3,
            "album_undo_groups": [
                {
                    "group_id": "a" * 32,
                    "moves": [{"source": str(path.absolute())} for path in (first, second)],
                }
            ],
        }
    )
    panel._select_row(2)
    assert panel.album_undo_button.isVisible()
    assert not panel.album_undo_button.isEnabled()
    panel._select_row(1)
    with qtbot.waitSignal(panel.album_undo_requested, timeout=1000) as undo:  # type: ignore[attr-defined]
        qtbot.mouseClick(panel.album_undo_button, Qt.MouseButton.LeftButton)  # type: ignore[attr-defined]
    assert undo.args == ["a" * 32]
    panel.album_undo_finished("a" * 32)
    assert not panel.album_undo_button.isVisible()


def test_full_auto_panel_distinguishes_expected_non_write_outcomes(
    qtbot: object, tmp_path: Path
) -> None:
    panel = FullAutoDecisionPanel()
    qtbot.addWidget(panel)  # type: ignore[attr-defined]
    path = tmp_path / "retry.mp3"
    panel.begin((path,))

    panel.apply_event(
        {
            "event": "track_completed",
            "path": str(path.absolute()),
            "outcome": "provider_retry_queued",
            "requires_attention": False,
            "completed": 1,
            "total": 1,
            "message": "Temporary provider failure retained for retry.",
        }
    )
    panel.set_finished(
        {
            "count": 1,
            "applied_count": 0,
            "no_change_count": 0,
            "provider_retry_queued_count": 1,
            "manual_release_review_count": 0,
            "unresolved_count": 0,
            "failed_count": 0,
            "cancelled": False,
        }
    )

    assert panel.queue_model.item(0, 5).text() == "Retry Queued"
    assert "1 provider retries" in panel.summary_label.text()
    assert "0 failed" in panel.summary_label.text()


def test_full_auto_panel_displays_provider_wait_heartbeat(qtbot: object, tmp_path: Path) -> None:
    panel = FullAutoDecisionPanel()
    qtbot.addWidget(panel)  # type: ignore[attr-defined]
    path = tmp_path / "slow-provider.mp3"
    panel.begin((path,))

    panel.apply_event(
        {
            "event": "preparation_progress",
            "path": str(path.absolute()),
            "pipeline_stage": "Deep Research",
            "completed": 0,
            "total": 1,
            "message": "Provider wait active · 0 of 3 workers finished · 8s elapsed.",
        }
    )

    assert panel.queue_model.item(0, 2).text() == "Deep Research"
    assert panel.queue_model.item(0, 3).text() == "Provider work remains active"
    assert "8s elapsed" in panel.summary_label.text()


def test_full_auto_panel_displays_exact_plex_lane_progress(qtbot: object, tmp_path: Path) -> None:
    panel = FullAutoDecisionPanel()
    qtbot.addWidget(panel)  # type: ignore[attr-defined]
    panel.begin((tmp_path / "track.mp3",))

    panel.apply_event(
        {
            "event": "plex_progress",
            "plex_lane": "path_stable",
            "completed": 4,
            "total": 10,
            "message": "Updating · 4/10 · ETA 12s",
        }
    )

    assert panel.state_badge.text() == "Syncing Plex"
    assert panel.progress.value() == 4
    assert panel.progress.format() == "Plex · Path Stable · 4 / 10"
    assert "ETA 12s" in panel.summary_label.text()


def test_full_auto_panel_keeps_track_progress_during_background_plex_waves(
    qtbot: object, tmp_path: Path
) -> None:
    panel = FullAutoDecisionPanel()
    qtbot.addWidget(panel)  # type: ignore[attr-defined]
    panel.begin((tmp_path / "one.mp3", tmp_path / "two.mp3", tmp_path / "three.mp3"))
    panel.apply_event(
        {
            "event": "plex_wave_started",
            "plex_lane": "path_stable_wave_1",
            "completed": 2,
            "total": 3,
            "message": "Synchronizing 2 finished path-stable track(s) with Plex in the background.",
        }
    )
    state = panel.state_badge.text()

    panel.apply_event(
        {
            "event": "plex_progress",
            "plex_lane": "path_stable_wave_1",
            "background": True,
            "completed": 7,
            "total": 9,
            "message": "Updating · 7/9",
        }
    )

    assert panel.state_badge.text() == state != "Syncing Plex"
    assert panel.progress.value() == 2
    assert panel.progress.format() == "2 / 3"
    assert "in the background" in panel.summary_label.text()


def test_full_auto_panel_displays_phase_mix_eta(qtbot: object, tmp_path: Path) -> None:
    panel = FullAutoDecisionPanel()
    qtbot.addWidget(panel)  # type: ignore[attr-defined]
    path = tmp_path / "eta-track.mp3"
    panel.begin((path, tmp_path / "next.mp3"))

    panel.apply_event(
        {
            "event": "track_completed",
            "path": str(path.absolute()),
            "outcome": "no_changes",
            "completed": 1,
            "total": 2,
            "eta_seconds": 3665,
            "eta_phase": "preparation",
            "eta_mix": {"unknown": 1},
        }
    )

    assert panel.progress.format() == "1 / 2 · ETA 1h 01m"

    panel.apply_event(
        {
            "event": "track_completed",
            "path": str(path.absolute()),
            "outcome": "unresolved_after_complete_research",
            "completed": 1,
            "total": 2,
            "eta_seconds": None,
            "eta_phase": "calibrating",
            "eta_confidence": "calibrating",
        }
    )
    assert panel.progress.format() == "1 / 2"


def test_continued_server_run_keeps_paths_that_need_confirmation(tmp_path, monkeypatch):
    from tests.ui.test_v0862_round3_paused_server_jobs import _FullAutoServer

    from beatneat.ui.server_full_auto import ServerFullAuto

    first, second = tmp_path / "First.mp3", tmp_path / "Second.mp3"
    writer = _FullAutoServer("waiting", (second,))
    replies = iter(
        [
            {
                "desktop_paused_run_id": "waiting",
                "count": 1,
                "companion_review_count": 1,
                "companion_review_paths": [str(first)],
                "cue_sheet_hold_count": 0,
                "cue_sheet_hold_paths": [],
            },
            {"count": 1, "companion_review_paths": [], "cue_sheet_hold_paths": [str(second)]},
        ]
    )
    monkeypatch.setattr(writer, "run_operation", lambda *a, **kw: next(replies))
    run = ServerFullAuto(lambda: writer)

    def execute(paths):
        return run.execute(
            paths, "fresh", progress=lambda *a: None, control=lambda: None, completed=lambda _: None
        )

    execute((first, second))
    summary = execute((second,))
    assert summary["companion_review_paths"] == [str(first)]
    assert summary["cue_sheet_hold_paths"] == [str(second)]


def test_full_auto_panel_treats_a_filename_only_commit_as_undoable(
    qtbot: object, tmp_path: Path
) -> None:
    panel = FullAutoDecisionPanel()
    qtbot.addWidget(panel)  # type: ignore[attr-defined]
    path = tmp_path / "legacy-name.mp3"
    panel.begin((path,))
    panel.apply_event(
        {
            "event": "filename_applied",
            "path": str(path.absolute()),
            "target_path": str(tmp_path / "Artist - Title.mp3"),
            "filename_operation_id": "filename-operation",
            "decision_state": "applied",
            "completed": 1,
            "total": 1,
        }
    )
    panel.set_paused()

    assert panel.queue_model.item(0, 5).text() == "Applied"
    assert panel.undo_button.isEnabled()
