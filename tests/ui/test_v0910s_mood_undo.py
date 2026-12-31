"""0.9.10: the Undo of the Mood tool. Every fill keeps it, and it tells what the journal says."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import pytest
from tests.ui.measuring_pages import settle, tick
from tests.ui.mood_library import MoodRuns, few_songs, mood_page, read

from beatneat.ui import measuring_fills as fills
from beatneat.ui import measuring_page as pages
from beatneat.ui.mood_page import MoodPage
from beatneat.ui.write_confirmation import WriteConfirmationSpec

_UNDO = "library.mood.batch.undo"
_WRITES = "library.mood.batch.writes"


@pytest.fixture(autouse=True)
def _quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pages, "_POLL_MS", 10)
    monkeypatch.setattr(pages, "_RETRY_MS", 10)
    monkeypatch.setattr(fills, "_FOLLOW_SECONDS", 0.01)


def _open(qtbot: Any, service: MoodRuns, *, readings: bool = True, **options: Any) -> MoodPage:
    page = mood_page(service, **options)
    qtbot.addWidget(page)
    page.show()
    if readings:
        page.open_saved()
    read(qtbot, page)
    return page


def _fill(qtbot: Any, page: MoodPage, *names: str) -> None:
    tick(page, *(f"{name}.mp3" for name in names))
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: page.stage == "review" and bool(page.changes))
    read(qtbot, page)


def _undo(qtbot: Any, page: MoodPage) -> str:
    page.bar.undo_button.click()
    settle(qtbot, page, lambda: not page.outcome.isHidden())
    read(qtbot, page)
    return page.outcome.message_label.text()


def test_every_fill_keeps_its_undo_also_in_another_window(qtbot: Any) -> None:
    service = MoodRuns(few_songs())
    page = _open(qtbot, service)
    assert not page.bar.done.isVisible()
    _fill(qtbot, page, "Quiet Hours", "Lantern")
    assert page.bar.undo_button.text() == "Undo 2 changes…"
    _fill(qtbot, page, "Copper Wire")
    assert page.bar.undo_button.text() == "Choose what to undo…"

    # Review > Mood measurements lists every reading anew. Both fills are still there.
    page.open_saved()
    read(qtbot, page)
    assert page.bar.done.isVisible() and page.bar.undo_button.text() == "Choose what to undo…"

    # So they are after a restart, before anything is listed.
    asked: list[WriteConfirmationSpec] = []

    def confirm(_parent: object, spec: WriteConfirmationSpec) -> bool:
        asked.append(spec)
        return True

    later = _open(qtbot, service, readings=False, confirm=confirm)
    assert later.stage == "setup"
    assert later.bar.done.isVisible() and later.bar.undo_button.isEnabled()
    later.bar.undo_button.click()
    newest, oldest = later.fill_menu.actions()
    later.fill_menu.hide()
    assert newest.text().endswith("· Copper Wire")
    assert oldest.text().endswith("· Quiet Hours and 1 more")
    oldest.trigger()
    settle(qtbot, later, lambda: not later.outcome.isHidden())
    read(qtbot, later)

    (spec,) = asked
    assert spec.title == "Undo the mood tags of 2 tracks?"
    assert "Quiet Hours" in spec.scope and "Lantern" in spec.scope and spec.unchanged
    assert spec.summary.startswith("Written ") and ": Quiet Hours and 1 more. " in spec.summary
    assert service.called(_UNDO) == [{"run_id": "run-2"}]
    assert later.outcome.message_label.text() == "Restored 2 files."
    assert list(service.written.values()) == [service.item("Copper Wire")["path"]]
    assert later.bar.undo_button.text() == "Undo 1 change…"
    assert "Restored 1 file." in _undo(qtbot, later)
    assert not service.written and not later.bar.done.isVisible()


def test_what_was_undone_elsewhere_is_not_offered_again(qtbot: Any) -> None:
    service = MoodRuns(few_songs())
    page = _open(qtbot, service)
    _fill(qtbot, page, "Quiet Hours", "Lantern", "Copper Wire")
    service.undo_file(service.fills["run-2"][0])
    page.hide()
    page.show()
    read(qtbot, page)
    assert page.bar.undo_button.text() == "Undo 2 changes…"
    # Another one is undone between the list and the question.
    service.undo_file(service.fills["run-2"][1])
    assert _undo(qtbot, page) == "Restored 1 file. 2 were undone before."
    assert not page.changes and not page.fills and not page.bar.done.isVisible()

    _fill(qtbot, page, "Quiet Hours")
    service.undo_file(service.fills[service.last][0])
    page.hide()
    page.show()
    read(qtbot, page)
    assert not page.changes and not page.bar.done.isVisible()


def test_a_title_with_an_ampersand_stands_whole_in_the_list(qtbot: Any) -> None:
    page = _open(qtbot, MoodRuns(few_songs()))
    page.fills = tuple(
        fills.Fill(run * 32, datetime.now(UTC), 1, 1, title)
        for run, title in (("a", "Salt & Pepper"), ("b", "Lantern"))
    )
    page.undo()
    page.fill_menu.hide()
    assert page.fill_menu.actions()[0].text().endswith("· Salt && Pepper")


def test_a_track_that_was_filled_again_keeps_the_undo_of_its_newer_tag(qtbot: Any) -> None:
    service = MoodRuns(few_songs())
    page = _open(qtbot, service)
    _fill(qtbot, page, "Quiet Hours", "Lantern")
    older = service.last
    # Undone in Activity and then filled again: only the newer tag stands.
    service.undo_file(service.fills[older][0])
    page.open_saved()
    read(qtbot, page)
    _fill(qtbot, page, "Quiet Hours")
    song = service.item("Quiet Hours")["path"]
    newer = page.changes[song]

    page.bar.undo_button.click()
    page.fill_menu.hide()
    lines = [action.text().partition(" · ")[2] for action in page.fill_menu.actions()]
    assert lines == ["Quiet Hours", "Lantern · 1 of 2 left"]
    page.fill_menu.actions()[1].trigger()
    settle(qtbot, page, lambda: not page.outcome.isHidden())
    read(qtbot, page)
    assert page.outcome.message_label.text() == "Restored 1 file. 1 was undone before."
    assert page.changes == {song: newer}
    page._undo_one(song)
    settle(qtbot, page, lambda: not page.changes)


def test_one_track_that_was_undone_elsewhere_is_dropped(qtbot: Any) -> None:
    service = MoodRuns(few_songs())
    page = _open(qtbot, service)
    _fill(qtbot, page, "Quiet Hours", "Lantern")
    service.undo_file(service.fills["run-2"][0])
    page._undo_one(service.item("Quiet Hours")["path"])
    settle(qtbot, page, lambda: not page.outcome.isHidden())
    read(qtbot, page)
    assert page.outcome.message_label.text() == "1 was undone before."
    assert list(page.changes) == [service.item("Lantern")["path"]]


def test_a_file_that_stays_is_named_with_its_reason(qtbot: Any) -> None:
    service = MoodRuns(few_songs())
    page = _open(qtbot, service)
    _fill(qtbot, page, "Quiet Hours", "Lantern")
    service.stuck[service.item("Lantern")["path"]] = "The file was changed since."
    text = _undo(qtbot, page)
    assert text == (
        "Restored 1 file. 1 track was left as it is. Lantern: The file was changed since."
    )
    assert page.outcome.tone == "danger" and page.bar.undo_button.text() == "Undo 1 change…"


def test_a_file_that_only_the_undo_knows_is_named_too(qtbot: Any) -> None:
    """Written, but its Library entry could not follow, so no list of the fill holds it yet."""

    service = MoodRuns(few_songs())
    page = _open(qtbot, service)
    _fill(qtbot, page, "Quiet Hours")
    path = service.item("Lantern")["path"]
    real = service.submit_operation_run

    def also(operation: str, *arguments: Any, **options: Any) -> dict[str, Any]:
        run = real(operation, *arguments, **options)
        if operation == _UNDO:
            left = {"path": path, "operation_id": "open", "reason": "The library is locked."}
            service.runs[run["run_id"]]["result"]["left_out"].append(left)
        return run

    service.submit_operation_run = also  # type: ignore[method-assign]
    assert _undo(qtbot, page) == (
        "Restored 1 file. 1 track was left as it is. Lantern: The library is locked."
    )


def test_undo_cannot_swap_a_song_after_the_question(qtbot: Any) -> None:
    service = MoodRuns(few_songs())

    def confirm(_parent: object, spec: WriteConfirmationSpec) -> bool:
        if spec.title.startswith("Undo"):
            service.fills["run-2"][0]["path"] = service.item("Lantern")["path"]
        return True

    page = _open(qtbot, service, confirm=confirm)
    _fill(qtbot, page, "Quiet Hours")
    _undo(qtbot, page)
    assert not service.called(_UNDO)


def test_a_fill_that_holds_more_than_the_list_said_is_not_undone(qtbot: Any) -> None:
    service = MoodRuns(few_songs())
    page = _open(qtbot, service)
    _fill(qtbot, page, "Quiet Hours")
    path = service.item("Lantern")["path"]
    service.fills["run-2"].append({"path": path, "operation_id": "late", "undone": False})
    assert "Nothing was undone" in _undo(qtbot, page)
    assert not service.called(_UNDO) and page.bar.undo_button.text() == "Undo 2 changes…"


# Lost answers and early ends ----------------------------------------------------------------------


def _submit(service: MoodRuns, *, begins: bool) -> None:
    """The request arrives (or not), and its answer is lost."""

    real = service.submit_operation_run

    def lost(operation: str, *arguments: Any, **options: Any) -> dict[str, Any]:
        if operation == _UNDO:
            if begins:
                real(operation, *arguments, **options)
            raise OSError("no connection")
        return real(operation, *arguments, **options)

    service.submit_operation_run = lost  # type: ignore[method-assign]


def _failed_after_one(service: MoodRuns) -> None:
    service.at_once.discard(_UNDO)
    real = service.submit_operation_run

    def fails(operation: str, *arguments: Any, **options: Any) -> dict[str, Any]:
        run = real(operation, *arguments, **options)
        if operation == _UNDO:
            service.undo_file(service.fills["run-2"][0])
            error = {"message": "The database is full."}
            service.runs[run["run_id"]] |= {"status": "failed", "controls": {}, "error": error}
        return run

    service.submit_operation_run = fails  # type: ignore[method-assign]


def _never_ends(service: MoodRuns) -> None:
    service.at_once.discard(_UNDO)

    def nobody(_run_id: str, **_options: Any) -> dict[str, Any]:
        raise OSError("no connection")

    service.get_operation_run = nobody  # type: ignore[method-assign]


def _journal_away(service: MoodRuns) -> None:
    """The Undo starts, then neither the run nor the journal can be read."""

    _never_ends(service)
    real = service.answers[_WRITES]

    def answer(asked: dict[str, Any]) -> Any:
        if service.called(_UNDO):
            raise OSError("no connection")
        return real(asked)

    service.answers[_WRITES] = answer


_GONE_ON = "The background server may have gone on. Look in Activity."


@pytest.mark.parametrize(
    ("happens", "said", "tone"),
    [
        # Its run is found again, so nothing is lost.
        (lambda service: _submit(service, begins=True), "Restored 2 files.", "ok"),
        (lambda service: _submit(service, begins=False), _GONE_ON, "danger"),
        (_never_ends, _GONE_ON, "danger"),
        (_journal_away, _GONE_ON, "danger"),
        (
            _failed_after_one,
            "Restored 1 file. 1 track was left as it is. Lantern: The database is full.",
            "danger",
        ),
    ],
    ids=["answer lost", "never arrived", "server gone", "journal gone", "failed half way"],
)
def test_an_undo_never_claims_what_nobody_confirmed(
    qtbot: Any,
    monkeypatch: pytest.MonkeyPatch,
    happens: Callable[[MoodRuns], None],
    said: str,
    tone: str,
) -> None:
    monkeypatch.setattr(fills, "_MISSED_ANSWERS", 3)
    service = MoodRuns(few_songs())
    page = _open(qtbot, service)
    _fill(qtbot, page, "Quiet Hours", "Lantern")
    happens(service)
    assert _undo(qtbot, page) == said
    assert page.outcome.tone == tone
    # The Undo of whatever still stands is there again.
    standing = sum(not item["undone"] for item in service.fills["run-2"])
    assert page.bar.done.isVisible() == bool(standing)


def test_cancel_that_is_not_answered_is_asked_again(qtbot: Any) -> None:
    service = MoodRuns(few_songs())
    page = _open(qtbot, service)
    _fill(qtbot, page, "Quiet Hours", "Lantern")
    service.at_once.discard(_UNDO)
    page.bar.undo_button.click()
    qtbot.waitUntil(lambda: bool(service.called(_UNDO)))
    real, tries = service.cancel_operation_run, []

    def lost_once(run_id: str) -> dict[str, Any]:
        tries.append(run_id)
        if len(tries) == 1:
            raise OSError("no connection")
        return real(run_id)

    service.cancel_operation_run = lost_once  # type: ignore[method-assign]
    page.run_line.cancel_button.click()
    settle(qtbot, page, lambda: page.stage == "review")
    read(qtbot, page)
    assert len(tries) == 2
    assert page.outcome.message_label.text() == (
        "Cancelled. 2 changes stay. Undo goes on with them."
    )
    assert page.bar.undo_button.text() == "Undo 2 changes…"


def test_fills_that_cannot_be_read_are_not_hidden(qtbot: Any) -> None:
    service = MoodRuns(few_songs())

    def away(_asked: dict[str, Any]) -> Any:
        raise OSError("no connection")

    service.answers[_WRITES] = away
    page = _open(qtbot, service, readings=False)
    assert "Earlier changes could not be read" in page.outcome.message_label.text()
