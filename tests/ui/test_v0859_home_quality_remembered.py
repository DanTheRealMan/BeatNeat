"""Library quality's Show N fold is remembered across restarts.

It is interface state (``ui-home-v1``), not a setting: saved through the UI-state repository,
off the GUI thread in the desktop application, and read once when Home is built.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.models import AppSettingModel
from beatneat.db.ui_state_repository import (
    HOME_INTERFACE_KEY,
    HomeInterfaceState,
    HomeInterfaceStateRepository,
)
from beatneat.ui.home_workspace import HomeWorkspace
from beatneat.ui.main_window import MainWindow


def _factory(tmp_path: Path) -> SessionFactory:
    return create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


def test_the_document_round_trips_and_reads_defaults_when_malformed(tmp_path: Path) -> None:
    factory = _factory(tmp_path)
    with factory() as session:
        assert HomeInterfaceStateRepository(session).load() == HomeInterfaceState()
    with factory.begin() as session:
        HomeInterfaceStateRepository(session).save(HomeInterfaceState(quality_details_open=True))
    with factory() as session:
        assert HomeInterfaceStateRepository(session).load().quality_details_open is True
    for broken in ("not json", "[1, 2]", '{"quality_details_open": "yes"}'):
        with factory.begin() as session:
            model = session.get(AppSettingModel, HOME_INTERFACE_KEY)
            assert model is not None
            model.value = broken
        with factory() as session:
            assert HomeInterfaceStateRepository(session).load() == HomeInterfaceState()


def test_home_hands_the_remembered_fold_to_the_card_when_it_is_built(qtbot: Any) -> None:
    home = HomeWorkspace()
    qtbot.addWidget(home)
    toggled: list[bool] = []
    home.quality_details_toggled.connect(toggled.append)
    home.set_quality_details_open(True)
    # The card is built on its first line; it opens already unfolded.
    home.set_paths_line(None, checked=True)
    assert home.health_panel.quality.details_open
    assert toggled == []
    home.health_panel.quality.toggle_details()
    assert toggled == [False] and not home.health_panel.quality.details_open
    home.set_quality_details_open(True)
    assert home.health_panel.quality.details_open


def test_show_n_survives_a_restart(qtbot: Any, tmp_path: Path) -> None:
    factory = _factory(tmp_path)
    first = MainWindow(factory)
    qtbot.addWidget(first)
    first.shell.home.set_paths_line(None, checked=True)
    quality = first.shell.home.health_panel.quality
    assert not quality.details_open
    quality.toggle_details()
    assert quality.details_open
    with factory() as session:
        assert HomeInterfaceStateRepository(session).load().quality_details_open is True
    first.close()

    second = MainWindow(factory)
    qtbot.addWidget(second)
    assert second.shell.home_interface.state.quality_details_open is True
    second.shell.home.set_paths_line(None, checked=True)
    assert second.shell.home.health_panel.quality.details_open
    # Folded again, the next start opens folded.
    second.shell.home.health_panel.quality.toggle_details()
    with factory() as session:
        assert HomeInterfaceStateRepository(session).load().quality_details_open is False


def test_the_desktop_reads_and_saves_off_the_gui_thread(qtbot: Any, tmp_path: Path) -> None:
    factory = _factory(tmp_path)
    with factory.begin() as session:
        HomeInterfaceStateRepository(session).save(HomeInterfaceState(quality_details_open=True))
    window = MainWindow(factory, defer_startup_work=True)
    qtbot.addWidget(window)
    store = window.shell.home_interface
    qtbot.waitUntil(lambda: store.state.quality_details_open, timeout=10_000)
    window.shell.home.set_paths_line(None, checked=True)
    quality = window.shell.home.health_panel.quality
    assert quality.details_open
    quality.toggle_details()

    def saved() -> bool:
        with factory() as session:
            return HomeInterfaceStateRepository(session).load().quality_details_open is False

    qtbot.waitUntil(saved, timeout=10_000)
