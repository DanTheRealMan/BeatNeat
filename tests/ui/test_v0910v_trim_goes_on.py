"""0.9.10: a paused trim stays paused until it is finished or can never go on, and a start or a
Continue without an answer is looked up: it can have arrived all the same."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from tests.ui.test_audio_trim_end_to_end import ONE, THREE, TWO, desk
from tests.ui.test_audio_trim_end_to_end import _Desk as _RealDesk
from tests.ui.test_audio_trim_page import (
    _KEPT_SAFE,
    FIND_RUN,
    JOURNAL_RUN,
    TRIM_RUN,
    _Desk,
    _entry,
    _finding,
    _idle,
    _mark,
    _marked,
    _results,
    _run,
    _said,
    open_page,
)
from tests.unit.automation.audio_trim_support import fingerprints

from beatneat.automation.audio_trim_operations import AudioTrimOperations
from beatneat.automation.desktop_server import DesktopServerDisconnected
from beatneat.ui.audio_trim_page import AudioTrimPage
from beatneat.ui.tool_server_service import continue_run, start_run

__all__ = ["desk", "fingerprints", "open_page"]

_WAITS = "Waiting"
_AWAY = "The file is not at its place now"
_SECOND_RUN = "e" * 32


def _repaired(run_id: str, *songs: dict[str, Any]) -> dict[str, Any]:
    results = [{"state": "REPAIRED", "path": song["path"]} for song in songs]
    return {"run_id": run_id, "repaired_count": len(songs), "results": results}


def _paused(
    open_page: Callable[..., _Desk],
    qtbot: Any,
    songs: list[dict[str, Any]],
    **service: Any,
) -> _Desk:
    """Three songs in a trim that paused after the first one, and what ends it."""

    first, second = _repaired(JOURNAL_RUN, songs[0]), _repaired(_SECOND_RUN, *songs[1:])
    parts = [{"segment": 1, "result": first}, {"segment": 2, "result": second}]
    controls = {"resume": True, "cancel": True}
    desk = open_page(
        songs,
        trim_runs=[
            _run(TRIM_RUN, "paused", controls=controls, result=first),
            _run(TRIM_RUN, "completed", result=second, segments=parts),
        ],
        **service,
    )
    _mark(desk.page, 1, 2, 3)
    desk.page.trim_button.click()
    qtbot.waitUntil(lambda: desk.page.continue_button.isEnabled() and _idle(desk.page))
    assert _results(desk.page) == ["Trimmed", _WAITS, _WAITS]
    return desk


def _continue(desk: _Desk, qtbot: Any) -> None:
    before = len(desk.trimmer.previews)
    desk.page.continue_button.click()
    qtbot.waitUntil(lambda: len(desk.trimmer.previews) > before and _idle(desk.page))


def _still_paused(desk: _Desk) -> None:
    page = desk.page
    assert (page._run["run_id"], page._run["status"]) == (TRIM_RUN, "paused")
    assert page.continue_button.isVisible() and page.continue_button.isEnabled()
    assert "cancel" not in [name for name, _arguments in desk.service.calls]
    assert _marked(page) == ["Song 2", "Song 3"]
    assert _results(page) == ["Trimmed", _WAITS, _WAITS]


# What keeps every song of a paused trim from going on, and what the page says then.
_REASONS = {
    "the folder is away": (
        {"reason": "unreadable", "error": f"{_AWAY}."},
        f"2 songs can't be trimmed now, for example Synthetic 2.mp3: {_AWAY}.",
    ),
    "no backup folder": (
        {"reason": "no_backup_directory", "error": "Choose a backup folder in Settings first."},
        "Choose a backup folder in Settings first.",
    ),
    "no room": (
        {"reason": "no_space", "error": "The drive needs 9 MB free for the new copy."},
        "2 songs can't be trimmed now, for example Synthetic 2.mp3: The drive needs 9 MB free for "
        "the new copy.",
    ),
}


@pytest.mark.parametrize("what", _REASONS)
def test_a_paused_trim_that_cannot_go_on_now_says_why_and_waits(
    open_page: Callable[..., _Desk],
    qtbot: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    what: str,
) -> None:
    desk = _paused(open_page, qtbot, [_finding(number, tmp_path) for number in (1, 2, 3)])
    refusal, says = _REASONS[what]
    real = desk.trimmer.preview

    def refused(requests: Any, controls: Any = None) -> dict[str, Any]:
        found = real(requests, controls)
        items = [{"path": item["path"], "status": "refused", **refusal} for item in found["items"]]
        return {**found, "items": items, "confirmation_id": None}

    with monkeypatch.context() as scoped:
        scoped.setattr(desk.trimmer, "preview", refused)
        _continue(desk, qtbot)
        assert _said(desk.page) == f"The trim still waits for Continue. {says}"
        _still_paused(desk)
    # It is there again: Continue goes on with both songs.
    _continue(desk, qtbot)
    qtbot.waitUntil(lambda: desk.page.undo_button.isVisible() and _idle(desk.page))
    assert [Path(item["path"]).stem for item in desk.trimmer.trims[-1][0]] == [
        "Synthetic 2",
        "Synthetic 3",
    ]
    assert _said(desk.page) == f"3 songs trimmed.{_KEPT_SAFE}"
    assert _results(desk.page) == ["Trimmed"] * 3


def test_a_paused_trim_ends_only_when_none_of_its_songs_can_be_trimmed_any_more(
    open_page: Callable[..., _Desk],
    qtbot: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    desk = _paused(open_page, qtbot, [_finding(number, tmp_path) for number in (1, 2, 3)])
    page, real = desk.page, desk.trimmer.preview
    reasons = {"Synthetic 2.mp3": "changed_since_plan", "Synthetic 3.mp3": "unreadable"}

    def refused(requests: Any, controls: Any = None) -> dict[str, Any]:
        items = []
        for item in real(requests, controls)["items"]:
            reason = reasons[Path(item["path"]).name]
            why = "The file changed." if reason == "changed_since_plan" else f"{_AWAY}."
            items.append(
                {"path": item["path"], "status": "refused", "reason": reason, "error": why}
            )
        return {"items": items, "confirmation_id": None}

    monkeypatch.setattr(desk.trimmer, "preview", refused)
    _continue(desk, qtbot)
    # One can never be trimmed with its cut, and the other one waits.
    assert _said(page) == f"The trim still waits for Continue. Synthetic 3.mp3: {_AWAY}."
    assert _results(page) == ["Trimmed", "Left out: The file changed", _WAITS]
    assert _marked(page) == ["Song 3"] and page._run["status"] == "paused"
    reasons["Synthetic 3.mp3"] = "changed_since_plan"
    _continue(desk, qtbot)
    qtbot.waitUntil(lambda: page._run.get("status") != "paused" and _idle(page))
    assert ("cancel", {"run_id": TRIM_RUN}) in desk.service.calls
    assert len(desk.trimmer.previews[-1]) == 1


@pytest.mark.parametrize("look", [False, True], ids=["", "a look is paused too"])
def test_a_continue_that_does_not_start_leaves_the_trim_as_it_was(
    open_page: Callable[..., _Desk],
    qtbot: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    look: bool,
) -> None:
    controls = {"resume": True, "cancel": True}
    more = {"last_run": _run(FIND_RUN, "paused", controls=controls)} if look else {}
    desk = _paused(open_page, qtbot, [_finding(number, tmp_path) for number in (1, 2, 3)], **more)

    def lost(*_arguments: Any) -> dict[str, Any]:
        raise DesktopServerDisconnected("The background server stopped answering.")

    with monkeypatch.context() as scoped:
        scoped.setattr(desk.trimmer, "trim", lost)
        _continue(desk, qtbot)
        assert _said(desk.page) == (
            "The trim still waits for Continue. The background server stopped answering."
        )
        _still_paused(desk)
    _continue(desk, qtbot)
    qtbot.waitUntil(lambda: desk.page.undo_button.isVisible() and _idle(desk.page))
    assert _said(desk.page) == f"3 songs trimmed.{_KEPT_SAFE}"
    assert _results(desk.page) == ["Trimmed"] * 3
    assert desk.page._undo_runs == [_SECOND_RUN, JOURNAL_RUN]
    # Only now the look that was paused before has the page.
    assert desk.page._run.get("run_id") == (FIND_RUN if look else None)


def test_an_interrupted_trim_is_told_from_the_journal_and_undone_whole(
    open_page: Callable[..., _Desk],
    qtbot: Any,
    tmp_path: Path,
) -> None:
    """The server ended in the middle: the trim has no result, and another run continues it."""

    songs = [_finding(number, tmp_path) for number in (1, 2, 3)]
    controls = {"resume": True, "cancel": True}
    began = "2026-12-18T10:00:00+00:00"
    again = {**_run(TRIM_RUN, "completed", result=_repaired(_SECOND_RUN, *songs[1:]))}
    desk = open_page(
        songs,
        journal=[{**_entry("REPAIRED"), "scope": songs[0]["path"], "run_id": JOURNAL_RUN}],
        trim_runs=[_run(TRIM_RUN, "interrupted", controls=controls, started_at=began), again],
    )
    page = desk.page
    _mark(page, 1, 2, 3)
    page.trim_button.click()
    qtbot.waitUntil(lambda: page._run.get("status") == "interrupted" and _idle(page))
    assert _results(page) == ["Trimmed", _WAITS, _WAITS]
    assert _marked(page) == ["Song 2", "Song 3"]
    _continue(desk, qtbot)
    qtbot.waitUntil(lambda: page.undo_button.isVisible() and _idle(page))
    assert [Path(item["path"]).stem for item in desk.trimmer.trims[-1][0]] == [
        "Synthetic 2",
        "Synthetic 3",
    ]
    assert _said(page) == f"3 songs trimmed.{_KEPT_SAFE}"
    page.undo_button.click()
    qtbot.waitUntil(lambda: len(desk.trimmer.undone) == 2 and _idle(page))
    assert desk.trimmer.undone == [_SECOND_RUN, JOURNAL_RUN]


# With the real service: it does what was asked, and the answer gets lost --------------------------


def _without_an_answer(call: Callable[..., Any]) -> Callable[..., Any]:
    def lost(*arguments: Any, **values: Any) -> Any:
        call(*arguments, **values)
        raise DesktopServerDisconnected("The background server stopped answering.")

    return lost


def _ends(desk: _RealDesk, page: AudioTrimPage) -> None:
    desk.qtbot.waitUntil(lambda: page.undo_button.isVisible() and _idle(page), timeout=120_000)
    desk.settle(page)
    assert _said(page) == f"3 songs trimmed.{_KEPT_SAFE}"
    assert [row.result for row in page.results.rows] == ["Trimmed"] * 3
    assert desk.changed() == [ONE, TWO, THREE]
    page.undo_button.click()
    desk.qtbot.waitUntil(lambda: "original files back" in _said(page), timeout=120_000)
    assert desk.changed() == []


def test_a_start_without_an_answer_shows_its_trim(
    desk: _RealDesk,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page = desk.open()
    _mark(page, 1, 2, 3)
    lost = _without_an_answer(desk.service.submit_operation_run)
    monkeypatch.setattr(desk.service, "submit_operation_run", lost)
    page.trim_button.click()
    _ends(desk, page)


def test_a_look_without_an_answer_goes_on(
    desk: _RealDesk,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page = desk.open()
    lost = _without_an_answer(desk.service.submit_operation_run)
    monkeypatch.setattr(desk.service, "submit_operation_run", lost)
    page.find_button.click()
    desk.qtbot.waitUntil(lambda: "3 songs to look at" in _said(page), timeout=120_000)


def test_a_continue_without_an_answer_shows_its_trim(
    desk: _RealDesk,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page = desk.open()
    _mark(page, 1, 2, 3)
    real, seen = AudioTrimOperations._stage, list[Path]()

    def pausing(self: AudioTrimOperations, path: Path, staged: Path, item: Any) -> Any:
        if not seen:
            runs = desk.service.list_operation_runs(operation="audio.trim.execute", limit=1)["runs"]
            desk.service.pause_operation_run(runs[0]["run_id"])
        seen.append(path)
        return real(self, path, staged, item)

    with monkeypatch.context() as scoped:
        scoped.setattr(AudioTrimOperations, "_stage", pausing)
        page.trim_button.click()
        desk.qtbot.waitUntil(
            lambda: page._run.get("status") == "paused" and _idle(page), timeout=120_000
        )
    lost = _without_an_answer(desk.service.resume_operation_run)
    monkeypatch.setattr(desk.service, "resume_operation_run", lost)
    page.continue_button.click()
    _ends(desk, page)


# The shared calls ---------------------------------------------------------------------------------


class _Runs:
    """A service whose Continue fails, and what its database has."""

    def __init__(self, error: Exception, *runs: dict[str, Any]) -> None:
        self.error, self.runs = error, {run["run_id"]: run for run in runs}
        self.operation_runs = type("", (), {"background": False})()

    def resume_operation_run(self, _run_id: str) -> dict[str, Any]:
        raise self.error

    def submit_operation_run(self, *_arguments: Any, **_values: Any) -> dict[str, Any]:
        raise self.error

    def get_operation_run(self, run_id: str) -> dict[str, Any]:
        return self.runs[run_id]

    def list_operation_runs(self, *, operation: str, limit: int) -> dict[str, Any]:
        runs = [run for run in self.runs.values() if run["operation"] == operation]
        return {"runs": runs[:limit]}


def _stored(run_id: str, status: str, **values: Any) -> dict[str, Any]:
    return {"run_id": run_id, "operation": "library.sound", "status": status, **values}


def test_a_refused_continue_of_a_run_that_went_on_shows_that_run() -> None:
    first, second = "1" * 32, "2" * 32
    refused = ValueError(f"Only a paused or interrupted run can be resumed; {first} is completed.")
    for error in (refused, DesktopServerDisconnected("No answer")):
        went_on: Any = _Runs(error, _stored(first, "completed"))
        assert continue_run(went_on, first)["status"] == "completed"
        # An interrupted run stays as it is: another run continues it.
        next_run = _stored(second, "running", progress={"resumed_from": first})
        went_on = _Runs(error, next_run, _stored(first, "interrupted"))
        assert continue_run(went_on, first)["run_id"] == second


@pytest.mark.parametrize("status", ["paused", "interrupted"])
def test_a_run_that_still_waits_keeps_the_reason_without_its_number(status: str) -> None:
    run_id = "1" * 32
    said = f"The end of run {run_id} is still being saved. Try again."
    waits: Any = _Runs(ValueError(said), _stored(run_id, status, progress={}))
    with pytest.raises(ValueError, match=r"^The end of this run is still being saved\. Try again"):
        continue_run(waits, run_id)


def test_an_older_run_is_not_taken_for_a_start_without_an_answer() -> None:
    """After an Undo the files are as they were, so an older run can have the same confirmation."""

    old = "2026-12-18T10:00:00+00:00"
    for arguments in ({}, {"confirmation_id": "a" * 64}):
        before = _stored("1" * 32, "completed", submitted_at=old, arguments=arguments)
        service: Any = _Runs(DesktopServerDisconnected("No answer"), before)
        with pytest.raises(DesktopServerDisconnected):
            start_run(service, "library.sound", arguments)
        arrived = _stored("2" * 32, "running", submitted_at="9999-01-01T00:00:00+00:00")
        service.runs = {arrived["run_id"]: {**arrived, "arguments": arguments}, **service.runs}
        assert start_run(service, "library.sound", arguments)["run_id"] == "2" * 32
