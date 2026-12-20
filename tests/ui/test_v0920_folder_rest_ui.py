"""The desktop shows what moves along with an album, and one Rename can choose otherwise (0.9.2).

Every title, artist and folder here is invented."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from mutagen.id3 import ID3, TIT2
from PySide6.QtWidgets import QDialog, QLabel, QMessageBox, QPushButton, QWidget
from tests.ui.test_main_window import _seed_review_candidate
from tests.ui.test_v0920_rename_albums import _rename, _songs, window  # noqa: F401

from beatneat.application.folder_rest_plan import FolderRest, RestFile, StayingFiles
from beatneat.audio.synthetic_media import mpeg_frames
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import RootRepository
from beatneat.domain.scope import ScanRoot
from beatneat.ui import full_auto_controller, write_confirmation
from beatneat.ui.background_workers import FullAutoWorker, ScanCancellationToken
from beatneat.ui.desktop_writer import album_files_left_message
from beatneat.ui.filename_rename_controller import MOVE_FOLDER_REST, _chosen, _folder_choices
from beatneat.ui.full_auto_controller import FullAutoController
from beatneat.ui.main_window import MainWindow
from beatneat.ui.review_items import folder_rest_rows, other_files_text
from beatneat.ui.write_confirmation import (
    ChangeRow,
    PreviewChoice,
    StructuredWriteDialog,
    WriteConfirmationPanel,
    WriteConfirmationSpec,
    confirm_write,
)

ALBUM = {"01 - Low Tide.mp3", "old.mp3"}
type Answers = list[Callable[[WriteConfirmationPanel], bool]]


@pytest.fixture
def answers(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> Answers:
    """What the person does with each question, in order. A question too many fails."""

    if "window" in request.fixturenames:
        request.getfixturevalue("window")  # it answers every question with a failure
    monkeypatch.setattr(QMessageBox, "question", write_confirmation._ORIGINAL_QUESTION)

    planned: Answers = []

    def answer(dialog: StructuredWriteDialog) -> QDialog.DialogCode:
        accepted = planned.pop(0)(dialog.panel)
        return QDialog.DialogCode.Accepted if accepted else QDialog.DialogCode.Rejected

    monkeypatch.setattr(StructuredWriteDialog, "exec", answer)
    return planned


def _boxes(panel: WriteConfirmationPanel) -> dict[str, bool]:
    return {box.text(): box.isChecked() for box in panel.preview_boxes.values()}


def _files(tmp_path: Path) -> list[str]:
    library = tmp_path / "library"
    return sorted(
        path.relative_to(library).as_posix()
        for path in library.rglob("*")
        if path.is_file() and path.suffix != ".mp3"
    )


def _add(tmp_path: Path, *names: str, folder: str = "The Alders/Coastlines") -> None:
    for name in names:
        path = tmp_path / "library" / folder / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(name.encode())


def test_rename_lists_the_files_and_undo_brings_them_back(
    window: MainWindow,  # noqa: F811
    qtbot: Any,
    tmp_path: Path,
    answers: Answers,
) -> None:
    _add(tmp_path, "rip.log", "Scans/front.png")
    seen: list[str] = []

    def accept(panel: WriteConfirmationPanel) -> bool:
        seen.append(panel.spec.plain_text())
        assert _boxes(panel) == {MOVE_FOLDER_REST: True}
        assert panel.confirm_button.text() == panel.spec.button_label
        return True

    answers.append(accept)
    _status, detail = _rename(window, qtbot, ALBUM)
    assert '2 other files move along to "Coastlines (1969)"' in seen[0]
    assert "rip.log, Scans/front.png" in seen[0]
    assert MOVE_FOLDER_REST in seen[0]
    assert detail.startswith("2 other files moved along. ")
    assert _files(tmp_path) == [
        "The Alders/Coastlines (1969)/Scans/front.png",
        "The Alders/Coastlines (1969)/rip.log",
    ]
    assert not (tmp_path / "library" / "The Alders" / "Coastlines").exists()

    answers.append(lambda panel: "come back" in panel.spec.plain_text())
    window.filename_rename_controller.undo_last_filename_change()
    qtbot.waitUntil(
        lambda: (
            window._filename_mutation_thread is None
            and "Undo completed" in window.status_label.text()
        ),
        timeout=60_000,
    )
    assert _files(tmp_path) == [
        "The Alders/Coastlines/Scans/front.png",
        "The Alders/Coastlines/rip.log",
    ]
    assert "2 other files moved back." in window.status_label.toolTip()
    assert answers == []


def test_another_choice_makes_a_new_preview_and_asks_again(
    window: MainWindow,  # noqa: F811
    qtbot: Any,
    tmp_path: Path,
    answers: Answers,
) -> None:
    _add(tmp_path, "rip.log")

    def choose_otherwise(panel: WriteConfirmationPanel) -> bool:
        (box,) = panel.preview_boxes.values()
        box.setChecked(False)
        assert panel.confirm_button.text() == "Preview again"
        box.setChecked(True)
        assert panel.confirm_button.text() == panel.spec.button_label
        box.setChecked(False)
        return True

    second: list[str] = []

    def accept(panel: WriteConfirmationPanel) -> bool:
        assert _boxes(panel) == {MOVE_FOLDER_REST: False}
        second.append(panel.spec.plain_text())
        return True

    answers.extend([choose_otherwise, accept])
    _rename(window, qtbot, ALBUM)
    assert answers == []
    assert 'stays in the old folder "Coastlines": rip.log.' in second[0]
    assert "move along to" not in second[0]
    assert _files(tmp_path) == ["The Alders/Coastlines/rip.log"]
    assert all("(1969)" in song for song in _songs(tmp_path))
    assert window._user_settings.move_folder_rest  # only this once


DOUBT = "This folder doesn't look like one album's own folder."
MINE = ("diary.txt", "guest list.xlsx", "beach.jpg", "trip.jpg")


@pytest.mark.parametrize("window", ("Documents",), indirect=True)
def test_a_doubtful_folder_has_a_box_that_is_off_until_the_person_ticks_it(
    window: MainWindow,  # noqa: F811
    qtbot: Any,
    tmp_path: Path,
    answers: Answers,
) -> None:
    _add(tmp_path, *MINE, folder="Documents")
    window._user_settings = window._user_settings.model_copy(
        update={"apply_changes_immediately": False}
    )
    question = 'Move the other files in "Documents" along'
    seen: list[str] = []

    def tick(panel: WriteConfirmationPanel) -> bool:
        assert _boxes(panel) == {question: False}
        (box,) = panel.preview_boxes.values()
        assert box.accessibleDescription() == DOUBT
        notes = panel.findChildren(QLabel, "writePreviewChoiceNote")
        assert [note.text() for note in notes] == [DOUBT]
        listed = panel.spec.other_files
        assert all(name in listed for name in MINE) and "Move along" not in listed
        box.setChecked(True)
        assert panel.confirm_button.text() == "Preview again"
        return True

    def accept(panel: WriteConfirmationPanel) -> bool:
        assert _boxes(panel) == {question: True}
        seen.append(panel.spec.plain_text())
        return True

    answers.extend([tick, accept])
    _rename(window, qtbot, ALBUM)
    assert answers == []
    assert "\"Documents\" doesn't look like one album's own folder. Check the list" in seen[0]
    assert '3 other files of "Documents" move along to "Coastlines (1969)"' in seen[0]
    assert _files(tmp_path) == [
        "Documents/guest list.xlsx",
        *(
            f"The Alders/Coastlines (1969)/{name}"
            for name in ("beach.jpg", "diary.txt", "trip.jpg")
        ),
    ]


@pytest.mark.parametrize("window", ("Documents",), indirect=True)
def test_without_a_question_the_files_of_a_doubtful_folder_stay(
    window: MainWindow,  # noqa: F811
    qtbot: Any,
    tmp_path: Path,
    answers: Answers,
) -> None:
    _add(tmp_path, *MINE, folder="Documents")
    _status, detail = _rename(window, qtbot, ALBUM)
    assert answers == []
    assert DOUBT in detail
    assert _files(tmp_path) == sorted(f"Documents/{name}" for name in MINE)


def test_the_boxes_for_clear_and_doubtful_folders() -> None:
    """Both kinds in one Rename: each box says what it is about, and what is ticked counts."""

    clear = FolderRest(Path("Alma/Pier"), Path("new/Pier"), (RestFile("rip.log", 1, 1),))
    doubt = FolderRest(Path("Documents"), Path("new/Quay"), clear.files, doubtful=True)
    stays = StayingFiles(Path("Photos"), ("1.jpg",), DOUBT, can_go=True)
    taken = StayingFiles(Path("Alma/Pier"), ("2.jpg",), "Its name is taken.")

    def boxes(moving: tuple[Any, ...], staying: tuple[Any, ...], choice: Any, again: bool) -> Any:
        preview = SimpleNamespace(moving_along=moving, staying_files=staying)
        return _folder_choices(preview, choice, again=again)  # type: ignore[arg-type]

    def shown(*args: Any) -> list[tuple[str, bool, str]]:
        return [(box.text, box.on, box.note) for box in boxes(*args)]

    assert boxes((), (), "own", False) == ()
    assert shown((), (), "own", True) == [(MOVE_FOLDER_REST, True, "")]
    assert shown((), (taken,), False, False) == [(MOVE_FOLDER_REST, False, "")]
    assert shown((), (stays,), "own", False) == [
        ('Move the other files in "Photos" along', False, DOUBT)
    ]
    both = boxes((clear,), (stays,), "own", False)
    assert [(box.text, box.on) for box in both] == [
        (MOVE_FOLDER_REST, True),
        ('Move the other files in "Photos" along too', False),
    ]
    assert [box.on for box in boxes((clear, doubt), (), True, True)] == [True, True]
    files, doubtful = (box.key for box in both)
    assert _chosen(both, frozenset()) is False
    assert _chosen(both, frozenset({doubtful})) is False
    assert _chosen(both, frozenset({files})) == "own"
    assert _chosen(both, frozenset({files, doubtful})) is True
    assert _chosen(both[1:], frozenset()) == "own"


def test_the_confirmation_opens_a_list_of_every_file(qtbot: Any) -> None:
    names = [f"Scans/{number:03d}.png" for number in range(400)]
    text = other_files_text(
        [{"folder": "Pier", "target": "new", "count": 400, "names": names}],
        [{"folder": "All", "count": 1_500, "names": names[:2], "reason": ""}],
    )
    spec = WriteConfirmationSpec(
        title="Rename", summary="", rows=(), steps=("Rename.",), other_files=text
    )
    dialog = StructuredWriteDialog(spec)
    qtbot.addWidget(dialog)
    dialog.show()
    panel = dialog.panel
    assert panel.files_toggle is not None and panel.files_list is not None
    assert panel.files_toggle.text() == "All other files that move along or stay"
    assert not panel.files_list.isVisible()
    panel.files_toggle.click()
    assert panel.files_list.isVisible()
    lines = panel.files_list.toPlainText().splitlines()
    assert lines[1:401] == names and lines[-1] == "and 1,498 more"
    panel.files_toggle.click()
    assert not panel.files_list.isVisible()


def test_an_album_with_only_songs_needs_no_question(
    window: MainWindow,  # noqa: F811
    qtbot: Any,
    tmp_path: Path,
    answers: Answers,
) -> None:
    _status, detail = _rename(window, qtbot, ALBUM)
    assert answers == [] and "moved along" not in detail
    assert not (tmp_path / "library" / "The Alders" / "Coastlines").exists()


def test_a_changed_choice_never_confirms_the_write(qtbot: Any, answers: Answers) -> None:
    spec = WriteConfirmationSpec(
        title="Rename",
        summary="2 files",
        rows=(ChangeRow("Low Tide", "Filename", "old", "new"),),
        steps=("Rename.",),
        reversibility="Undo.",
        confirm_label="Rename 2 Files",
        preview_choices=(
            PreviewChoice("files", MOVE_FOLDER_REST, True),
            PreviewChoice("more", "And more", False, "Why it is off."),
        ),
    )
    again: list[frozenset[str]] = []

    def change(panel: WriteConfirmationPanel) -> bool:
        for box in panel.preview_boxes.values():
            box.toggle()
        return True

    answers.extend([change, lambda _panel: True, change])
    assert confirm_write(None, spec, on_preview_again=again.append) is False
    assert again == [frozenset({"more"})]
    assert confirm_write(None, spec, on_preview_again=again.append) is True
    assert again == [frozenset({"more"})]
    assert confirm_write(None, spec) is False  # also where no one offers a new preview


def test_the_rows_and_the_notice_after_a_crash_say_it_plainly() -> None:
    folder = {"folder": "Music/Coastlines", "target": "Music/Coastlines (1969)", "message": "m"}
    along, emptied = folder_rest_rows([{**folder, "count": 2}, {**folder, "count": 0}])
    assert (along.field, along.after) == ("2 other files", "Music/Coastlines (1969)")
    assert (emptied.field, emptied.after) == ("Old folder", "Removed once it is empty")
    assert album_files_left_message(("Scans/a.png",)) == (
        "BeatNeat finished moving an album. a.png stays in its old folder. Activity says why, at "
        "the change that moved the album."
    )
    assert "a, b, c and 1 more stay in the old folder." in album_files_left_message(
        ("a", "b", "c", "d")
    )


@pytest.mark.parametrize("songs", (1, 2))
def test_review_lists_and_moves_the_files_with_the_last_song(
    qtbot: Any, tmp_path: Path, answers: Answers, songs: int
) -> None:
    library = tmp_path / "library"
    folder = library / "The Alders - Coastlines [FLAC]"
    (folder / "Scans").mkdir(parents=True)
    (folder / "Scans" / "front.png").write_bytes(b"front")
    factory = create_session_factory(create_database(tmp_path / "review.sqlite3"))
    with factory.begin() as session:
        RootRepository(session).upsert_root(ScanRoot(path=library, recursive=True), available=True)
    for number in range(1, songs + 1):
        song = folder / f"{number}.mp3"
        tags = ID3()
        tags.add(TIT2(encoding=3, text=[f"Old {number}"]))
        tags.save(song, v2_version=3)
        with song.open("ab") as stream:
            stream.write(mpeg_frames(layer=3, frames=20 + number, kbps=128))
        _seed_review_candidate(
            factory,
            song,
            title=f"Tide {number}",
            artist="The Alders",
            album="Coastlines",
            current_album="Coastlines",
        )
    window = MainWindow(  # noqa: F811
        factory,
        user_settings=UserSettings(
            path_update_mode="standardized",
            naming_template="{album_artist}/{album}/{title}.mp3",
            backup_directory=str(tmp_path / "backups"),
            apply_changes_immediately=True,
        ),
    )
    qtbot.addWidget(window)
    window.review_page.review_table.selectAll()
    seen: list[str] = []
    answers.append(lambda panel: bool(seen.append(panel.spec.plain_text())) or True)
    window.findChild(QPushButton, "approveAndApplyChangesButton").click()
    target = library / "The Alders" / "Coastlines" / "Scans" / "front.png"
    qtbot.waitUntil(
        lambda: (
            target.is_file()
            and window._file_preflight_thread is None
            and window._file_mutation_thread is None
        ),
        timeout=60_000,
    )
    assert answers == []
    assert "1 other file" in seen[0] and str(folder) in seen[0]
    assert not folder.exists()
    assert window._last_file_receipt is not None or window._last_bulk_file_receipt is not None


@pytest.mark.parametrize("count", (0, 2))
def test_full_auto_asks_only_when_files_move_along(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, count: int
) -> None:
    song = tmp_path / "Coastlines" / "last.mp3"
    entry = {
        "path": str(song),
        "target_path": "new/last.mp3",
        "folder_rest": {"plan_id": "0" * 64, "file_count": count},
        "folder": str(song.parent),
        "target": "new",
        "count": count,
        "names": ["rip.log", "Scans/1.png"][:count],
        "message": "What happens.",
    }
    stays = {"folder": "Documents", "count": 1, "names": ["diary.txt"], "reason": "A doubt."}
    done: list[str] = []
    service = SimpleNamespace(
        preview_full_auto=lambda _paths: {
            "confirmation_id": "exact",
            "preview": {"folder_rests": [entry]},
            "staying_files": [stays],
        },
        execute_full_auto=lambda _paths, **options: (
            done.append(options["confirmation_id"]) or {"applied_count": 1}
        ),
    )
    parent = QWidget()
    qtbot.addWidget(parent)
    controller = FullAutoController(parent)
    worker = FullAutoWorker(service, (song,), ScanCancellationToken())
    controller.job.worker = worker
    worker.companion_preview.connect(controller._on_companion_preview)
    rows: list[str] = []

    def confirm(_parent: object, spec: WriteConfirmationSpec, **_options: object) -> bool:
        rows.extend(row.field for row in spec.rows)
        assert spec.other_files.splitlines() == [
            f"Move along from {song.parent} to new:", "rip.log", "Scans/1.png", "",
            "Stay in Documents: A doubt.", "diary.txt",
        ]  # fmt: skip
        return True

    monkeypatch.setattr(full_auto_controller, "confirm_write", confirm)
    worker.run()
    assert done == ["exact"]
    assert rows == (["2 other files"] if count else [])
