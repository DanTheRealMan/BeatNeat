"""0.9.10: Fingerprint look-alikes in the window: what waits for it, the byte check, the player,
and where removed copies go. Moved here from test_main_window.py; synthetic files only."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from threading import Event
from typing import Any

import pytest
from PySide6.QtWidgets import QMessageBox
from tests.ui.look_alikes_pages import (
    answer,
    check_look_alikes,
    keep_settings,
    mark_others,
    said,
    seed_look_alikes,
)

from beatneat.application.exact_duplicate_service import ExactDuplicateAnalysis
from beatneat.config import UserSettings
from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.ui.home_workspace import RunningJob
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace


@pytest.fixture
def factory(tmp_path: Path) -> SessionFactory:
    return create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


def _open(qtbot: Any, factory: SessionFactory, **settings: Any) -> MainWindow:
    window = MainWindow(factory, user_settings=UserSettings(**settings))
    qtbot.addWidget(window)
    keep_settings(window)
    return window


def _read_bytes(key: str, total: int, read: int) -> ExactDuplicateAnalysis:
    """The result of a byte check of the page's group ``key``, with no identical files."""

    digest, length = key.split(":")
    return ExactDuplicateAnalysis(digest, total, read, (), (), (), False, duration_ms=int(length))


def _notices(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    shown: list[str] = []
    monkeypatch.setattr(QMessageBox, "information", lambda _p, title, *_a: shown.append(title))
    return shown


@pytest.mark.parametrize("job", ["scan", "duplicate_removal"])
def test_remove_names_the_job_it_waits_for(
    qtbot: Any, factory: SessionFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, job: str
) -> None:
    seed_look_alikes(factory, [[tmp_path / "first.mp3", tmp_path / "second.mp3"]])
    window = _open(qtbot, factory, backup_directory=str(tmp_path / "Recovery"))
    page = check_look_alikes(window)
    marked = mark_others(page)
    button = page.bar.apply_button
    assert button.isEnabled()

    held = True
    label = "Scanning folders" if job == "scan" else "Removing duplicate copies"
    if job == "duplicate_removal":
        window.lazy_pages.ensure(Workspace.DUPLICATES)
        monkeypatch.setattr(window.duplicates_controller, "write_running", lambda: held)
    monkeypatch.setattr(window, "_has_active_job", lambda **_options: held)
    monkeypatch.setattr(
        window.shell,
        "running_jobs",
        lambda: (RunningJob(label, key="scan" if job == "scan" else ""),) if held else (),
    )
    asked = answer(monkeypatch, yes=False)
    timer = window.job_surface_controller.strip_jobs.timer
    timer.timeout.emit()
    assert not button.isEnabled()
    assert page.bar.why_label.text() == f"Available when {label} finishes."
    window.look_alikes_controller.remove_marked()
    assert label in said(page) and not asked

    held = False
    timer.timeout.emit()
    assert button.isEnabled() and page.marked_copies() == marked
    button.click()
    assert len(asked) == 1


@pytest.mark.parametrize("identical", [False, True])
def test_the_byte_check_reads_one_group_and_changes_nothing(
    qtbot: Any, factory: SessionFactory, tmp_path: Path, identical: bool
) -> None:
    paths = [tmp_path / "Music" / "copy-a.mp3", tmp_path / "Music" / "copy-b.mp3"]
    seed_look_alikes(factory, [paths], contents=b"identical source bytes" if identical else None)
    before = [path.read_bytes() for path in paths]
    window = _open(qtbot, factory)
    page = check_look_alikes(window)
    page.open_group(page.model.listed()[0])
    page.group.bytes_button.click()
    qtbot.waitUntil(
        lambda: page.run.kind == "" and page.group.bytes_label.text() != "", timeout=30_000
    )

    words = [card.bytes.text() for card in page.group.cards]
    if identical:
        assert page.group.bytes_label.text() == "Files with the same bytes: 2. Read 2 of 2 files."
        assert all(word.startswith("Exact byte match") for word in words)
    else:
        assert page.group.bytes_label.text() == (
            "No two of the files read have the same bytes. Read 2 of 2 files."
        )
        assert words == ["Its bytes differ from the other files read"] * 2
    assert [path.read_bytes() for path in paths] == before
    assert page.marked_copies() == ()


def test_a_byte_result_stays_with_the_group_it_was_asked_for(
    qtbot: Any, factory: SessionFactory, tmp_path: Path
) -> None:
    groups = [
        [tmp_path / name / "first.mp3", tmp_path / name / "second.mp3"] for name in ("a", "b")
    ]
    seed_look_alikes(factory, groups)
    window = _open(qtbot, factory)
    page = check_look_alikes(window)
    first, second = page.model.listed()
    page.open_group(second)
    window.look_alikes_controller._on_exact_duplicate_finished(_read_bytes(first, 2, 2))
    assert page.group.bytes_label.text() == ""
    page.open_group(first)
    assert "No two of the files read" in page.group.bytes_label.text()
    # It ends when the group is read again after a change.
    page.read_again((first,), (page.model.group(first).found,))
    assert page.group.bytes_label.isHidden()


def test_a_file_that_was_not_read_takes_the_answer_of_the_byte_check_away(
    qtbot: Any, factory: SessionFactory, tmp_path: Path
) -> None:
    paths = [tmp_path / "Music" / name for name in ("a.mp3", "b.mp3", "c.mp3")]
    seed_look_alikes(factory, [paths])
    window = _open(qtbot, factory)
    page = check_look_alikes(window)
    key = page.model.listed()[0]
    page.open_group(key)

    def finished(**how: Any) -> tuple[str, dict[str, str]]:
        done = _read_bytes(key, 3, len(how.get("hashed_paths", ())))
        window.look_alikes_controller._on_exact_duplicate_finished(replace(done, **how))
        words = {card.path.name: card.bytes.text() for card in page.group.cards}
        return page.group.bytes_label.text(), words

    summary, words = finished(hashed_paths=tuple(paths[:2]), unavailable_paths=(paths[2],))
    assert summary == (
        "No two of the files read have the same bytes. Read 2 of 3 files. "
        "Not read: 1 could not be opened."
    )
    assert words["a.mp3"] == words["b.mp3"] != words["c.mp3"]
    summary, words = finished(hashed_paths=(paths[0],), stale_paths=(paths[1],))
    assert summary.startswith("The bytes could not be compared. Read 1 of 3 files.")
    assert (words["a.mp3"], words["c.mp3"]) == ("", "Not read")
    summary, words = finished(hashed_paths=(paths[0],), cancelled=True)
    assert summary == "Cancelled, so there is no answer yet. Read 1 of 3 files."
    assert set(words.values()) == {""}


def test_play_uses_the_built_in_player_and_the_page_says_what_it_does(
    qtbot: Any, factory: SessionFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = [tmp_path / "copy-a.mp3", tmp_path / "copy-b.mp3"]
    seed_look_alikes(factory, [paths])
    played: list[tuple[Path, str]] = []

    class Engine:
        state = "idle"

        def status(self) -> dict[str, object]:
            return {"state": self.state, "path": str(paths[1]), "position_seconds": 1.0}

        def close(self) -> None:
            return None

    class Operations:
        engine_object = Engine()

        def engine(self) -> Engine:
            return self.engine_object

        def play(self, *, path: str, player: str, **_options: object) -> dict[str, object]:
            played.append((Path(path), player))
            self.engine_object.state = "playing"
            return {}

    operations = Operations()
    monkeypatch.setattr(MainWindow, "_playback_operations", lambda self: operations)
    window = _open(qtbot, factory)
    page = check_look_alikes(window)
    page.open_group(page.model.listed()[0])
    card = next(card for card in page.group.cards if card.path == paths[1])
    card.play_button.click()
    qtbot.waitUntil(lambda: played == [(paths[1], "builtin")], timeout=30_000)
    qtbot.waitUntil(
        lambda: page.group.player_label.text().startswith("Playing copy-b.mp3"), timeout=30_000
    )
    assert card.play_button.text() == "Stop"
    assert page.marked_copies() == ()


def test_the_removal_runs_in_the_background_and_the_group_ends(
    qtbot: Any, factory: SessionFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed_look_alikes(factory, [[tmp_path / "copy-a.mp3", tmp_path / "copy-b.mp3"]])
    answer(monkeypatch)
    notices = _notices(monkeypatch)
    started, release = Event(), Event()

    def held(value: str) -> None:
        started.set()
        # Released only after the click returned: a removal on the window's thread would wait
        # here in vain and fail.
        assert release.wait(10)
        Path(value).unlink()

    monkeypatch.setattr("beatneat.application.duplicate_recycle.send2trash", held)
    window = _open(qtbot, factory, local_removal_destination="windows_recycle_bin")
    page = check_look_alikes(window)
    (path,) = mark_others(page)
    page.bar.apply_button.click()
    assert page.run.kind == "remove" and not page.bar.apply_button.isEnabled()
    qtbot.waitUntil(started.is_set, timeout=30_000)
    assert path.exists()
    # The person goes on elsewhere, so a message says the end of it.
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    release.set()
    qtbot.waitUntil(lambda: page.run.kind == "" and bool(said(page)), timeout=30_000)

    assert not path.exists()
    assert page.model.counts()["open"] == 0 and page.model.counts()["removed"] == 1
    assert "the Windows Recycle Bin" in said(page)
    # The Recycle Bin has the file: nothing to put back here.
    assert page.bar.done.isHidden()
    assert notices == []
    toast = window.toast_host.toasts[-1]
    assert toast.message.title == "1 copy removed" and toast.undo_button is None
    assert DuplicateRecoveryEventStore(factory).list_recent()[0].event_type == "COMPLETED"
    drawer = window.job_surface_controller.job_model
    assert any(
        drawer.item(row, 0).text().startswith("Duplicate recovery ·")
        and drawer.item(row, 1).text() == "Completed"
        for row in range(drawer.rowCount())
    )


def test_network_copies_go_to_the_recovery_folder_and_undo_brings_them_back(
    qtbot: Any, factory: SessionFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed_look_alikes(
        factory,
        [[tmp_path / "network-a.mp3", tmp_path / "network-b.mp3"]],
        contents=b"identical network audio",
    )
    asked = answer(monkeypatch)
    notices = _notices(monkeypatch)
    monkeypatch.setattr(
        "beatneat.application.duplicate_recycle.is_network_path", lambda _path: True
    )
    window = _open(
        qtbot,
        factory,
        backup_directory=str(tmp_path / "backups"),
        local_removal_destination="windows_recycle_bin",
    )
    page = check_look_alikes(window)
    (path,) = mark_others(page)
    page.bar.apply_button.click()
    qtbot.waitUntil(lambda: page.run.kind == "" and bool(said(page)), timeout=30_000)
    assert not path.exists()
    assert "Recycle Bin" not in asked[0] and "the recovery folder" in said(page)
    # The open page says the end and has the Undo: no message says it again.
    assert window.toast_host.toasts == ()
    assert not page.bar.done.isHidden() and page.bar.undo_button.isEnabled()
    page.bar.undo_button.click()
    qtbot.waitUntil(lambda: "1 copy is back" in said(page), timeout=30_000)

    assert path.read_bytes() == b"identical network audio"
    assert page.model.counts()["open"] == 1 and page.bar.done.isHidden()
    events = DuplicateRecoveryEventStore(factory).list_recent()
    assert [event.event_type for event in events][:2] == ["COMPLETED", "STARTED"]
    assert notices == []
    titles = [toast.message.title for toast in window.toast_host.toasts]
    assert any(title.startswith("Restored 1") for title in titles)


def test_a_declined_removal_is_in_recent_activity(
    qtbot: Any, factory: SessionFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = [tmp_path / "copy-a.mp3", tmp_path / "copy-b.mp3"]
    seed_look_alikes(factory, [paths])
    answer(monkeypatch, yes=False)
    window = _open(qtbot, factory, local_removal_destination="windows_recycle_bin")
    page = check_look_alikes(window)
    mark_others(page)
    page.bar.apply_button.click()
    assert all(path.exists() for path in paths)
    assert DuplicateRecoveryEventStore(factory).list_recent()[0].event_type == "CANCELLED"
    assert window.job_surface_controller.job_model.item(0, 1).text() == "Cancelled"


@pytest.mark.parametrize("notice", ["", 'Another program changed "a.mp3".'])
def test_a_restore_that_left_the_original_elsewhere_says_so(
    qtbot: Any, factory: SessionFactory, tmp_path: Path, notice: str
) -> None:
    """Undo goes through the restore every removal uses, so its notices show here too."""

    window = _open(qtbot, factory)
    warned: list[str] = []
    window._show_operation_warning = lambda _title, text: warned.append(text)  # type: ignore[method-assign]
    row = {"operation_id": "1", "path": str(tmp_path / "a.mp3")} | (
        {"notice": notice} if notice else {}
    )
    window.library_delete_controller._finish_restore(
        "restore", {"restored": [row], "failed": []}, None
    )
    assert warned == ([notice] if notice else [])
