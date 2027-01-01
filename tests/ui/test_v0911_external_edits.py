from pathlib import Path
from typing import Any

from PySide6.QtWidgets import QPlainTextEdit, QPushButton, QWidget

from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory


def test_review_cover_without_folder_images_keeps_the_previewed_bytes(
    qtbot: Any, tmp_path: Path, monkeypatch: Any
) -> None:
    from tests.ui.test_v0864_preview_reservations_ui import _choose_cover, _embed, _window

    window, song, _ = _window(qtbot, tmp_path, embed_artwork=True, confirm_artwork_replacement=True)
    _choose_cover(window)
    edited = song.read_bytes() + b"outside"

    def confirm(*args: Any, **options: Any) -> bool:
        song.write_bytes(edited)
        return True

    monkeypatch.setattr(window.artwork_apply_controller, "_confirm_artwork_embedding", confirm)
    _embed(qtbot, window, monkeypatch)
    assert song.read_bytes() == edited


def test_old_cover_worker_cannot_open_a_question(monkeypatch: Any) -> None:
    from unittest.mock import Mock

    from beatneat.ui import external_edits
    from beatneat.ui.artwork_apply_controller import ArtworkApplyController

    show = Mock()
    monkeypatch.setattr(external_edits, "show_external_edits", show)
    controller = Mock()
    job = controller.mutation_job
    job.preview_abandoned = False
    ArtworkApplyController._show_external_edits(controller, [Mock()])
    controller.sender.return_value = job.worker
    job.preview_abandoned = True
    ArtworkApplyController._show_external_edits(controller, [Mock()])
    show.assert_not_called()
    job.preview_abandoned = False
    ArtworkApplyController._show_external_edits(controller, [Mock()])
    show.assert_called_once()


def test_cover_worker_keeps_the_refusal_and_offers_one_comparison(
    qtbot: Any, tmp_path: Path
) -> None:
    from beatneat.application.external_edits import external_edit
    from beatneat.ui.background_workers import ArtworkMutationWorker

    factory = create_session_factory(create_database(tmp_path / "test.sqlite3"))
    settings = UserSettings(external_edit_response="ask")

    def refused() -> None:
        external_edit(settings, factory, tmp_path / "song.mp3", 4, 1)
        raise ValueError("Changed")

    worker = ArtworkMutationWorker(refused)
    groups: list[Any] = []
    failures: list[str] = []
    worker.failed.connect(failures.append)
    worker.external_edits.connect(groups.append)
    worker.run()
    assert failures == ["Changed"]
    assert len(groups) == len(groups[0]) == 1


def test_activity_keeps_both_the_undo_error_and_the_comparison(
    tmp_path: Path, monkeypatch: Any
) -> None:
    from unittest.mock import Mock

    from tests.ui.test_album_cover_activity import _activity_undo

    from beatneat.application.external_edits import external_edit
    from beatneat.ui import external_edits
    from beatneat.ui.activity_wiring import ActivityController

    factory = create_session_factory(create_database(tmp_path / "test.sqlite3"))
    settings = UserSettings(external_edit_response="ask")
    controller = _activity_undo(monkeypatch, local=True)
    phase, work = controller._undo_runner.start.call_args.args
    show = Mock()
    monkeypatch.setattr(external_edits, "show_external_edits", show)
    controller._on_tool_undo_failed = Mock()

    def blocked(*args: Any, **kwargs: Any) -> None:
        external_edit(settings, factory, tmp_path / "song.mp3", 4, 1)
        raise ValueError("Changed")

    controller._window._create_ui_automation_service.return_value.invoke.side_effect = blocked
    result = work(Mock())
    show.assert_not_called()
    ActivityController._on_tool_undone(controller, phase, result)
    controller._on_tool_undo_failed.assert_called_once_with(phase, "Changed")
    assert [item.path for item in show.call_args.args[1]] == [tmp_path / "song.mp3"]


def test_tool_undo_offers_one_question_for_two_changed_songs(qtbot: Any, tmp_path: Path) -> None:
    from tests.ui.test_v0910r_measuring_page import _measured, _Songs, settle, tick

    from beatneat.application.external_edits import external_edit

    factory = create_session_factory(create_database(tmp_path / "test.sqlite3"))
    settings = UserSettings(external_edit_response="ask")

    class Songs(_Songs):
        def _undo(self, arguments: dict[str, Any]) -> dict[str, Any]:
            external_edit(settings, factory, tmp_path / Path(arguments["operation_id"]).name, 4, 1)
            raise ValueError("Changed")

    page, _ = _measured(qtbot, Songs())
    tick(page, "00000 Song.mp3", "00004 Song.mp3")
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: bool(page.changes))
    page.bar.undo_button.click()
    settle(qtbot, page, lambda: page.outcome.tone == "danger")
    assert len(page.changes) == 2
    assert len(page.findChildren(QPushButton, "compareChangedFiles")) == 1


def test_genres_delivers_a_single_question_after_a_refusal(qtbot: Any, tmp_path: Path) -> None:
    from beatneat.application.external_edits import external_edit
    from beatneat.ui.genres_page import GenresPage

    factory = create_session_factory(create_database(tmp_path / "test.sqlite3"))
    settings = UserSettings(external_edit_response="ask")

    class Service:
        def execute_genre_repair(self, **_options: Any) -> dict[str, Any]:
            for name in ("one.mp3", "two.mp3"):
                external_edit(settings, factory, tmp_path / name, 4, 1)
            return {"status": "failed", "written": 0, "outcomes": {"changed_since_preview": 2}}

    page = GenresPage(Service)
    qtbot.addWidget(page)
    assert page.start_execute("1" * 64, 2, synchronize_plex=False)
    qtbot.waitUntil(lambda: not page.running, timeout=8000)
    assert len(page.findChildren(QPushButton, "compareChangedFiles")) == 1


def test_ask_waits_for_a_choice_and_only_compares(qtbot: Any, tmp_path: Path) -> None:
    from beatneat.application.external_edits import collect_external_edits, external_edit
    from beatneat.ui.external_edits import show_external_edits

    parent = QWidget()
    qtbot.addWidget(parent)
    source = tmp_path / "sample.mp3"
    source.write_bytes(b"outside edit")
    factory = create_session_factory(create_database(tmp_path / "test.sqlite3"))
    settings = UserSettings(external_edit_response="ask")
    with collect_external_edits() as edits:
        external_edit(settings, factory, source, 4, 1)
    assert "differences" not in edits[0].report
    dialog = show_external_edits(parent, edits)
    read = dialog.findChild(QPushButton, "compareChangedFiles")
    assert read.isVisible() and not read.isDefault()
    source.write_bytes(b"later edit")
    read.click()
    box = dialog.findChild(QPlainTextEdit, "externalDifferences")
    qtbot.waitUntil(lambda: "4 → 10" in box.toPlainText(), timeout=5000)
    assert source.read_bytes() == b"later edit"
    dialog.close()


def test_a_file_missing_at_reread_is_never_reported_as_unchanged(tmp_path: Path) -> None:
    from beatneat.application.external_edits import external_edit

    factory = create_session_factory(create_database(tmp_path / "test.sqlite3"))
    report = external_edit(
        UserSettings(external_edit_response="rescan"), factory, tmp_path / "missing.mp3", 4, 1
    )["external_edit"]
    assert report["requires_preview"] and report["unread"]
    assert "differences" not in report
