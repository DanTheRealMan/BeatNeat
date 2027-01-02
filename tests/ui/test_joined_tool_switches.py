"""Switching a tab leaves the other page exactly where the person left it."""

from pathlib import Path
from unittest.mock import Mock

import pytest
from tests.ui.test_v099_every_tool_after_every_other import window as window

from beatneat.application.duplicate_service import LookAlikeCoverage
from beatneat.application.research_outcomes import ResearchScope
from beatneat.ui.navigation_map import Workspace


@pytest.fixture
def shown(window, qtbot):
    window.show()
    qtbot.waitExposed(window)
    return window


def _scroll(page, position, qtbot):
    page.page_scroll.widget().setMinimumHeight(2400)
    bar = page.page_scroll.verticalScrollBar()
    qtbot.waitUntil(lambda: bar.maximum() > position)
    bar.setValue(position)
    return bar


def test_research_switch_does_not_repeat_either_count(shown, monkeypatch, qtbot):
    wiring = shown.tools_wiring
    wiring.show_research_page()
    lookup = shown.research_workspace
    lookup.deep_box.setChecked(True)
    here = _scroll(lookup, 118, qtbot)
    lookup.parts.setCurrentIndex(1)
    again = shown.tools_workspace.pages.currentWidget()
    qtbot.waitUntil(lambda: not again._counts.busy)
    age = again.age.currentData()
    there = _scroll(again, 205, qtbot)
    read = Mock()
    monkeypatch.setattr(shown.identification_controller, "research_page_shown", read)
    monkeypatch.setattr(again, "refresh_counts", read)
    again.parts.setCurrentIndex(0)
    assert lookup.isVisible() and lookup.deep_afterwards
    assert here.value() == 118
    lookup.parts.setCurrentIndex(1)
    assert again.isVisible() and again.age.currentData() == age
    assert there.value() == 205
    read.assert_not_called()
    shown.inventory_model.reload()
    again.parts.setCurrentIndex(0)
    assert read.called


def test_duplicate_tabs_keep_the_search_and_the_named_songs(shown, monkeypatch, qtbot):
    shown.tools_wiring.open_duplicate_copies_tool()
    copies = shown.duplicates_workspace
    copies.patterns.search.setText("piano")
    named = (Path("first.flac"), Path("second.flac"))
    controller = shown.look_alikes_controller
    controller.open_tool(named=named)
    alike = controller.page
    here = _scroll(alike, 164, qtbot)
    read = Mock()
    monkeypatch.setattr(controller, "_read_coverage", read)
    monkeypatch.setattr(shown.duplicates_controller, "read_removals", read)
    monkeypatch.setattr(shown.tools_workspace, "refresh_states", read)
    alike.parts.setCurrentIndex(0)
    assert shown.navigation.currentRow() == Workspace.DUPLICATES
    assert copies.patterns.search.text() == "piano"
    copies.parts.setCurrentIndex(1)
    assert alike.isVisible() and here.value() == 164
    assert alike.scope_value == "selected" and controller._named == named
    read.assert_not_called()
    alike.cards.set_value("folder")
    alike.folder_field.setText("piano")
    alike.parts.setCurrentIndex(0)
    copies.parts.setCurrentIndex(1)
    assert alike.scope_value == "folder" and alike.folder == "piano"


def test_convert_counts_only_after_the_final_scope_is_visible(shown, monkeypatch, qtbot):
    from beatneat.ui.sound_steps import SoundSteps

    calls = []
    monkeypatch.setattr(
        SoundSteps, "_count_now", lambda page: calls.append((page.isVisible(), page.tracks.value))
    )
    shown.tools_wiring.open_tool("lossless")
    assert not calls
    qtbot.waitUntil(lambda: bool(calls))
    assert calls == [(True, "library")]


def test_every_sound_door_keeps_its_album_and_scroll(shown, monkeypatch, qtbot):
    doors = ("lossless", "audio_leveling", "audio_trim")
    wiring = shown.tools_wiring
    wiring.open_tool(doors[0])
    shop = shown.tools_workspace._sound_workshop
    read = Mock()
    monkeypatch.setattr(shop, "_read_recipes", read)
    bars = {}
    for index, key in enumerate(doors):
        if index:
            wiring.open_tool(key)
        page = shop.page
        page.tracks.choose("album")
        page.tracks.album.setText(f"Album {index}")
        bars[key] = _scroll(page, 100 + index, qtbot)
        monkeypatch.setattr(page, "open_selection", read)
    for index, key in enumerate(doors):
        wiring.open_tool(key)
        page = shop.page
        assert page.tracks.value == "album"
        assert page.tracks.album.text() == f"Album {index}"
        assert bars[key].value() == 100 + index
    read.assert_not_called()


def test_late_coverage_does_not_replace_a_choice_or_reach_a_closed_page(shown, monkeypatch):
    controller = shown.look_alikes_controller
    monkeypatch.setattr(controller, "_read", lambda *_: None)
    controller.open_tool()
    page = controller.page
    assert "Counting" in page.coverage.text()
    page.cards.set_value("folder")
    page.folder_field.setText("piano")
    answer = (("all", ""), LookAlikeCoverage(12, {"waiting": 8}))
    controller._on_coverage("coverage", answer)
    assert page.scope_value == "folder" and page.folder == "piano"
    assert not page.coverage.text() and page._covers is None
    page.cards.set_value("all")
    controller.shutdown()
    controller._on_coverage("coverage", answer)
    assert page._covers is None


def test_pending_fingerprint_count_does_not_offer_an_old_action(shown, monkeypatch):
    shown.tools_wiring.open_duplicate_copies_tool()
    copies = shown.duplicates_workspace
    controller = shown.look_alikes_controller
    copies.set_missing_prints(3, None)
    monkeypatch.setattr(controller, "_read", lambda *_: None)
    controller._count_missing()
    assert copies.print_note.text() == "Counting…"
    assert copies.print_button.isHidden()
    controller.shutdown()
    controller._copies_counted("copies", LookAlikeCoverage(15, {"waiting": 11}))
    assert copies.print_button.isHidden()


def test_lookup_uses_the_workers_list_without_walking_it_again(shown):
    shown.tools_wiring.show_research_page()
    page = shown.research_workspace
    paths = (Path("first.flac"), Path("second.flac"))
    page.set_scope(page.kind, ResearchScope(without=paths))
    assert page._bare is paths
    page.print_tried.add(paths[0])
    page.set_scope(page.kind, ResearchScope(without=paths), limit=1)
    assert page._bare == paths[1:]


def test_count_cannot_put_back_the_old_match_age_while_saving(shown, monkeypatch, qtbot):
    shown.tools_wiring.open_musicbrainz_recheck()
    page = shown.tools_workspace.pages.currentWidget()
    qtbot.waitUntil(lambda: not page._counts.busy)
    old = page.age.itemData(0)
    new = page.age.itemData(1)
    previous = {"match_age": old, "library": {"matched_count": 4, "due_count": 1}}
    page._on_counts("counts", previous)
    saved = []
    monkeypatch.setattr(page, "_save_age", lambda _age, answer: saved.append(answer))
    page.choose_age(new)
    page._on_counts("counts", previous)
    assert page.age.currentData() == new
    assert not page.summary.check_button.isEnabled()
    saved[0]("Could not save")
    assert page.age.currentData() == old
    page.shutdown()
    page._on_counts("counts", {**previous, "match_age": new})
    assert page.age.currentData() == old
