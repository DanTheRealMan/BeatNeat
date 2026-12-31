"""0.9.9 review: what the Plex playlists page says and asks when something goes another way."""

from __future__ import annotations

from collections.abc import Callable
from threading import Event
from typing import Any

import pytest
from tests.ui.plex_playlist_page import (
    LATE,
    MORNING,
    PlaylistService,
    change,
    playlist_page,
    settle,
)

from beatneat.domain.plex_playlist_recipe import PlaylistRecipeInput
from beatneat.ui.action_availability import ReadOnlyReason
from beatneat.ui.playlist_builder_parts import ask_to_leave
from beatneat.ui.write_confirmation import WriteConfirmationSpec


class CheckedService(PlaylistService):
    """Refuses what the real service refuses."""

    def _preview(self, arguments: dict[str, Any]) -> dict[str, Any]:
        if "recipe" in arguments:
            PlaylistRecipeInput.model_validate(arguments["recipe"])
        return super()._preview(arguments)

    def _save(self, arguments: dict[str, Any]) -> dict[str, Any]:
        PlaylistRecipeInput.model_validate(arguments["recipe"])
        return super()._save(arguments)


def _open_late(qtbot: Any, service: PlaylistService, **options: Any) -> Any:
    page, asked = playlist_page(qtbot, service, **options)
    page.recipe.setCurrentIndex(page.recipe.findData(LATE))
    settle(qtbot, page)
    return page, asked


def _said(page: Any) -> str:
    return "" if page.outcome.isHidden() else page.outcome.message_label.text()


def _write_off(page: Any) -> list[Any]:
    """The window reads only from now on; returns what each question would do after the switch."""

    asked: list[Any] = []

    def blocked(action: str, retry: Any) -> str:
        reason = ReadOnlyReason("Another window writes to the library.", action)
        reason.ask = lambda: asked.append(retry)
        return reason

    page.write_blocker = blocked
    return asked


# Values that can't be used ------------------------------------------------------------------


def _no_rules(page: Any) -> None:
    for key in page.rules.shown:
        page.rules.remove_rule(key)


def _only_an_order(page: Any) -> None:
    _no_rules(page)
    page.order.order.setCurrentIndex(page.order.order.findData("key_and_energy"))


def _bpm(page: Any) -> None:
    page.rules.bpm[0].setValue(150)


def _file(page: Any, path: str) -> None:
    page.destination.buttons["file"].setEnabled(True)
    page.destination.buttons["file"].setChecked(True)
    page.destination.path.setText(path)


@pytest.mark.parametrize(
    ("break_it", "says"),
    [
        (_no_rules, "Add a rule to see which tracks match."),
        (_only_an_order, "Add a rule to see which tracks match."),
        (_bpm, "Enter a BPM minimum at or below the maximum."),
        (
            lambda page: _file(page, "C:/Lists/../Late night.m3u"),
            "Choose an absolute path ending in .m3u.",
        ),
    ],
)
def test_a_value_that_cannot_be_used_is_said_in_the_pages_words(
    qtbot: Any, break_it: Callable[[Any], None], says: str
) -> None:
    service = CheckedService()
    page, _ = _open_late(qtbot, service)
    before = len(service.named(".preview"))
    break_it(page)
    settle(qtbot, page)
    assert page.summary.headline_label.text() == "The preview is not complete"
    assert page.summary.note_label.text() == says
    assert len(service.named(".preview")) == before
    assert not page.apply_button.isEnabled()
    page._save()
    settle(qtbot, page)
    assert service.writes == []
    assert "validation" not in _said(page) and "pydantic" not in _said(page)


def test_a_name_with_a_character_that_cannot_be_shown_is_refused_in_words(qtbot: Any) -> None:
    service = CheckedService()
    page, _ = _open_late(qtbot, service)
    page.destination.name.setText("Late\u200bnight")
    settle(qtbot, page)
    assert page.bar.why_label.text().startswith("The name has a character")
    assert not page.apply_button.isEnabled() and not page.save_button.isEnabled()
    page.rules.bpm[0].setValue(70)
    settle(qtbot, page)
    assert page.summary.headline_label.text().startswith("8 tracks match")


# After the recipe was saved -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("answer", "says"),
    [
        (ValueError("Plex stopped answering."), "Plex stopped answering.\nThe recipe is saved."),
        (
            {"status": "cancelled"},
            "The playlist request was cancelled.\nThe recipe is saved.",
        ),
        (
            {"unconfirmed": "The server did not answer."},
            "The server did not answer.\nThe recipe is saved.",
        ),
    ],
)
def test_a_change_that_ends_early_says_that_the_recipe_is_saved(
    qtbot: Any, answer: Any, says: str
) -> None:
    service = PlaylistService()

    def execute(_arguments: dict[str, Any]) -> dict[str, Any]:
        if isinstance(answer, Exception):
            raise answer
        return dict(answer)

    service._execute = execute  # type: ignore[method-assign]
    page, asked = _open_late(qtbot, service)
    page.rules.bpm[0].setValue(70)
    settle(qtbot, page)
    page.apply_button.click()
    settle(qtbot, page)
    assert _said(page) == says
    # Said in view before: the recipe as it was has no way back.
    assert "Undo puts back the playlist, not the recipe" in asked[0].summary
    # Without edits nothing was saved, so nothing is said about it.
    page.apply_button.click()
    settle(qtbot, page)
    assert "not the recipe" not in asked[1].summary
    assert "The recipe is saved" not in _said(page)


def test_a_recipe_that_is_deleted_says_in_view_that_there_is_no_undo(qtbot: Any) -> None:
    page, asked = _open_late(qtbot, PlaylistService(), answer=False)
    page.delete_button.click()
    settle(qtbot, page)
    assert asked[0].no_undo and "no Undo" in asked[0].reversibility


# Undo and Keep --------------------------------------------------------------------------------


def test_the_undo_of_the_bar_repeats_itself_after_the_switch_to_writing(qtbot: Any) -> None:
    """Writing was lost during the question; the retry undid the change selected in History."""

    service = PlaylistService()
    pages: list[Any] = []
    retries: list[Any] = []

    def answer(spec: WriteConfirmationSpec) -> bool:
        if "Undo" in spec.confirm_label and not retries:
            retries.append(_write_off(pages[0]))
        return True

    page, _ = _open_late(qtbot, service, answer=answer)
    pages.append(page)
    page.apply_button.click()
    settle(qtbot, page)
    page.view.buttons["history"].click()
    page.history.select(change(3)["id"])
    page.bar.undo_button.click()
    settle(qtbot, page)
    assert service.named(".undo") == []
    (retry,) = retries[0]
    assert retry.targets() == change(9)["id"]
    page.write_blocker = lambda _action, _retry: None
    retry()
    settle(qtbot, page)
    assert service.named(".undo") == [{"change_id": change(9)["id"]}]


def test_a_change_this_page_left_unfinished_is_announced_below_the_reason(qtbot: Any) -> None:
    service = PlaylistService()
    page, _ = _open_late(qtbot, service)

    def stops(_arguments: dict[str, Any]) -> dict[str, Any]:
        service.changes.insert(0, change(9, state="EDIT_STEP"))
        raise ValueError("Plex stopped answering.")

    service._execute = stops  # type: ignore[method-assign]
    page.apply_button.click()
    settle(qtbot, page)
    reason, announced = _said(page).split("\n")
    assert reason == "Plex stopped answering."
    assert announced.startswith("A change of “Late night” did not finish.")
    assert [button.text() for button in page.outcome.buttons] == [
        "Undo this change…",
        "Keep it as it is…",
    ]
    page.outcome.buttons[0].click()
    settle(qtbot, page)
    assert service.named(".undo") == [{"change_id": change(9)["id"]}]


def test_an_unfinished_change_and_too_many_tracks_are_both_said(qtbot: Any) -> None:
    service = PlaylistService(changes=[change(5, state="EDIT_STEP")])
    page, _ = playlist_page(qtbot, service)
    page.reload_scope((), from_selection=False)
    page.show_notice("A playlist of selected tracks takes 500 tracks at most.")
    settle(qtbot, page)
    first, second = _said(page).split("\n")
    assert "500 tracks" in first and "did not finish" in second
    # A later re-read leaves the result of an Apply alone.
    service.changes = []
    page.recipe.setCurrentIndex(page.recipe.findData(LATE))
    settle(qtbot, page)
    page.apply_button.click()
    settle(qtbot, page)
    assert _said(page).startswith("Plex verified “Late night”")


def test_a_step_that_ends_while_another_page_is_open_asks_nothing(qtbot: Any) -> None:
    entered, release = Event(), Event()
    service = PlaylistService(changes=[change(3, state="EDIT_STEP")])
    page, asked = _open_late(qtbot, service)

    def hold(_operation: str, arguments: dict[str, Any]) -> None:
        if arguments.get("mode") == "preview_keep":
            entered.set()
            release.wait(10)

    service.on_call = hold
    page.view.buttons["history"].click()
    page.history.select(change(3)["id"])
    page.history.keep_button.click()
    qtbot.waitUntil(entered.is_set, timeout=5_000)
    page.hide()
    release.set()
    settle(qtbot, page)
    assert asked == [] and len(service.named(".undo")) == 1
    page.show()
    assert _said(page).startswith("You left this page before the question")


# Another recipe -------------------------------------------------------------------------------


@pytest.mark.parametrize("answer", ["save", "drop", "stay"])
def test_another_recipe_asks_about_edits_that_are_not_saved(qtbot: Any, answer: str) -> None:
    service = PlaylistService()
    questions: list[tuple[str, str]] = []

    def leave(name: str, why: str) -> str:
        questions.append((name, why))
        return answer

    page, _ = _open_late(qtbot, service, leave=leave)
    page.recipe.setCurrentIndex(page.recipe.findData(MORNING))
    settle(qtbot, page)
    page.recipe.setCurrentIndex(page.recipe.findData(LATE))
    settle(qtbot, page)
    assert questions == []  # nothing was edited
    page.rules.bpm[0].setValue(72)
    settle(qtbot, page)
    page.recipe.setCurrentIndex(page.recipe.findData(MORNING))
    settle(qtbot, page)
    assert questions == [("Late night", "")]
    saved = service.named(".save")
    if answer == "stay":
        assert page.recipe.currentData() == LATE and page.rules.bpm[0].value() == 72
        assert page.badge.text() == "Unsaved edits" and saved == []
        assert page.apply_button.isEnabled()
        return
    assert page.recipe.currentData() == MORNING
    assert page.destination.name.text() == "Morning walk" and page.badge.isHidden()
    assert [row["recipe"]["rule"]["bpm_min"] for row in saved] == ([72] if answer == "save" else [])


def test_a_recipe_that_cannot_be_saved_stays_with_its_edits(qtbot: Any) -> None:
    questions: list[str] = []

    def leave(_name: str, why: str) -> str:
        questions.append(why)
        return "save"

    service = PlaylistService(errors={"save": "The recipe is in use."})
    page, _ = _open_late(qtbot, service, leave=leave)
    page.rules.bpm[0].setValue(72)
    settle(qtbot, page)
    page.new_button.click()
    settle(qtbot, page)
    assert page.recipe.currentData() == LATE and page.rules.bpm[0].value() == 72
    assert _said(page) == "The recipe is in use."
    service.errors.clear()
    page.destination.name.clear()
    settle(qtbot, page)
    page.new_button.click()
    assert questions == ["", page.destination.missing()] and questions[1]


def test_the_page_keeps_unsaved_edits_when_it_opens_again_as_it_was(qtbot: Any) -> None:
    questions: list[str] = []

    def leave(name: str, _why: str) -> str:
        questions.append(name)
        return "stay"

    page, _ = _open_late(qtbot, PlaylistService(), leave=leave)
    page.rules.bpm[0].setValue(72)
    settle(qtbot, page)
    page.reload_scope((), from_selection=False)
    settle(qtbot, page)
    assert questions == [] and page.rules.bpm[0].value() == 72
    # With other tracks the page would start again, so it asks.
    from pathlib import Path

    page.reload_scope((Path("Library/01 Lantern Song.mp3"),), from_selection=True)
    settle(qtbot, page)
    assert questions == ["Late night"] and page.rules.bpm[0].value() == 72


def test_the_question_offers_saving_only_when_it_is_possible(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QMessageBox, QWidget

    parent = QWidget()
    qtbot.addWidget(parent)
    seen: list[tuple[str, str, list[str]]] = []

    def answered(position: int) -> Callable[[QMessageBox], int]:
        def exec_(box: QMessageBox) -> int:
            buttons = sorted(
                box.buttons(), key=lambda button: box.buttonRole(button).value, reverse=False
            )
            seen.append((box.text(), box.informativeText(), [b.text() for b in buttons]))
            names = {button.text(): button for button in buttons}
            names[("Save recipe", "Drop the edits", "Keep editing")[position]].click()
            return 0

        return exec_

    for position, result in enumerate(("save", "drop", "stay")):
        monkeypatch.setattr(QMessageBox, "exec", answered(position))
        assert ask_to_leave(parent, "Late night", "") == result
    monkeypatch.setattr(QMessageBox, "exec", answered(2))
    assert ask_to_leave(parent, "", "Enter a name first.") == "stay"
    assert seen[0][0] == "“Late night” has edits that are not saved."
    assert set(seen[0][2]) == {"Save recipe", "Drop the edits", "Keep editing"}
    text, why, buttons = seen[3]
    assert (text, why) == ("The new recipe is not saved.", "Enter a name first.")
    assert set(buttons) == {"Drop the edits", "Keep editing"}


# The history ----------------------------------------------------------------------------------


def test_the_history_reads_a_recipes_own_changes_when_newer_ones_pushed_them_out(
    qtbot: Any,
) -> None:
    others = [change(number % 28 + 1, recipe=None) for number in range(50)]
    for number, item in enumerate(others):
        item["id"] = f"{1000 + number:032x}"
    old = change(1, title="Late night")
    old["updated_at"] = "2025-06-01T10:00:00+00:00"
    service = PlaylistService(changes=others, older=[old])
    page, _ = _open_late(qtbot, service)
    qtbot.waitUntil(lambda: len(page.history.changes) == 51, timeout=5_000)
    assert {"recipe_id": LATE} in service.named(".list")
    page.view.buttons["history"].click()
    page.history.chips.buttons["recipe"].click()
    assert page.history.table.rowCount() == 1
    page.history.select(old["id"])
    page.history.undo_button.click()
    settle(qtbot, page)
    assert service.named(".undo") == [{"change_id": old["id"]}]


def test_two_playlists_with_one_name_are_told_apart_in_the_question(qtbot: Any) -> None:
    targets = [
        {"rating_key": "410", "title": "Late night"},
        {"rating_key": "411", "title": "late Night"},
    ]
    mine = change(3, playlist_key="410")
    service = PlaylistService(targets=targets, changes=[mine])
    page, asked = _open_late(qtbot, service, answer=False)
    page.apply_button.click()
    assert asked[0].title == "Update “Late night · #410” in Plex"
    page.view.buttons["history"].click()
    page.history.select(mine["id"])
    assert page.history.table.item(0, 1).text() == "Late night · #410"
    page.history.undo_button.click()
    assert "Late night · #410" in asked[1].summary and "48 songs" in asked[1].summary
    page.view.buttons["builder"].click()
    page.destination.playlist.setCurrentIndex(page.destination.playlist.findData("411"))
    settle(qtbot, page)
    page.apply_button.click()
    assert asked[2].title == "Update “late Night · #411” in Plex"


def test_a_new_random_order_of_a_playlist_is_said_before_it_is_written(qtbot: Any) -> None:
    service = PlaylistService()
    service.report = {"new_random_order": True}
    page, _ = _open_late(qtbot, service)
    said = "The songs already there take a new random order."
    assert said in page.summary.note_label.text()
    service.report = {"new_random_order": False}
    page.rules.bpm[0].setValue(70)
    settle(qtbot, page)
    assert said not in page.summary.note_label.text()
