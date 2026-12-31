"""The desktop explains the whole selection before and after a write."""

from pathlib import Path

from PySide6.QtWidgets import QLabel
from tests.ui.test_v084d_first_run import _open_setup, session_factory, window  # noqa: F401

from beatneat.ui.first_run import STEP_TITLES
from beatneat.ui.full_auto_panel import FullAutoDecisionPanel


def test_setup_follows_saved_switch_without_starting(window, tmp_path, monkeypatch):  # noqa: F811
    panel = window.library_page.full_auto_decision_panel
    actions = window.library_actions_controller
    paths = (tmp_path / "Track.flac",)
    monkeypatch.setattr(actions, "selected_inventory_paths", lambda: paths)
    started = []
    monkeypatch.setattr(window.full_auto_controller, "_start_full_auto", started.append)
    window._user_settings = window._user_settings.model_copy(
        update=dict(online_lookup_enabled=True, embed_artwork=True, backup_directory=tmp_path)
    )
    panel.begin(paths)
    panel.show_blocked(window.full_auto_controller.full_auto_setup_blocker(), setup_available=True)
    window._user_settings = window._user_settings.model_copy(
        update=dict(full_auto_processing_enabled=True)
    )
    actions.update_library_actions()
    assert panel.state_badge.text() == "Ready"
    assert panel.setup_button.isHidden() and not panel.preview_button.isHidden()
    assert not started
    panel.preview_button.click()
    assert started == [paths]
    window._user_settings = window._user_settings.model_copy(
        update=dict(full_auto_processing_enabled=False)
    )
    actions.update_library_actions()
    assert not panel.setup_button.isHidden() and panel.preview_button.isHidden()
    assert "needs Full Auto" not in panel.summary_label.text()


def test_approved_without_changes_and_completed_cover(qtbot):
    panel = FullAutoDecisionPanel()
    qtbot.addWidget(panel)
    paths = tuple(Path(name + ".flac").absolute() for name in ("Day", "Night"))
    panel.begin(paths)
    panel.apply_event(
        dict(
            event="artwork_selected",
            path=str(paths[0]),
            proposed=dict(artwork=dict(label="Cover", dimensions="dimensions pending validation")),
        )
    )
    panel.set_finished(
        dict(
            count=2,
            items=[
                dict(path=str(paths[0]), outcome="applied", artwork_embedded=True),
                dict(path=str(paths[1]), approved=True, path_kept="Playlist", outcome="no_changes"),
            ],
        )
    )
    assert "pending" not in panel._chosen_labels["artwork"].text()
    assert "1 unchanged" in panel.summary_label.text()
    assert "Playlist" in panel.queue_model.item(1, 3).text()


def test_one_answer_per_song(qtbot):
    panel = FullAutoDecisionPanel()
    qtbot.addWidget(panel)
    paths = tuple(Path(name + ".flac").absolute() for name in ("Rain", "Sun", "Snow", "Wind"))
    panel.begin(paths)
    panel.set_finished(
        dict(
            count=4,
            applied_count=1,
            failed_count=1,
            operation_id="a" * 32,
            items=[
                dict(
                    path=str(paths[0]),
                    outcome="applied",
                    applied=True,
                    provider="musicbrainz-deep-research",
                    confidence=0.99,
                    reason="policy v1",
                    proposed=dict(album="Beam", date="2013"),
                ),
                dict(
                    path=str(paths[1]),
                    outcome="playlist_review_required",
                    outcome_reason="Road names this song.",
                ),
                dict(
                    path=str(paths[2]),
                    outcome="media_server_review_required",
                    outcome_reason="Jellyfin",
                ),
                dict(path=str(paths[3]), error="ValueError: The values under Now changed."),
            ],
        )
    )
    assert panel.findChild(QLabel, "fullAutoStudioTitle").text() == "Full Auto: 4 songs"
    assert "1 written" in panel.summary_label.text() and "2 left out" in panel.summary_label.text()
    assert "Road" in panel.queue_model.item(1, 3).text()
    deferred = panel._queue_words("track_deferred", dict(outcome_reason="Road names it."))
    assert "Road" in deferred[1] and deferred[2] == "Waits for you"
    assert "Jellyfin" in panel.queue_model.item(2, 3).text()
    assert "ValueError" not in panel.queue_model.item(3, 3).text()
    assert "Beam" in panel.detail_evidence.text() and "policy" not in panel.detail_evidence.text()
    assert not panel.run_undo_button.isHidden()


def test_setup_and_first_run(window, tmp_path, monkeypatch):  # noqa: F811
    from beatneat.ui import full_auto_controller

    controller = window.full_auto_controller
    window._user_settings = window._user_settings.model_copy(
        update=dict(
            full_auto_processing_enabled=True,
            online_lookup_enabled=True,
            embed_artwork=False,
            backup_directory=None,
        )
    )
    assert "Continue" in window.settings_controls.confirm_full_auto_processing_setting.text()
    reason = controller.full_auto_setup_blocker()
    assert "covers" in reason and "Recovery folder" in reason
    window._user_settings = window._user_settings.model_copy(update=dict(embed_artwork=True))
    seen = []
    monkeypatch.setattr(window.navigation_controller, "setup_open_settings", seen.append)
    controller.open_full_auto_setup()
    assert seen == ["backup_directory"]
    assert full_auto_controller.FullAutoController is type(controller)
    dialog = _open_setup(window)
    dialog._show_page(len(STEP_TITLES) - 1)
    assert dialog.recovery_edit.text() and not dialog.recovery_edit.isHidden()
    assert dialog.plan(start_tour=False).recovery is None
    dialog.reject()


def test_split_album_is_visible_even_after_pause(qtbot):
    from beatneat.application.full_auto_results import split_albums

    paths = (Path("Clouds/One.mp3"), Path("Clouds/Two.mp3"))
    items = [dict(path=str(paths[0]), target_path="Sky/One.mp3", applied=True)]
    split = split_albums(paths, items)
    assert split == ["Clouds"]
    assert not split_albums(
        paths, [*items, dict(path=str(paths[1]), target_path="Sky/Two.mp3", applied=True)]
    )
    panel = FullAutoDecisionPanel()
    qtbot.addWidget(panel)
    panel.begin(paths)
    panel.set_finished(
        dict(operation_id="run", applied_count=1, items=items, split_albums=split, cancelled=True)
    )
    panel.set_paused()
    assert all(word in panel.summary_label.text() for word in ("Clouds", "Continue", "Undo"))


def test_one_confirmation_after_preview(qtbot, monkeypatch):
    from contextlib import contextmanager

    from beatneat.ui.background_workers import FullAutoWorker, ScanCancellationToken

    class Preview:
        choice = False

        @contextmanager
        def full_auto_history_choice(self, enabled):
            self.choice = enabled
            try:
                yield
            finally:
                self.choice = False

        def preview_full_auto(self, paths):
            return dict(
                confirmation_id="x",
                preview=dict(
                    media_server_review_holds=[dict(path=str(paths[0]), servers=["Jellyfin"])],
                    media_server_warning="Jellyfin may lose plays.",
                    folder_rests=[dict(count=1, path="B" if self.choice else "A")],
                ),
            )

    paths = (Path("Song.mp3"),)
    worker = FullAutoWorker(Preview(), paths, ScanCancellationToken())
    worker.confirm_selection = True
    asked = []

    def decline(spec):
        asked.append(spec)
        worker.answer_companion_preview(False)

    worker.companion_preview.connect(decline)
    worker.run()
    assert len(asked) == 1 and asked[0]["selected_tracks"] == paths
    assert len(asked[0]["media_server_review_holds"]) == 1
    assert {row["path"] for row in asked[0]["folder_rests"]} == {"A", "B"}


def test_turning_on_asks_once(window, tmp_path, qtbot):  # noqa: F811
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtWidgets import QApplication, QDialogButtonBox, QLineEdit

    window.navigation_controller.setup_open_settings("full_auto_processing_enabled")
    controls = window.settings_controls
    controls.file_write_policy_settings.set_values(
        window._user_settings.model_copy(update={"backup_strategy": "database_history"})
    )
    window._data_dir = tmp_path
    answers = []

    def choose():
        question = QApplication.activeModalWidget()
        if not question:
            return
        field = question.findChild(QLineEdit)
        answers.append(field.text())
        field.setText(str(tmp_path / "copies"))
        buttons = question.findChild(QDialogButtonBox)
        qtbot.mouseClick(
            buttons.button(QDialogButtonBox.StandardButton.Yes), Qt.MouseButton.LeftButton
        )

    QTimer.singleShot(50, choose)
    controls.full_auto_processing_setting.click()
    assert answers == [str(tmp_path / "Recovery")]
    assert controls.file_write_policy_settings.values()["backup_strategy"] == "database_history"
    draft = window.settings_form.settings_from_controls()
    from beatneat.ui.full_auto_setup import missing

    assert not missing(draft)
    assert draft.embed_artwork and draft.online_lookup_enabled
    assert draft.backup_directory == str(tmp_path / "copies")
    assert not window._user_settings.full_auto_processing_enabled
    assert not (tmp_path / "copies").exists()


def test_history_choice_is_off_and_bound_to_this_preview(qtbot, monkeypatch, tmp_path):
    from tests.naming_fixtures import named_library
    from tests.unit.automation.test_t1099_server_history import connect
    from tests.unit.automation.test_v0950_full_auto_folders import _album
    from tests.unit.automation.test_v0950_full_auto_names import _prepare

    from beatneat.ui.background_workers import FullAutoWorker, ScanCancellationToken

    with named_library(tmp_path) as library:
        paths = tuple(_album(library, "right right"))
        _prepare(library, monkeypatch)
        service = library.service
        connect(service, library.root)
        ids = []
        for accept in (False, True):
            with service.full_auto_history_choice(accept):
                ids.append(service.preview_full_auto(list(paths))["confirmation_id"])
        assert ids[0] != ids[1]
        for accept in (False, True):
            worker = FullAutoWorker(service, paths, ScanCancellationToken())
            used = []

            def confirm(preview, worker=worker, accept=accept):
                assert preview["offer_history_choice"]
                assert len(preview["media_server_review_holds"]) == len(paths)
                assert not worker.change_anyway
                worker.change_anyway = accept
                worker.answer_companion_preview(True)

            def execute(paths, used=used, **options):
                used.append(
                    (options["confirmation_id"], service._settings().full_auto_media_server_history)
                )
                return {}

            monkeypatch.setattr(service, "execute_full_auto", execute)
            worker.companion_preview.connect(confirm)
            worker.run()
            assert used == [(ids[int(accept)], "change_anyway" if accept else "review")]
            assert service._settings().full_auto_media_server_history == "review"


def test_pages_keep_song_results_available_without_building_the_whole_table(qtbot):
    panel = FullAutoDecisionPanel()
    qtbot.addWidget(panel)
    paths = tuple(Path(f"{n}.mp3").absolute() for n in range(600))
    panel.begin(paths)
    assert panel.queue_model.rowCount() <= 256
    for start in (0, 256, 512):
        part = paths[start : start + 256]
        panel.apply_event(dict(event="part_started", paths=part))
        panel.apply_event(
            dict(
                event="part_finished",
                items=[dict(path=str(p), outcome="applied", applied=True) for p in part],
            )
        )
    panel.set_finished(dict(paged=True, count=600, applied_count=600, operation_id="run"))
    assert "600 written" in panel.totals
    assert len(panel._events_by_path) <= 256
    panel.previous_part.click()
    assert panel.queue_model.item(0, 1).text() == "256.mp3"
    assert panel.queue_model.item(0, 2).text() == "Written"


def test_declining_continue_keeps_paused_selection(window, tmp_path):  # noqa: F811
    controller = window.full_auto_controller
    paths = (tmp_path / "Song.mp3",)
    controller._full_auto_batch = paths
    controller._continuing_local = True
    controller._on_full_auto_finished(dict(cancelled=True, companion_confirmation_cancelled=True))
    assert controller._full_auto_left == paths


def test_large_question_is_counted_once(window, monkeypatch, tmp_path):  # noqa: F811
    from beatneat.automation.full_auto_selection import Space
    from beatneat.ui import full_auto_controller
    from beatneat.ui.background_workers import FullAutoWorker, ScanCancellationToken

    controller = window.full_auto_controller
    paths = tuple(tmp_path / f"{i}.mp3" for i in range(600))
    service = window._create_ui_automation_service()
    service.update_settings(
        {
            "backup_directory": str(tmp_path / "copies"),
            "backup_strategy": "full_file",
            "recovery_max_file_count": 2,
        }
    )
    calls = []

    def preview(part):
        calls.append(len(part))
        return dict(
            confirmation_id="part",
            preview=dict(sources=[dict(path=str(path), size_bytes=500) for path in part]),
        )

    monkeypatch.setattr(service, "preview_full_auto", preview)
    worker = FullAutoWorker(service, paths, ScanCancellationToken())
    controller.job.worker = worker
    questions = []
    monkeypatch.setattr(
        full_auto_controller, "confirm_write", lambda parent, spec: questions.append(spec) or False
    )
    worker.companion_preview.connect(controller._on_companion_preview)
    try:
        worker.run()
        assert sum(calls) == 600 and max(calls) <= 256
        assert len(questions) == 1
        question = questions[0]
        assert len(question.rows) <= 256
        assert "600" in question.summary and "300 KB" in question.summary
        assert "Raise" in question.confirm_label
        assert "Undo" in question.reversibility
        history = Space(tmp_path, True, conversions=1, examples=["Sun.wav"], covers=2)
        message = full_auto_controller.space_summary(history)
        assert "1" in message and "Sun.wav" in message and "2" in message and "cover" in message
    finally:
        controller.job.worker = None


def test_processing_reports_unknown_and_unchecked_separately(window, monkeypatch):  # noqa: F811
    from beatneat.application.library_processing import LibraryProcessingResult

    controller = window.library_processing_controller
    monkeypatch.setattr(window, "_record_workflow_activity", lambda **values: None)
    result = LibraryProcessingResult(
        requested=152,
        audited=151,
        fingerprinted=151,
        identified=69,
        deep_researched=0,
        review_candidates=69,
        unresolved=82,
        blocked_or_failed=1,
        cancelled=False,
    )
    controller._on_library_processing_finished(result)
    assert window.status_label.text() == (
        "69 proposals wait for you. 82 songs weren't recognized. 1 could not be checked."
    )
