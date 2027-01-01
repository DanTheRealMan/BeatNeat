"""0.9.9: Plex playlists is a recipe builder on the shared tool page.

The preview follows the edits and stores nothing; one confirmation shows exactly the change the
page showed; Undo acts on one named change.
"""

from __future__ import annotations

import sys
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel
from tests.ui.plex_playlist_page import (
    AFTER,
    BEFORE,
    LATE,
    MORNING,
    PlaylistService,
    change,
    playlist_page,
    settle,
    song,
)

from beatneat.audio.mood_profile import CALIBRATION
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui import mood_settings
from beatneat.ui import review_messages as words
from beatneat.ui.action_availability import ReadOnlyReason
from beatneat.ui.playlist_comparison import (
    AFTER as AFTER_COLUMN,
)
from beatneat.ui.playlist_comparison import (
    ARTIST,
    BPM,
    CHANGE,
    ENERGY,
    KEY,
    NOW,
    TRACK,
    compare_orders,
)
from beatneat.ui.theme import stylesheet_for_theme
from beatneat.ui.tool_steps import PAGE_CHECK, PAGE_DONE, PAGE_REVIEW, PAGE_SCOPE

if TYPE_CHECKING:
    from pytest import MonkeyPatch
    from pytestqt.qtbot import QtBot


def _open_late(qtbot: QtBot, service: PlaylistService, **options: Any) -> Any:
    page, asked = playlist_page(qtbot, service, **options)
    page.recipe.setCurrentIndex(page.recipe.findData(LATE))
    settle(qtbot, page)
    return page, asked


def _rows(page: Any) -> list[tuple[str, ...]]:
    model = page.comparison.table.model()
    return [
        tuple(str(model.index(row, column).data()) for column in (NOW, AFTER_COLUMN, TRACK, CHANGE))
        for row in range(model.rowCount())
    ]


def _write_off(page: Any, asked: list[tuple[str, Any]]) -> None:
    def blocked(action: str, retry: Any) -> str:
        reason = ReadOnlyReason("Another window writes to the library.", action)
        reason.ask = lambda: asked.append((action, retry))
        return reason

    page.write_blocker = blocked


# -- the mood settings of playlists ------------------------------------------------------------


def test_mood_range_policy_settings_row_loads_and_collects_value(
    qtbot: QtBot, monkeypatch: MonkeyPatch
) -> None:
    monkeypatch.setattr(mood_settings, "mood_addon_available", lambda: False)
    group = mood_settings.MoodSettingsGroup(UserSettings())
    key = "mood_playlist_include_low_confidence"
    checkbox = group.playlist_low_confidence
    qtbot.addWidget(checkbox)
    assert group.field_widgets()[key] is checkbox
    assert checkbox.accessibleName() == "Use low-confidence Mood scores in playlists"
    assert group.values()[key]
    group.set_values(UserSettings(mood_playlist_include_low_confidence=False))
    assert not checkbox.isChecked()
    assert not group.values()[key]


# -- comparing two orders ----------------------------------------------------------------------


def test_only_the_songs_that_changed_places_are_called_moved() -> None:
    before = [song(number) for number in range(6)]
    # 5 goes to the front; the others only shift by one.
    rows, counts = compare_orders(before, [before[5], *before[:5]])
    assert counts == {"added": 0, "removed": 0, "moved": 6, "kept": 0}
    assert (rows[0].kind, rows[0].now, rows[0].after) == ("moved", 6, 1)
    assert [row.kind for row in rows[1:]] == ["moved"] * 5


def test_songs_that_leave_stand_where_they_were() -> None:
    rows, counts = compare_orders(BEFORE, AFTER)
    assert counts == {"added": 2, "removed": 2, "moved": 2, "kept": 4}
    assert [(row.kind, row.now, row.after) for row in rows] == [
        ("kept", 1, 1),
        ("moved", 8, 2),
        ("removed", 2, None),
        ("kept", 3, 3),
        ("kept", 4, 4),
        ("added", None, 5),
        ("moved", 5, 6),
        ("removed", 6, None),
        ("kept", 7, 7),
        ("added", None, 8),
    ]
    everything = compare_orders(BEFORE, [])[0]
    assert [row.kind for row in everything] == ["removed"] * len(BEFORE)
    assert compare_orders([], [])[0] == []


def test_a_playlist_file_is_compared_by_path_as_the_system_tells_files_apart(
    tmp_path: Path,
) -> None:
    before = [{"path": str(tmp_path / "Blue Oak.mp3"), "title": "Blue Oak"}]
    after = [{"path": str(tmp_path / "Blue Oak.mp3").upper(), "title": "Blue Oak"}]
    # Another case is the same file on Windows, and another one on Linux.
    assert compare_orders(before, after)[1]["kept"] == int(sys.platform == "win32")
    assert compare_orders(before, before)[1]["kept"] == 1


# -- opening -----------------------------------------------------------------------------------


def test_destination_help_is_visible_and_selection_can_be_replaced(qtbot: QtBot) -> None:
    service = PlaylistService(listing={"file_destination_available": False}, targets=[])
    page, _ = playlist_page(qtbot, service)
    assert page.use_current.isVisible()
    assert page.destination.file_help.isVisible()
    assert "Navidrome" in page.destination.file_help.text()
    assert page.destination.plex_setup.isVisible()
    page.destination.name.setText("Sunset")
    service.listing["file_destination_available"] = True
    page.hide()
    page.show()
    settle(qtbot, page)
    assert not page.destination.file_help.isVisible()
    assert page.destination.name.text() == "Sunset"


def test_the_page_opens_on_a_new_recipe_and_previews_nothing(qtbot: QtBot) -> None:
    service = PlaylistService()
    page, _ = playlist_page(qtbot, service)
    assert [name.rsplit(".", 1)[1] for name, _ in service.calls] == ["list"]
    assert page.badge.isVisible() and page.badge.text() == "New recipe, not saved"
    assert page.summary.headline_label.text() == (
        "Choose a saved playlist recipe or make a new one: rules that find the songs"
    )
    assert not page.apply_button.isEnabled() and not page.save_button.isEnabled()
    assert "Add a rule" in page.bar.why_label.text()
    assert not page.delete_button.isVisible()
    assert page.steps.current == PAGE_SCOPE


def test_an_unfinished_change_is_announced_on_opening_with_undo_and_keep(qtbot: QtBot) -> None:
    broken = change(5, state="EDIT_STEP", recipe=None)
    service = PlaylistService(changes=[change(7), broken])
    page, asked = playlist_page(qtbot, service)
    assert "Sunday kitchen" in page.outcome.message_label.text()
    assert "did not finish" in page.outcome.message_label.text()
    names = [button.text() for button in page.outcome.buttons]
    assert names == ["Undo this change…", "Keep it as it is…"]
    page.outcome.buttons[1].click()
    settle(qtbot, page)
    assert [spec.title for spec in asked] == ["Keep the list and close this change"]
    assert service.named(".undo") == [
        {"change_id": broken["id"], "mode": "preview_keep"},
        {"change_id": broken["id"], "mode": "keep", "confirmation_id": "keep-confirmation"},
    ]
    assert "stays in Plex" in page.outcome.message_label.text()


def test_undo_of_an_unfinished_change_acts_on_that_change_only(qtbot: QtBot) -> None:
    broken = change(5, state="FAILED", recipe=None)
    service = PlaylistService(changes=[change(7), broken, change(3)])
    page, _ = playlist_page(qtbot, service)
    page.outcome.buttons[0].click()
    settle(qtbot, page)
    assert service.named(".undo") == [{"change_id": broken["id"]}]


class _InterruptedCarry(PlaylistService):
    """Plex stopped in the middle of a playlist change; both choices are open."""

    def __init__(self) -> None:
        super().__init__()
        self.listing["recoveries"] = [
            {
                "carry_id": "a" * 32,
                "name": "Mix",
                "position": 2,
                "choices": ["restore", "leave"],
                "unconfirmed_add": True,
            }
        ]

    def _preview(self, arguments: Any) -> Any:
        waiting = self.listing["recoveries"][0].get("waiting")
        return {
            **arguments,
            "waiting": waiting,
            "entries": ["first.mp3", "second.mp3"] if waiting else [],
            "confirmation_id": "checked",
            "name": "Mix",
            "before": [1],
            "current": [1, 2],
        }

    def _execute(self, arguments: Any) -> Any:
        self.listing["recoveries"] = []
        return {"status": "settled"}


def test_interrupted_add_leads_to_the_choices_instead_of_offering_undo_again(qtbot):
    service = _InterruptedCarry()
    broken = change(5, state="EDIT_STEP", recipe=None)
    broken["unconfirmed_add"] = True
    service.listing["changes"] = [broken]
    row = service.listing["recoveries"][0]
    service.listing["recoveries"].append({**row, "carry_id": broken["id"], "name": "Second"})
    page, asked = playlist_page(qtbot, service)
    (button,) = page.outcome.buttons
    button.click()
    assert page.recovery_row.currentData()["carry_id"] == broken["id"]
    assert not asked and not service.named(".undo")
    assert not service.named("carry.execute")


def test_songs_that_never_came_back_can_be_given_up(qtbot: QtBot) -> None:
    """0.9.12: nothing stopped halfway, so there is no older list to bring back."""

    service = _InterruptedCarry()
    row = service.listing["recoveries"][0]
    row |= {"choices": ["leave"], "unconfirmed_add": False, "waiting": 2}
    page, asked = playlist_page(qtbot, service)
    assert "“Mix” has waited more than 7 days for 2 entries" in page.recovery_label.text()
    assert page.recovery.isVisibleTo(page) and not page.bring_back.isVisibleTo(page)
    page.leave.click()
    settle(qtbot, page)
    assert len(asked) == 1 and len(service.named("carry.execute")) == 1
    assert "2 entries" in asked[0].summary and "nightly" in asked[0].summary
    assert asked[0].no_undo and "cannot be undone" in asked[0].summary
    assert [change.track for change in asked[0].rows] == ["first.mp3", "second.mp3"]
    assert not page.recovery.isVisibleTo(page)


@pytest.mark.parametrize("choice", ["restore", "leave"])
def test_losing_writing_in_the_question_leaves_an_interrupted_carry_open(
    qtbot: QtBot, choice: str
) -> None:
    service = _InterruptedCarry()
    refused: list[tuple[str, Any]] = []
    pages: list[Any] = []

    def lose_it(_spec: object) -> bool:
        _write_off(pages[0], refused)
        return True

    page, _ = playlist_page(qtbot, service, answer=lose_it)
    pages.append(page)
    (page.bring_back if choice == "restore" else page.leave).click()
    settle(qtbot, page)
    assert service.named("carry.execute") == [] and len(refused) == 1
    assert page.recovery.isVisible(), "the choice stays open"


def test_interrupted_carry_has_both_choices_and_confirms_the_selected_one(qtbot: QtBot) -> None:
    for choice in ("restore", "leave"):
        service = _InterruptedCarry()
        page, asked = playlist_page(qtbot, service)
        label = page.recovery_label.text()
        assert "Mix" in label and "song 2" in label
        assert "which entry" in label and "replaces later edits" in label
        assert page.bring_back.isVisible() and page.leave.isVisible()
        (page.bring_back if choice == "restore" else page.leave).click()
        settle(qtbot, page)
        assert len(asked) == 1
        if choice == "restore":
            assert "Later edits will be lost" in asked[0].summary
        assert service.named("carry.execute") == [
            {"carry_ids": ["a" * 32], "settle": choice, "confirmation_id": "checked"}
        ]
        assert not page.recovery.isVisible()


def test_without_plex_the_page_explains_the_setup_and_can_open_it(qtbot: QtBot) -> None:
    refusal = "Enable Plex integration in Settings before synchronizing."
    service = PlaylistService(errors={"list": refusal})
    page, _ = playlist_page(qtbot, service)
    opened: list[str] = []
    page.settings_requested.connect(opened.append)
    assert page.setup_panel.isVisible()
    assert not page.builder.isVisible() and not page.bar.isVisible()
    assert page.outcome.isHidden()
    page.setup_button.click()
    page.setup_file_button.click()
    assert opened == ["plex_enabled", "media_server_navidrome"]
    page.hide()
    service.errors.clear()
    page.show()
    settle(qtbot, page)
    assert page.builder.isVisible() and not page.setup_panel.isVisible()


def test_catalog_progress_counts_songs_not_folders(qtbot: QtBot) -> None:
    page, _ = playlist_page(qtbot, PlaylistService(targets=[]))
    page._show_looking("look", 1000, 300000, "Finding the songs in Plex.")
    label = page.run_line.progress_label.text()
    assert "1,000 of 300,000" in label and "folder" not in label.lower()
    assert page.run_line.progress_bar.maximum() == 300000
    assert page.run_line.progress_bar.value() == 1000


def test_file_destination_keeps_a_way_to_reconnect_plex(qtbot: QtBot) -> None:
    page, _ = playlist_page(qtbot, PlaylistService(targets=[]))
    page._fill_lists(
        {
            "recipes": [],
            "targets": [],
            "changes": [],
            "file_destination_available": True,
            "plex_targets_unavailable": True,
        }
    )
    page._refresh_page()
    assert page.builder.isVisible() and not page.destination.existing_note.isVisible()
    assert any("Test" in button.text() for button in page.outcome.buttons)


def test_loading_never_claims_plex_has_no_playlists(qtbot: QtBot) -> None:
    page, _ = playlist_page(qtbot, PlaylistService(targets=[]))
    page._loaded = False
    page._refresh_page()
    assert not page.destination.existing_note.isVisible()


def test_missing_library_never_claims_to_be_reading(qtbot: QtBot) -> None:
    page, _ = playlist_page(
        qtbot, PlaylistService(errors={"list": "Discover and select a Plex music library first."})
    )
    assert page.setup_panel.isVisible() and "Test" in page.setup_button.text()
    assert page.retry.isEnabled() and not page.summary.isVisible()


def test_real_choices_count_children_explain_unavailable_options_and_smart_lists(
    qtbot: QtBot,
) -> None:
    service = PlaylistService(
        listing={"rule_counts": {"genre_branch": {"rock": 6}, "decade": {"2000": 5}}}
    )
    service.targets.append({"rating_key": "99", "title": "Daily", "smart": True})
    page, _ = playlist_page(qtbot, service)
    assert page.library_button.isHidden()
    # The largest size stands there before anything is chosen.
    assert page.source_note.text() == words.PLEX_PLAYLISTS_RECIPE_LIMIT()
    assert page.file_settings.isVisible()
    page.rules.add_rule("genre_branch")
    genres = page.rules.pickers["genre_branch"]
    assert genres.isEditable() and genres.count() == 2 and "6" in genres.itemText(1)
    assert "genre" in page.bar.why_label.text().lower()
    playlist = page.destination.playlist
    index = playlist.findData("99")
    assert "Smart" in playlist.itemText(index) and not playlist.model().item(index).isEnabled()
    page.destination.buttons["existing"].click()
    playlist.setCurrentIndex(0)
    assert page.destination.name.text() == service.targets[0]["title"]


def test_recipe_name_follows_destination_until_typed(qtbot: QtBot) -> None:
    service = PlaylistService()
    page, _ = playlist_page(qtbot, service)
    destination = page.destination
    destination.buttons["existing"].click()
    destination.playlist.setCurrentIndex(0)
    destination.playlist.setCurrentIndex(1)
    assert destination.name.text() == service.targets[1]["title"]
    destination.name.selectAll()
    QTest.keyClicks(destination.name, "Dawn")
    destination.playlist.setCurrentIndex(0)
    assert destination.name.text() == "Dawn"


def test_long_preview_and_unmatched_songs_are_explained_before_writing(qtbot: QtBot) -> None:
    service = PlaylistService(
        after=[song(n) for n in range(501)],
        report={"skipped": [{"title": "Clear lake", "reason": "ambiguous", "path": "lake.mp3"}]},
    )
    page, asked = _open_late(qtbot, service)
    assert "slow" in page.summary.note_label.text()
    assert "Clear lake" in page.comparison.skipped.toPlainText()
    page.apply_button.click()
    settle(qtbot, page)
    assert "Clear lake" in asked[0].plain_text()
    assert asked[0].show_details and "left out" in asked[0].summary


def test_another_list_error_keeps_its_words_and_can_be_tried_again(qtbot: QtBot) -> None:
    service = PlaylistService(errors={"list": "Plex did not answer in time."})
    page, _ = playlist_page(qtbot, service)
    assert page.outcome.message_label.text() == "Plex did not answer in time."
    assert not page.setup_panel.isVisible()
    service.errors.clear()
    page.outcome.buttons[0].click()
    settle(qtbot, page)
    assert page.recipe.count() == 2 and page.outcome.isHidden()


def test_the_message_about_too_many_tracks_stays_past_the_first_read(qtbot: QtBot) -> None:
    service = PlaylistService()
    page, _ = playlist_page(qtbot, service)
    page.reload_scope((), from_selection=False)
    page.show_notice("A playlist of selected tracks takes 500 tracks at most.")
    settle(qtbot, page)
    assert "500 tracks" in page.outcome.message_label.text()
    assert page.source.value() == "rules"
    chosen = page.source.buttons["selected"]
    assert not chosen.isEnabled()
    assert chosen.toolTip() == "Select tracks in Library first."


# -- the preview that follows the edits ----------------------------------------------------------


def test_the_preview_follows_an_edit_and_stores_nothing(qtbot: QtBot) -> None:
    service = PlaylistService()
    page, _ = _open_late(qtbot, service)
    assert service.named(".preview")[-1]["recipe_id"] == LATE
    before = len(service.named(".preview"))
    low, _high = page.rules.bpm
    page.rules.open_row(page.rules.rows["bpm"])
    low.setValue(70)
    assert not page.apply_button.isEnabled()  # what is shown is not what would be written
    settle(qtbot, page)
    previews = service.named(".preview")
    assert len(previews) == before + 1
    assert previews[-1]["recipe"]["rule"]["bpm_min"] == 70
    assert set(previews[-1]) == {"recipe", "recipe_id"}
    assert service.writes == []
    assert page.badge.text() == "Unsaved edits" and page.badge.isVisible()
    assert page.apply_button.isEnabled()
    assert page.apply_button.text() == "Save and update playlist…"


def test_the_page_shows_counts_rows_and_why_a_song_leaves(qtbot: QtBot) -> None:
    page, _ = _open_late(qtbot, PlaylistService())
    assert page.summary.headline_label.text() == "8 tracks match · 6 changes"
    assert _rows(page)[:4] == [
        ("1", "1", "Lantern Song", "Same relative order"),
        ("8", "2", "River Dock", "Moved"),
        ("2", "—", "Slow Harbor", "Removed"),
        ("3", "3", "Tidewater", "Same relative order"),
    ]
    chips = page.comparison.chips
    chips.buttons["removed"].click()
    assert [row[2] for row in _rows(page)] == ["Slow Harbor", "Cinder"]
    page.comparison.table.selectRow(0)
    assert "Slow Harbor" in page.comparison.caption.text()
    assert "2" in page.comparison.caption.text()
    chips.buttons["moved"].click()
    page.comparison.table.selectRow(0)
    assert "River Dock" in page.comparison.caption.text()
    assert page.steps.current == PAGE_REVIEW
    assert "Late night" in page.bar.selection_label.text()
    assert "6 changes" in page.bar.selection_label.text()


def test_a_name_that_is_missing_or_taken_does_not_stop_the_preview(qtbot: QtBot) -> None:
    service = PlaylistService()
    page, asked = playlist_page(qtbot, service)
    page.rules.add_rule("decade")
    decade = page.rules.decade
    decade.setCurrentIndex(decade.findData(1990))
    settle(qtbot, page)
    sent = service.named(".preview")[-1]["recipe"]
    assert sent["name"].startswith("BeatNeat ") and sent["rule"]["decade"] == 1990
    assert len(_rows(page)) == len(AFTER)
    assert not page.apply_button.isEnabled()
    assert "name" in page.bar.why_label.text()
    page.destination.name.setText("sunday Kitchen")
    settle(qtbot, page)
    assert page.destination.name_note.isVisible()
    assert not page.apply_button.isEnabled()
    assert page.bar.why_label.text() == "Choose a name that is free."
    page.destination.name.setText("Nineties walk")
    settle(qtbot, page)
    # A name changes no song, so the preview stays and Plex is asked nothing.
    assert len(service.named(".preview")) == 1
    assert page.apply_button.text() == "Save and create playlist…"
    assert page.apply_button.isEnabled()
    assert page.comparison.table.isColumnHidden(NOW)
    assert not page.comparison.chips.isVisible()
    assert service.writes == []
    page.apply_button.click()
    settle(qtbot, page)
    assert asked[0].title == "Create “Nineties walk” in Plex"
    assert service.named(".save")[0]["recipe"]["name"] == "Nineties walk"
    assert len(service.named(".execute")) == 1


def test_a_range_that_is_the_wrong_way_round_is_explained_and_not_saved(qtbot: QtBot) -> None:
    service = PlaylistService()
    recipe = service.recipes[0]["rule"] = {
        "energy": "High",
        "valence_range": {"min": -0.1979539394378662, "max": 0.4},
    }
    page, _ = _open_late(qtbot, service)
    energy = page.rules.pickers["energy"]
    assert energy.currentData() == "High"
    assert f"{CALIBRATION.energy_sign_split:.2f}" in energy.currentText()
    low, high = page.rules.ranges["valence"]
    assert low.text() == str(CALIBRATION.valence_sign_split)
    low.setText("1")
    settle(qtbot, page)
    assert "minimum at or below the maximum" in page.summary.note_label.text()
    assert not page.apply_button.isEnabled() and page.steps.current == PAGE_CHECK
    low.setText(str(recipe["valence_range"]["min"]))
    high.setText("0.45")
    settle(qtbot, page)
    page.save_button.click()
    settle(qtbot, page)
    (saved,) = service.named(".save")
    assert saved["recipe"]["rule"]["valence_range"]["max"] == 0.45
    assert saved["recipe"]["rule"]["energy"] == "High"
    assert "valence" not in saved["recipe"]["rule"]
    assert page.badge.isHidden()
    assert page.apply_button.text() == "Update playlist…"


def test_repeated_destination_offers_only_the_reviewed_playlist(qtbot: QtBot) -> None:
    service = PlaylistService(
        report={
            "status": "blocked",
            "repeated_songs": 1,
            "extra_entries": 1,
        }
    )
    page, asked = _open_late(qtbot, service)
    assert not page.apply_button.isEnabled()
    assert page.summary.note_label.text() == (
        "This playlist holds 1 song twice. Take the repeat out first."
    )
    opened: list[str] = []
    page.repeats_requested.connect(opened.append)
    assert page.repeats_button.isVisible()
    page.repeats_button.click()
    assert opened == ["410"] and not asked and not service.writes
    service.report.clear()
    page.destination.playlist.setCurrentIndex(1)
    assert not page.repeats_button.isVisible()
    settle(qtbot, page)
    assert not page.repeats_button.isVisible()


def test_a_preview_error_is_shown_and_can_be_tried_again(qtbot: QtBot) -> None:
    service = PlaylistService(errors={"preview": "Plex did not answer in time."})
    page, _ = _open_late(qtbot, service)
    assert page.summary.note_label.text() == "Plex did not answer in time."
    assert page.steps.stopped and page.steps.current == PAGE_CHECK
    assert not page.apply_button.isEnabled()
    service.errors.clear()
    page.summary.check_button.click()
    settle(qtbot, page)
    assert page.apply_button.isEnabled()


def test_an_outdated_preview_never_replaces_the_newer_one(qtbot: QtBot) -> None:
    started, release = Event(), Event()
    service = PlaylistService()
    page, _ = _open_late(qtbot, service)

    def hold(operation: str, arguments: dict[str, Any]) -> None:
        if arguments.get("recipe", {}).get("rule", {}).get("bpm_min") == 71:
            started.set()
            release.wait(10)

    service.on_call = hold
    low, _high = page.rules.bpm
    low.setValue(71)
    qtbot.waitUntil(started.is_set)
    service.after = AFTER[:3]
    low.setValue(72)
    assert page.comparison.changes == 6 and not page.apply_button.isEnabled()
    release.set()
    settle(qtbot, page)
    assert service.named(".preview")[-1]["recipe"]["rule"]["bpm_min"] == 72
    assert page.summary.headline_label.text().startswith("3 tracks match")


def test_an_unchanged_playlist_has_nothing_to_apply(qtbot: QtBot) -> None:
    page, _ = _open_late(qtbot, PlaylistService(after=list(BEFORE)))
    assert not page.apply_button.isEnabled()
    assert page.bar.why_label.text() == page.summary.headline_label.text().split(" · ", 1)[1]


def test_an_order_by_key_and_energy_shows_its_measurements(qtbot: QtBot) -> None:
    after = [
        song(0, camelot_key="1A", musical_key="Abm", bpm=120.5, energy=-0.2),
        song(1, camelot_key="1B", bpm=122, energy=-0.12, measured=["bpm"]),
        song(2, camelot_key="12A", bpm=None, energy=None),
    ]
    summary = {
        "compatible_transitions": 1,
        "measured_transitions": 1,
        "max_bpm_change": 1.5,
        "max_energy_change": 0.08,
        "missing_tracks": 1,
    }
    service = PlaylistService(
        after=after,
        report={
            "order_summary": summary,
            "omitted_tracks": 2,
            "match_count": 5,
            "missing_order_tags": 1,
        },
    )
    page, _ = _open_late(qtbot, service)
    order = page.order.order
    order.setCurrentIndex(order.findData("key_and_energy"))
    assert order.currentText() == "Smooth transitions"
    assert (
        page.order.note.text() == "Match compatible keys and keep tempo and energy changes gradual."
    )
    settle(qtbot, page)
    sent = service.named(".preview")[-1]["recipe"]
    assert sent["rule"]["order"] == "key_and_energy" and "sort" not in sent
    model, table = page.comparison.table.model(), page.comparison.table
    assert not any(table.isColumnHidden(column) for column in (KEY, BPM, ENERGY))
    first = next(row for row in range(model.rowCount()) if _rows(page)[row][1] == "1")
    assert [model.index(first, column).data() for column in (KEY, BPM, ENERGY)] == [
        "1A",
        "120.5",
        "-0.2",
    ]
    assert "Abm" in model.index(first, KEY).data(Qt.ItemDataRole.ToolTipRole)
    text = page.comparison.order_label.text()
    assert "1 of 1 measured transition" in text and "1 track at the end" in text
    assert "2 tracks left out" in text
    assert page.warning.isVisible() and "1 track" in page.warning.text.text()


def test_the_drawn_order_is_new_each_time_randomize_is_chosen(qtbot: QtBot) -> None:
    seeds = iter((31, 85))
    service = PlaylistService()
    page, _ = _open_late(qtbot, service, shuffle_seed=lambda: next(seeds))
    topics: list[str] = []
    page.help_requested.connect(topics.append)
    page.order.info_button.click()
    assert not topics and page.order_help.isVisible()
    order = page.order.order
    choice = order.findData("random")
    order.setCurrentIndex(choice)
    order.activated.emit(choice)
    settle(qtbot, page)
    assert service.named(".preview")[-1]["recipe"]["sort"]["seed"] == 31
    order.activated.emit(choice)
    settle(qtbot, page)
    assert service.named(".preview")[-1]["recipe"]["sort"]["seed"] == 85
    order.setCurrentIndex(order.findData("field"))
    page.order.field.setCurrentIndex(page.order.field.findData("decade"))
    page.order.direction.setCurrentIndex(1)
    settle(qtbot, page)
    sort = service.named(".preview")[-1]["recipe"]["sort"]
    assert (sort["field"], sort["descending"], sort["seed"]) == ("decade", True, None)


# -- saving and changing ------------------------------------------------------------------------


def test_apply_confirms_the_shown_change_then_saves_and_writes_it(qtbot: QtBot) -> None:
    service = PlaylistService()
    page, asked = _open_late(qtbot, service)
    page.rules.bpm[0].setValue(70)
    settle(qtbot, page)
    page.apply_button.click()
    settle(qtbot, page)
    (spec,) = asked
    assert spec.title == "Update “Late night” in Plex"
    shown = {(row.field, row.before, row.after) for row in spec.rows}
    assert shown == {
        ("Added", None, "2"),
        ("Removed", None, "2"),
        ("Moved", None, "2"),
        ("Track count", "8", "8"),
    }
    assert service.writes == ["save", "preview", "execute"]
    assert service.named(".save")[0]["recipe"]["rule"]["bpm_min"] == 70
    assert service.named(".execute") == [
        {"recipe_id": LATE, "confirmation_id": "synthetic-confirmation"}
    ]
    assert "Late night" in page.outcome.message_label.text()
    assert "8" in page.outcome.message_label.text()
    assert page.bar.done.isVisible() and page.steps.current == PAGE_DONE
    assert page.badge.isHidden()


def test_declining_the_confirmation_saves_and_writes_nothing(qtbot: QtBot) -> None:
    service = PlaylistService()
    page, asked = _open_late(qtbot, service, answer=False)
    page.rules.bpm[0].setValue(70)
    settle(qtbot, page)
    page.apply_button.click()
    settle(qtbot, page)
    assert len(asked) == 1 and service.writes == []
    assert "Nothing was changed" in page.outcome.message_label.text()
    assert page.badge.text() == "Unsaved edits" and page.apply_button.isEnabled()


def test_a_playlist_that_changed_since_the_preview_is_not_written(qtbot: QtBot) -> None:
    service = PlaylistService()

    def someone_edits(_spec: object) -> bool:
        service.before = [*BEFORE, song(11)]
        return True

    page, _ = _open_late(qtbot, service, answer=someone_edits)
    page.rules.bpm[0].setValue(70)
    settle(qtbot, page)
    page.apply_button.click()
    settle(qtbot, page)
    assert service.writes == ["save", "preview"]  # the recipe is kept, Plex is untouched
    assert "changed" in page.outcome.message_label.text()
    assert not page.bar.done.isVisible()
    assert page.badge.isHidden() and page.comparison.changes == 7


def test_an_edit_while_the_confirmation_is_open_stops_the_change(qtbot: QtBot) -> None:
    service = PlaylistService()
    pages: list[Any] = []

    def edit(_spec: object) -> bool:
        pages[0].rules.bpm[0].setValue(90)
        return True

    page, _ = _open_late(qtbot, service, answer=edit)
    pages.append(page)
    page.apply_button.click()
    settle(qtbot, page)
    assert service.writes == []


def test_a_failed_change_keeps_the_saved_recipe_and_says_what_happened(qtbot: QtBot) -> None:
    service = PlaylistService(errors={"execute": "Plex stopped answering."})
    page, _ = _open_late(qtbot, service)
    page.rules.bpm[0].setValue(70)
    settle(qtbot, page)
    page.apply_button.click()
    settle(qtbot, page)
    assert page.outcome.message_label.text() == "Plex stopped answering.\nThe recipe is saved."
    assert page.badge.isHidden() and not page.bar.done.isVisible()


def test_saving_the_recipe_only_changes_no_playlist(qtbot: QtBot) -> None:
    service = PlaylistService()
    page, asked = _open_late(qtbot, service)
    assert not page.save_button.isEnabled()  # it is saved as it is
    page.rules.bpm[0].setValue(70)
    settle(qtbot, page)
    page.save_button.click()
    settle(qtbot, page)
    assert service.writes == ["save"] and asked == []
    assert not page.save_button.isEnabled() and page.apply_button.isEnabled()
    assert "Late night" in page.outcome.message_label.text()


def test_a_playlist_file_is_confirmed_with_its_exact_path(qtbot: QtBot, tmp_path: Path) -> None:
    target = str(tmp_path / "Evening.m3u")
    note = "Navidrome picks up the playlist file at its next scan."
    service = PlaylistService(
        recipes=[
            {"recipe_id": LATE, "name": "Evening", "rule": {"decade": 1990}, "file_path": target}
        ],
        before=[{"title": "First", "path": str(tmp_path / "First.mp3")}],
        after=[{"title": "Second", "path": str(tmp_path / "Second.mp3")}],
        report={"note": note},
        changes=[],
    )
    page, asked = _open_late(qtbot, service)
    assert page.destination.path.isVisible() and page.destination.path.text() == target
    assert target in page.summary.note_label.text()
    assert "files" in page.header.touches.touches
    page.apply_button.click()
    settle(qtbot, page)
    assert asked[0].rows[0].after == target and asked[0].kind == "write"
    assert note in asked[0].steps


def test_deleting_a_recipe_asks_and_keeps_the_playlist(qtbot: QtBot) -> None:
    service = PlaylistService()
    answers = [False, True]
    page, asked = _open_late(qtbot, service, answer=lambda _spec: answers.pop(0))
    page.delete_button.click()
    settle(qtbot, page)
    assert service.named("recipes.delete") == []
    page.delete_button.click()
    settle(qtbot, page)
    assert service.named("recipes.delete") == [
        {"recipe_id": LATE, "confirmation_id": "delete-confirmation"}
    ]
    assert len(asked) == 2 and page.recipe.findData(LATE) < 0
    assert page.badge.text() == "New recipe, not saved" and page.destination.name.text() == ""


# -- Undo and the history ------------------------------------------------------------------------


def test_new_recipe_starts_again_after_writing(qtbot: QtBot) -> None:
    page, _ = _open_late(qtbot, PlaylistService())
    page.apply_button.click()
    settle(qtbot, page)
    assert "Late night" in page.bar.done.hint_label.text()
    page._new_recipe()
    settle(qtbot, page)
    assert not page.bar.done.isVisible()


def test_undo_after_a_change_acts_on_that_change(qtbot: QtBot) -> None:
    service = PlaylistService()
    page, asked = _open_late(qtbot, service)
    page.apply_button.click()
    settle(qtbot, page)
    # Another playlist's change is selected in the history: the page's own Undo ignores it.
    page.view.buttons["history"].click()
    page.history.select(change(3)["id"])
    page.bar.undo_button.click()
    settle(qtbot, page)
    assert service.named(".undo") == [{"change_id": change(9)["id"]}]
    assert "Late night" in asked[-1].summary and "8 songs" in asked[-1].summary
    assert not page.bar.done.isVisible()


def test_the_history_shows_a_recipes_own_changes_and_undoes_the_selected_one(
    qtbot: QtBot,
) -> None:
    other = change(8, recipe=MORNING)
    service = PlaylistService(changes=[other, change(3), change(2, state="UNDONE")])
    page, asked = _open_late(qtbot, service)
    page.view.buttons["history"].click()
    history = page.history
    assert history.table.rowCount() == 2 and history.current()["id"] == change(3)["id"]
    assert [history.table.item(row, 3).text() for row in range(2)] == ["Applied", "Undone"]
    assert history.table.item(0, 2).text() == "48 → 47 songs"
    history.table.selectRow(1)
    assert not history.undo_button.isEnabled()
    assert "undone" in history.why_label.text().lower()
    history.chips.buttons["all"].click()
    assert history.table.rowCount() == 3
    assert history.current() is None and not history.undo_button.isEnabled()
    history.table.selectRow(0)
    assert history.current()["id"] == other["id"]
    history.undo_button.click()
    settle(qtbot, page)
    assert service.named(".undo") == [{"change_id": other["id"]}]
    assert "Sunday kitchen" in asked[0].summary and "48 songs" in asked[0].summary


def test_paged_history_uses_total_songs_and_tooltips_do_not_cover_the_list(qtbot: QtBot) -> None:
    from beatneat.ui.navigation_controller import NavigationController
    from beatneat.ui.playlist_history import change_words

    page, _ = playlist_page(qtbot, PlaylistService())
    NavigationController.install_control_help(None, page)
    assert not page.comparison.table.toolTip() and page.comparison.table.accessibleName()
    assert (
        change_words(
            {"before_count": 501, "after_count": 600, "before_order": [], "after_order": []}
        )
        == "501 → 600 songs"
    )


def test_a_recipe_without_changes_selects_no_change_of_another_playlist(qtbot: QtBot) -> None:
    page, _ = playlist_page(qtbot, PlaylistService(changes=[change(3)]))
    page.recipe.setCurrentIndex(page.recipe.findData(MORNING))
    settle(qtbot, page)
    page.view.buttons["history"].click()
    assert page.history.current() is None
    assert not page.history.undo_button.isEnabled()
    assert "Select" in page.history.why_label.text()


# -- a window that only reads --------------------------------------------------------------------


def test_a_read_only_window_previews_and_every_write_button_asks(qtbot: QtBot) -> None:
    service = PlaylistService(writes_allowed=False)
    page, confirmed = _open_late(qtbot, service)
    asked: list[tuple[str, Any]] = []
    _write_off(page, asked)
    page.rules.bpm[0].setValue(70)
    settle(qtbot, page)
    assert page.apply_button.isEnabled() and _rows(page)
    page.save_button.click()
    page.apply_button.click()
    page.delete_button.click()
    page.view.buttons["history"].click()
    page.history.undo_button.click()
    assert [action for action, _ in asked] == [
        "save playlist recipes",
        "change Plex playlists",
        "delete playlist recipes",
        "undo a playlist change",
    ]
    assert service.writes == [] and confirmed == []
    # The window writes now: the same click goes on.
    service.writes_allowed = True
    page.write_blocker = lambda _action, _retry: None
    asked[1][1]()
    settle(qtbot, page)
    assert len(confirmed) == 1 and service.writes == ["save", "preview", "execute"]


def test_losing_writing_in_the_confirmation_stops_the_change(qtbot: QtBot) -> None:
    service = PlaylistService()
    asked: list[tuple[str, Any]] = []
    pages: list[Any] = []

    def lose_it(_spec: object) -> bool:
        _write_off(pages[0], asked)
        return True

    page, _ = _open_late(qtbot, service, answer=lose_it)
    pages.append(page)
    page.apply_button.click()
    settle(qtbot, page)
    assert service.writes == [] and [action for action, _ in asked] == ["change Plex playlists"]


# -- selected tracks -----------------------------------------------------------------------------


def test_a_fixed_selection_keeps_its_order(qtbot: QtBot, tmp_path: Path) -> None:
    from beatneat.db.repositories import InventoryRepository

    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    paths = (tmp_path / "Night Harbor.mp3", tmp_path / "Dawn Lights.mp3")
    with factory.begin() as session:
        repository = InventoryRepository(session)
        ids = tuple(
            repository.upsert_discovered_file(
                path=path, size_bytes=100, modified_time_ns=1, status="ok"
            ).id
            for path in reversed(paths)
        )
    service = PlaylistService()
    service.session_factory = factory  # type: ignore[attr-defined]
    page, _ = playlist_page(qtbot, service, paths=paths, from_selection=True)
    assert page.source.value() == "selected"
    assert page.rules_heading.isHidden()
    assert page.order_heading.text().startswith("3 · ")
    assert page.save_heading.text().startswith("1 · ")
    assert page.source.buttons["selected"].text() == "Selected in Library (2)"
    assert service.named(".preview")[-1]["recipe"]["track_ids"] == list(reversed(ids))
    order = page.order.order
    assert not order.model().item(order.findData("key_and_energy")).isEnabled()
    page.destination.name.setText("Night and dawn")
    settle(qtbot, page)
    page.save_button.click()
    settle(qtbot, page)
    assert service.named(".save")[0]["recipe"]["track_ids"] == list(reversed(ids))
    page.destination.name.setText("Another name")
    page.current_selection = lambda: paths[:1]
    page.use_current.click()
    settle(qtbot, page)
    assert service.named(".preview")[-1]["recipe"]["track_ids"] == [ids[1]]
    assert page.destination.name.text() == "Another name"
    page.source.buttons["rules"].click()
    settle(qtbot, page)
    assert not page.rules_heading.isHidden()
    assert page.order_heading.text().startswith("4 · ")
    assert page.save_heading.text().startswith("1 · ")


# -- reading tags --------------------------------------------------------------------------------


def test_unread_tags_stop_apply_and_can_be_read_paused_and_cancelled(qtbot: QtBot) -> None:
    from beatneat.ui.job_choices import answer_with

    service = PlaylistService(
        report={"status": "blocked", "unindexed": 59103, "before": [], "after": []}
    )
    page, _ = _open_late(qtbot, service)
    button = page.warning.button
    assert page.warning.isVisible() and not page.apply_button.isEnabled()
    assert button.text() in page.warning.text.text() and "59,103" in page.warning.text.text()
    assert not page.warning.icon.pixmap().isNull()
    button.click()
    qtbot.waitUntil(lambda: page.run_line.pause_button.isEnabled() and page._reading_tags)
    assert page.run_line.progress_bar.value() == 25
    assert "less than a minute left" in page.run_line.progress_label.text()
    assert not page.recipe_panel.isEnabled() and page._running() and not page.writing
    page.run_line.pause_button.click()
    qtbot.waitUntil(page.run_line.continue_button.isVisible)
    page.run_line.continue_button.click()
    qtbot.waitUntil(lambda: page._reading_tags and page.run_line.cancel_button.isEnabled())
    assert page.run_line.cancel_button.text() == "Cancel…"
    with answer_with(cancel=True) as asked:
        page.run_line.cancel_button.click()
    assert "is discarded" in asked[0].text
    settle(qtbot, page)
    assert "cancelled" in page.outcome.message_label.text()
    assert not page.run_line.isVisible() and page.recipe_panel.isEnabled()


def test_the_tag_warning_keeps_its_button_on_screen_when_narrow(qtbot: QtBot) -> None:
    service = PlaylistService(
        report={"status": "blocked", "unindexed": 59103, "before": [], "after": []}
    )
    page, _ = _open_late(qtbot, service)
    page.setStyleSheet(stylesheet_for_theme("light", "medium"))
    row, button = page.warning, page.warning.button
    for width in (1900, 1150, 900, 740):
        page.resize(width, 700)
        qtbot.wait(30)
        left = button.mapTo(page, QPoint()).x()
        assert left >= 0 and left + button.width() <= page.width(), width
        assert button.width() >= button.sizeHint().width(), width
    assert row.button_beside
    row.setParent(None)
    qtbot.addWidget(row)
    row.resize(row.minimumSizeHint().width(), 200)
    row.show()
    qtbot.waitUntil(lambda: not row.button_beside)
    assert button.geometry().right() < row.width()


# -- the keyboard, the layout and closing ----------------------------------------------------------


def test_a_recipe_is_made_and_applied_with_the_keyboard_only(qtbot: QtBot) -> None:
    service = PlaylistService()
    page, _ = playlist_page(qtbot, service)
    page.activateWindow()
    qtbot.waitUntil(page.isActiveWindow)
    page.rules.actions_by_key["decade"].trigger()
    decade = page.rules.decade
    qtbot.waitUntil(decade.hasFocus)
    QTest.keyClick(decade, Qt.Key.Key_Down)
    page.destination.name.setFocus()
    QTest.keyClicks(page.destination.name, "Eighties")
    settle(qtbot, page)
    page.apply_button.setFocus()
    QTest.keyClick(page.apply_button, Qt.Key.Key_Space)
    settle(qtbot, page)
    assert service.writes == ["save", "preview", "execute"]
    assert service.named(".save")[0]["recipe"]["name"] == "Eighties"
    focus, seen = page.source.buttons["rules"], set()
    focus.setFocus()
    for _ in range(40):
        QTest.keyClick(QApplication.focusWidget(), Qt.Key.Key_Tab)
        seen.add(QApplication.focusWidget())
    assert {page.save_button, page.apply_button, page.comparison.table} & seen


def test_the_recipe_stands_above_the_result_in_a_narrow_window(qtbot: QtBot) -> None:
    page, _ = _open_late(qtbot, PlaylistService())
    page.resize(1900, 800)
    qtbot.waitUntil(lambda: page.builder.wide)
    # The builder counts in letters, and a font with narrow ones still fits side by side at 740.
    letters = page.builder.WIDE_LETTERS * page.builder.fontMetrics().averageCharWidth()
    page.resize(min(740, letters - 1), 700)
    qtbot.waitUntil(lambda: not page.builder.wide)
    table, panel = page.comparison.table, page.recipe_panel
    # The parts move with the next layout, a moment after the builder decided.
    qtbot.waitUntil(lambda: table.mapTo(page, QPoint()).x() < panel.width())
    assert table.mapTo(page, QPoint()).y() >= panel.mapTo(page, QPoint(0, panel.height())).y()
    assert page.minimumSizeHint().width() <= 740


def test_a_step_that_runs_is_named_and_a_second_one_waits(qtbot: QtBot) -> None:
    started, release = Event(), Event()
    service = PlaylistService()
    page, _ = _open_late(qtbot, service)

    def hold(operation: str, _arguments: dict[str, Any]) -> None:
        if operation.endswith(".execute"):
            started.set()
            release.wait(10)

    service.on_call = hold
    page.apply_button.click()
    qtbot.waitUntil(started.is_set)
    try:
        assert page.writing and page._running()
        assert page.run_line.isVisible() and "Late night" in page.run_line.title_label.text()
        assert not page.apply_button.isEnabled() and not page.recipe_panel.isEnabled()
        left: list[bool] = []
        page.back_requested.connect(lambda: left.append(True))
        QTest.keyClick(page, Qt.Key.Key_Escape)
        assert left == []
        page.reload_scope((), from_selection=False)
        assert "waits" in page.outcome.message_label.text()
    finally:
        release.set()
    settle(qtbot, page)
    assert page._recipe_id is None and page.recipe.currentIndex() < 0


@pytest.mark.parametrize("size", [501, 10_000, 100_000])
def test_long_prepared_playlist_preview_only_draws_one_page(qtbot: QtBot, size: int) -> None:
    from time import perf_counter

    from beatneat.ui.playlist_comparison import compare_orders

    page, _ = playlist_page(qtbot, PlaylistService())
    before = [song(number) for number in range(size)]
    after = [*before[1:], before[0]]
    # The live preview worker prepares the comparison before the UI thread receives it.
    import tracemalloc

    tracemalloc.start()
    try:
        prepared = compare_orders(before, after)
        # Keep one comparison, not a copy of the order per displaced entry.
        assert tracemalloc.get_traced_memory()[1] < 8_000_000 + 512 * size
    finally:
        tracemalloc.stop()
    start = perf_counter()
    page.comparison.show_orders(before, after, heading="Order", empty="", prepared=prepared)
    assert perf_counter() - start < 0.25
    assert page.comparison.table.model().rowCount() == 250
    assert len(page.comparison.model.filtered) == size


def test_ten_thousand_rows_are_compared_and_shown_quickly(qtbot: QtBot) -> None:
    from time import perf_counter

    page, _ = playlist_page(qtbot, PlaylistService())
    before = [song(number) for number in range(10_000)]
    after = [*before[5000:], *(song(number) for number in range(10_000, 12_000)), *before[:3000]]
    begin = perf_counter()
    page.comparison.show_orders(before, after, heading="Now in Plex → After", empty="")
    page.comparison.chips.buttons["moved"].click()
    page.comparison.chips.buttons["all"].click()
    assert page.comparison.table.model().rowCount() == 250
    page.comparison.next_page.click()
    assert page.comparison.model.rows[0].after == 251
    assert perf_counter() - begin < 5.0


def test_closing_the_page_drops_what_still_runs(qtbot: QtBot) -> None:
    service = PlaylistService()
    page, _ = _open_late(qtbot, service)
    page.rules.bpm[0].setValue(70)
    page.shutdown()
    count = len(service.calls)
    qtbot.wait(50)
    assert len(service.calls) == count


@pytest.mark.parametrize("artist", ["Mara Quill", ""])
def test_a_song_without_an_artist_leaves_its_cell_empty(qtbot: QtBot, artist: str) -> None:
    page, _ = _open_late(qtbot, PlaylistService(after=[{**song(0), "artist": artist}]))
    assert page.comparison.table.model().index(0, ARTIST).data() == artist


def test_the_page_takes_a_service_without_a_permit_check(qtbot: QtBot) -> None:
    service = SimpleNamespace(invoke=PlaylistService().invoke, operation_runs=SimpleNamespace())
    page, _ = playlist_page(qtbot, service)  # type: ignore[arg-type]
    assert page.recipe.count() == 2


def test_a_cancel_between_the_preview_and_the_change_is_never_lost(qtbot: Any) -> None:
    """The fresh preview has ended and the change has not begun: nothing says "can be cancelled"
    then, and a click used to be dropped without a word."""

    service = PlaylistService()
    page, _asked = playlist_page(qtbot, service)
    page.recipe.setCurrentIndex(0)
    settle(qtbot, page)
    entered, release = Event(), Event()

    def hold(operation: str, arguments: dict[str, Any]) -> None:
        if operation.endswith("recipes.preview") and "recipe" not in arguments:
            entered.set()
            assert release.wait(10)

    service.on_call = hold
    page.apply_button.click()
    qtbot.waitUntil(entered.is_set, timeout=5_000)
    page._can_cancel.clear()
    page.run_line.cancel_button.click()
    release.set()
    settle(qtbot, page)
    assert not service.named("execute")
    assert page.outcome.message_label.text() == words.RECIPE_EDITOR_CANCELLED()


def test_a_server_that_does_not_answer_is_never_called_a_change(qtbot: Any) -> None:
    """The last check before the change got no answer: nothing was started, and nobody knows
    whether anything changed."""

    from beatneat.automation.desktop_server import DesktopRunUnconfirmed
    from beatneat.ui.tool_server_service import ToolServerService

    local, sent = PlaylistService(), []

    class Server:
        def run_operation(self, operation: str, _arguments: Any, **_more: Any) -> Any:
            sent.append(operation.rsplit(".", 1)[1])
            raise DesktopRunUnconfirmed("The run could not be confirmed.")

        def call(self, operation: str, arguments: Any, **_more: Any) -> Any:
            return local.invoke(operation, arguments)

    page, asked = playlist_page(qtbot, ToolServerService(local, Server()))  # type: ignore[arg-type]
    page.recipe.setCurrentIndex(0)
    settle(qtbot, page)
    page.apply_button.click()
    settle(qtbot, page)
    assert len(asked) == 1 and sent == ["preview"]
    assert page.outcome.message_label.text() == words.PLEX_PLAYLISTS_NO_ANSWER()


def test_a_renamed_playlist_is_not_changed_under_its_old_name(qtbot: Any) -> None:
    service = PlaylistService()
    page, _asked = playlist_page(qtbot, service)
    page.recipe.setCurrentIndex(0)
    settle(qtbot, page)
    service.report = {**service.report, "name": "Another name"}
    page.apply_button.click()
    settle(qtbot, page)
    assert not service.named("execute")
    assert page.outcome.message_label.text() == words.PLEX_PLAYLISTS_OUTDATED()


def test_undoing_a_new_playlist_says_that_it_leaves_plex(qtbot: Any) -> None:
    service = PlaylistService(changes=[])
    page, asked = playlist_page(qtbot, service)
    page.recipe.setCurrentIndex(page.recipe.findData(MORNING))
    settle(qtbot, page)
    service._undo = lambda arguments: {"status": "undone", **arguments}  # type: ignore[method-assign]
    page._done_id = change(9)["id"]
    page._done_item = change(9, recipe=MORNING, created=True)
    bar = page.page_scroll.verticalScrollBar()
    bar.setValue(bar.maximum())
    page._undo_done()
    settle(qtbot, page)
    (spec,) = asked
    assert spec.title == words.M3U_REMOVE() and spec.steps == (words.M3U_UNDO(),)
    assert [(row.field, row.before, row.after) for row in spec.rows] == [
        (words.RECIPE_EDITOR_PLAYLIST(), "Sunday kitchen", None)
    ]
    assert bar.value() == 0
    assert (
        "Sunday kitchen" in page.outcome.message_label.text()
        and "no longer" in page.outcome.message_label.text()
    )


def test_the_page_says_that_activity_has_its_undo_too(qtbot: Any) -> None:
    page, asked = _open_late(qtbot, PlaylistService())
    chips = [chip.toolTip() for chip in page.header.findChildren(QLabel) if chip.toolTip()]
    assert words.TOOL_PAGE_CAN_UNDO_TIP() in chips
    page.apply_button.click()
    settle(qtbot, page)
    assert asked[0].item_heading == words.RECIPE_EDITOR_PLAYLIST()


def test_activity_and_playlist_history_explain_why_a_new_list_stays() -> None:
    from beatneat.ui.playlist_history import state_words
    from beatneat.ui.program_undo import playlist_answer

    result = {"status": "undone", "kept_other_entries": True}
    row = {"state": "UNDONE", "outcome": result}
    expected = words.PLAYLIST_KEPT_OTHER_ENTRIES()
    assert state_words(row) == expected
    for imported in (False, True):
        assert playlist_answer(result, new=True, m3u=imported).text == expected
    assert "songs" in words.M3U_UNDO()


def test_defaults_destination_and_filtering(qtbot: QtBot) -> None:
    service = PlaylistService()
    page, _ = playlist_page(qtbot, service)
    page.default_order = lambda: "random"
    page._load_recipe(None)
    assert page.order.value() == ("random", False)
    assert page._recipe_column.indexOf(page.destination) < page._recipe_column.indexOf(page.source)
    assert page.recipe.isEditable()
    page._load_recipe(LATE)
    assert page.order.value()[0] != "random"
    page.rules.set_counts({"composer": {"Mélodie, One": 2}})
    page.rules.add_field_rule("composer")
    edit = page.rules.field_rows[-1][0].value
    assert edit.completer() is not None
    assert "Mélodie, One" in edit.completer().model().index(0, 0).data()
    assert not service.writes
