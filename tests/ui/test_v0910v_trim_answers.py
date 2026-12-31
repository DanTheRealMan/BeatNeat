"""0.9.10: what the person decides while Trim checks, and what Trim leaves out, is what counts; the
way back to where to look is always there; and what the page plays ends with it."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from threading import Event
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QHideEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from tests.ui.test_audio_trim_page import (  # noqa: F401
    _KEPT_SAFE,
    JOURNAL_RUN,
    RATE,
    TRIM_RUN,
    _Desk,
    _entry,
    _finding,
    _go,
    _idle,
    _mark,
    _marked,
    _results,
    _run,
    _said,
    open_page,
)

from beatneat.config import UserSettings
from beatneat.ui.audio_trim_page import AudioTrimPage

_UNMARKED = "its mark was taken off while it was checked"
_MOVED = "its cut was moved while it was checked. It stays marked for the next trim"


def _trimmed(*songs: dict[str, Any], **extra: Any) -> dict[str, Any]:
    """A finished run that trimmed these songs."""

    results = [{"state": "REPAIRED", "path": song["path"]} for song in songs]
    result = {"run_id": JOURNAL_RUN, "repaired_count": len(songs), "results": results}
    return _run(TRIM_RUN, "completed", result=result, **extra)


def _hold(desk: _Desk) -> Event:
    """The next check waits for this event, as it does while it reads long files."""

    go_on, real = Event(), desk.trimmer.preview

    def slow(requests: Any, controls: Any = None) -> dict[str, Any]:
        go_on.wait(20)
        return real(requests, controls)

    desk.trimmer.preview = slow  # type: ignore[method-assign]
    return go_on


# The way back -------------------------------------------------------------------------------------


def test_the_results_of_a_trim_always_have_the_way_back(
    open_page: Callable[..., _Desk],  # noqa: F811
    qtbot: Any,
    tmp_path: Path,
) -> None:
    songs = [_finding(1, tmp_path), _finding(2, tmp_path)]
    page = open_page(songs, trim_runs=[_trimmed(songs[0])]).page
    _mark(page, 1)
    page.trim_button.click()
    qtbot.waitUntil(lambda: page.undo_button.isVisible() and _idle(page))
    back = page.results.overview_button
    assert back.isVisible() and back.text() == "Where to look"
    assert not page.scope.isVisible() and not page.find_button.isVisible()
    back.click()
    assert page.scope.isVisible() and page.find_button.isEnabled()
    assert page.overview.isVisible() and not page.results.isVisible()


@pytest.mark.parametrize("view", ["results", "listen"])
def test_opening_the_tool_again_shows_where_to_look(
    open_page: Callable[..., _Desk],  # noqa: F811
    qtbot: Any,
    tmp_path: Path,
    view: str,
) -> None:
    songs = [_finding(1, tmp_path), _finding(2, tmp_path)]
    page = open_page(songs, trim_runs=[_trimmed(songs[0])]).page
    _mark(page, 1)
    if view == "results":
        page.trim_button.click()
        qtbot.waitUntil(lambda: page.undo_button.isVisible() and _idle(page))
        assert page.results.isVisible()
    page.open_selection([tmp_path / "Other.mp3"] * 2, UserSettings(), selection_count=2)
    qtbot.waitUntil(lambda: _idle(page))
    assert page.scope.isVisible() and page.scope_cards.value() == "paths"
    assert page.overview.isVisible() and page.find_button.isEnabled()


def test_a_running_trim_keeps_its_results_when_the_tool_is_opened_again(
    open_page: Callable[..., _Desk],  # noqa: F811
    qtbot: Any,
    tmp_path: Path,
) -> None:
    song = _finding(1, tmp_path)
    desk = open_page([song], trim_runs=[_run(TRIM_RUN, "running"), _trimmed(song)])
    page = desk.page
    _mark(page, 1)
    desk.service.allow_trim_finish = Event()
    try:
        page.trim_button.click()
        qtbot.waitUntil(lambda: page._run.get("status") == "running" and _idle(page))
        page.open_selection((), UserSettings(), selection_count=0)
        assert page.results.isVisible() and page.results.overview_button.isEnabled()
    finally:
        desk.service.allow_trim_finish.set()
    qtbot.waitUntil(lambda: page.undo_button.isVisible() and _idle(page), timeout=10_000)


# What is decided while the songs are checked ------------------------------------------------------


def test_only_the_songs_that_are_still_marked_as_they_were_are_trimmed(
    open_page: Callable[..., _Desk],  # noqa: F811
    qtbot: Any,
    tmp_path: Path,
) -> None:
    songs = [_finding(number, tmp_path) for number in (1, 2, 3, 4)]
    desk = open_page(songs, trim_runs=[_trimmed(songs[0])])
    page = desk.page
    _mark(page, 1, 2, 3, 4)
    go_on = _hold(desk)
    page.trim_button.click()
    qtbot.waitUntil(lambda: page._work.busy)
    # Meanwhile: one without its mark, one with another cut, and one that stays as it is.
    _go(page, 2)
    page.unmark()
    _go(page, 3)
    qtbot.waitUntil(lambda: page.detail.edges["end"].waveform.cut is not None)
    page.detail.edges["end"].waveform.setValue(9_500)
    _go(page, 4)
    page.keep()
    go_on.set()
    qtbot.waitUntil(lambda: page.undo_button.isVisible() and _idle(page))

    # The songs that are left were checked once more, and only they were asked for and trimmed.
    names = [[Path(item["path"]).stem for item in asked] for asked in desk.trimmer.previews]
    assert names[-1] == ["Synthetic 1"] and len(desk.asked) == 1
    assert desk.trimmer.trims[0][0] == [songs[0]["request"]]
    assert desk.asked[0].title == "Trim 1 song?"
    assert "1 file" in desk.asked[0].scope
    assert "Synthetic 1.mp3" in page.outcome.accessibleName()
    assert desk.asked[0].problems == (
        f"Synthetic 2.mp3: {_UNMARKED}.",
        f"Synthetic 3.mp3: {_MOVED}.",
        f"Synthetic 4.mp3: {_UNMARKED}.",
    )
    assert _results(page) == [
        "Trimmed",
        f"Left out: {_UNMARKED}",
        f"Left out: {_MOVED}",
        f"Left out: {_UNMARKED}",
    ]
    assert _said(page).startswith("1 song trimmed. 3 left out. Synthetic 2.mp3: its mark was")
    # The moved cut waits for the next trim, at its new place.
    assert _marked(page) == ["Song 3"]
    assert page._requested(page._marks.songs()[-1])["request"]["keep_to"] == 95 * RATE


def test_nothing_is_asked_when_every_song_was_changed_meanwhile(
    open_page: Callable[..., _Desk],  # noqa: F811
    qtbot: Any,
    tmp_path: Path,
) -> None:
    desk = open_page([_finding(1, tmp_path)])
    page = desk.page
    _mark(page, 1)
    go_on = _hold(desk)
    page.trim_button.click()
    qtbot.waitUntil(lambda: page._work.busy)
    page._clear_marks()
    go_on.set()
    qtbot.waitUntil(lambda: _said(page) == f"Nothing was trimmed. Synthetic 1.mp3: {_UNMARKED}.")
    assert not desk.asked and not desk.trimmer.trims and len(desk.trimmer.previews) == 1


def test_the_table_shows_the_cuts_that_were_asked_for(
    open_page: Callable[..., _Desk],  # noqa: F811
    qtbot: Any,
    tmp_path: Path,
) -> None:
    song = _finding(1, tmp_path)
    desk = open_page([song], trim_runs=[_run(TRIM_RUN, "running"), _trimmed(song)])
    page = desk.page
    _go(page, 1)
    qtbot.waitUntil(lambda: _idle(page))
    page.detail.edges["end"].waveform.setValue(9_500)
    page.mark()
    page.trim_button.click()
    qtbot.waitUntil(lambda: page.undo_button.isVisible() and _idle(page), timeout=10_000)
    row = page.results.rows[0]
    assert (row.end, row.length) == ("25.0 s · silence", "2:00.0 → 1:35.0")
    assert desk.trimmer.trims[0][0][0]["keep_to"] == 95 * RATE


def test_a_paused_trim_goes_on_with_the_marks_as_they_are_now(
    open_page: Callable[..., _Desk],  # noqa: F811
    qtbot: Any,
    tmp_path: Path,
) -> None:
    songs = [_finding(number, tmp_path) for number in (1, 2, 3, 4)]
    first = {
        "run_id": JOURNAL_RUN,
        "repaired_count": 1,
        "results": [{"state": "REPAIRED", "path": songs[0]["path"]}],
    }
    second = {
        "run_id": "e" * 32,
        "repaired_count": 1,
        "results": [{"state": "REPAIRED", "path": songs[2]["path"]}],
    }
    parts = [{"segment": 1, "result": first}, {"segment": 2, "result": second}]
    desk = open_page(
        songs[:3],
        trim_runs=[
            _run(TRIM_RUN, "paused", controls={"resume": True}, result=first),
            _run(TRIM_RUN, "completed", result=second, segments=parts),
        ],
    )
    page = desk.page
    _mark(page, 1, 2, 3)
    page.trim_button.click()
    qtbot.waitUntil(lambda: page.continue_button.isEnabled() and _idle(page))
    # While it is paused: one song without its mark, and one with another cut.
    page._marks.drop(songs[1]["path"])
    page._cuts.move(songs[2], "end", 95.0)
    page.continue_button.click()
    qtbot.waitUntil(lambda: page.undo_button.isVisible() and _idle(page))
    # The song that is done is not asked for again, and the moved cut is the one that is trimmed.
    (asked, _confirmation) = desk.trimmer.trims[-1]
    assert [(Path(item["path"]).stem, item["keep_to"]) for item in asked] == [
        ("Synthetic 3", 95 * RATE)
    ]
    assert _results(page) == ["Trimmed", f"Left out: {_UNMARKED}", "Trimmed"]
    assert page.results.rows[2].length == "2:00.0 → 1:35.0"
    assert "2 songs trimmed. 1 left out." in _said(page)


# What Trim leaves out -----------------------------------------------------------------------------


def test_songs_that_cannot_be_trimmed_are_named_and_make_way_for_the_others(
    open_page: Callable[..., _Desk],  # noqa: F811
    qtbot: Any,
    tmp_path: Path,
) -> None:
    songs = [_finding(number, tmp_path) for number in range(1, 8)]
    desk = open_page(songs)
    for number in range(1, 6):
        desk.trimmer.refuse[f"Synthetic {number}.mp3"] = "It is read-only."
    page = desk.page
    _mark(page, *range(1, 6))
    page.trim_button.click()
    qtbot.waitUntil(lambda: bool(_said(page)) and _idle(page))
    assert _said(page) == (
        "Nothing was trimmed. Synthetic 1.mp3: It is read-only. Synthetic 2.mp3: It is read-only. "
        "Synthetic 3.mp3: It is read-only. And 2 more."
    )
    assert not desk.asked
    # Every one is named in the list that the page opens.
    page.outcome.log_button.click()
    assert page.problems.isVisible() and page.problems.text().count("It is read-only.") == 5
    # They lost their mark, so the others get their turn.
    assert not _marked(page)
    _mark(page, 6, 7)
    assert _marked(page) == ["Song 6", "Song 7"]


def test_what_the_settings_lack_takes_no_mark_off(
    open_page: Callable[..., _Desk],  # noqa: F811
    qtbot: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    songs = [_finding(1, tmp_path), _finding(2, tmp_path)]
    desk = open_page(songs)
    page = desk.page
    _mark(page, 1, 2)
    lacks = {
        "status": "refused",
        "reason": "no_backup_directory",
        "error": "Choose a backup folder in Settings first.",
    }

    def refused(requests: Any, _controls: Any = None) -> dict[str, Any]:
        items = [{"path": request["path"], **lacks} for request in requests]
        return {"items": items, "confirmation_id": None}

    monkeypatch.setattr(desk.trimmer, "preview", refused)
    page.trim_button.click()
    qtbot.waitUntil(
        lambda: _said(page) == "Nothing was trimmed. Choose a backup folder in Settings first."
    )
    assert len(_marked(page)) == 2


@pytest.mark.parametrize("state", ["FAILED", "ORIGINAL_RECOVERED"])
def test_a_song_whose_trim_did_not_end_well_loses_its_mark_and_a_waiting_one_keeps_it(
    open_page: Callable[..., _Desk],  # noqa: F811
    qtbot: Any,
    tmp_path: Path,
    state: str,
) -> None:
    songs = [_finding(1, tmp_path), _finding(2, tmp_path)]
    result = {
        "run_id": JOURNAL_RUN,
        "repaired_count": 0,
        "results": [{"state": state, "path": songs[0]["path"], "error": "It is in use."}],
    }
    page = open_page(songs, trim_runs=[_run(TRIM_RUN, "cancelled", result=result)]).page
    _mark(page, 1, 2)
    page.trim_button.click()
    qtbot.waitUntil(lambda: bool(_said(page)) and _idle(page) and not page._trimming)
    assert _marked(page) == ["Song 2"]
    first = "Not trimmed: It is in use" if state == "FAILED" else "Not finished yet"
    assert _results(page) == [first, "Stays as it was"]


def test_a_trim_without_a_result_is_told_song_by_song_from_the_journal(
    open_page: Callable[..., _Desk],  # noqa: F811
    qtbot: Any,
    tmp_path: Path,
) -> None:
    songs = [_finding(number, tmp_path) for number in (1, 2, 3)]
    failed = _run(
        TRIM_RUN,
        "failed",
        started_at="2026-12-18T10:00:00+00:00",
        error={"message": "disk I/O error"},
    )
    journal = [
        {**_entry("ORIGINAL_RECOVERED"), "scope": songs[1]["path"]},
        {**_entry("REPAIRED"), "scope": songs[0]["path"]},
    ]
    desk = open_page(songs, trim_runs=[failed])
    page = desk.page
    _mark(page, 1, 2, 3)
    desk.service.journal[:] = journal
    page.trim_button.click()
    qtbot.waitUntil(lambda: page.stopped.isVisible() and _idle(page))
    assert _results(page) == ["Trimmed", "Not finished yet", "Stays as it was"]
    assert _marked(page) == ["Song 3"]


# Keep as is, then mark every sure song ------------------------------------------------------------


def test_a_song_kept_a_moment_before_is_not_marked_again(
    open_page: Callable[..., _Desk],  # noqa: F811
    qtbot: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    desk = open_page([_finding(number, tmp_path) for number in (1, 2, 3)])
    page, go_on = desk.page, Event()
    real = desk.service.invoke

    def slow(operation: str, arguments: dict[str, Any], *, controls: Any = None) -> Any:
        if operation == "audio.trim.dismiss":
            go_on.wait(20)
        return real(operation, arguments, controls=controls)

    monkeypatch.setattr(desk.service, "invoke", slow)
    _go(page, 2)
    page.keep()
    page.bar.all_button.click()
    qtbot.waitUntil(lambda: "marked now" in _said(page))
    assert _marked(page) == ["Song 1", "Song 3"]
    assert _said(page) == "2 Sure songs are marked now."
    go_on.set()
    qtbot.waitUntil(lambda: _idle(page))
    # Taken back, it is a song like the others again.
    page._take_back()
    qtbot.waitUntil(lambda: _idle(page))
    page.bar.all_button.click()
    qtbot.waitUntil(lambda: len(_marked(page)) == 3)


# What plays ---------------------------------------------------------------------------------------


def _playing(open_page: Callable[..., _Desk], tmp_path: Path) -> tuple[AudioTrimPage, list[bool]]:  # noqa: F811
    page = open_page([_finding(1, tmp_path), _finding(2, tmp_path)]).page
    stopped: list[bool] = []
    page.stop_requested.connect(lambda: stopped.append(True))
    page.listen()
    page.set_playback("Playing Synthetic 1.mp3", True)
    return page, stopped


def test_what_the_page_plays_ends_when_the_page_is_left(
    open_page: Callable[..., _Desk],  # noqa: F811
    tmp_path: Path,
) -> None:
    page, stopped = _playing(open_page, tmp_path)
    page.hide()
    assert stopped == [True]


def test_a_minimized_window_goes_on_playing(
    open_page: Callable[..., _Desk],  # noqa: F811
    tmp_path: Path,
) -> None:
    class FromTheSystem(QHideEvent):
        def spontaneous(self) -> bool:
            return True

    page, stopped = _playing(open_page, tmp_path)
    page.hideEvent(FromTheSystem())
    assert stopped == []


def test_a_song_started_in_another_place_goes_on(
    open_page: Callable[..., _Desk],  # noqa: F811
    tmp_path: Path,
) -> None:
    page, stopped = _playing(open_page, tmp_path)
    # Library plays a song now: the window tells this page that nothing of its own plays.
    page.set_playback("", False)
    page.hide()
    assert stopped == []


# The keyboard alone -------------------------------------------------------------------------------


def test_the_keyboard_alone_reaches_the_trim_and_the_way_back(
    open_page: Callable[..., _Desk],  # noqa: F811
    qtbot: Any,
    tmp_path: Path,
) -> None:
    songs = [_finding(1, tmp_path), _finding(2, tmp_path)]
    page = open_page(songs, trim_runs=[_trimmed(songs[0])]).page
    page.activateWindow()

    def tab_to(widget: Any) -> None:
        for _ in range(80):
            if QApplication.focusWidget() is widget:
                return
            QTest.keyClick(QApplication.focusWidget() or page, Qt.Key.Key_Tab)
        raise AssertionError(f"Tab never reached {widget.objectName()}")

    page.scope_cards.setFocus()
    tab_to(page.overview.listen_button)
    QTest.keyClick(page.overview.listen_button, Qt.Key.Key_Space)
    focus = QApplication.focusWidget()
    assert focus is not None and page.detail.isAncestorOf(focus)
    QTest.keyClick(focus, Qt.Key.Key_T)
    assert _marked(page) == ["Song 1"]
    tab_to(page.trim_button)
    QTest.keyClick(page.trim_button, Qt.Key.Key_Space)
    qtbot.waitUntil(lambda: page.undo_button.isVisible() and _idle(page))
    tab_to(page.results.overview_button)
    QTest.keyClick(page.results.overview_button, Qt.Key.Key_Space)
    # The button is gone; the focus is at a part of the page that is there.
    focus = QApplication.focusWidget()
    assert focus is not None and focus.isVisible() and page.isAncestorOf(focus)
