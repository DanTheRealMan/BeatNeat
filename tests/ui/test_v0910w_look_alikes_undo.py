"""0.9.10: what goes along when Fingerprint look-alikes removes copies, what its question says
first, and what Undo brings back, from the page and from Activity. Synthetic files only."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from tests.ui.look_alikes_pages import (
    answer,
    check_look_alikes,
    keep_settings,
    look_alikes_page,
    mark_others,
    open_look_alikes,
    said,
    seed_look_alikes,
)
from tests.ui.test_v099_keyboard import _down_the_page

from beatneat.application.duplicate_recycle import RecoverableFileRemovalService
from beatneat.automation.service import AutomationService
from beatneat.db.audio_quality_repository import AudioQualityStore, ProfileEntry
from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.models import FingerprintModel, InventoryRecordModel
from beatneat.db.repositories import RootRepository
from beatneat.db.ui_state_repository import ToolAuditRecord, ToolAuditRepository
from beatneat.domain.audio_quality import DecodedFacts, HeaderFacts, QualityProfile
from beatneat.domain.audit_currency import AUDIT_VERSION
from beatneat.domain.scope import ScanRoot
from beatneat.ui.look_alikes_model import decision_words
from beatneat.ui.look_alikes_page import LookAlikesPage
from beatneat.ui.main_window import MainWindow

_WAIT = 30_000
Open = Callable[[], MainWindow]


@pytest.fixture
def factory(tmp_path: Path) -> SessionFactory:
    return create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


@pytest.fixture
def open_window(qtbot: Any, factory: SessionFactory, tmp_path: Path) -> Open:
    """Each call is a start of the program on the same database."""

    def start() -> MainWindow:
        window = MainWindow(factory)
        qtbot.addWidget(window)
        keep_settings(window, backup_directory=str(tmp_path / "Recovery"))
        window._show_operation_warning = lambda *_words: None  # type: ignore[method-assign]
        return window

    return start


def _songs(folder: Path, count: int = 2) -> list[list[Path]]:
    return [
        [folder / place / f"{song}.mp3" for place in ("Main", "Phone", "Loose")]
        for song in ("Harbor", "Low Tide", "Paper Moons")[:count]
    ]


def _keep_main(page: LookAlikesPage) -> tuple[Path, ...]:
    """The person keeps the copy in Main, whatever is suggested."""

    for row in page.model.groups():
        page.open_group(row.key)
        page.keep_only(next(each.path for each in row.found.members if "Main" in each.path.parts))
    page.show_list()
    return page.marked_copies()


def _remove(window: MainWindow, qtbot: Any) -> LookAlikesPage:
    page = window.look_alikes_controller.page
    assert page is not None
    page.bar.apply_button.click()
    qtbot.waitUntil(lambda: page.run.kind == "" and bool(said(page)), timeout=_WAIT)
    return page


def _undo(window: MainWindow, qtbot: Any) -> str:
    """Press Undo on the page. What the page says at its end."""

    page = window.look_alikes_controller.page
    assert page is not None
    page._say("")
    page.bar.undo_button.click()
    qtbot.waitUntil(
        lambda: bool(said(page)) and not window.library_delete_controller.job.active(),
        timeout=_WAIT,
    )
    return said(page)


# What goes along -------------------------------------------------------------------------------


@pytest.mark.parametrize("where", ["page", "activity"])
def test_playlist_lines_follow_and_undo_brings_them_back(
    open_window: Open,
    qtbot: Any,
    factory: SessionFactory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    where: str,
) -> None:
    """The same Undo, from the page or after a restart from Activity, also when one copy failed."""

    music = tmp_path / "Music"
    seed_look_alikes(factory, _songs(music))
    playlist = music / "Evening.m3u8"
    lines = b"#EXTM3U\nMain/Harbor.mp3\nPhone/Low Tide.mp3\n"
    playlist.write_bytes(lines)
    window = open_window()
    with factory.begin() as session:
        RootRepository(session).upsert_root(ScanRoot(path=music, recursive=True), available=True)
    page = check_look_alikes(window)
    marked = _keep_main(page)
    before = {path: path.read_bytes() for path in marked}
    stuck = music / "Loose" / "Low Tide.mp3"
    real = RecoverableFileRemovalService.remove

    def remove(self: Any, *, path: Path, **more: Any) -> Any:
        if path == stuck:
            raise PermissionError("the file is open in another program")
        return real(self, path=path, **more)

    monkeypatch.setattr(RecoverableFileRemovalService, "remove", remove)
    asked = answer(monkeypatch)
    page = _remove(window, qtbot)
    assert "Evening.m3u8" in asked[0]
    assert [path for path in marked if path.exists()] == [stuck]
    assert playlist.read_bytes().replace(b"\\", b"/").count(b"Main/") == 2
    assert page.undoable == 3 and str(stuck) in said(page)

    if where == "page":
        assert "3 copies are back" in _undo(window, qtbot)
    else:
        window.close()
        window = open_window()
        window.shell.refresh_home()
        # One removal is one row, whatever failed in it.
        (change,) = window.home_workspace.overview.changes
        assert (change.category, len(change.operation_ids)) == ("duplicate_removal", 3)
        route = window.shell.undo_route(change)
        assert route is not None
        route()
        qtbot.waitUntil(lambda: all(path.exists() for path in marked), timeout=_WAIT)
        qtbot.waitUntil(lambda: not window.library_delete_controller.job.active(), timeout=_WAIT)
    assert {path: path.read_bytes() for path in marked} == before
    assert playlist.read_bytes() == lines
    # The copies are look-alikes again at once, with everything that was known of them.
    page = check_look_alikes(window)
    assert [len(row.found.members) for row in page.model.groups()] == [3, 3]


def test_undo_gives_the_record_its_fingerprint_and_identification_back(
    open_window: Open, qtbot: Any, factory: SessionFactory, tmp_path: Path, monkeypatch: Any
) -> None:
    seed_look_alikes(factory, _songs(tmp_path / "Music", 1))

    def records() -> list[dict[str, Any]]:
        with factory() as session:
            return [
                {
                    column.key: getattr(row, column.key)
                    for column in InventoryRecordModel.__mapper__.column_attrs
                    if column.key not in {"updated_at", "pipeline_updated_at"}
                }
                for row in session.query(InventoryRecordModel).order_by(InventoryRecordModel.id)
            ]

    with factory.begin() as session:
        for row in session.query(InventoryRecordModel):
            row.identification_state = "identified"
            row.review_state = "approved"
            row.confidence_score = 0.97
            row.audio_integrity_state = "pass"
            row.audio_integrity_version = AUDIT_VERSION
    before = records()
    window = open_window()
    page = check_look_alikes(window)
    _keep_main(page)
    answer(monkeypatch)
    _remove(window, qtbot)
    assert records() != before
    _undo(window, qtbot)
    assert records() == before


# The question ----------------------------------------------------------------------------------


def _damage(factory: SessionFactory, path: Path) -> None:
    with factory.begin() as session:
        row = session.query(InventoryRecordModel).filter_by(path=str(path)).one()
        row.audio_integrity_state = "fail"
        row.audio_integrity_version = AUDIT_VERSION
        row.audio_integrity_findings = (
            '[{"code": "decode_failure", "severity": "fail", "summary": "Synthetic"}]'
        )


def _measure(factory: SessionFactory, *paths: Path) -> None:
    """These files play without an error."""

    profile = QualityProfile(
        header=HeaderFacts(codec="mp3", bitrate_kbps=192.0, bitrate_mode="cbr"),
        decoded=DecodedFacts(seconds=180.0),
        status="analysed",
    )
    facts = {path: path.stat() for path in paths}
    AudioQualityStore(factory).put_many(
        [ProfileEntry(str(p), s.st_size, s.st_mtime_ns, profile) for p, s in facts.items()]
    )


def test_a_damaged_copy_is_named_and_never_suggested_but_a_person_may_keep_it(
    open_window: Open, qtbot: Any, factory: SessionFactory, tmp_path: Path, monkeypatch: Any
) -> None:
    ((main, phone, loose), second) = _songs(tmp_path / "Music")
    seed_look_alikes(factory, [[main, phone, loose], second])
    _damage(factory, main)
    for path in second:
        _damage(factory, path)
    # Only a copy that is known to play well goes ahead of a damaged one.
    _measure(factory, phone, loose)
    window = open_window()
    page = check_look_alikes(window)
    first, broken = page.model.groups()
    assert first.found.suggested != main and broken.found.suggested is None
    page.bar.all_button.click()  # Keep suggested in the sure groups
    assert first.marked == {main, *(first.found.others(first.found.suggested))}
    assert not broken.marked
    page.open_group(first.key)
    cards = {card.path: card for card in page.group.cards}
    checked = cards[main].values["check"]
    assert "damaged" in checked.text() and "Integrity check" in checked.accessibleName()
    assert cards[main].suggested.isHidden()
    page.keep_only(main)
    asked = answer(monkeypatch)
    _remove(window, qtbot)
    question = asked[0]
    assert (
        f"The copy that stays failed the integrity check. File: {Path('Main', main.name)}"
        in question
    )
    assert main.exists() and not phone.exists() and not loose.exists()


def test_a_marked_file_that_vanishes_during_the_question_is_said_in_plain_words(
    open_window: Open, qtbot: Any, factory: SessionFactory, tmp_path: Path, monkeypatch: Any
) -> None:
    ((main, phone, loose),) = _songs(tmp_path / "Music", 1)
    seed_look_alikes(factory, [[main, phone, loose]])
    window = open_window()
    page = check_look_alikes(window)
    _keep_main(page)

    from PySide6.QtWidgets import QMessageBox

    def question(*_args: object) -> object:
        phone.unlink()
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", question)
    _remove(window, qtbot)
    assert main.exists() and "WinError" not in said(page) and "Errno" not in said(page)
    assert loose.exists() or page.undoable


# Undo ------------------------------------------------------------------------------------------


def _recovery_copies(folder: Path) -> list[Path]:
    return sorted(path for path in folder.rglob("*.mp3") if path.is_file())


def test_undo_names_the_copy_that_did_not_come_back_each_time(
    open_window: Open, qtbot: Any, factory: SessionFactory, tmp_path: Path, monkeypatch: Any
) -> None:
    seed_look_alikes(factory, _songs(tmp_path / "Music"))
    window = open_window()
    page = check_look_alikes(window)
    marked = _keep_main(page)
    asked = answer(monkeypatch)
    _remove(window, qtbot)
    lost = _recovery_copies(tmp_path / "Recovery")[0]
    lost.unlink()

    # The page says it, after a declined question too.
    asked_undo = answer(monkeypatch, yes=False)
    words = _undo(window, qtbot)
    assert "did not come back" in asked_undo[0] or "missing" in asked_undo[0]
    assert words.startswith("Nothing was put back.") and page.undoable == 4

    answer(monkeypatch)
    words = _undo(window, qtbot)
    (missing,) = [path for path in marked if not path.exists()]
    assert words.startswith("3 copies are back") and "1 copy did not come back" in words
    assert f"{missing.name}: its copy in the recovery folder is missing" in words
    assert page.outcome.tone == "danger" and page.undoable == 1
    # Undo again: it still says so, and nothing is green.
    words = _undo(window, qtbot)
    assert words.startswith("Nothing was put back.") and missing.name in words
    assert page.outcome.tone == "danger" and page.undoable == 1
    assert len(asked) == 1


def _undo_in_activity(window: MainWindow, qtbot: Any) -> None:
    """Undo on the removal's row, as Home and Activity offer it."""

    window.shell.refresh_home()
    (change,) = (
        each
        for each in window.home_workspace.overview.changes
        if each.category == "duplicate_removal" and not each.is_undo
    )
    route = window.shell.undo_route(change)
    assert route is not None
    # What the window still reads after an earlier Undo would refuse this one.
    qtbot.waitUntil(
        lambda: not window._has_active_job(ignore_identification=True, ignore_cover_discovery=True),
        timeout=_WAIT,
    )
    route()
    assert window.library_delete_controller.job.active()
    # Between its check and the restore the job has no thread for a moment.
    controller = window.library_delete_controller
    qtbot.waitUntil(
        lambda: not controller.job.active() and not controller._restore_operations, timeout=_WAIT
    )


@pytest.mark.parametrize("where", ["page", "activity"])
@pytest.mark.parametrize("lost", ["Harbor", "Low Tide", "Paper Moons"])
def test_a_lost_copy_keeps_no_song_of_its_playlist_back(
    open_window: Open,
    qtbot: Any,
    factory: SessionFactory,
    tmp_path: Path,
    monkeypatch: Any,
    where: str,
    lost: str,
) -> None:
    """Three songs in one playlist, one recovery copy gone, and Undo again when it is there."""

    music = tmp_path / "Music"
    songs = _songs(music, 3)
    seed_look_alikes(factory, songs)
    playlist = music / "Evening.m3u8"
    lines = b"Phone/Harbor.mp3\nPhone/Low Tide.mp3\nPhone/Paper Moons.mp3\n"
    playlist.write_bytes(lines)
    window = open_window()
    with factory.begin() as session:
        RootRepository(session).upsert_root(ScanRoot(path=music, recursive=True), available=True)
    marked = _keep_main(check_look_alikes(window))
    answer(monkeypatch)
    page = _remove(window, qtbot)
    removed = playlist.read_bytes()
    gone = music / "Phone" / f"{lost}.mp3"
    (copy,) = [
        path
        for path in _recovery_copies(tmp_path / "Recovery")
        if path.name == gone.name and (path.parent / "playlists").is_dir()
    ]
    copy.rename(tmp_path / "found later")

    if where == "page":
        words = _undo(window, qtbot)
        assert words.startswith("5 copies are back") and page.undoable == 1
        assert f"{gone.name}: its copy in the recovery folder is missing" in words
        assert "playlist" not in words
    else:
        _undo_in_activity(window, qtbot)
    assert [path for path in marked if not path.exists()] == [gone]
    at = [path.stem for path in (song[1] for song in songs)].index(lost)
    now, before = removed.splitlines(keepends=True), lines.splitlines(keepends=True)
    before[at] = now[at]
    assert playlist.read_bytes() == b"".join(before)

    (tmp_path / "found later").rename(copy)
    if where == "page":
        assert _undo(window, qtbot).startswith("1 copy is back")
    else:
        _undo_in_activity(window, qtbot)
    assert gone.exists() and playlist.read_bytes() == lines


def test_a_playlist_that_something_else_changed_is_named_and_left_alone(
    open_window: Open, qtbot: Any, factory: SessionFactory, tmp_path: Path, monkeypatch: Any
) -> None:
    music = tmp_path / "Music"
    seed_look_alikes(factory, _songs(music))
    playlist = music / "Evening.m3u8"
    playlist.write_bytes(b"Phone/Harbor.mp3\nPhone/Low Tide.mp3\n")
    window = open_window()
    with factory.begin() as session:
        RootRepository(session).upsert_root(ScanRoot(path=music, recursive=True), available=True)
    marked = _keep_main(check_look_alikes(window))
    answer(monkeypatch)
    page = _remove(window, qtbot)
    changed = b"Main/Another Song.mp3\n"  # None of the songs, so there is no line to put back.
    playlist.write_bytes(changed)
    asked = answer(monkeypatch)
    words = _undo(window, qtbot)
    for text in (asked[0], words):
        assert "Evening.m3u8: This playlist changed since" in text
        assert "kept copy" in text
        assert "playlist editor" in text and "Harbor.mp3" in text and "Low Tide.mp3" in text
    assert words.startswith("4 copies are back") and page.outcome.tone == "danger"
    assert "1 playlist stays as it is now, without this change:" in words
    assert all(path.exists() for path in marked) and page.undoable == 0
    assert playlist.read_bytes() == changed


@pytest.mark.parametrize("where", ["page", "activity"])
def test_an_undo_waits_for_a_playlist_whose_folder_is_away_and_says_so(
    open_window: Open,
    qtbot: Any,
    factory: SessionFactory,
    tmp_path: Path,
    monkeypatch: Any,
    where: str,
) -> None:
    music, lists = tmp_path / "Music", tmp_path / "Lists"
    seed_look_alikes(factory, _songs(music))
    lists.mkdir()
    playlist = lists / "Evening.m3u8"
    lines = b"../Music/Phone/Harbor.mp3\n../Music/Phone/Low Tide.mp3\n"
    playlist.write_bytes(lines)
    window = open_window()
    with factory.begin() as session:
        for folder in (music, lists):
            root = ScanRoot(path=folder, recursive=True)
            RootRepository(session).upsert_root(root, available=True)
    marked = _keep_main(check_look_alikes(window))
    answer(monkeypatch)
    page = _remove(window, qtbot)
    removed = playlist.read_bytes()
    assert removed != lines
    warned: list[str] = []
    monkeypatch.setattr(window, "_show_operation_warning", lambda *words: warned.append(words[1]))
    asked = answer(monkeypatch)

    lists.rename(tmp_path / "Away")
    if where == "page":
        words = _undo(window, qtbot)
        assert words.startswith("Nothing was put back.") and page.outcome.tone == "danger"
        assert warned[0] in words
    else:
        _undo_in_activity(window, qtbot)
    assert warned[0].startswith("1 playlist with these songs can't be opened now:")
    assert "Evening.m3u8: its library folder can't be reached now." in warned[0]
    assert (asked, page.undoable) == ([], 4) and not any(path.exists() for path in marked)

    (tmp_path / "Away").rename(lists)
    assert playlist.read_bytes() == removed
    if where == "page":
        assert _undo(window, qtbot).startswith("4 copies are back")
    else:
        _undo_in_activity(window, qtbot)
    assert all(path.exists() for path in marked) and playlist.read_bytes() == lines


def test_a_recovery_folder_of_earlier_that_is_away_is_not_called_missing(
    open_window: Open, qtbot: Any, factory: SessionFactory, tmp_path: Path, monkeypatch: Any
) -> None:
    """The settings name another folder by now."""

    seed_look_alikes(factory, _songs(tmp_path / "Music", 1))
    window = open_window()
    _keep_main(check_look_alikes(window))
    answer(monkeypatch)
    _remove(window, qtbot)
    (tmp_path / "Recovery").rename(tmp_path / "Away")
    (tmp_path / "Recovery 2").mkdir()
    keep_settings(window, backup_directory=str(tmp_path / "Recovery 2"))
    words = _undo(window, qtbot)
    assert "2 copies did not come back" in words
    assert "the recovery folder can't be reached now" in words and "is missing" not in words


def test_undo_with_the_recovery_folder_away_says_so_and_works_when_it_is_back(
    open_window: Open, qtbot: Any, factory: SessionFactory, tmp_path: Path, monkeypatch: Any
) -> None:
    seed_look_alikes(factory, _songs(tmp_path / "Music"))
    window = open_window()
    page = check_look_alikes(window)
    marked = _keep_main(page)
    answer(monkeypatch)
    _remove(window, qtbot)
    recovery = tmp_path / "Recovery"
    recovery.rename(tmp_path / "Away")
    words = _undo(window, qtbot)
    assert "4 copies did not come back" in words
    assert "the recovery folder can't be reached now" in words and "and 1 more file" in words
    assert page.outcome.tone == "danger" and page.undoable == 4
    assert not any(path.exists() for path in marked)
    (tmp_path / "Away").rename(recovery)
    assert "4 copies are back" in _undo(window, qtbot)
    assert all(path.exists() for path in marked) and page.outcome.tone == "ok"
    assert page.bar.done.isHidden()


# Two views, two checks -------------------------------------------------------------------------


def test_one_fingerprint_with_two_lengths_is_two_groups_in_the_list_too(
    open_window: Open, factory: SessionFactory, tmp_path: Path
) -> None:
    seed_look_alikes(factory, _songs(tmp_path / "Music"))
    with factory.begin() as session:
        first, second = session.query(FingerprintModel).order_by(FingerprintModel.id)
        second.duration_ms = first.duration_ms + 1_500
        session.flush()
        second.fingerprint_digest = first.fingerprint_digest
    window = open_window()
    page = check_look_alikes(window)
    assert page.model.rowCount() == 2 == page.model.counts()["open"]
    assert "2 groups" in page.summary.headline_label.text()
    rows = page.model.groups()
    page.open_group(rows[0].key)
    page.keep_only(rows[0].found.members[0].path)
    assert rows[0].marked and not rows[1].marked


def test_a_check_of_another_folder_says_how_many_marks_it_took_off(
    open_window: Open, factory: SessionFactory, tmp_path: Path
) -> None:
    harbor, low_tide = _songs(tmp_path / "Music")
    low_tide = [path.parent / "Other" / path.name for path in low_tide]
    seed_look_alikes(factory, [harbor, low_tide])
    window = open_window()
    page = check_look_alikes(window)
    assert len(mark_others(page)) == 4
    page.cards.cards["folder"].button.click()
    page.folder_field.setText(str(tmp_path / "Music" / "Main" / "Other"))
    page.summary.check_button.click()
    assert len(page.marked_copies()) == 2
    assert said(page).startswith("2 copies are not marked for removal any more")


def test_a_removal_for_one_track_shows_in_the_whole_list_too(
    open_window: Open, qtbot: Any, factory: SessionFactory, tmp_path: Path, monkeypatch: Any
) -> None:
    from beatneat.application.duplicate_service import DuplicateCandidateMember

    seed_look_alikes(factory, _songs(tmp_path / "Music"))
    window = open_window()
    page = check_look_alikes(window)
    key = page.model.listed()[0]
    path = page.model.group(key).found.members[0].path
    window.look_alikes_controller.review_track_look_alikes(DuplicateCandidateMember(1, path, 1, 1))
    assert page.open_key == key
    _keep_main(page)
    answer(monkeypatch)
    _remove(window, qtbot)
    page = open_look_alikes(window)
    row = page.model.group(key)
    assert row is not None and len(row.removed) == 2 and not row.marked
    assert page.model.counts()["open"] == 1
    assert decision_words(row) and page.undoable == 2
    assert "2 copies are back" in _undo(window, qtbot)
    assert page.model.counts()["open"] == 2


def test_the_journal_and_the_card_tell_the_same_after_a_removal(
    open_window: Open, qtbot: Any, factory: SessionFactory, tmp_path: Path, monkeypatch: Any
) -> None:
    seed_look_alikes(factory, _songs(tmp_path / "Music"))
    window = open_window()
    page = check_look_alikes(window)
    marked = _keep_main(page)
    answer(monkeypatch)
    _remove(window, qtbot)
    done = [
        event
        for event in DuplicateRecoveryEventStore(factory).list_recent(limit=20)
        if event.event_type == "COMPLETED"
    ]
    assert len(done) == len(marked) == page.undoable == 4
    assert "Moved 4 copies to the recovery folder" in said(page)


def test_the_open_group_works_with_the_keyboard_alone_and_every_stop_has_a_name(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = look_alikes_page(qtbot, monkeypatch)
    try:
        page.resize(1500, 900)
        page.open_group(page.model.listed()[0])
        page.keep_only(page.group.cards[0].path)  # Remove is on: the last stop
        _down_the_page(qtbot, page, "an open group")
        # Each Play button says which copy it plays.
        names = [card.play_button.accessibleName() for card in page.group.cards]
        assert len(set(names)) == 3
        assert all(
            card.path.name in name for card, name in zip(page.group.cards, names, strict=True)
        )
    finally:
        for end in page.end_of_test:  # type: ignore[attr-defined]
            end()


def _saved(window: MainWindow) -> ToolAuditRecord | None:
    with window._session_factory() as session:
        return ToolAuditRepository(session).load_all().get("look_alikes")


@pytest.mark.parametrize("scope", ["selected", "folder", "all"])
def test_only_a_check_of_everything_is_the_result_of_the_tool(
    open_window: Open, factory: SessionFactory, tmp_path: Path, monkeypatch: Any, scope: str
) -> None:
    seed_look_alikes(factory, _songs(tmp_path / "Music"))
    window = open_window()
    page = check_look_alikes(window)
    whole = _saved(window)
    assert whole is not None and (whole.found, whole.unread) == (2, 0)
    assert "6 of 6" in whole.summary
    library = window.library_actions_controller
    paths = tuple(row.found.members[0].path for row in page.model.groups()[:1])
    monkeypatch.setattr(library, "selected_inventory_paths", lambda: paths)
    monkeypatch.setattr(library, "inventory_selection_count", lambda: len(paths))
    page = open_look_alikes(window)
    page.cards.cards[scope].button.click()
    if scope == "folder":
        page.folder_field.setText(str(tmp_path / "Music" / "Main"))
    page.summary.check_button.click()
    assert page.checked
    again = _saved(window)
    assert (again == whole) is (scope != "all")


def test_a_removal_without_room_says_why_on_the_page_and_keeps_the_marks(
    open_window: Open, qtbot: Any, factory: SessionFactory, tmp_path: Path, monkeypatch: Any
) -> None:
    seed_look_alikes(factory, _songs(tmp_path / "Music"))
    window = open_window()
    page = check_look_alikes(window)
    marked = _keep_main(page)
    full = {"allowed": False, "message": "The recovery folder is full."}
    monkeypatch.setattr(AutomationService, "_recovery_capacity", lambda *_a, **_k: full)
    asked = answer(monkeypatch)
    _remove(window, qtbot)
    assert not asked and page.marked_copies() == marked
    assert said(page) == "Nothing was moved: The recovery folder is full. Your marks are kept."
    assert page.outcome.tone == "danger" and all(path.exists() for path in marked)
    (event,) = DuplicateRecoveryEventStore(factory).list_recent(limit=5)
    assert event.event_type == "BLOCKED"
