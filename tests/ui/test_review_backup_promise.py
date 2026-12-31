"""Review saves the backup choice shown to the reviewer, including a delayed cover."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any, cast
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QThread
from PySide6.QtWidgets import QMessageBox
from pytestqt.qtbot import QtBot
from tests.ui.test_main_window import _ONE_PIXEL_PNG
from tests.ui.test_v0865_review_saved_covers import _embedded, _row_of, _select
from tests.ui.test_v0865_saved_cover_review_fixes import _approve_with_covers
from tests.unit.application.wsl_drive import save_over

from beatneat.application.saved_cover_writes import SavedCoverOutcome
from beatneat.application.saved_covers import SavedCover, covers_waiting_after_apply
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui import activity_wiring, artwork_apply_controller, review_apply_controller
from beatneat.ui.artwork_apply_controller import ArtworkApplyController
from beatneat.ui.main_window import MainWindow
from beatneat.ui.write_confirmation import WriteConfirmationSpec


def _strategy(window: MainWindow, keep: bool) -> None:
    """Change the setting as Settings does: in the window and in the saved settings."""

    window._user_settings = window._user_settings.model_copy(
        update={
            "backup_strategy": "full_file" if keep else "database_history",
            "apply_changes_immediately": False,
        }
    )
    with window._session_factory.begin() as session:
        UserSettingsRepository(session).save(window._user_settings)


@pytest.mark.parametrize(("keep", "later"), [(True, False), (False, True), (False, False)])
@pytest.mark.parametrize("kind", ["single", "queued", "bulk"])
def test_local_review_and_cover_keep_the_choice_shown_during_confirmation(
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    keep: bool,
    later: bool,
    kind: str,
) -> None:
    """The cover and tag originals stay even when neither setting keeps ordinary writes."""

    names = ("one", "two") if kind == "bulk" else ("one",)
    _factory, songs, window = _approve_with_covers(qtbot, tmp_path, names)
    _strategy(window, keep)
    _select(window, tuple(_row_of(window, song) for song in songs))
    specs: list[WriteConfirmationSpec] = []
    release = review_apply_controller.release_after_write
    released: list[Path] = []
    writes: list[bool] = []
    promises: list[tuple[bool, bool | None]] = []
    artwork = window.artwork_apply_controller
    execute = artwork._execute_authorized_artwork_cohort

    def confirm(_parent: object, spec: WriteConfirmationSpec, **_options: object) -> bool:
        specs.append(spec)
        _strategy(window, later)
        return True

    def release_tags(receipt: Any, root: Path) -> str | None:
        released.append(receipt.backup_path)
        return release(receipt, root)

    def embed(**options: Any) -> Any:
        writes.append(options["retain_backup"])
        # A fresh read must find the choice even if the window closes after writing tags.
        with _factory() as session:
            for cover in covers_waiting_after_apply(session, [options["primary_source"]]):
                promises.append((cover.sealed, cover.backup_retained))
        return execute(**options)

    monkeypatch.setattr(review_apply_controller, "confirm_write", confirm)
    monkeypatch.setattr(review_apply_controller, "release_after_write", release_tags)
    monkeypatch.setattr(artwork, "_execute_authorized_artwork_cohort", embed)
    monkeypatch.setattr(QMessageBox, "question", lambda *_a, **_k: QMessageBox.StandardButton.Yes)
    if kind == "queued":
        window._library_processing_thread = QThread(window)
        window.library_processing_controller._library_processing_current_path = songs[0]
    try:
        window.review_apply_controller.apply_review_selection()
        qtbot.waitUntil(lambda: bool(specs), timeout=15000)
        if kind == "queued":
            assert not writes and window._last_file_receipt is None
            window.library_processing_controller._library_processing_current_path = None
            window._library_processing_thread = None
        qtbot.waitUntil(
            lambda: (
                all(_embedded(song) == _ONE_PIXEL_PNG for song in songs)
                and window._file_mutation_thread is None
                and window._artwork_mutation_thread is None
            ),
            timeout=30000,
        )
        assert len(specs) == 1
        assert "Undo restores" in specs[0].reversibility
        assert "Each cover write has its own Undo" in specs[0].summary
        assert f"{2 * len(songs)} backups (about " in specs[0].summary
        assert not released
        assert writes == [True] * len(songs)
        assert promises == [(True, True)] * len(songs)
        receipt = window._last_bulk_file_receipt if kind == "bulk" else window._last_file_receipt
        assert receipt is not None
        for member in getattr(receipt, "member_receipts", (receipt,)):
            assert member.backup_path.is_file()
    finally:
        window.library_processing_controller._library_processing_current_path = None
        window._library_processing_thread = None
        window.close()


@pytest.mark.parametrize("keep", [True, False])
@pytest.mark.parametrize("server", [True, False])
def test_activity_confirms_current_writer_retention_and_never_rechecks_the_setting(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, keep: bool, server: bool
) -> None:
    _factory, (song,), window = _approve_with_covers(qtbot, tmp_path, ("one",))
    controller = window.activity_controller
    owed = SavedCover("decision", 1, song, "candidate", "a" * 64, {})
    controller._owed_covers = (owed,)
    if not server:
        # Earlier full-file and legacy seals still protect the original after a new choice.
        controller._owed_covers += tuple(
            replace(
                owed,
                inventory_record_id=n,
                path=tmp_path / f"{n}.mp3",
                sealed=True,
                backup_retained=prior,
            )
            for n, prior in enumerate((True, None, False), start=2)
        )
    _strategy(window, not keep if server else keep)
    specs: list[WriteConfirmationSpec] = []
    sent: list[SavedCover] = []
    events: list[str] = []

    def confirm(_parent: object, spec: WriteConfirmationSpec, **_options: object) -> bool:
        events.append("confirm")
        specs.append(spec)
        _strategy(window, not keep)
        return True

    class Writer:
        def call(
            self, operation: str, args: dict[str, object], *, timeout: float
        ) -> dict[str, Any]:
            events.append(operation)
            if operation == "review.saved_covers.preview":
                return {
                    "offered": True,
                    "covers": [{"path": str(song)}],
                    "backup_retained": keep,
                    "confirmation_id": "this-preview",
                }
            assert args == {"confirmation_id": "this-preview"}
            return {"message": "Written."}

    lease = window.writer_lease_controller
    monkeypatch.setattr(lease, "tool_server_connected", lambda: server)
    monkeypatch.setattr(lease, "connect_tool_server", lambda **_options: Writer())
    monkeypatch.setattr(activity_wiring, "confirm_write", confirm)
    monkeypatch.setattr(window.artwork_apply_controller, "write_owed_saved_covers", sent.extend)
    controller.write_saved_covers()
    qtbot.waitUntil(lambda: not controller._covers_runner.busy, timeout=15000)
    if server:
        assert events == ["review.saved_covers.preview", "confirm", "review.saved_covers.execute"]
        assert not sent
    else:
        assert events == ["confirm"]
        assert [saved.backup_retained for saved in sent] == [keep, True, True, keep]
    assert len(specs) == 1
    words = specs[0].reversibility
    assert ("Each cover write has its own Undo" in words) is keep
    if not keep:
        assert "old picture" in words and "cannot be undone" in words
        if not server:
            assert "2 of 4 cover" in words
    window.close()


def test_automatic_cover_catch_up_keeps_individual_promises_in_one_batch(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    controller = Mock()
    controller._execute_authorized_artwork_cohort.return_value.backup_notices = ()
    settings = controller._window._user_settings
    settings.backup_directory = str(tmp_path / "backups")
    settings.backup_strategy = "database_history"
    waiting = tuple(
        SavedCover(
            str(i),
            i,
            tmp_path / f"{i}.mp3",
            str(i),
            "a" * 64,
            {},
            sealed=True,
            backup_retained=keep,
        )
        for i, keep in enumerate((False, True, None), start=1)
    )
    for saved in waiting:
        saved.path.write_bytes(b"synthetic")

    def write(
        _factory: object, covers: tuple[SavedCover, ...], **options: Any
    ) -> SavedCoverOutcome:
        outcome = SavedCoverOutcome()
        for saved in covers:
            receipt, _pending = options["write_one"](saved, Mock(), Mock(), Mock(), None)
            outcome.written.append((saved, receipt))
        return outcome

    monkeypatch.setattr(artwork_apply_controller, "write_saved_covers", write)
    ArtworkApplyController.embed_saved_covers(cast(ArtworkApplyController, controller), waiting)
    start = controller._start_saved_cover_write.call_args
    assert start.kwargs["retain_backup"] is True
    result = start.args[0](Mock())
    calls = controller._execute_authorized_artwork_cohort.call_args_list
    assert [call.kwargs["retain_backup"] for call in calls] == [False, True, True]
    assert result.backup_retained is False
    assert result.backups_retained_count == 2


@pytest.mark.parametrize("first", ["read", "write"])
def test_startup_snapshot_cannot_race_a_saved_cover_write(first: str, tmp_path: Path) -> None:
    controller = Mock()
    controller._window._close_committed = False
    controller._window._safe_mode = False
    controller._window.database_writer_state = "ready"
    controller._window._pending_bundled_artwork_source = None
    controller._window._background_processing_conflicts.return_value = False
    controller._saved_covers_held.return_value = False
    controller._saved_cover_paths = set()
    controller._saved_covers_being_read = {}
    saved = SavedCover("1", 1, tmp_path / "one.mp3", "1", "a" * 64, {}, sealed=True)
    controller._saved_covers_ready = {1: saved} if first == "read" else {}
    controller._saved_cover_reader.busy = first == "read"
    controller._saved_cover_write_running = first == "write"
    controller._saved_cover_catch_up = first == "write"
    run = ArtworkApplyController._embed_saved_covers_when_idle.__get__(controller)
    run()
    controller.embed_saved_covers.assert_not_called()
    controller._read_owed_saved_covers.assert_not_called()
    controller._saved_cover_timer.start.assert_called_once()

    controller._saved_cover_reader.busy = controller._saved_cover_write_running = False
    run()
    if first == "read":
        controller.embed_saved_covers.assert_called_once_with((saved,))
    else:
        controller._read_owed_saved_covers.assert_called_once()


@pytest.mark.parametrize("keep_selection", [True, False])
def test_stopped_bulk_does_not_queue_cover_writes(tmp_path: Path, keep_selection: bool) -> None:
    from tests.unit.automation.test_stopped_review_apply_followthrough import _stopped

    controller = Mock()
    controller._confirmed_bulk_covers = (Mock(),)
    controller._file_mutation_keeps_review_selection = keep_selection
    publish_rows = review_apply_controller.ReviewApplyController._publish_apply_rows
    controller._publish_apply_rows = publish_rows.__get__(controller)
    stopped = _stopped(tmp_path / "one.mp3", tmp_path / "two.mp3")
    review_apply_controller.ReviewApplyController._publish_stopped_bulk_apply(controller, stopped)
    window = controller._window
    window.artwork_apply_controller.note_confirmed_bulk_covers.assert_not_called()
    queue = window.review_queue_controller
    publish = queue.reload_review_queue if keep_selection else queue.publish_completed_review_apply
    assert publish.call_args.kwargs["follow_saved_covers"] is False


def test_desktop_folder_picture_rechecks_everything_except_the_promised_backup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from contextlib import closing

    from tests.unit.automation.test_v0752_reviewer_artwork import _image

    from beatneat.application.uat_seed import seed_synthetic_uat
    from beatneat.automation.service import AutomationService

    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-folder-picture")
    image = tmp_path / "front.png"
    image.write_bytes(_image(size=(400, 400)))
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.update_settings(
            {"artwork_max_dimension": 300, "artwork_preserve_capped_originals": True}
        )
        preview = service.preview_cover_only(seed.source_path, image_path=image)
        plan = service._artwork_plan_cache[preview["confirmation_id"]].plan
        assert plan.companion_images and plan.backup_retained is True
        service.update_settings({"backup_strategy": "database_history"})
        controller = Mock()
        controller._window._session_factory = service.session_factory

        class ReadyToPublish(Exception):
            pass

        def stop(*_args: Any, **_kwargs: Any) -> None:
            raise ReadyToPublish

        def check() -> None:
            ArtworkApplyController._execute_authorized_artwork_cohort(
                cast(ArtworkApplyController, controller),
                authorizations=[(seed.source_path, Mock())],
                artwork=plan.artwork,
                backup_directory=plan.backup_directory,
                provenance=plan.provenance,
                primary_source=seed.source_path,
                retain_backup=True,
                companions=plan.companion_images,
                source_identities=plan.source_identities,
            )

        monkeypatch.setattr(artwork_apply_controller, "publish_cover_companions", stop)
        with pytest.raises(ReadyToPublish):
            check()
        service.update_settings({"artwork_preserve_capped_originals": False})
        with pytest.raises(ValueError, match="album image settings"):
            check()


@pytest.mark.parametrize("kind", ["single", "bulk", "cover"])
def test_the_window_names_the_original_it_keeps_after_another_save(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, kind: str
) -> None:
    """Database history only. Another program saves right after the write."""
    names = ("one", "two") if kind == "bulk" else ("one",)
    _factory, songs, window = _approve_with_covers(qtbot, tmp_path, names)
    # Exercise the release guard on ordinary tags or a separate Write them now.
    # Covers confirmed with the tags always keep their backups.
    window._user_settings = window._user_settings.model_copy(update={"embed_artwork": False})
    _strategy(window, False)
    _select(window, tuple(_row_of(window, song) for song in songs))
    module = artwork_apply_controller if kind == "cover" else review_apply_controller
    release, kept, warnings = module.release_after_write, list[Path](), list[str]()

    def after_another_save(receipt: Any, root: Path) -> str | None:
        song = getattr(receipt, "target_path", receipt.source_path)
        save_over(song, song.read_bytes() + b"somebody's edit")
        kept.append(receipt.backup_path)
        return release(receipt, root)

    monkeypatch.setattr(module, "release_after_write", after_another_save)
    monkeypatch.setattr(review_apply_controller, "confirm_write", lambda *_a, **_k: True)
    monkeypatch.setattr(QMessageBox, "question", lambda *_a, **_k: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(
        window, "_show_operation_warning", lambda _title, text: warnings.append(text)
    )
    try:
        window.review_apply_controller.apply_review_selection()
        if kind == "cover":
            qtbot.waitUntil(
                lambda: (
                    window._file_mutation_thread is None and window._file_preflight_thread is None
                ),
                timeout=15000,
            )
            with _factory() as session:
                (saved,) = covers_waiting_after_apply(session, songs)
            window._user_settings = window._user_settings.model_copy(update={"embed_artwork": True})
            _strategy(window, False)
            window.artwork_apply_controller.write_owed_saved_covers([saved])
        qtbot.waitUntil(
            lambda: any("keeps the original" in text for text in warnings), timeout=30000
        )
        (text,) = (text for text in warnings if "keeps the original" in text)
        assert len(kept) == len(songs)
        for backup in kept:
            assert backup.is_file() and f'the original at "{backup}"' in text
        if kind == "single":
            assert window._last_file_receipt is not None  # its Undo is still there
        qtbot.waitUntil(
            lambda: (
                window._file_mutation_thread is None and window._artwork_mutation_thread is None
            ),
            timeout=30000,
        )
    finally:
        window.close()
