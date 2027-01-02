"""Behavior tests for the live Full Auto operator surface."""

from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget

from beatneat.ui import full_auto_controller
from beatneat.ui.background_workers import FullAutoWorker, ScanCancellationToken
from beatneat.ui.full_auto_controller import PAGE, FullAutoController
from beatneat.ui.full_auto_panel import FullAutoDecisionPanel
from beatneat.ui.messages_full_auto import SAMPLE
from beatneat.ui.write_confirmation import StructuredWriteDialog


def test_full_auto_shows_a_numbered_song_without_companions(qtbot, tmp_path, monkeypatch):
    source = tmp_path / "Recording.mp3"
    target = tmp_path / "Sample (2).mp3"
    service = SimpleNamespace(
        preview_full_auto=lambda _paths: {
            "confirmation_id": "exact",
            "preview": {
                "numbered_names": [
                    {
                        "path": str(source),
                        "target_path": str(target),
                        "occupied": str(tmp_path / "Sample.mp3"),
                    }
                ]
            },
        },
    )
    window = QWidget()
    qtbot.addWidget(window)
    controller = FullAutoController(window)
    worker = FullAutoWorker(service, (source,), ScanCancellationToken())
    controller.job.worker = worker
    worker.companion_preview.connect(controller._on_companion_preview)
    shown = []
    monkeypatch.setattr(
        full_auto_controller,
        "confirm_write",
        lambda parent, spec, **kw: shown.append(spec) or False,
    )
    worker.run()
    assert len(shown) == 1
    assert [(row.before, row.after) for row in shown[0].rows] == [(str(source), str(target))]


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
    assert panel.pause_button.isHidden()
    assert panel.continue_button.isVisible()
    assert panel.continue_button.x() < panel.rewind_button.x() < panel.undo_button.x()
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
    assert "1 song is tried again" in panel.summary_label.text()
    assert panel.headline.text() == "1 checked · 0 written · 1 left out"
    assert panel.failures == 0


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


def test_large_auto_asks_once_after_the_entire_preview(qtbot, tmp_path, monkeypatch):
    from beatneat.config import UserSettings

    paths = tuple(tmp_path / f"Song {n}.mp3" for n in range(257))
    events = []

    def preview(selected):
        assert selected == list(paths)
        events.append("preview")
        return {"confirmation_id": "f" * 64, "preview": {"paths": list(map(str, selected))}}

    def execute(selected, **kwargs):
        events.append((selected[-1], kwargs["confirmation_id"]))
        return {"count": len(paths)}

    service = SimpleNamespace(preview_full_auto=preview, execute_full_auto=execute)
    window = QWidget()
    qtbot.addWidget(window)
    window._user_settings = UserSettings()
    controller = FullAutoController(window)
    controller._full_auto_batch = paths
    worker = FullAutoWorker(service, paths, ScanCancellationToken())
    controller.job.worker = worker
    worker.companion_preview.connect(controller._on_companion_preview)

    def confirm(parent, spec):
        # The question lists the first 256 songs and says so; the preview covered all of them.
        assert SAMPLE(count=str(PAGE)) in spec.summary
        events.append(len(spec.rows))
        return True

    monkeypatch.setattr(full_auto_controller, "confirm_write", confirm)
    worker.run()
    assert events == ["preview", PAGE, (paths[-1], "f" * 64)]


def test_auto_queue_keeps_selection_identity_after_sort(qtbot, tmp_path):
    panel = FullAutoDecisionPanel()
    qtbot.addWidget(panel)
    first, last = tmp_path / "Z.mp3", tmp_path / "A.mp3"
    panel.begin((first, last))
    panel.queue_model.sort(1, Qt.SortOrder.AscendingOrder)
    panel.mark_undoing(str(first))
    assert panel.queue_model.item(1, 5).text() == "Undoing"
    assert panel.queue_model.item(0, 5).text() == "Waiting"


def test_server_reads_each_remaining_page_and_refuses_a_changed_segment(tmp_path):
    from beatneat.ui.server_full_auto import DesktopServerUnavailable, ServerFullAuto

    paths = [tmp_path / f"Track {n}.mp3" for n in range(502)]
    changed = False

    def get(run_id, *, items_limit, items_offset=0):
        return dict(
            run_id=run_id,
            operation="library.full_auto.execute",
            status="paused",
            segment=2 if changed and items_offset else 1,
            item_count=len(paths),
            items_offset=items_offset,
            items=[
                dict(item=str(path), state="pending")
                for path in paths[items_offset : items_offset + items_limit]
            ],
        )

    controller = ServerFullAuto(lambda: SimpleNamespace(get=get))
    assert controller._remaining("r") == (tuple(paths), 1)
    changed = True
    with pytest.raises(DesktopServerUnavailable):
        controller._remaining("r")


def test_large_library_actions_can_start_without_enabling_other_writes(tmp_path, monkeypatch):
    from unittest.mock import Mock

    from beatneat.ui import audio_tools_controller as audio
    from beatneat.ui import library_actions_controller as library

    window = Mock()
    window._has_active_job.return_value = False
    window._library_processing_thread = window.full_auto_controller.job.thread = None
    window.library_processing_controller.owned_background_batch_paths.return_value = set()
    window.library_processing_controller.owned_library_processing_paths.return_value = set()
    window.plex_sync_controller.plex_setup_blocker.return_value = None
    window._deep_research_settings_ready.return_value = True
    window._safe_mode = False
    actions = window.library_actions_controller
    actions._window = window
    window._user_settings.tag_editor_batch_size = 100
    actions._selection_summary.return_value = library._SelectionSummary(
        300000, 0, True, None, frozenset
    )
    monkeypatch.setattr(
        library, "set_action_blocker", lambda button, reason, *, enabled: button.setEnabled(enabled)
    )
    library.LibraryActionsController.update_library_actions(actions)
    page = window.library_page
    page.full_auto_process_button.setEnabled.assert_called_once_with(True)
    page.audio_integrity_button.setEnabled.assert_called_once_with(True)
    page.deep_research_selected_button.setEnabled.assert_called_once_with(True)
    page.delete_library_files_button.setEnabled.assert_called_once_with(False)
    window._reject_start_while_busy.return_value = False
    monkeypatch.setattr(audio, "guard_start", lambda *args: True)
    actions.inventory_selection_count.return_value = 257
    paths = tuple(tmp_path / f"track{n}.mp3" for n in range(257))
    actions.selected_inventory_records.return_value = tuple(SimpleNamespace(path=p) for p in paths)
    tools = window.audio_tools_controller
    tools._window = window
    audio.AudioToolsController.audit_selected_audio(tools)
    run = window.track_menu_controller.run_selected_on_server
    assert run.call_args.args == ("library.integrity_audit", paths)
    actions.inventory_selection_count.return_value = 258
    audio.AudioToolsController.audit_selected_audio(tools)
    assert run.call_count == 1
