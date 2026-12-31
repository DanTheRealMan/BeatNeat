"""0.9.10: a look that got no answer for some files never looks as if all were well."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from tests.ui.test_audio_trim_page import (  # noqa: F401
    FIND_RUN,
    JOURNAL_RUN,
    TRIM_RUN,
    _Desk,
    _finding,
    _idle,
    _mark,
    _run,
    _said,
    open_page,
)

from beatneat.config import UserSettings
from beatneat.ui.audio_trim_page import AudioTrimPage
from beatneat.ui.tool_steps import PAGE_CHECK, PAGE_REVIEW


def _look(unread: dict[str, int], *, run_id: str = "a" * 32, **arguments: Any) -> dict[str, Any]:
    """A finished look; ``arguments``: it was not for the whole Library."""

    result = {"read": 9, "found": 0, "unread": unread}
    return _run(run_id, "completed", result=result, arguments=arguments)


def _states(page: AudioTrimPage) -> tuple[str, str]:
    cards = page.steps._cards
    return cards[PAGE_CHECK].property("step"), cards[PAGE_REVIEW].property("step")


def _shown(page: AudioTrimPage) -> str:
    """Everything the first page says about what was found."""

    labels = (page.summary.headline_label, page.summary.note_label, page.overview.empty)
    return " | ".join(label.text() for label in labels if not label.isHidden())


def test_an_offline_drive_takes_nothing_to_trim_away(
    open_page: Callable[..., _Desk],  # noqa: F811
    qtbot: Any,
) -> None:
    away = {"read": 9, "found": 0, "unreachable": 48, "changed_or_unavailable": 48}
    done = _run(FIND_RUN, "completed", result={**away, "unread": {"unreachable": 48}})
    page = open_page([], measured=9, unreadable=2, find_runs=[done]).page
    page.find_button.click()
    qtbot.waitUntil(lambda: "could not be reached" in _said(page) and _idle(page))

    assert page.outcome.tone == "neutral"
    assert page.summary.headline_label.text() == ("48 could not be reached · 2 could not be read")
    assert page.overview.empty.text() == (
        "Nothing to trim so far. 9 files have been read. "
        "48 could not be reached · 2 could not be read."
    )
    assert "Nothing to trim. " not in _shown(page)
    assert _states(page) == ("partial", "now")
    assert page.steps.facts[PAGE_REVIEW].text() == ("48 could not be reached · 2 could not be read")


def test_songs_left_alone_on_purpose_leave_nothing_open(
    open_page: Callable[..., _Desk],  # noqa: F811
    qtbot: Any,
) -> None:
    alone = [{"reason": "live", "count": 3, "text": "Live songs are left alone."}]
    result = {"read": 9, "found": 0, "unread": {}, "left_alone": alone, "not_supported": 4}
    page = open_page([], find_runs=[_run(FIND_RUN, "completed", result=result)]).page
    page.find_button.click()
    qtbot.waitUntil(lambda: bool(_said(page)) and _idle(page))
    assert page.outcome.tone == "ok"
    assert page.overview.empty.text() == "Nothing to trim. 7 files have been read."
    assert "partial" not in _states(page)


@pytest.mark.parametrize(
    ("looks", "headline"),
    [
        # One song was looked at again since: nothing is known about the others.
        ([_look({}, paths=["D:/Song.mp3"]), _look({"unreachable": 5}, run_id="b" * 32)], "5 could"),
        ([_look({}), _look({"unreachable": 5}, run_id="b" * 32)], "0 songs"),
        (
            [_look({"not_reached": 4, "changed": 1})],
            "1 changed since the last scan · 4 not checked",
        ),
    ],
)
def test_the_earlier_looks_are_asked_when_the_page_opens(
    open_page: Callable[..., _Desk],  # noqa: F811
    looks: list[dict[str, Any]],
    headline: str,
) -> None:
    page = open_page([], looks=looks).page
    assert page.summary.headline_label.text().startswith(headline)


def test_a_look_at_one_song_does_not_forget_the_files_that_were_away(
    open_page: Callable[..., _Desk],  # noqa: F811
    qtbot: Any,
    tmp_path: Path,
) -> None:
    song = _finding(1, tmp_path)
    again = _run(FIND_RUN, "completed", result=_look({})["result"], arguments={"paths": ["x"]})
    whole = _run(FIND_RUN, "completed", result=_look({})["result"], arguments={})
    desk = open_page([song], looks=[_look({"unreachable": 5})], find_runs=[again, whole])
    page = desk.page
    page.listen()
    qtbot.waitUntil(lambda: _idle(page))
    # Here the person is at Review: Check, behind it, may not look done.
    assert _states(page) == ("partial", "now")
    page._look_again()
    qtbot.waitUntil(lambda: bool(_said(page)) and _idle(page))
    page.show_overview()
    assert "5 could not be reached" in _shown(page)
    page.find_button.click()
    qtbot.waitUntil(lambda: not desk.service.find_runs and _idle(page))
    assert "reached" not in _shown(page)


def test_a_trim_that_left_songs_out_is_not_all_green(
    open_page: Callable[..., _Desk],  # noqa: F811
    qtbot: Any,
    tmp_path: Path,
) -> None:
    songs = [_finding(number, tmp_path) for number in (1, 2)]
    results = [{"path": songs[0]["path"], "state": "REPAIRED"}]
    result = {"run_id": JOURNAL_RUN, "repaired_count": 1, "results": results}
    desk = open_page(songs, trim_runs=[_run(TRIM_RUN, "completed", result=result)] * 2)
    page = desk.page
    desk.trimmer.refuse[Path(songs[1]["path"]).name] = "It is read-only."
    _mark(page, 1, 2)
    page.trim_button.click()
    qtbot.waitUntil(lambda: "1 song trimmed." in _said(page) and _idle(page))
    assert page.outcome.tone == "neutral"
    page.open_selection((), UserSettings(), selection_count=0)
