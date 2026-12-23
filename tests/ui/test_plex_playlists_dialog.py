"""The desktop displays exact order before requesting a Plex playlist write."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QApplication, QWidget

from beatneat.audio.mood_profile import CALIBRATION
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui import mood_settings
from beatneat.ui.plex_playlists_dialog import PlexPlaylistsDialog
from beatneat.ui.theme import stylesheet_for_theme

if TYPE_CHECKING:
    from pathlib import Path

    from pytest import MonkeyPatch
    from pytestqt.qtbot import QtBot

    from beatneat.automation.service import AutomationService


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


def test_playlist_editor_shows_validated_cutoffs_and_round_trips_exact_ranges(
    qtbot: QtBot,
) -> None:
    recipe = {
        "recipe_id": "1" * 32,
        "name": "Measured Valence",
        "rule": {
            "energy": "High",
            "valence_range": {"min": -0.1979539394378662, "max": 0.4},
        },
    }
    saved: list[dict[str, Any]] = []

    def invoke(operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if operation.endswith(".list"):
            return {"recipes": [recipe], "targets": [], "changes": []}
        if operation.endswith(".preview"):
            return {"status": "ready", "unmeasured_valence": 1}
        assert operation.endswith(".save")
        saved.append(arguments)
        return {"recipe_id": recipe["recipe_id"], **arguments["recipe"]}

    service = SimpleNamespace(
        invoke=invoke, operation_runs=SimpleNamespace(background=False, stop=lambda: None)
    )
    dialog = PlexPlaylistsDialog(lambda: cast("AutomationService", service))
    dialog.setStyleSheet(stylesheet_for_theme("light", "medium"))
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.recipe.count() == 1)
    dialog.recipe.setCurrentIndex(0)
    qtbot.waitUntil(lambda: dialog.height() <= 700)
    energy = dialog.rule_text["energy"]
    assert energy.currentData() == "High"
    assert f"{CALIBRATION.energy_sign_split:.2f}" in energy.currentText()
    min_valence, max_valence = dialog.range_fields["valence"]
    assert min_valence.isVisible()
    assert min_valence.text() == str(CALIBRATION.valence_sign_split)
    assert "less certain" in dialog.range_note.text()
    assert dialog.range_note.isVisible()
    # The genre loader and the first read run in the background first; a click on
    # the still-disabled Preview would be lost on a slow computer (0.8.61 Linux CI).
    qtbot.waitUntil(dialog.preview_button.isEnabled)
    qtbot.mouseClick(dialog.preview_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(dialog.change_summary.isVisible)
    assert dialog.change_summary.text().endswith("Valence score unavailable on 1 track")
    energy.setCurrentIndex(energy.findData("Unknown"))
    assert energy.currentText() == "No confirmed band"
    assert dialog.no_band_note.isVisible()
    assert "below 80%" in dialog.no_band_note.text()
    energy.setCurrentIndex(energy.findData("High"))

    minimum_entered = min_valence.text()
    min_valence.setText("1")
    qtbot.mouseClick(dialog.save_button, Qt.MouseButton.LeftButton)
    assert not saved
    assert "minimum at or below the maximum" in dialog.status.text()
    min_valence.setText(minimum_entered)
    max_valence.setText("0.45")
    qtbot.mouseClick(dialog.save_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: bool(saved))
    assert saved[0]["recipe"]["rule"]["valence_range"] == {
        "min": CALIBRATION.valence_sign_split,
        "max": 0.45,
    }
    assert saved[0]["recipe"]["rule"]["energy"] == "High"
    assert "valence" not in saved[0]["recipe"]["rule"]


def test_playlist_dialog_shows_both_orders_and_requires_confirmation(qtbot: QtBot) -> None:
    recipe_id = "1" * 32
    playlist = {"rating_key": "42", "title": "Evening drive"}
    recipe = {
        "recipe_id": recipe_id,
        "name": "Evening drive",
        "playlist_key": "42",
        "rule": {"genre_branch": "Folk", "decade": 1990},
    }
    calls: list[tuple[str, dict[str, Any]]] = []

    def invoke(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        calls.append((name, arguments))
        if name.endswith(".list"):
            return {"recipes": [recipe], "targets": [playlist], "changes": []}
        if name.endswith(".preview"):
            return {
                "name": "Evening drive",
                "before": [{"rating_key": "101", "title": "River dock", "artist": "Wide Sky"}],
                "after": [{"rating_key": "102", "title": "Blue oak", "artist": "Wide Sky"}],
                "confirmation_id": "synthetic-confirmation",
                "status": "ready",
            }
        assert name.endswith(".execute")
        return {"status": "applied"}

    result = SimpleNamespace(
        invoke=invoke, operation_runs=SimpleNamespace(background=False, stop=lambda: None)
    )
    allow = [False, True]
    dialog = PlexPlaylistsDialog(
        lambda: cast("AutomationService", result), confirm=lambda _parent, _spec: allow.pop(0)
    )
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.recipe.count() == 1)
    dialog.recipe.setCurrentIndex(0)
    # The genre loader and the first read run in the background first; a click on
    # the still-disabled Preview would be lost on a slow computer (0.8.61 Linux CI).
    qtbot.waitUntil(dialog.preview_button.isEnabled)
    qtbot.mouseClick(dialog.preview_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(dialog.apply_button.isEnabled)
    assert dialog.before.item(0, 1).text() == "River dock"
    assert dialog.before.item(0, 2).text() == "Wide Sky"
    assert dialog.after.item(0, 1).text() == "Blue oak"
    assert dialog.change_summary.text() == "1 added · 1 removed · 0 kept · 0 moved"
    assert "Removed" in dialog.before.item(0, 3).text()
    assert "Added" in dialog.after.item(0, 3).text()
    assert not dialog.before.item(0, 3).icon().isNull()
    assert not dialog.after.item(0, 3).icon().isNull()
    assert not dialog.days.isEnabled()
    dialog.fixed.setChecked(True)
    assert dialog.days.isEnabled()
    dialog.fixed.setChecked(False)
    assert not dialog.days.isEnabled()
    dialog.recipe.setCurrentIndex(-1)
    dialog.recipe.setCurrentIndex(0)
    # The genre loader and the first read run in the background first; a click on
    # the still-disabled Preview would be lost on a slow computer (0.8.61 Linux CI).
    qtbot.waitUntil(dialog.preview_button.isEnabled)
    qtbot.mouseClick(dialog.preview_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(dialog.apply_button.isEnabled)
    qtbot.mouseClick(dialog.apply_button, Qt.MouseButton.LeftButton)
    assert not any(name.endswith(".execute") for name, _ in calls)
    qtbot.mouseClick(dialog.apply_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: any(name.endswith(".execute") for name, _ in calls))
    qtbot.waitUntil(dialog.close_button.isEnabled)
    assert next(args for name, args in calls if name.endswith(".execute")) == {
        "recipe_id": recipe_id,
        "confirmation_id": "synthetic-confirmation",
    }


def test_playlist_order_is_saved_and_preview_shows_transitions_and_limit(
    qtbot: QtBot, tmp_path: Path
) -> None:
    recipe = {"recipe_id": "1" * 32, "name": "Mix", "playlist_key": "42", "rule": {"decade": 1990}}
    help_topics: list[str] = []
    saved: list[dict[str, Any]] = []

    def invoke(operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if operation.endswith(".list"):
            return {
                "recipes": [recipe],
                "targets": [{"rating_key": "42", "title": "Mix"}],
                "changes": [],
            }
        if operation.endswith(".save"):
            saved.append(arguments["recipe"])
            return {"recipe_id": recipe["recipe_id"], **saved[-1]}
        assert operation.endswith(".preview")
        return {
            "status": "ready",
            "before": [],
            "after": [
                {
                    "rating_key": "101",
                    "title": "Oak",
                    "camelot_key": "1A",
                    "bpm": 120.5,
                    "energy": -0.2,
                },
                {
                    "rating_key": "103",
                    "title": "Ivy",
                    "camelot_key": "1B",
                    "bpm": 122,
                    "energy": -0.12,
                },
                {
                    "rating_key": "102",
                    "title": "Beech",
                    "camelot_key": "12A",
                    "bpm": None,
                    "energy": None,
                },
            ],
            "order_summary": {
                "compatible_transitions": 1,
                "measured_transitions": 1,
                "max_bpm_change": 1.5,
                "max_energy_change": 0.08,
                "missing_tracks": 1,
            },
            "omitted_tracks": 2,
            "match_count": 5,
            "kept_count": 3,
            "missing_order_tags": 1,
            "read_tags_operation": "plex.playlists.tags.read",
        }

    service = SimpleNamespace(
        invoke=invoke, operation_runs=SimpleNamespace(background=False, stop=lambda: None)
    )
    engine = create_database(tmp_path / "inventory.sqlite3")
    first = QWidget()
    first._session_factory = create_session_factory(engine)  # type: ignore[attr-defined]
    qtbot.addWidget(first)
    dialog = PlexPlaylistsDialog(
        lambda: cast("AutomationService", service), parent=first, show_help=help_topics.append
    )
    dialog.show()
    qtbot.waitUntil(lambda: dialog.recipe.count() == 1)
    dialog.recipe.setCurrentIndex(0)
    assert dialog.playlist_order.currentText() == "As listed"
    assert dialog.order_info.accessibleName() == "About playlist order"
    assert not dialog.order_info.isCheckable()
    # The focus arrives with the window's activation, which a busy machine can deliver late
    # (0.8.61 Linux CI: more than 5 s on a loaded runner), so activate it and allow longer.
    # The first background read disables the editor for a moment, and a disabled button takes no
    # focus (0.8.65 Linux CI), so ask again once it is enabled.
    dialog.activateWindow()

    def order_info_focused() -> bool:
        if dialog.order_info.isEnabled() and not dialog.order_info.hasFocus():
            dialog.order_info.setFocus()
        return dialog.order_info.hasFocus()

    qtbot.waitUntil(order_info_focused, timeout=20_000)
    qtbot.keyClick(dialog.order_info, Qt.Key.Key_Space)
    assert help_topics == ["plex"]
    dialog.playlist_order.setCurrentIndex(dialog.playlist_order.findData("key_and_energy"))
    # 0.9.7: unsaved edits can be previewed; Apply waits for Save and a fresh preview.
    assert dialog.preview_button.isEnabled()
    assert not dialog.apply_button.isEnabled()
    qtbot.mouseClick(dialog.save_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(dialog.preview_button.isEnabled)
    assert saved[-1]["rule"]["order"] == "key_and_energy"
    # The genre loader and the first read run in the background first; a click on
    # the still-disabled Preview would be lost on a slow computer (0.8.61 Linux CI).
    qtbot.waitUntil(dialog.preview_button.isEnabled)
    qtbot.mouseClick(dialog.preview_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: dialog.after.rowCount() == 3)
    header = {
        dialog.after.horizontalHeaderItem(index).text(): index
        for index in range(dialog.after.columnCount())
    }
    assert dialog.after.item(0, header["Key"]).text() == "1A"
    assert dialog.after.item(0, header["BPM"]).text() == "120.5"
    assert dialog.after.item(0, header["Energy"]).text() == "-0.2"
    assert dialog.after.item(2, header["Energy"]).text() == "Unknown"
    assert "1 of 1 measured transition" in dialog.order_summary.text()
    assert "1 track at the end" in dialog.order_summary.text()
    assert "2 tracks left out" in dialog.order_summary.text()
    assert "5 matches" in dialog.change_summary.text()
    assert "3 in proposed order" in dialog.change_summary.text()
    assert dialog.read_button.isVisible() and dialog.read_button.isEnabled()
    assert "1 track" in dialog.warning_text.text()
    assert dialog.after.mapTo(dialog, QPoint()).y() > dialog.before.mapTo(dialog, QPoint()).y()
    dialog.resize(1600, 700)
    qtbot.waitUntil(
        lambda: (
            dialog.after.mapTo(dialog, QPoint()).y() == dialog.before.mapTo(dialog, QPoint()).y()
        )
    )

    bpm, energy = header["BPM"], header["Energy"]
    order = dialog.after.horizontalHeader()
    dialog.after.setColumnWidth(bpm, 242)
    order.moveSection(order.visualIndex(energy), 1)
    dialog.close()

    second = QWidget()
    second._session_factory = create_session_factory(engine)  # type: ignore[attr-defined]
    qtbot.addWidget(second)
    reopened = PlexPlaylistsDialog(lambda: cast("AutomationService", service), parent=second)
    assert reopened.after.isColumnHidden(bpm)
    reopened.target.addItem("Mix", "42")
    reopened.target.setCurrentIndex(reopened.target.findData("42"))
    reopened._preview = {"order_summary": {}}
    reopened._layout_orders()
    assert reopened.after.columnWidth(bpm) == 242
    assert reopened.after.horizontalHeader().visualIndex(energy) == 1
    reopened.close()


def test_blocked_preview_allows_read_pause_continue_and_cancel(qtbot: QtBot) -> None:
    from beatneat.ui.job_choices import answer_with

    recipe_id = "1" * 32
    run_id = "2" * 32
    recipe = {
        "recipe_id": recipe_id,
        "name": "Fast folk",
        "rule": {"bpm_min": 119.5, "bpm_max": 129.5},
    }
    calls: list[str] = []
    run = {
        "run_id": run_id,
        "status": "running",
        "progress": {"percent": 25, "eta_seconds": 11},
        "controls": {"pause": True, "cancel": True},
    }

    def invoke(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        calls.append(name)
        if name.endswith(".list"):
            return {"recipes": [recipe], "targets": [], "changes": []}
        if name.endswith(".preview"):
            return {"status": "blocked", "unindexed": 2, "confirmation_id": None}
        if name.endswith("tags.read"):
            return run
        assert arguments == {"run_id": run_id}
        if name.endswith(".pause"):
            return {**run, "status": "paused", "controls": {"resume": True}}
        if name.endswith(".cancel"):
            return {**run, "status": "cancelled", "controls": {}}
        return run

    service = SimpleNamespace(
        invoke=invoke, operation_runs=SimpleNamespace(background=False, stop=lambda: None)
    )
    dialog = PlexPlaylistsDialog(lambda: cast("AutomationService", service))
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.recipe.count() == 1)
    dialog.recipe.setCurrentIndex(0)
    assert dialog.rule_number["bpm_min"].value() == 119.5
    # The genre loader and the first read run in the background first; a click on
    # the still-disabled Preview would be lost on a slow computer (0.8.61 Linux CI).
    qtbot.waitUntil(dialog.preview_button.isEnabled)
    qtbot.mouseClick(dialog.preview_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(dialog.read_button.isVisible)
    assert not dialog.apply_button.isEnabled()
    assert not dialog.warning_icon.pixmap().isNull()
    empty = dialog._empty_orders["before"]
    assert empty.isVisible() and empty.parentWidget() is dialog.before.viewport()
    qtbot.mouseClick(dialog.read_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(dialog.pause_button.isEnabled)
    assert dialog.progress.value() == 25
    assert "less than a minute left" in dialog.status.text()
    assert not hasattr(dialog, "stop_button")
    qtbot.mouseClick(dialog.pause_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(dialog.resume_button.isVisible)
    qtbot.mouseClick(dialog.resume_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: dialog.cancel_button.isVisible() and dialog.cancel_button.isEnabled())
    assert dialog.cancel_button.text() == "Cancel…"
    with answer_with(cancel=True) as asked:
        qtbot.mouseClick(dialog.cancel_button, Qt.MouseButton.LeftButton)
    assert "is discarded" in asked[0].text
    qtbot.waitUntil(lambda: "cancelled" in dialog.status.text())
    # A cancelled read can't continue; Read starts it again from the beginning.
    assert not dialog.resume_button.isVisible()
    assert {
        "operations.runs.pause",
        "operations.runs.resume",
        "operations.runs.cancel",
    }.issubset(calls)


def test_delete_recipe_confirms_the_exact_saved_recipe(qtbot: QtBot) -> None:
    recipe_id = "1" * 32
    recipe = {"recipe_id": recipe_id, "name": "Evening folk", "rule": {"decade": 1990}}
    calls: list[tuple[str, dict[str, Any]]] = []
    choices = [False, True]

    def invoke(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        calls.append((name, arguments))
        if name.endswith(".list"):
            return {"recipes": [recipe] if recipe else [], "targets": [], "changes": []}
        if name.endswith(".delete.preview"):
            assert arguments == {"recipe_id": recipe_id}
            return {**recipe, "confirmation_id": "synthetic-confirmation"}
        assert name.endswith(".delete")
        assert arguments == {"recipe_id": recipe_id, "confirmation_id": "synthetic-confirmation"}
        recipe.clear()
        return {"recipe_id": recipe_id, "status": "deleted"}

    service = SimpleNamespace(
        invoke=invoke, operation_runs=SimpleNamespace(background=False, stop=lambda: None)
    )
    dialog = PlexPlaylistsDialog(
        lambda: cast("AutomationService", service), confirm=lambda _parent, _spec: choices.pop(0)
    )
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.recipe.count() == 1)
    assert not dialog.delete_recipe_button.isEnabled()
    dialog.recipe.setCurrentIndex(0)
    qtbot.mouseClick(dialog.delete_recipe_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: len(choices) == 1)
    assert not any(name.endswith(".delete") for name, _ in calls)
    qtbot.mouseClick(dialog.delete_recipe_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: dialog.recipe.count() == 0)
    assert not dialog.delete_recipe_button.isEnabled()
    assert not dialog.apply_button.isEnabled()
    qtbot.keyClicks(dialog.name, "New draft")
    qtbot.mouseClick(dialog.new_recipe_button, Qt.MouseButton.LeftButton)
    assert dialog.name.text() == ""


def test_new_playlist_order_reselects_randomize_and_opens_help(qtbot: QtBot) -> None:
    help_topics: list[str] = []
    seeds = iter((31, 85))
    calls: list[dict[str, Any]] = []

    def invoke(operation: str, args: dict[str, Any]) -> dict[str, Any]:
        if operation.endswith(".list"):
            return {"recipes": [], "targets": [], "changes": []}
        assert operation.endswith(".save")
        calls.append(args["recipe"])
        return {"recipe_id": "1" * 32, **args["recipe"]}

    service = SimpleNamespace(
        invoke=invoke, operation_runs=SimpleNamespace(background=False, stop=lambda: None)
    )
    dialog = PlexPlaylistsDialog(
        lambda: cast("AutomationService", service),
        show_help=help_topics.append,
        shuffle_seed=lambda: next(seeds),
    )
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.available and dialog.target.count() == 1)
    assert dialog.target.currentText() == "New playlist"
    assert dialog.recipe.findText("New recipe") < 0
    assert not dialog.after.isVisible()
    dialog.order_info.click()
    assert help_topics == ["plex"]
    dialog.name.setText("Morning tracks")
    dialog.decade.addItem("1990s", 1990)
    dialog.decade.setCurrentIndex(dialog.decade.findData(1990))
    chooser = dialog.create_order
    choice = chooser.findData("random")
    chooser.setCurrentIndex(choice)
    chooser.activated.emit(choice)
    dialog.save_button.click()
    qtbot.waitUntil(lambda: len(calls) == 1 and dialog.available)
    assert calls[0]["sort"]["seed"] == 31
    chooser.activated.emit(choice)
    dialog.save_button.click()
    qtbot.waitUntil(lambda: len(calls) == 2 and dialog.available)
    assert calls[1]["sort"]["seed"] == 85
    chooser.setCurrentIndex(chooser.findData("decade"))
    dialog.order_direction.setCurrentIndex(1)
    dialog.save_button.click()
    qtbot.waitUntil(lambda: len(calls) == 3 and dialog.available)
    assert calls[2]["sort"]["field"] == "decade"
    assert calls[2]["sort"]["descending"] is True
    chooser.setCurrentIndex(chooser.findData("key_and_energy"))
    assert not dialog.order_direction.isEnabled()
    dialog.save_button.click()
    qtbot.waitUntil(lambda: len(calls) == 4 and dialog.available)
    assert calls[3]["rule"]["order"] == "key_and_energy"
    assert "sort" not in calls[3]
    assert chooser.currentText() == "By key and energy"


def test_fixed_selection_starts_in_current_order(qtbot: QtBot, tmp_path: Path) -> None:
    from beatneat.db.engine import create_database, create_session_factory
    from beatneat.db.repositories import InventoryRepository

    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    paths = (tmp_path / "Night Harbor.mp3", tmp_path / "Dawn Lights.mp3")
    with factory.begin() as session:
        repository = InventoryRepository(session)
        ids = tuple(
            repository.upsert_discovered_file(
                path=path,
                size_bytes=100,
                modified_time_ns=1,
                status="ok",
            ).id
            for path in reversed(paths)
        )
    saved = []

    def invoke(operation: str, args: dict[str, Any]) -> dict[str, Any]:
        if operation.endswith(".list"):
            return {"recipes": [], "targets": [], "changes": []}
        assert operation.endswith(".save")
        saved.append(args["recipe"])
        return {"recipe_id": "1" * 32, **args["recipe"]}

    service = SimpleNamespace(
        invoke=invoke,
        operation_runs=SimpleNamespace(background=False, stop=lambda: None),
        session_factory=factory,
    )
    dialog = PlexPlaylistsDialog(
        lambda: cast("AutomationService", service), paths=paths, from_selection=True
    )
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.before.rowCount() == 2 and dialog.available, timeout=30_000)
    assert [dialog.before.item(index, 1).text() for index in range(2)] == [
        "Night Harbor",
        "Dawn Lights",
    ]
    assert not dialog.after.isVisible()
    assert dialog.source.currentData() == "selection"
    dialog.name.setText("Night and dawn")
    dialog.save_button.click()
    qtbot.waitUntil(lambda: len(saved) == 1 and dialog.available)
    assert saved[0]["track_ids"] == list(reversed(ids))


def test_plex_playlists_reports_the_preview_that_is_already_running(qtbot: QtBot) -> None:
    from threading import Event

    started, release = Event(), Event()
    service = SimpleNamespace(operation_runs=SimpleNamespace(background=False, stop=lambda: None))
    dialog = PlexPlaylistsDialog(lambda: cast("AutomationService", service))
    dialog._initial_read.stop()
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.available)
    dialog.recipe.addItem("Synthetic mix", "1" * 32)
    dialog.recipe.setCurrentIndex(dialog.recipe.count() - 1)
    dialog._dirty = False
    dialog._controls()
    assert dialog.preview_button.isEnabled()

    def hold(_progress: object) -> tuple[Any, dict[str, Any]]:
        started.set()
        if not release.wait(10):
            raise RuntimeError("The synthetic playlist preview did not finish.")
        return service, {"status": "blocked", "reason": "Synthetic preview finished."}

    assert dialog._runner.start("preview", hold)
    try:
        qtbot.waitUntil(started.is_set)
        assert not dialog.preview_button.isEnabled()
        assert "playlist preview" in dialog.preview_button.toolTip()
        for action in (dialog._make_preview, dialog._save, dialog._preview_delete, dialog._apply):
            action()
            assert "playlist preview" in dialog.status.text()
    finally:
        release.set()
        qtbot.waitUntil(lambda: dialog.available)
    assert dialog.preview_button.isEnabled()


def test_playlist_file_shows_both_orders_and_confirms_exact_destination(
    qtbot: QtBot, tmp_path: Path
) -> None:
    target = str(tmp_path / "Evening.m3u")
    recipe = {
        "recipe_id": "1" * 32,
        "name": "Evening",
        "rule": {"decade": 1990},
        "file_path": target,
    }
    before = {"title": "First", "path": str(tmp_path / "First.mp3")}
    after = {"title": "Second", "path": str(tmp_path / "Second.mp3")}
    calls: list[tuple[str, dict[str, Any]]] = []
    confirmations = []
    note = "Navidrome picks up the playlist file at its next scan."

    def invoke(operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
        calls.append((operation, arguments))
        if operation.endswith(".list"):
            return {
                "recipes": [recipe],
                "targets": [],
                "changes": [],
                "file_destination_available": True,
                "default_file_folder": str(tmp_path),
            }
        if operation.endswith(".preview"):
            return {
                "name": "Evening",
                "before": [before],
                "after": [after],
                "file_path": target,
                "confirmation_id": "exact-file-preview",
                "status": "ready",
                "note": note,
            }
        assert operation.endswith(".execute")
        return {"status": "applied", "file_path": target}

    def confirm(_parent, spec):
        confirmations.append(spec)
        return len(confirmations) == 2

    result = SimpleNamespace(
        invoke=invoke, operation_runs=SimpleNamespace(background=False, stop=lambda: None)
    )
    dialog = PlexPlaylistsDialog(lambda: cast("AutomationService", result), confirm=confirm)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.recipe.count() == 1)
    assert dialog.target.currentData() is None
    dialog.recipe.setCurrentIndex(0)
    qtbot.waitUntil(dialog.preview_button.isEnabled)
    assert dialog.file_target.isVisible() and dialog.file_target.text() == target
    assert dialog.file_target.accessibleName() == "Playlist file path"
    qtbot.mouseClick(dialog.preview_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(dialog.apply_button.isEnabled)
    assert dialog.before.item(0, 1).text() == "First"
    assert dialog.after.item(0, 1).text() == "Second"
    assert target in dialog.status.text()

    qtbot.mouseClick(dialog.apply_button, Qt.MouseButton.LeftButton)
    assert not any(operation.endswith(".execute") for operation, _ in calls)
    qtbot.mouseClick(dialog.apply_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: any(operation.endswith(".execute") for operation, _ in calls))
    assert confirmations[-1].rows[0].after == target
    assert note in confirmations[-1].steps
    qtbot.waitUntil(dialog.close_button.isEnabled)


def _recipe_service(
    recipes: list[dict[str, Any]], preview: dict[str, Any], calls: list[tuple[str, Any]]
) -> SimpleNamespace:
    def invoke(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        calls.append((name, arguments))
        if name.endswith(".list"):
            return {"recipes": recipes, "targets": [], "changes": []}
        if name.endswith(".preview"):
            return preview
        raise AssertionError(f"Unexpected call {name}")

    return SimpleNamespace(
        invoke=invoke, operation_runs=SimpleNamespace(background=False, stop=lambda: None)
    )


def test_preview_shows_the_unsaved_rules_without_saving_them(qtbot: QtBot) -> None:
    """0.9.7: Preview works before Save and on unsaved edits; Save stays a separate step."""

    preview = {
        "status": "ready",
        "unsaved": True,
        "recipe_id": None,
        "confirmation_id": None,
        "name": "Draft tempo",
        "mode": "create",
        "match_count": 1,
        "kept_count": 1,
        "before": [],
        "after": [{"id": 5, "path": "C:/Synthetic/Blue oak.mp3", "title": "Blue oak"}],
    }
    calls: list[tuple[str, Any]] = []
    service = _recipe_service([], preview, calls)
    dialog = PlexPlaylistsDialog(lambda: cast("AutomationService", service))
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: any(name.endswith(".list") for name, _ in calls))
    qtbot.waitUntil(lambda: dialog.available and dialog.editor.isEnabled())
    dialog.name.setText("Draft tempo")
    dialog.rule_number["bpm_min"].setValue(120)
    qtbot.waitUntil(dialog.preview_button.isEnabled)
    qtbot.mouseClick(dialog.preview_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: dialog.before.rowCount() == 1)
    previews = [arguments for name, arguments in calls if name.endswith(".preview")]
    assert len(previews) == 1 and set(previews[0]) == {"recipe"}
    assert previews[0]["recipe"]["name"] == "Draft tempo"
    assert previews[0]["recipe"]["rule"]["bpm_min"] == 120
    assert not any(name.endswith(".save") for name, _ in calls)
    assert not dialog.apply_button.isEnabled()
    assert "Save" in dialog.status.text() and "unsaved" in dialog.status.text()
    assert dialog.before.item(0, 1).text() == "Blue oak"


def test_preview_of_an_edited_saved_recipe_uses_the_unsaved_rules(qtbot: QtBot) -> None:
    recipe = {"recipe_id": "1" * 32, "name": "Fast folk", "rule": {"bpm_min": 120}}
    calls: list[tuple[str, Any]] = []
    preview = {"status": "ready", "confirmation_id": "synthetic", "before": [], "after": []}
    service = _recipe_service([recipe], preview, calls)
    dialog = PlexPlaylistsDialog(lambda: cast("AutomationService", service))
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.recipe.count() == 1)
    dialog.recipe.setCurrentIndex(0)
    qtbot.waitUntil(dialog.preview_button.isEnabled)
    qtbot.mouseClick(dialog.preview_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: sum(name.endswith(".preview") for name, _ in calls) == 1)
    assert calls[-1][1] == {"recipe_id": "1" * 32}
    qtbot.waitUntil(dialog.apply_button.isEnabled)
    dialog.rule_number["bpm_min"].setValue(130)
    assert not dialog.apply_button.isEnabled()
    qtbot.waitUntil(dialog.preview_button.isEnabled)
    preview.update(unsaved=True, confirmation_id=None, recipe_id=None)
    qtbot.mouseClick(dialog.preview_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: sum(name.endswith(".preview") for name, _ in calls) == 2)
    # The edits of the saved recipe, previewed as that recipe.
    assert set(calls[-1][1]) == {"recipe", "recipe_id"}
    assert calls[-1][1]["recipe_id"] == "1" * 32
    assert calls[-1][1]["recipe"]["rule"]["bpm_min"] == 130
    assert not any(name.endswith(".save") for name, _ in calls)
    qtbot.waitUntil(lambda: "unsaved" in dialog.status.text())
    assert not dialog.apply_button.isEnabled()


def test_unread_tag_warning_names_its_button_and_keeps_it_on_screen_when_narrow(
    qtbot: QtBot,
) -> None:
    """0.9.7: the warning says which button reads the tags, and the button stays visible
    inside a narrow window."""

    recipe = {"recipe_id": "1" * 32, "name": "Rock in F minor", "rule": {"musical_key": "Fm"}}
    calls: list[tuple[str, Any]] = []
    preview = {"status": "blocked", "unindexed": 59103, "confirmation_id": None}
    service = _recipe_service([recipe], preview, calls)
    dialog = PlexPlaylistsDialog(lambda: cast("AutomationService", service))
    dialog.setStyleSheet(stylesheet_for_theme("light", "medium"))
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.recipe.count() == 1)
    dialog.recipe.setCurrentIndex(0)
    qtbot.waitUntil(dialog.preview_button.isEnabled)
    narrowest = dialog.minimumSizeHint().width()
    qtbot.mouseClick(dialog.preview_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(dialog.read_button.isVisible)
    button = dialog.read_button.text()
    assert button == "Read BPM, key and mood tags"
    assert button in dialog.warning_text.text()
    assert "59,103" in dialog.warning_text.text()
    # The warning never makes the window wider than it already had to be.
    assert dialog.minimumSizeHint().width() <= narrowest
    arrangements = set()
    for width in (1600, 1150, 900, narrowest):
        dialog.resize(width, 700)
        qtbot.waitUntil(lambda width=width: dialog.width() == width)
        QApplication.processEvents()
        QApplication.processEvents()
        arrangements.add(dialog.warning.button_beside)
        left = dialog.read_button.mapTo(dialog, QPoint())
        assert dialog.read_button.isVisible()
        assert left.x() >= 0
        assert left.x() + dialog.read_button.width() <= dialog.width(), width
        assert dialog.read_button.width() >= dialog.read_button.sizeHint().width(), width
        inside = dialog.read_button.mapTo(dialog.warning, QPoint())
        assert inside.x() + dialog.read_button.width() <= dialog.warning.width(), width
    # Beside the text when there is room, under it when there is not.
    assert arrangements == {True, False}
