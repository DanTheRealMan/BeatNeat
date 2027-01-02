"""0.9.11: a person's own copies as Duplicates and Fingerprint look-alikes show them."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from tests.unit.automation.test_v0911_own_copies import Library, Shelf, library

from beatneat.application.duplicate_service import DuplicateAnalysisService
from beatneat.application.look_alikes import LookAlike, LookAlikeCheck
from beatneat.ui.duplicate_ranking_text import origin_text, sound_text
from beatneat.ui.duplicate_refusals import display_reasons
from beatneat.ui.duplicates_controller import DuplicatesController, _own_options
from beatneat.ui.duplicates_presenter import CopyView, GroupView, group_view
from beatneat.ui.look_alikes_cards import suggestion_words
from beatneat.ui.look_alikes_model import sure_words
from beatneat.ui.look_alikes_page import LookAlikesPage

__all__ = ["library"]

LISTEN = (
    "Check by ear before removing copies. A lossless file can come from a lossy one. The "
    "format alone does not prove it sounds better."
)
LEFT_ALONE = (
    "Copies you made in the Sound workshop are left alone, as your setting says. Tick one to "
    "remove it."
)


def shown(group: dict[str, Any], **options: Any) -> tuple[GroupView, dict[Path, CopyView]]:
    view = group_view(group, format_duration=str, refusal_messages=display_reasons, **options)
    return view, {Path(copy.path): copy for copy in view.copies}


def test_duplicates_shows_your_copies_with_a_box_you_can_tick(library: Library) -> None:
    shelf = Shelf(library, second=False)
    shelf.settings("leave_alone")
    group = shelf.group()
    view, copies = shown(group)
    assert (view.removable, view.note) == (False, f"{LEFT_ALONE} {LISTEN}")
    for path in shelf.own:
        assert copies[path].tag == "Your copy of Love Shack.flac"
        assert copies[path].keep and copies[path].removable
    assert "sound changed in the Sound workshop (Tone)" in copies[shelf.toned].quality
    assert not copies[shelf.song].removable

    car = str(shelf.car)
    view, copies = shown(group, ticked=frozenset({car}))
    assert not copies[shelf.car].keep and copies[shelf.toned].keep and view.note == LISTEN

    # What the ticked box asks for.
    class Selection(SimpleNamespace):
        _related = DuplicatesController._related
        _shown_item = DuplicatesController._shown_item
        _candidates = staticmethod(DuplicatesController._candidates)

    controller = Selection(
        item=lambda _: group,
        _unchecked={},
        _own={"g": {car}},
        _choices={},
        _recovery_revision=0,
        _remember={},
        _revisions={},
        _items=[group],
    )
    plan = DuplicatesController._plan_for(controller, "g")
    assert plan is not None and plan.remove_own == (car,)
    assert _own_options([plan]) == {"remove_own_copies": [shelf.car]}
    preview = shelf.service.preview_duplicate_copies_removal(
        paths=[Path(path) for path in plan.paths], group_ids=plan.group_ids, **_own_options([plan])
    )
    view, copies = shown(group, ticked=frozenset({car}), preview_group=preview["groups"][0])
    assert view.removable and not copies[shelf.car].keep
    assert copies[shelf.toned].tag == "Your copy of Love Shack.flac"


def look_alike(shelf: Shelf) -> tuple[LookAlike, LookAlikeCheck]:
    settings = shelf.service._settings()
    analysis = DuplicateAnalysisService.for_settings(shelf.service.session_factory, settings)
    done = LookAlikeCheck(analysis, settings).read(lambda *_: None, lambda: False)
    (found,) = done.found
    return found, done


def test_look_alikes_never_marks_your_copies_by_itself(library: Library, qtbot: Any) -> None:
    shelf = Shelf(library)
    shelf.settings("leave_alone")
    found, check = look_alike(shelf)
    assert found.sure and found.suggested in shelf.real
    assert set(found.own) == set(shelf.own)
    assert found.goes_for_suggested == set(shelf.real) - {found.suggested}

    page = LookAlikesPage(
        shelf.service.session_factory,
        writing=lambda: False,
        running=lambda: False,
        duration=lambda seconds: f"{seconds:.0f} s",
    )
    qtbot.addWidget(page)
    page.cards.cards["all"].button.click()
    page.check_started()
    page.show_checked((found,), check.covered(datetime.now(UTC)))
    page.keep_suggested_in_sure_groups()
    (row,) = page.model.marks()
    assert row.marked == found.goes_for_suggested
    # A person can mark one of them, and "keep only this copy" means every other one.
    page.show_chip("decided")
    page.open_group(page.model.listed()[0])
    assert page.choose(shelf.car, False)
    assert shelf.car in page.model.marks()[0].marked

    preview = shelf.service.invoke("duplicates.auto_deduplicate.preview", {"limit": 10})
    (group,) = preview["plan"]["groups"]
    assert {Path(path) for path in group["remove_paths"]} == found.goes_for_suggested
    refused = {Path(entry["path"]): entry["message"] for entry in group["refused"]}
    assert refused == dict.fromkeys(shelf.own, LEFT_ALONE)


def test_look_alikes_suggests_nothing_for_a_song_and_your_copies(library: Library) -> None:
    shelf = Shelf(library, second=False)
    shelf.settings("leave_alone")
    found, _check = look_alike(shelf)
    assert (found.suggested, found.held, found.goes_for_suggested) == (None, "own_copies", set())
    assert found.order[0] == shelf.song
    assert suggestion_words(found) == f"No suggestion. {LEFT_ALONE}"
    assert "Sound workshop" in sure_words(found)

    shelf.settings("like_any_other")
    found, _check = look_alike(shelf)
    assert found.own == {} and found.held != "own_copies"


@pytest.mark.parametrize(
    ("sound", "words"),
    [
        ({"changed": False, "mark": "changes"}, ""),
        ({"changed": True, "mark": "changes"}, "sound changed in the Sound workshop"),
        (
            {"changed": True, "mark": "adds", "steps": ["Enhance", "Tone"]},
            "enhanced in the Sound workshop (Enhance, Tone)",
        ),
    ],
)
def test_the_words_for_a_changed_sound(sound: dict[str, Any], words: str) -> None:
    assert sound_text(sound) == words
    assert origin_text(f"FLAC, {words}") == f"FLAC, {words}"
