"""Research and Check matched tracks against MusicBrainz never say "all right" without knowing it
(0.9.9): each way a track can stay without an answer, for each choice of tracks. The track is
counted and named with its reason, and neither the page's words nor its steps show an all-clear.
Synthetic records; no provider, no network, no file."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QLabel
from sqlalchemy import delete, update
from tests.ui.test_v099l_musicbrainz_check import _FOUND, _LIBRARY, FakeService, _Call, _job, _page
from tests.ui.test_v099l_research import _finish, _window, factory, held
from tests.unit.application.test_v099l_research_outcomes import _track

from beatneat.db.engine import SessionFactory
from beatneat.db.inventory_scope import MISSING_FROM_SCAN_REASON, UNREACHABLE_AT_SCAN_REASON
from beatneat.db.models import InventoryRecordModel
from beatneat.ui.research_page import CHOSEN, FOLDER, NEW, SELECTED, ResearchPage
from beatneat.ui.tool_shell import ToolShell
from beatneat.ui.tool_steps import PAGE_CHECK, PAGE_REVIEW

__all__ = ["factory", "held"]

_SCOPES = (SELECTED, CHOSEN, NEW, FOLDER)
_AWAY = {"status": "unavailable", "error_message": UNREACHABLE_AT_SCAN_REASON}
_DELETED = {"status": "unavailable", "error_message": MISSING_FROM_SCAN_REASON}
_NOT_FOUND = "1 file could not be found (moved, deleted or its drive is offline)."
_GONE_NOTE = "3 files are no longer there."
_NO_ANSWER = "1 track has no answer yet; the list says why."
_ALL_CLEAR = (
    "Research has an answer for every track",
    "The Library has no track in this folder",
    "No track is selected in Library",
    "No proposal for these tracks",
    "MusicBrainz has nothing new for these tracks",
    "No track is matched to MusicBrainz yet",
)


def _set(factory: SessionFactory, path: Path, **values: Any) -> None:
    if not values:
        return
    with factory.begin() as session:
        model = InventoryRecordModel
        session.execute(update(model).where(model.path == str(path)).values(**values))


def _forget(factory: SessionFactory, path: Path) -> None:
    with factory.begin() as session:
        model = InventoryRecordModel
        session.execute(delete(model).where(model.path == str(path)))


def _said(page: ToolShell) -> str:
    """Every word the page shows now."""

    labels = [label for label in page.findChildren(QLabel) if label.isVisibleTo(page)]
    return "\n".join(label.text() for label in labels if label.text())


def _step_done(page: ToolShell, step: int) -> bool:
    return bool(page.steps.marks[step].property("step") == "done")


def _no_all_clear(page: ToolShell, reason: str) -> None:
    said = _said(page)
    assert not [words for words in _ALL_CLEAR if words in said], said
    assert reason in said
    assert not _step_done(page, PAGE_CHECK)


# How the other track stays without an answer: what happens to it before the start, what while
# research runs, how the run ends (None: it does the track too), and what the page must say.
_Way = tuple[dict[str, Any], dict[str, Any] | None, str | None, str]
_WAYS: dict[str, _Way] = {
    "a source did not answer": (
        {},
        {"identification_state": "failed", "unresolved_reason": "MusicBrainz did not answer."},
        None,
        _NO_ANSWER,
    ),
    "a source refused": (
        {},
        {"identification_state": "blocked", "unresolved_reason": "The key was refused."},
        None,
        _NO_ANSWER,
    ),
    "one of the sources was silent": (
        {},
        {"identification_state": "unresolved", "provider_lookup_state": "partial"},
        None,
        _NO_ANSWER,
    ),
    "cancelled before it": ({}, {}, "cancelled", _NO_ANSWER),
    "paused before it": ({}, {}, "paused", _NO_ANSWER),
    "stopped by an error before it": ({}, {}, "error", _NO_ANSWER),
    "no fingerprint": (
        {"fingerprint_state": "not_started", "current_fingerprint_id": None},
        None,
        None,
        "1 needs a fingerprint first and is left out.",
    ),
    "its drive was away before": (dict(_AWAY), None, None, _NOT_FOUND),
    "its drive went away during it": ({}, dict(_AWAY), None, _NOT_FOUND),
    "a personal recording": (
        {"artist": "Me", "genre": "Personal"},
        None,
        None,
        "1 is a personal recording, which research leaves out.",
    ),
}


def _choose(window: Any, kind: str, paths: tuple[Path, ...]) -> ResearchPage:
    page: ResearchPage = window.research_workspace
    if kind == SELECTED:
        window.library_page.inventory_table.selectAll()
    if kind == CHOSEN:
        window.identification_controller._open_with(paths)
    window.tools_wiring.show_research_page()
    if page.kind != kind:
        page.scope_requested.emit(kind, paths[0].parent if kind == FOLDER else None)
    assert page.kind == kind
    return page


@pytest.mark.parametrize("kind", _SCOPES)
@pytest.mark.parametrize("way", _WAYS)
def test_research_never_says_all_right_while_a_track_has_no_answer(
    qtbot: Any, factory: SessionFactory, tmp_path: Path, held: list[Any], kind: str, way: str
) -> None:
    before, during, ending, reason = _WAYS[way]
    if way == "a personal recording" and kind in {SELECTED, CHOSEN}:
        pytest.skip("research takes a personal recording that was chosen by hand")
    good, other = (_track(factory, tmp_path / "Here" / f"{name}.mp3") for name in "ab")
    if kind != SELECTED:
        _set(factory, other, **before)
    window = _window(qtbot, factory)
    page = _choose(window, kind, (good, other))
    if kind == SELECTED:
        _set(factory, other, **before)  # since it was selected
    page.research_button.click()
    assert held[0]._paths == ((good,) if during is None else (good, other))

    # The first track gets its answer: nothing sure. The other one does not.
    _set(factory, good, identification_state="unresolved", provider_lookup_state="no_match")
    if during:
        _set(factory, other, **during)
    done = (good, other) if during and ending is None else (good,)
    controller = window.identification_controller
    if ending == "cancelled":
        controller.job.cancel()
    elif ending == "paused":
        controller.job.pause()
    if ending == "error":
        controller._on_identification_progress(1, 2, str(good))
        controller._on_identification_failed("The disk is full.")
        controller._on_identification_thread_finished()
    else:
        failed = int(during is not None and during.get("identification_state") == "failed")
        _finish(window, *done, failed=failed, termination="stopped" if ending else "completed")

    _no_all_clear(page, reason)
    if ending == "error":
        assert page.steps.current == PAGE_CHECK and page.steps.stopped
    elif ending == "paused":
        assert page.steps.current == PAGE_CHECK
        assert page.steps.facts[PAGE_CHECK].text() == "Paused"
        assert page.card.title_label.text() == "No new proposals"
    else:
        assert page.steps.current == PAGE_REVIEW and page.steps.partial == {PAGE_CHECK}
        assert page.steps.facts[PAGE_CHECK].text() == "1 not checked"
        assert page.card.title_label.text() == "No new proposals"
    # "Researched" is for the tracks that got an answer.
    assert "Researched 2 tracks" not in page.card.note_label.text()


@pytest.mark.parametrize("kind", _SCOPES)
def test_research_says_all_right_once_every_track_has_an_answer(
    qtbot: Any, factory: SessionFactory, tmp_path: Path, held: list[Any], kind: str
) -> None:
    paths = tuple(_track(factory, tmp_path / "Here" / f"{name}.mp3") for name in "ab")
    # BeatNeat moved this one to the recycle bin: it is no track of the Library any more.
    _track(factory, tmp_path / "Here" / "copy.mp3", status="unavailable",
           error_message="Moved to the Recycle Bin from reviewed duplicate evidence.")  # fmt: skip
    window = _window(qtbot, factory)
    page = _choose(window, kind, paths)
    page.research_button.click()
    assert held[0]._paths == paths
    _set(factory, paths[0], identification_state="unresolved", provider_lookup_state="no_match")
    _set(factory, paths[1], identification_state="identified")
    _finish(window, *paths)

    assert page.card.title_label.text() == "No proposal for these tracks"
    assert "Researched 2 tracks" in page.card.note_label.text()
    assert not page.card.left_label.isVisibleTo(page)
    assert page.steps.current == PAGE_REVIEW and _step_done(page, PAGE_CHECK)
    if kind == NEW:
        assert page.summary.headline_label.text() == _ALL_CLEAR[0]


@pytest.mark.parametrize("kind", _SCOPES)
@pytest.mark.parametrize(
    ("other", "reason"),
    [
        (_AWAY, _NOT_FOUND),
        ({"status": "unavailable"}, _NOT_FOUND),
        ({"artist": "Me", "genre": "Personal"}, "1 is a personal recording"),
        ({"identification_state": "failed"}, "1 track can be researched"),
        ({"identification_state": "blocked"}, "1 track can be researched"),
        ({"identification_state": "querying"}, "1 track can be researched"),
        (
            {"identification_state": "unresolved", "provider_lookup_state": "failed_terminal"},
            "1 track can be researched",
        ),
        ({"fingerprint_state": "failed"}, "1 track needs a fingerprint first"),
    ],
)
def test_the_headline_never_leaves_a_track_out_without_a_word(
    qtbot: Any,
    factory: SessionFactory,
    tmp_path: Path,
    kind: str,
    other: dict[str, Any],
    reason: str,
) -> None:
    personal = "genre" in other
    if personal and kind in {SELECTED, CHOSEN}:
        pytest.skip("research takes a personal recording that was chosen by hand")
    path = _track(factory, tmp_path / "Here" / "b.mp3", **({} if kind == SELECTED else other))
    window = _window(qtbot, factory)
    page = _choose(window, kind, (path,))
    if kind == SELECTED:
        _set(factory, path, **other)
        window.identification_controller._read_research_scope(
            window.identification_controller._scope
        )
    _no_all_clear(page, reason)


@pytest.mark.parametrize("kind", [NEW, FOLDER])
def test_a_deleted_file_is_named_and_takes_no_all_clear_away(
    qtbot: Any, factory: SessionFactory, tmp_path: Path, held: list[Any], kind: str
) -> None:
    """Somebody deleted or moved it in the file manager, and a scan has looked: there is nothing
    to research, and nobody can do anything about it."""

    good = _track(factory, tmp_path / "Here" / "a.mp3")
    _track(factory, tmp_path / "Here" / "b.mp3", **_DELETED)
    window = _window(qtbot, factory)
    page = _choose(window, kind, (good,))
    assert page.summary.headline_label.text() == "1 track can be researched"
    assert "1 file is no longer there." in page.summary.note_label.text()
    page.research_button.click()
    assert held[0]._paths == (good,)
    _set(factory, good, identification_state="identified")
    _finish(window, good)

    assert page.card.title_label.text() == "No proposal for these tracks"
    assert not page.card.left_label.isVisibleTo(page)
    assert page.steps.current == PAGE_REVIEW and _step_done(page, PAGE_CHECK)
    said = _said(page)
    assert _NOT_FOUND not in said and "not checked" not in said
    assert "1 file is no longer there." in page.summary.note_label.text()
    if kind == NEW:
        assert page.summary.headline_label.text() == _ALL_CLEAR[0]


def test_a_chosen_track_that_left_the_library_is_named(
    qtbot: Any, factory: SessionFactory, tmp_path: Path, held: list[Any]
) -> None:
    paths = tuple(_track(factory, tmp_path / f"{name}.mp3") for name in "ab")
    window = _window(qtbot, factory)
    window.identification_controller._open_with(paths)
    _forget(factory, paths[1])
    window.tools_wiring.show_research_page()
    page = window.research_workspace
    assert page.tracks_box.currentText() == "2 chosen tracks"
    assert _NOT_FOUND in page.summary.note_label.text()
    page.research_button.click()
    _set(factory, paths[0], identification_state="identified")
    _finish(window, paths[0])
    _no_all_clear(page, _NOT_FOUND)


@pytest.mark.parametrize("kind", [NEW, FOLDER])
@pytest.mark.parametrize("fingerprint", [True, False])
def test_the_tracks_a_run_did_not_get_to_are_counted(
    qtbot: Any,
    factory: SessionFactory,
    tmp_path: Path,
    held: list[Any],
    kind: str,
    fingerprint: bool,
) -> None:
    """A run takes the whole choice. Two new answers still leave two songs to account for."""

    paths = [_track(factory, tmp_path / "Here" / f"{name}.mp3") for name in "abc"]
    # A folder includes previously identified songs. The new tracks scope excludes them.
    old = _track(factory, tmp_path / "Here" / "0.mp3", identification_state="identified")
    bare = _track(factory, tmp_path / "Here" / "d.mp3", fingerprint=fingerprint)
    window = _window(qtbot, factory)
    page = _choose(window, kind, (*paths, old, bare))
    left = "2 tracks have no answer yet; the list says why."
    if not fingerprint:
        left = f"{_NO_ANSWER} 1 needs a fingerprint first and is left out."

    page.research_button.click()
    previous = (old,) if kind == FOLDER else ()
    ready = (*paths, bare) if fingerprint else tuple(paths)
    assert held[0]._paths == (*previous, *ready)
    for path in paths[:2]:
        _set(factory, path, identification_state="unresolved", provider_lookup_state="no_match")
    _finish(window, *previous, *paths[:2])
    _no_all_clear(page, left)
    assert page.steps.facts[PAGE_CHECK].text() == "2 not checked"
    if fingerprint:
        # Resume the unfinished run. A fresh folder check would include earlier answers.
        window.identification_controller.resume_identification()
        assert held[1]._paths == (paths[2], bare)
        for path in held[1]._paths:
            _set(factory, path, identification_state="identified")
        _finish(window, *held[1]._paths)
        assert _step_done(page, PAGE_CHECK)
        assert page.card.title_label.text() == "No proposal for these tracks"


# ---- Check matched tracks against MusicBrainz -------------------------------------------------


def _checked(unchanged: int, **others: Any) -> dict[str, Any]:
    """A finished check of 10 due tracks (of 40 matched ones) without a proposal."""

    outcomes = {"unchanged": unchanged, **others}
    checked = sum(outcomes.values())
    # A track that was not compared stays due; one read for the first time does not.
    due = 10 - unchanged - others.get("no_match_data", 0) - others.get("offered_before", 0)
    return {
        **_FOUND,
        "library": {"matched_count": 40, "due_count": due},
        "waiting_count": 0,
        "changed_fields": [],
        "replaced_recordings": {"count": 0, "paths": []},
        "counts": {
            "matched_count": 40,
            "due_count": 10,
            "checked_count": checked,
            "remaining_count": 10 - checked,
            "proposed_count": 0,
            "unchanged_count": unchanged,
            "outcomes": {name: count for name, count in outcomes.items() if count},
        },
    }


_LEFT_WAYS: dict[str, tuple[dict[str, Any], str]] = {
    "read for the first time": (_checked(9, no_match_data=1), "1 was read for the first time"),
    "waits in Review": (_checked(9, in_review=1), "1 already waits in Review"),
    "being researched": (_checked(9, research_running=1), "or is being researched"),
    "no usable answer": (_checked(9, invalid_answer=1), "1 got no usable answer"),
    **{
        name: (_checked(9, **{name: 1}), "1 changed or was not available during the check.")
        for name in (
            "unavailable",
            "source_changed",
            "changed_since_read",
            "matched_again",
            "not_matched",
            "not_due",
        )
    },
    **{
        f"{status} before it": ({**_checked(9), "status": status}, "1 has not been checked.")
        for status in ("cancelled", "paused", "interrupted", "failed")
    },
    "its drive is away": (
        {
            **_checked(10),
            "library": {
                "matched_count": 40,
                "due_count": 0,
                "unavailable_count": 3,
                "unavailable_due_count": 1,
            },
        },
        _NOT_FOUND,
    ),
    "its drive was away": (
        {**_checked(10), "library": {"matched_count": 41, "due_count": 1}},
        "Checked 10 of 41 matched tracks",
    ),
}


@pytest.mark.parametrize("age", ["90_days", "every_match"])
@pytest.mark.parametrize("way", _LEFT_WAYS)
def test_the_check_never_says_all_right_while_a_track_was_not_compared(
    qtbot: Any, way: str, age: str
) -> None:
    status, reason = _LEFT_WAYS[way]
    page = _page(qtbot, _job(FakeService()), _Call({**status, "match_age": age}), _Call({}))
    page.show()
    _no_all_clear(page, reason)
    assert page.card.title_label.text() == "No new proposals"
    assert page.steps.current == PAGE_REVIEW and page.steps.partial == {PAGE_CHECK}
    fact = page.steps.facts[PAGE_CHECK].text()
    # A track that came back since is due again: the headline says so.
    known = way != "its drive was away"
    compared = status["counts"]["unchanged_count"]
    assert fact == f"{compared} tracks" + (" · 1 not checked" if known else "")
    page.shutdown()


@pytest.mark.parametrize(
    ("status", "title"),
    [
        (_checked(10), "MusicBrainz has nothing new for these tracks"),
        # Compared, and every difference was offered before.
        (_checked(9, offered_before=1), "No new proposals"),
        # Ones that are not due are no part of what was checked.
        (
            {**_checked(10), "library": {"matched_count": 45, "due_count": 0}},
            "MusicBrainz has nothing new for these tracks",
        ),
    ],
)
def test_the_check_says_all_right_once_every_due_track_was_compared(
    qtbot: Any, status: dict[str, Any], title: str
) -> None:
    page = _page(qtbot, _job(FakeService()), _Call(status), _Call({}))
    page.show()
    assert page.card.title_label.text() == title
    assert page.steps.current == PAGE_REVIEW and _step_done(page, PAGE_CHECK)
    page.shutdown()


@pytest.mark.parametrize(
    ("library", "headline"),
    [
        # Every matched track is away; and only the ones that are due.
        ((0, 0, 1, 1), "No track that is due for a check can be found now"),
        ((0, 0, 1, 0), "No track that is due for a check can be found now"),
        ((9, 0, 1, 1), "No track that is due for a check can be found now"),
        ((9, 4, 1, 1), "4 tracks are due for a check"),
    ],
)
def test_the_check_s_headline_names_the_matched_tracks_that_are_away(
    qtbot: Any, library: tuple[int, ...], headline: str
) -> None:
    names = ("matched_count", "due_count", "unavailable_count", "unavailable_due_count")
    status = {**_LIBRARY, "library": dict(zip(names, library, strict=True))}
    page = _page(qtbot, _job(FakeService()), _Call(status), _Call({}))
    page.show()
    assert page.summary.headline_label.text() == headline
    _no_all_clear(page, _NOT_FOUND)
    page.shutdown()


@pytest.mark.parametrize(
    ("library", "headline", "note"),
    [
        ((40, 0, 0), "No match is old enough to check now.", _GONE_NOTE),
        ((40, 4, 0), "4 tracks are due for a check", _GONE_NOTE),
        # Nothing is matched any more, and nothing is out of reach.
        ((0, 0, 0), "No track is matched to MusicBrainz yet", _GONE_NOTE),
        # A drive that is away is said as before, beside the deleted files.
        ((40, 0, 1), "No track that is due for a check can be found now", _NOT_FOUND),
    ],
)
def test_a_matched_track_that_somebody_deleted_is_only_named(
    qtbot: Any, library: tuple[int, ...], headline: str, note: str
) -> None:
    names = ("matched_count", "due_count", "unavailable_count", "unavailable_due_count")
    counts = dict(zip(names, (*library, library[2]), strict=True))
    status = {**_checked(10), "library": {**counts, "gone_count": 3}}
    page = _page(qtbot, _job(FakeService()), _Call(status), _Call({}))
    page.show()
    assert page.summary.headline_label.text().startswith(headline)
    shown = page.summary.note_label.text()
    assert note in shown and _GONE_NOTE in shown
    assert (_NOT_FOUND in shown) is bool(library[2])
    if library[2]:
        _no_all_clear(page, _NOT_FOUND)
    else:
        # Every track that was due was compared.
        assert page.card.title_label.text() == "MusicBrainz has nothing new for these tracks"
        assert _step_done(page, PAGE_CHECK)
        assert "not checked" not in page.steps.facts[PAGE_CHECK].text()
    page.shutdown()


@pytest.mark.parametrize(
    ("status", "gone_since", "still_open"),
    [
        (_checked(9, unavailable=1), {"unavailable": 1}, 0),
        (_checked(8, unavailable=2), {"unavailable": 1}, 1),
        ({**_checked(9), "status": "cancelled"}, {"remaining": 1}, 0),
        ({**_checked(8), "status": "cancelled"}, {"remaining": 1}, 1),
        (_checked(8, unavailable=1, invalid_answer=1), {"unavailable": 1}, 1),
    ],
)
def test_a_track_deleted_during_the_check_is_not_left_open_for_good(
    qtbot: Any, status: dict[str, Any], gone_since: dict[str, int], still_open: int
) -> None:
    library = {**status["library"], "due_count": still_open, "gone_count": 3}
    status = {**status, "library": library, "gone_since": gone_since}
    page = _page(qtbot, _job(FakeService()), _Call(status), _Call({}))
    page.show()
    assert _GONE_NOTE in page.summary.note_label.text()
    compared = status["counts"]["unchanged_count"]
    left = " · 1 not checked" if still_open else ""
    assert page.steps.facts[PAGE_CHECK].text() == f"{compared} tracks{left}"
    assert _step_done(page, PAGE_CHECK) is not bool(still_open)
    title = page.card.title_label.text()
    if still_open:
        assert title == "No new proposals"
    else:
        assert title == "MusicBrainz has nothing new for these tracks"
        assert page.card.left_label.text() == ""
    page.shutdown()


def test_a_check_that_compared_nothing_never_says_nothing_new(qtbot: Any) -> None:
    """Its one due track was deleted before its turn."""

    status = {**_checked(0, unavailable=1), "gone_since": {"unavailable": 1}}
    status["counts"] = {**status["counts"], "due_count": 1, "remaining_count": 0}
    status["library"] = {"matched_count": 39, "due_count": 0, "gone_count": 3}
    page = _page(qtbot, _job(FakeService()), _Call(status), _Call({}))
    page.show()
    assert page.card.title_label.text() == "No new proposals"
    assert "not checked" not in page.steps.facts[PAGE_CHECK].text()
    page.shutdown()


def test_a_match_that_is_away_but_not_due_changes_no_headline(qtbot: Any) -> None:
    library = {"matched_count": 9, "due_count": 0, "unavailable_count": 1}
    page = _page(qtbot, _job(FakeService()), _Call({**_LIBRARY, "library": library}), _Call({}))
    page.show()
    assert page.summary.headline_label.text().startswith("No match is old enough to check now.")
    assert _NOT_FOUND in page.summary.note_label.text()
    page.shutdown()


def test_the_time_is_joined_by_a_text_of_the_catalog(monkeypatch: pytest.MonkeyPatch) -> None:
    """French puts a space before the colon: no page writes one itself."""

    from beatneat.ui import musicbrainz_recheck_page as page

    real: Callable[..., str] = page.msg.MATCHES_TAKES
    monkeypatch.setattr(
        page.msg, "MATCHES_TAKES", lambda **values: real(**values).replace(": ", " : ")
    )
    assert "at 1 request per second : about 8 min." in page.overview_text(_LIBRARY)
