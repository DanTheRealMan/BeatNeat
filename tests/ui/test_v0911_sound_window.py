"""0.9.11: the Sound workshop in the window: opened from Tools and Library, on the server that
holds writing."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.ui.measuring_pages import settle
from tests.ui.sound_pages import rest
from tests.ui.test_track_menu_server import (  # noqa: F401
    _LEVELING_SOURCE,
    full_auto_signals,
    media_refreshes,
    playlist_models,
    selected_fingerprints,
    verified_menu_window,
)

from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.domain.sound_chain import LoudnessStep, SoundPlace, StepKind
from beatneat.ui import tools_open_audio
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.sound_steps import SoundSteps
from beatneat.ui.sound_trim import SoundTrim
from beatneat.ui.sound_workshop import SoundLeveling
from beatneat.ui.tool_catalog import TOOLS_BY_KEY
from beatneat.ui.tool_server_service import ToolServerService


@pytest.fixture
def session_factory(tmp_path: Path) -> SessionFactory:
    return create_session_factory(create_database(tmp_path / "state.sqlite3"))


def test_back_leads_to_where_the_workshop_was_opened(
    qtbot: Any, session_factory: SessionFactory
) -> None:
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    try:
        window.navigation.setCurrentRow(Workspace.TOOLS)
        tools = window.tools_workspace
        tools.rows["sound_workshop"].open_button.click()
        shop = tools._sound_workshop
        assert shop is not None and shop.head.shows_goals
        rest(qtbot, shop)
        assert isinstance(tools.pages.currentWidget(), SoundSteps)
        shop.head.goal_cards["even"].click()
        page = tools.pages.currentWidget()
        assert isinstance(page, SoundLeveling) and page is shop.page
        assert page.header.back_button.text() == "Back to Tools"
        page.header.back_button.click()
        assert tools.pages.currentIndex() == 0

        # From Library, and then from page to page: Back still leads to Library.
        tools_open_audio.open_sound_workshop(
            window.tools_wiring, Workspace.LIBRARY, step=StepKind.SAVE
        )
        assert tools.pages.currentWidget() is shop.steps
        for change in (shop.head.remove_step, shop.head.add_step):
            change(StepKind.SAVE)
        shop.head.add_step(StepKind.TONE)
        shop.start(shop.head.goal_cards["even"].goal)
        page = tools.pages.currentWidget()
        assert page is shop.page and isinstance(page, SoundLeveling)
        assert page.header.back_button.text() == "Back to Library"
        rest(qtbot, shop)
        page.header.back_button.click()
        assert window.navigation.currentRow() == Workspace.LIBRARY
        # Each page's job is in the activity strip.
        assert {"sound_workshop", "sound_leveling"} <= {job.key for job in window.tool_jobs()}
    finally:
        window.close()


def test_the_three_older_tools_are_the_workshop_with_their_step(
    qtbot: Any, session_factory: SessionFactory
) -> None:
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    try:
        window.navigation.setCurrentRow(Workspace.TOOLS)
        tools, wiring = window.tools_workspace, window.tools_wiring
        for key, step, kind in (
            ("lossless", StepKind.SAVE, SoundSteps),
            ("audio_leveling", StepKind.LOUDNESS, SoundLeveling),
            ("audio_trim", StepKind.CUT, SoundTrim),
            ("lossless", StepKind.SAVE, SoundSteps),
        ):
            tools._finder.setText(TOOLS_BY_KEY[key].name)
            assert tools.list_page.results.matches[0].opens == key
            tools.rows["sound_workshop"].open_button.click()
            shop = tools._sound_workshop
            page = tools.pages.currentWidget()
            assert shop is not None and shop.page is page and isinstance(page, kind), key
            assert shop.chain.kinds == (step,) and not shop.head.shows_goals
            assert page.header.title_label.text() == "Sound workshop"
            assert page.scope.isAncestorOf(shop.head) and shop.head.isVisibleTo(page)
            page.header.back_button.click()
            assert tools.pages.currentIndex() == 0
        assert shop.steps.listening is not None, "before and after can be heard"

        # The search for Loudness tags chooses tags, whatever Settings says.
        window._user_settings = window._user_settings.model_copy(
            update={"audio_leveling_method": "mp3"}
        )
        tools.open_tool("audio_leveling_tags")
        leveling = tools.pages.currentWidget()
        assert isinstance(leveling, SoundLeveling) and leveling.choices.method == "tags"
        loudness = shop.chain.find(LoudnessStep)
        assert loudness is not None and loudness.method == "tags"

        for opened, kind in (
            (wiring.open_format_conversion_from_library, SoundSteps),
            (wiring.open_audio_leveling_from_library, SoundLeveling),
        ):
            window.navigation.setCurrentRow(Workspace.LIBRARY)
            opened()
            page = tools.pages.currentWidget()
            assert isinstance(page, kind)
            assert page.header.back_button.text() == "Back to Library"
            page.header.back_button.click()
            assert window.navigation.currentRow() == Workspace.LIBRARY
        jobs = {job.key for job in window.tool_jobs()}
        assert {"sound_workshop", "sound_leveling", "audio_trim"} <= jobs
        assert not {"format_conversion", "audio_leveling"} & jobs
    finally:
        window.close()


def test_a_single_explicit_song_stays_selected_across_workshop_shortcuts(
    qtbot: Any, session_factory: SessionFactory, tmp_path: Path
) -> None:
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    paths = (tmp_path / "track.flac",)
    try:
        for key in ("lossless", "audio_leveling", "audio_trim"):
            window.navigation.setCurrentRow(Workspace.LIBRARY)
            window.tools_wiring.open_for_files(key, paths)
            shop = window.tools_workspace._sound_workshop
            assert shop is not None
            scope = shop.page.tracks
            assert scope.value == "paths", key
            assert scope.selected == paths, key
            shop.page.header.back_button.click()
            assert window.navigation.currentRow() == Workspace.LIBRARY
    finally:
        window.close()


@pytest.mark.allow_loopback
@pytest.mark.parametrize("verified_menu_window", ["audio_tools"], indirect=True)
def test_check_preview_and_recipes_run_on_the_server_that_holds_writing(
    qtbot: Any,
    verified_menu_window: MainWindow,  # noqa: F811
    tmp_path: Path,
) -> None:
    window = verified_menu_window
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    model = window.inventory_model
    qtbot.waitUntil(lambda: model.rowCount() >= 4, timeout=12_000)
    row = next(
        i for i in range(model.rowCount()) if model.record_at(i).path.name == _LEVELING_SOURCE
    )
    source = model.record_at(row).path
    before = source.read_bytes()
    window.library_page.inventory_table.selectRow(row)
    tools_open_audio.open_sound_workshop(window.tools_wiring, Workspace.LIBRARY, step=StepKind.SAVE)
    shop = window.tools_workspace._sound_workshop
    assert shop is not None
    rest(qtbot, shop)
    page = shop.steps
    folder = tmp_path / "Car"
    folder.mkdir()
    shop.head.add_step(StepKind.LOUDNESS)
    place = page.place_settings
    place.place.setCurrentIndex(place.place.findData(SoundPlace.MIRROR_TREE.value))
    place.folder.setText(str(folder))
    place._chosen()
    rest(qtbot, shop)
    assert isinstance(page._service, ToolServerService), page.outcome.message_label.text()
    assert page.summary.check_button.isEnabled(), page.summary.note_label.text()

    asked: list[Any] = []
    page._confirm = lambda _parent, spec: bool(asked.append(spec))
    page.summary.check_button.click()
    settle(qtbot, page, lambda: page.has_readings)
    assert [row.key for row in page.chosen] == [str(source)], page.outcome.message_label.text()
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: bool(asked) or page.outcome.isVisible())
    assert asked and asked[0].title == "Save 1 new file?", page.outcome.message_label.text()
    assert Path(asked[0].rows[0].tooltip.rpartition(" → ")[2]).is_relative_to(folder)
    assert source.read_bytes() == before and not any(folder.iterdir()), "a no writes nothing"

    shop._ask_name = lambda _parent, _suggestion: "Synthetic recipe"
    shop.head.recipe_wanted.emit("save")
    rest(qtbot, shop)
    assert [recipe.name for recipe in shop._recipes] == ["Synthetic recipe"]
