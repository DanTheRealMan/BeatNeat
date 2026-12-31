"""0.9.10: Fingerprint look-alikes says "no identical fingerprints" only when every track of the
scope was compared, and a group that a removal could not finish comes back without its mark."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from tests.ui.look_alikes_pages import (
    answer,
    check_look_alikes,
    keep_settings,
    mark_others,
    open_look_alikes,
    said,
    seed_look_alikes,
)

from beatneat.application.duplicate_recycle import RecoverableFileRemovalService
from beatneat.application.duplicate_service import (
    DuplicateAnalysisService,
    DuplicateCandidateMember,
)
from beatneat.automation.service import AutomationService
from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.inventory_scope import MISSING_FROM_SCAN_REASON, UNREACHABLE_AT_SCAN_REASON
from beatneat.db.models import FingerprintModel, InventoryRecordModel
from beatneat.ui import review_messages as msg
from beatneat.ui.look_alikes_model import DECISION, decision_words
from beatneat.ui.look_alikes_page import LookAlikesPage
from beatneat.ui.main_window import MainWindow
from beatneat.ui.tool_steps import PAGE_CHECK, PAGE_DONE, PAGE_REVIEW

_NONE = "No identical fingerprints"
_NONE_HERE = "No other track has the same fingerprint as the"


@pytest.fixture
def factory(tmp_path: Path) -> SessionFactory:
    return create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


def _open(qtbot: Any, factory: SessionFactory, tmp_path: Path) -> MainWindow:
    made = MainWindow(factory)
    qtbot.addWidget(made)
    keep_settings(made, backup_directory=str(tmp_path / "Recovery"))
    return made


# Only a full comparison says that there is nothing ------------------------------------------------

_GAPS: dict[str, tuple[dict[str, Any], str]] = {
    "no fingerprint yet": (
        {"fingerprint_state": "not_started", "current_fingerprint_id": None},
        "1 has no fingerprint yet",
    ),
    "failed": ({"fingerprint_state": "failed"}, "1 could not be read"),
    "scan error": (
        {"status": "error", "fingerprint_state": "not_started", "current_fingerprint_id": None},
        "1 could not be read",
    ),
    "too short": ({"fingerprint_state": "too_short"}, "1 is too short for a fingerprint"),
    "left out by the setting": (
        {"audio_integrity_findings": '[{"code": "matroska_contains_video"}]'},
        "1 has a video track, or its tracks could not be read",
    ),
    "older fingerprint": ({"algorithm_version": "1"}, "1 has no fingerprint yet"),
    # What the last scan could not read or not reach says so, whatever is known from before.
    "scan error, an older fingerprint": ({"status": "error"}, "1 could not be read"),
    "out of reach": (
        {"status": "unavailable", "error_message": UNREACHABLE_AT_SCAN_REASON},
        "1 could not be reached",
    ),
}


@contextmanager
def _gap(factory: SessionFactory, path: Path, values: dict[str, Any]) -> Iterator[None]:
    """One track that a check can't compare."""

    def put(values: dict[str, Any]) -> dict[str, Any]:
        before = {}
        with factory.begin() as session:
            row = session.query(InventoryRecordModel).filter_by(path=str(path)).one()
            for name, value in values.items():
                target: Any = row
                if name == "algorithm_version":
                    target = session.get_one(FingerprintModel, row.current_fingerprint_id)
                before[name] = getattr(target, name)
                setattr(target, name, value)
        return before

    before = put(values)
    try:
        yield
    finally:
        put(before)


def _proves_nothing(page: LookAlikesPage) -> bool:
    """The page does not say anywhere that there are no look-alikes."""

    headline = page.summary.headline_label.text()
    return (
        page.steps.fact(PAGE_REVIEW) != msg.TOOL_PAGE_FACT_NOTHING()
        and headline != _NONE
        and _NONE_HERE not in headline
    )


@pytest.mark.parametrize("scope", ["all", "selected", "folder", "track"])
def test_only_a_full_comparison_says_that_there_is_nothing(
    qtbot: Any,
    factory: SessionFactory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    scope: str,
) -> None:
    folder = tmp_path / "Music" / "Marla Voss"
    inside = [folder / "Low Tide.mp3", folder / "Harbor.mp3"]
    outside = tmp_path / "Music" / "Ines Holt" / "Ferry.mp3"
    seed_look_alikes(factory, [[inside[0]], [inside[1]], [outside]])
    window = _open(qtbot, factory, tmp_path)
    controller = window.look_alikes_controller
    chosen = tuple(inside)
    library = window.library_actions_controller
    monkeypatch.setattr(library, "selected_inventory_paths", lambda: chosen)
    monkeypatch.setattr(library, "inventory_selection_count", lambda: len(chosen))

    def check() -> LookAlikesPage:
        if scope == "track":
            controller.open_tool(DuplicateCandidateMember(1, inside[0], 1, 1))
        else:
            page = open_look_alikes(window)
            page.cards.cards[scope].button.click()
            if scope == "folder":
                page.folder_field.setText(str(folder))
            page.summary.check_button.click()
        page = controller.page
        assert page is not None and page.checked
        return page

    # Everything was compared: this, and only this, is an answer.
    page = check()
    assert not _proves_nothing(page)
    headline = page.summary.headline_label.text()
    assert headline == {
        "all": _NONE,
        "track": f"{_NONE_HERE} 1 track checked",
    }.get(scope, f"{_NONE_HERE} 2 tracks checked")
    assert "Not compared" not in page.summary.note_label.text()
    # The answer is about fingerprints: it says what they miss.
    assert "can't find a copy with a fingerprint of its own" in page.summary.note_label.text()
    assert page.whole and not page.steps.partial

    for name, (values, words) in _GAPS.items():
        with _gap(factory, inside[0], values):
            page = check()
            note = page.summary.note_label.text()
            assert _proves_nothing(page), name
            # Neither step has the green mark of a finished one.
            assert page.steps.partial == {PAGE_CHECK, PAGE_REVIEW}
            assert words in note, (name, note)
            total = {"all": 3, "track": 1}.get(scope, 2)
            assert f"Compared {total - 1} of {total} tracks" in note
            if scope == "track":
                assert page.summary.headline_label.text() == "No track could be compared"
        if scope != "all":
            # A look-alike could be among the tracks of the rest that were not compared.
            with _gap(factory, outside, values):
                page = check()
                assert _proves_nothing(page), name
                assert page.steps.partial == {PAGE_CHECK, PAGE_REVIEW}
                assert "1 other track of your library" in page.summary.note_label.text()

    # The answer ends with the scope or the library it was given for.
    page = check()
    assert not _proves_nothing(page)
    controller.library_changed()
    assert _proves_nothing(page)
    assert page.steps.fact(PAGE_REVIEW) == msg.TOOL_PAGE_FACT_STALE()
    page = check()
    if scope == "selected":
        chosen = (outside,)
        page = open_look_alikes(window)
        assert _proves_nothing(page) and "scope changed" in page.summary.stale_label.text()
        chosen = tuple(reversed(inside))
        assert not _proves_nothing(open_look_alikes(window))
    elif scope != "track":
        page.cards.cards["folder" if scope == "all" else "all"].button.click()
        assert _proves_nothing(page) and "scope changed" in page.summary.stale_label.text()


@pytest.mark.parametrize(
    ("scope", "headline"),
    [("all", _NONE), ("folder", f"{_NONE_HERE} 1 track checked"), ("selected", _NONE_HERE)],
)
def test_a_deleted_file_is_only_named(
    qtbot: Any,
    factory: SessionFactory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    scope: str,
    headline: str,
) -> None:
    """A complete scan found it gone. Nobody has to do anything about it, so it takes no
    all-clear away."""

    folder = tmp_path / "Music"
    paths = (folder / "Harbor.mp3", folder / "Ferry.mp3")
    seed_look_alikes(factory, [[path] for path in paths])
    window = _open(qtbot, factory, tmp_path)
    library = window.library_actions_controller
    monkeypatch.setattr(library, "selected_inventory_paths", lambda: paths)
    monkeypatch.setattr(library, "inventory_selection_count", lambda: 2)
    gone = {"status": "unavailable", "error_message": MISSING_FROM_SCAN_REASON}
    with _gap(factory, paths[1], gone):
        page = open_look_alikes(window)
        page.cards.cards[scope].button.click()
        if scope == "folder":
            page.folder_field.setText(str(folder))
        else:
            words = "1 of 1 tracks can be compared."
            assert page.coverage.text() == words
        page.summary.check_button.click()
        assert headline in page.summary.headline_label.text()
        note = page.summary.note_label.text()
        assert "Compared 1 of 1 tracks" in note and "1 file is no longer there." in note
        assert "Not compared" not in note and not page.steps.partial


def test_an_empty_scope_and_a_first_failure_are_no_answer(
    qtbot: Any, factory: SessionFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed_look_alikes(factory, [[tmp_path / "Music" / "Harbor.mp3"]])
    window = _open(qtbot, factory, tmp_path)
    page = open_look_alikes(window)
    page.cards.cards["folder"].button.click()
    nowhere = tmp_path / "Music" / "Nowhere"
    page.folder_field.setText(str(nowhere))
    page.summary.check_button.click()
    # A folder that isn't there is named.
    assert not page.checked and _proves_nothing(page)
    assert str(nowhere) in said(page)
    nowhere.mkdir()
    page.summary.check_button.click()
    assert _proves_nothing(page)
    assert page.summary.headline_label.text() == "No track could be compared"
    assert "no tracks in this scope" in page.summary.note_label.text()

    def fail(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("the database is locked")

    window = _open(qtbot, factory, tmp_path)
    monkeypatch.setattr(DuplicateAnalysisService, "list_look_alikes", fail)
    page = open_look_alikes(window)
    page.cards.cards["all"].button.click()
    page.summary.check_button.click()
    assert not page.checked and _proves_nothing(page)
    assert page.summary.headline_label.text() == msg.TOOL_PAGE_NOT_CHECKED()
    assert (page.steps.current, page.steps.stopped) == (PAGE_CHECK, True)
    assert "the database is locked" in said(page) and "before it" not in said(page)


@pytest.mark.parametrize("how", ["pause", "cancel"])
def test_a_check_that_did_not_end_has_no_answer(
    qtbot: Any, factory: SessionFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    monkeypatch.setattr("beatneat.application.look_alikes._CHUNK", 1)
    songs = [
        [tmp_path / "Music" / f"{n} a.mp3", tmp_path / "Music" / f"{n} b.mp3"] for n in range(3)
    ]
    seed_look_alikes(factory, songs)
    window = _open(qtbot, factory, tmp_path)
    controller = window.look_alikes_controller
    page = open_look_alikes(window)
    page.cards.cards["all"].button.click()

    def after(groups: int) -> Callable[..., Any]:
        reads = iter(range(100))

        def read(self: Any, ids: Any = (), **more: Any) -> Any:
            found = real(self, ids, **more)
            if next(reads) + 1 == groups:
                (controller._pause_run if how == "pause" else controller._cancel_run)()
            # The groups are gone by the time they are read, so the list stays empty.
            return () if empty else found

        return read

    real, empty = DuplicateAnalysisService.read_look_alikes, True
    with monkeypatch.context() as patched:
        patched.setattr(DuplicateAnalysisService, "read_look_alikes", after(2))
        page.summary.check_button.click()
    assert _proves_nothing(page)
    if how == "pause":
        assert not page.checked and page.run.paused
        assert page.steps.fact(PAGE_CHECK) == msg.TOOL_PAGE_FACT_PAUSED()
        page.run_line.continue_button.click()
        assert page.checked and not page.run.kind and page.model.rowCount() == 1
        return
    assert page.summary.headline_label.text() == "The check did not finish"
    # What was read when Cancel was pressed: it waits for no read.
    assert "Read 1 of 3 groups" in page.summary.note_label.text()
    assert page.steps.fact(PAGE_REVIEW) == msg.TOOL_PAGE_FACT_UNFINISHED()
    assert (page.steps.current, page.steps.stopped) == (PAGE_CHECK, True)

    # A cancelled check does not replace the list of one that ended, and says so.
    page.summary.check_button.click()
    assert page.model.rowCount() == 3 and not page.steps.stopped
    empty = False
    with monkeypatch.context() as patched:
        patched.setattr(DuplicateAnalysisService, "read_look_alikes", after(1))
        page.summary.check_button.click()
    assert page.model.rowCount() == 3 and "Compared 6 of 6" in page.summary.note_label.text()
    assert said(page) == "The check was cancelled. The page still shows the check before it."
    assert (page.steps.current, page.steps.stopped) == (PAGE_CHECK, True)


def test_a_change_during_the_check_makes_its_answer_old_at_once(
    qtbot: Any, factory: SessionFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed_look_alikes(factory, [[tmp_path / "Music" / "Harbor.mp3"]])
    window = _open(qtbot, factory, tmp_path)
    real = DuplicateAnalysisService.list_look_alikes

    def listed(self: Any, scope: Any = None) -> Any:
        window.look_alikes_controller.library_changed()
        return real(self, scope)

    monkeypatch.setattr(DuplicateAnalysisService, "list_look_alikes", listed)
    page = check_look_alikes(window)
    assert _proves_nothing(page) and page.summary.stale_label.text()


def test_the_age_of_an_answer_is_said_anew(
    qtbot: Any, factory: SessionFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed_look_alikes(factory, [[tmp_path / "Music" / "Harbor.mp3"]])
    window = _open(qtbot, factory, tmp_path)
    page = check_look_alikes(window)
    assert "just now" in page.summary.note_label.text()

    class Later(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> datetime:
            return datetime.now(tz or UTC) + timedelta(hours=3)

    monkeypatch.setattr("beatneat.ui.tool_status_line.datetime", Later)
    page._age.timeout.emit()
    assert "3 h ago" in page.summary.note_label.text()


def test_the_scope_line_belongs_to_the_chosen_scope(
    qtbot: Any, factory: SessionFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = [tmp_path / "Music" / name for name in ("Harbor.mp3", "Ferry.mp3")]
    seed_look_alikes(factory, [[path] for path in paths])
    window = _open(qtbot, factory, tmp_path)
    library = window.library_actions_controller
    monkeypatch.setattr(library, "selected_inventory_paths", lambda: (paths[0],))
    monkeypatch.setattr(library, "inventory_selection_count", lambda: 1)
    with _gap(factory, paths[1], _GAPS["failed"][0]):
        page = open_look_alikes(window)
        line = "1 of 2 tracks can be compared. Not compared: 1 could not be read."
        assert page.coverage.text() == line
        page.cards.cards["selected"].button.click()
        assert page.coverage.text() == "1 of 1 tracks can be compared."
        page.cards.cards["folder"].button.click()
        assert page.coverage.isHidden()
        page.cards.cards["all"].button.click()
        assert page.coverage.text() == line
        page.summary.check_button.click()
        # The summary says it now.
        assert page.coverage.isHidden()
        assert "Not compared: 1 could not be read." in page.summary.note_label.text()


# A removal that broke off -------------------------------------------------------------------------


def _songs(folder: Path, count: int = 3) -> list[list[Path]]:
    return [
        [folder / f"{n}" / f"{name}.mp3" for name in ("Low Tide", "Low Tide 2", "Low Tide 3")]
        for n in range(count)
    ]


def _removed(page: LookAlikesPage, window: MainWindow, qtbot: Any) -> None:
    qtbot.waitUntil(
        lambda: not window.look_alikes_controller.dedupe_job.active() and not page.run.kind,
        timeout=60_000,
    )


@pytest.mark.parametrize("moved", [False, True])
def test_a_group_that_was_not_finished_loses_its_mark_and_says_why(
    qtbot: Any,
    factory: SessionFactory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    moved: bool,
) -> None:
    """``moved``: the file went, and only then the error came."""

    seed_look_alikes(factory, _songs(tmp_path / "Music"))
    window = _open(qtbot, factory, tmp_path)
    page = check_look_alikes(window)
    marked = mark_others(page)
    first, broken, last = page.model.marks()
    bad = sorted(broken.marked)[1]
    real = RecoverableFileRemovalService.remove

    def remove(self: Any, *, path: Path, **more: Any) -> Any:
        if path == bad:
            if moved:
                real(self, path=path, **more)
            raise OSError("the file is in use")
        return real(self, path=path, **more)

    monkeypatch.setattr(RecoverableFileRemovalService, "remove", remove)
    monkeypatch.setattr(window, "_show_operation_warning", lambda *_words: None)
    answer(monkeypatch)
    page.bar.apply_button.click()
    _removed(page, window, qtbot)

    # The other groups are done, one copy of this one went too, and Undo knows all five.
    assert page.undoable == 5 and sum(not path.exists() for path in marked) == 5 + moved
    assert not first.marked and not last.marked and page.marked_copies() == ()
    # The group it could not finish is not planned again from the old choice.
    assert broken.remove is None and not broken.marked
    page.show_chip("removed")
    place = page.model.index(page.model.place(broken.key), DECISION)
    reason = "BeatNeat can't tell whether" if moved else "Not moved: the file is in use"
    assert reason in page.model.data(place)
    assert reason in page.model.data(place, 3)  # the tooltip
    page.open_group(broken.key)
    assert reason in page.group.decision_label.text()
    page.show_list()
    words = said(page)
    assert str(bad) in words and page.outcome.tone == "danger"
    assert ("BeatNeat can't tell" in words) is moved
    assert ("the file is in use" in words) is not moved
    page.model.decide(broken.key, frozenset())
    assert reason not in decision_words(broken)


def test_a_pair_whose_file_may_have_moved_stays_listed(
    qtbot: Any, factory: SessionFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pair = [tmp_path / "Music" / name for name in ("Low Tide.mp3", "Low Tide 2.mp3")]
    seed_look_alikes(factory, [pair])
    window = _open(qtbot, factory, tmp_path)
    page = check_look_alikes(window)
    (gone,) = mark_others(page)
    real = RecoverableFileRemovalService.remove

    def remove(self: Any, **more: Any) -> Any:
        real(self, **more)
        raise OSError("the database is locked")

    monkeypatch.setattr(RecoverableFileRemovalService, "remove", remove)
    monkeypatch.setattr(window, "_show_operation_warning", lambda *_words: None)
    answer(monkeypatch)
    page.bar.apply_button.click()
    _removed(page, window, qtbot)
    assert not gone.exists() and not page.undoable
    assert said(page).endswith(f"BeatNeat can't tell whether {gone} was moved. Look in Activity.")
    page.show_chip("removed")
    assert page.model.rowCount() == 1
    assert "can't tell" in page.model.data(page.model.index(0, DECISION))
    # A new check has its own answer, and the line stays listed.
    page.summary.check_button.click()
    assert page.steps.current == PAGE_REVIEW
    assert page.steps.fact(PAGE_REVIEW) == msg.TOOL_PAGE_FACT_NOTHING()
    page.show_chip("removed")
    assert "can't tell" in page.model.data(page.model.index(0, DECISION))


def test_an_error_after_the_moves_still_shows_what_moved(
    qtbot: Any, factory: SessionFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed_look_alikes(factory, _songs(tmp_path / "Music", 1))
    window = _open(qtbot, factory, tmp_path)
    page = check_look_alikes(window)
    marked = mark_others(page)
    real = AutomationService.execute_duplicate_copies_removal

    def execute(self: Any, *args: Any, **more: Any) -> Any:
        real(self, *args, **more)
        raise RuntimeError("the playlists could not be stored")

    monkeypatch.setattr(AutomationService, "execute_duplicate_copies_removal", execute)
    monkeypatch.setattr(window, "_show_operation_warning", lambda *_words: None)
    answer(monkeypatch)
    page.bar.apply_button.click()
    _removed(page, window, qtbot)
    assert not any(path.exists() for path in marked) and page.undoable == 2
    assert said(page) == (
        "Moved 2 copies, then the removal ended early: the playlists could not be stored"
    )
    assert page.marked_copies() == () and page.steps.current == PAGE_DONE
    # The next check is a new round, and Undo stays on the page.
    page.summary.check_button.click()
    assert page.steps.current == PAGE_REVIEW and page.undoable == 2
    done = [
        event
        for event in DuplicateRecoveryEventStore(factory).list_recent(limit=20)
        if event.event_type == "COMPLETED"
    ]
    assert len(done) == 2
    page.bar.undo_button.click()
    qtbot.waitUntil(lambda: "2 copies are back" in said(page), timeout=30_000)
    assert all(path.exists() for path in marked)


def test_a_removal_that_could_not_start_keeps_the_choices(
    qtbot: Any, factory: SessionFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed_look_alikes(factory, _songs(tmp_path / "Music", 2))
    window = _open(qtbot, factory, tmp_path)
    page = check_look_alikes(window)
    marked = mark_others(page)

    def execute(*_args: object, **_kwargs: object) -> Any:
        raise RuntimeError("the database is locked")

    monkeypatch.setattr(AutomationService, "execute_duplicate_copies_removal", execute)
    monkeypatch.setattr(window, "_show_operation_warning", lambda *_words: None)
    answer(monkeypatch)
    page.bar.apply_button.click()
    _removed(page, window, qtbot)
    assert all(path.exists() for path in marked) and page.marked_copies() == marked
    assert "could not start: the database is locked" in said(page)
    assert said(page).endswith("No copy was moved now.") and not page.undoable


@pytest.mark.parametrize("whole", [True, False])
def test_a_finished_removal_is_green_only_when_nothing_was_left_open(
    qtbot: Any,
    factory: SessionFactory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    whole: bool,
) -> None:
    alone = tmp_path / "Music" / "Harbor.mp3"
    seed_look_alikes(factory, [*_songs(tmp_path / "Music", 1), [alone]])
    window = _open(qtbot, factory, tmp_path)
    answer(monkeypatch)
    with _gap(factory, alone, {} if whole else {"fingerprint_state": "failed"}):
        page = check_look_alikes(window)
        marked = mark_others(page)
        page.bar.apply_button.click()
        _removed(page, window, qtbot)
    assert not any(path.exists() for path in marked)
    assert "Moved 2 copies" in said(page) and page.steps.current == PAGE_DONE
    assert page.outcome.tone == ("ok" if whole else "neutral")
    assert page.steps.partial == (set() if whole else {PAGE_CHECK, PAGE_REVIEW})
