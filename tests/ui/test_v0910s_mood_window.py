"""0.9.10: how the window opens the Mood tool, and one whole trip through the real service."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.ui.measuring_pages import settle, tick
from tests.ui.mood_library import read
from tests.unit.automation.mood_songs import mood_library, reading

from beatneat.audio.musical_tags import read_musical_tags
from beatneat.automation import mood_operations
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui import measuring_page as pages
from beatneat.ui.main_window import MainWindow
from beatneat.ui.mood_page import MoodPage
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.tool_catalog import TOOLS_BY_KEY
from beatneat.ui.tools_open_audio import AUDIO_OPENERS


@pytest.fixture(autouse=True)
def _quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pages, "_POLL_MS", 10)
    # Saved readings need no add-on: nothing is measured here.
    monkeypatch.setattr(mood_operations, "mood_addon_available", lambda: False)


@pytest.fixture
def window(qtbot: Any, tmp_path: Path) -> Any:
    created = MainWindow(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3")),
        user_settings=UserSettings(),
        defer_startup_work=True,
    )
    qtbot.addWidget(created)
    yield created
    created.close()


def test_the_catalog_opens_one_mood_page(window: MainWindow, qtbot: Any) -> None:
    AUDIO_OPENERS["mood"](window.tools_wiring)
    page = window.tools_workspace.pages.currentWidget()
    assert isinstance(page, MoodPage)
    assert page._title == TOOLS_BY_KEY["mood"].name == "Mood"
    assert page.job in window.tool_jobs()
    assert not window.tools_workspace.writing
    page.tracks.choose("library")
    settle(qtbot, page)
    # The real service understood which tracks were meant: this Library has none.
    assert page.summary.headline_label.text() == "0 tracks to measure"

    page.back_requested.emit()
    AUDIO_OPENERS["mood"](window.tools_wiring)
    assert window.tools_workspace.pages.currentWidget() is page

    settle(qtbot, page)
    window.tools_workspace.shutdown()
    assert page._closed


def test_review_opens_every_saved_reading_and_back_returns_to_review(
    window: MainWindow, qtbot: Any
) -> None:
    window.navigation.setCurrentRow(Workspace.REVIEW)
    button = window.review_page.review_mood_button
    assert button.text() == "Mood measurements"
    assert not button.isCheckable()

    button.click()
    page = window.tools_workspace.pages.currentWidget()
    assert isinstance(page, MoodPage)
    assert window.navigation.currentRow() == Workspace.TOOLS
    read(qtbot, page)
    assert page.stage == "review" and page.run["arguments"] == {"scope": {"library": True}}

    page.back_requested.emit()
    assert window.navigation.currentRow() == Workspace.REVIEW


def _page(qtbot: Any, service: Any, specs: list[Any]) -> MoodPage:
    class Shared:
        """The one service of this test: the page closes only its own."""

        def __getattr__(self, name: str) -> Any:
            return getattr(service, name)

        def close(self) -> None:
            return None

    page = MoodPage(
        Shared,
        title="Mood",
        help_topic="tool.mood",
        confirm=lambda _parent, spec: specs.append(spec) or True,
        session_factory=service.session_factory,
    )
    qtbot.addWidget(page)
    return page


def test_a_whole_trip_through_the_real_service(qtbot: Any, tmp_path: Path) -> None:
    calm = reading(("Low", 0.92), ("Positive", 0.88), "Calm")
    with mood_library(
        tmp_path,
        {"Lantern": calm, "Tidewater": calm, "Cinder": reading((None, 0.6), ("Negative", 0.9))},
    ) as (service, paths):
        specs: list[Any] = []
        page = _page(qtbot, service, specs)
        page.open_saved()
        read(qtbot, page)
        assert page.group_chips.count("suggested") == 2
        assert sorted(Path(row.key).stem for row in page.model.rows) == ["Lantern", "Tidewater"]

        page.show_view("map")
        read(qtbot, page)
        page.map_view.pick_corner("Calm")
        assert len(page.map_view.picked_songs()) == 2
        page.bar.apply_button.click()
        settle(qtbot, page, lambda: len(page.changes) == 2)
        assert len(specs) == 1
        for name in ("Lantern", "Tidewater"):
            assert read_musical_tags(paths[name], include_mood=True)["mood"] == ("Calm",)
        assert "mood" not in read_musical_tags(paths["Cinder"], include_mood=True)

        read(qtbot, page)
        page.bar.undo_button.click()
        settle(qtbot, page, lambda: not page.changes)
        for name in ("Lantern", "Tidewater"):
            assert "mood" not in read_musical_tags(paths[name], include_mood=True)

        read(qtbot, page)
        page.map_view.pick_corner("Calm")
        page.pane.confirm_pick_button.click()
        settle(qtbot, page)
        read(qtbot, page)
        listed = service.invoke("review.mood.list", {"limit": 10})["items"]
        confirmed = {item["path"]: item["confirmed_energy"] for item in listed}
        assert sorted(value or "" for value in confirmed.values()) == ["", "Low", "Low"]
        page.shutdown()


def _fill(qtbot: Any, page: MoodPage, names: tuple[str, ...]) -> None:
    tick(page, *(f"{name}.mp3" for name in names))
    before = len(page.changes)
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: len(page.changes) == before + len(names))
    read(qtbot, page)


def test_a_later_window_undoes_an_older_fill_and_names_what_stays(
    qtbot: Any, tmp_path: Path
) -> None:
    calm = reading(("Low", 0.92), ("Positive", 0.88), "Calm")
    names = ("Lantern", "Tidewater", "Quiet Hours", "Driftwood")
    with mood_library(tmp_path, dict.fromkeys(names, calm)) as (service, paths):
        specs: list[Any] = []
        page = _page(qtbot, service, specs)
        page.open_saved()
        read(qtbot, page)
        for chosen in (names[:3], names[3:]):
            _fill(qtbot, page, chosen)
        assert [fill.standing for fill in page.fills] == [1, 3]
        page.shutdown()

        # One file of the older fill is undone on its own, another one is edited elsewhere.
        items = service.invoke("library.mood.batch.writes", {"run_id": page.fills[1].run_id})
        receipts = {Path(item["path"]).stem: item["operation_id"] for item in items["items"]}
        service.undo_review_apply(receipts["Lantern"])
        paths["Tidewater"].write_bytes(paths["Tidewater"].read_bytes() + b"later")

        later = _page(qtbot, service, specs)
        later.show()
        read(qtbot, later)
        assert [(fill.standing, fill.written) for fill in later.fills] == [(1, 1), (2, 3)]
        later.bar.undo_button.click()
        later.fill_menu.hide()
        later.fill_menu.actions()[1].trigger()
        settle(qtbot, later, lambda: not later.outcome.isHidden())
        read(qtbot, later)
        text = later.outcome.message_label.text()
        assert text.startswith(
            "Restored 1 file. 1 was undone before. 1 track was left as it is. Tidewater: "
        )
        # The reason comes from the real service, whatever its words are.
        assert len(text.partition("Tidewater: ")[2]) > 10
        assert [(fill.standing, fill.written) for fill in later.fills] == [(1, 1), (1, 3)]
        assert "mood" not in read_musical_tags(paths["Quiet Hours"], include_mood=True)
        assert read_musical_tags(paths["Driftwood"], include_mood=True)["mood"] == ("Calm",)
        later.shutdown()
