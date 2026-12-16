"""Running and next: status and actions.

* Times are in the user's Windows short time format, like the rest of Home.
* How long an interrupted run stays listed is the Advanced setting Interrupted runs on Home
  (``home_interrupted_run_days``, 14 days by default), a display preference of this computer.
* Dismiss hides a paused run that can't be cancelled from Home only; the run is untouched and the
  choice is interface state, saved off the GUI thread.
"""

from __future__ import annotations

import json
import socket
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

from tests.ui.test_v0859_home_running import _card, _runtime

from beatneat.application import settings_profile
from beatneat.application.home_status import read_home_runtime
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.operation_run_repository import OperationRunRepository
from beatneat.db.ui_state_repository import (
    MAX_DISMISSED_RUNS,
    HomeInterfaceState,
    HomeInterfaceStateRepository,
)
from beatneat.ui.home_running import clock_text, eta_words, server_view
from beatneat.ui.home_settings import HOME_NUMBERS
from beatneat.ui.home_workspace import HomeWorkspace
from beatneat.ui.journal_time import short_time_text
from beatneat.ui.main_window import MainWindow
from beatneat.ui.setting_details import SETTING_DETAILS

PAUSED = "c" * 32


def _paused(**fields: Any) -> Any:
    return _card(
        PAUSED,
        status="paused",
        can_stop=False,
        can_pause=False,
        can_continue=True,
        # 0.8.61: a paused run that can't be cancelled (rare) offers Dismiss instead.
        can_cancel=False,
        name="Measuring loudness",
        **fields,
    )


# -- the user's short time ------------------------------------------------------------------------


def test_times_use_the_users_short_time_format() -> None:
    moment = datetime(2026, 11, 27, 15, 5, tzinfo=UTC)
    assert clock_text(moment) == short_time_text(moment)
    words = eta_words(600.0, now=moment)
    finish = moment + timedelta(seconds=600)
    assert words.endswith(f"done around {short_time_text(finish)}")


def test_a_paused_run_says_when_it_paused_in_the_short_format(qtbot: Any) -> None:
    home = HomeWorkspace()
    qtbot.addWidget(home)
    home.resize(1366, 1400)
    home.show()
    paused_at = datetime.now(UTC) - timedelta(minutes=5)
    home.set_runtime(_runtime((_paused(updated_at=paused_at.isoformat()),)))
    card = home.running_panel.card(f"run:{PAUSED}")
    assert card is not None
    assert f"paused {short_time_text(paused_at)}" in card.count_label.full_text()


# -- the interrupted-run window -------------------------------------------------------------------


def test_the_window_is_an_advanced_display_setting_with_an_informational() -> None:
    assert UserSettings().home_interrupted_run_days == 14
    assert "home_interrupted_run_days" in {row[0] for row in HOME_NUMBERS}
    details = SETTING_DETAILS["home_interrupted_run_days"]
    assert details.decides and details.default.startswith("14 days")
    # A display preference of this computer: never in a profile, and v101's list still reads.
    assert "home_interrupted_run_days" in settings_profile._LOCAL_DISPLAY_FIELDS
    assert "home_interrupted_run_days" not in settings_profile._PORTABLE_FIELDS
    assert "home_interrupted_run_days" not in settings_profile.V0859_PROFILE_FIELDS
    document = settings_profile.SettingsProfileService.portable_document(UserSettings())
    assert "home_interrupted_run_days" not in document["settings"]


def _interrupted(tmp_path: Path, days_ago: int) -> tuple[Path, Any, str]:
    database = tmp_path / "data" / "inventory.sqlite3"
    database.parent.mkdir(parents=True, exist_ok=True)
    factory = create_session_factory(create_database(database))
    run_id = uuid4().hex
    stamp = (datetime.now(UTC) - timedelta(days=days_ago)).isoformat()
    with factory.begin() as session:
        repository = OperationRunRepository(session.connection())
        repository.insert(
            run_id=run_id,
            operation="library.checkup.run",
            lane=None,
            status="running",
            transport="desktop",
            arguments={},
            items=(),
            owner=f"{socket.gethostname()}:999999:x",
            owner_process_id=999_999,
            progress={"done": 2, "total": 9},
        )
        repository.update(run_id, status="interrupted", now=stamp, finished_at=stamp)
    return database, factory, run_id


def test_the_setting_decides_how_long_an_interrupted_run_is_listed(tmp_path: Path) -> None:
    database, factory, run_id = _interrupted(tmp_path, days_ago=10)
    listed = read_home_runtime(factory, UserSettings(), database)
    assert run_id in {card.run_id for card in listed.runs}
    shorter = read_home_runtime(factory, UserSettings(home_interrupted_run_days=7), database)
    assert run_id not in {card.run_id for card in shorter.runs}


# -- Dismiss --------------------------------------------------------------------------------------


def test_a_failed_measurement_offers_dismiss_even_when_it_cannot_continue() -> None:
    failed = replace(_paused(), status="failed", operation="library.tempo_key.batch.measure")
    assert server_view(replace(failed, can_continue=False)).can_dismiss
    ready = server_view(replace(failed, can_continue=True))
    assert ready.can_dismiss and ready.can_continue


def test_only_paused_runs_that_cant_be_cancelled_offer_dismiss() -> None:
    assert server_view(_paused()).can_dismiss
    assert server_view(replace(_paused(), status="interrupted")).can_dismiss
    assert not server_view(_card(PAUSED, status="paused", can_cancel=True)).can_dismiss
    assert not server_view(_card(PAUSED)).can_dismiss  # running
    assert not server_view(_card(PAUSED, status="queued")).can_dismiss


def test_dismiss_hides_the_run_from_home_only(qtbot: Any) -> None:
    home = HomeWorkspace()
    qtbot.addWidget(home)
    home.resize(1366, 1400)
    home.show()
    controls: list[tuple[object, str]] = []
    dismissed: list[str] = []
    home.run_control_requested.connect(lambda card, action: controls.append((card, action)))
    home.run_dismissed.connect(dismissed.append)
    home.set_runtime(_runtime((_paused(), _card("d" * 32))))
    card = home.running_panel.card(f"run:{PAUSED}")
    assert card is not None
    assert card.dismiss_button.isVisibleTo(card)
    assert "kept" in card.dismiss_button.toolTip()
    running = home.running_panel.card(f"run:{'d' * 32}")
    assert running is not None and not running.dismiss_button.isVisibleTo(running)
    card.dismiss_button.click()
    assert dismissed == [PAUSED]
    assert controls == []  # nothing is sent to the run
    assert PAUSED not in {view.run_id for view in home.running_views()}
    # The same run running again shows again.
    home.set_runtime(_runtime((replace(_paused(), status="running", can_cancel=True),)))
    assert PAUSED in {view.run_id for view in home.running_views()}


def test_dismissed_runs_are_remembered_across_restarts(qtbot: Any, tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    first = MainWindow(factory)
    qtbot.addWidget(first)
    first.shell.home.dismiss_run(PAUSED)
    with factory() as session:
        assert HomeInterfaceStateRepository(session).load().dismissed_runs == (PAUSED,)
    first.close()

    second = MainWindow(factory)
    qtbot.addWidget(second)
    assert PAUSED in second.shell.home.dismissed_runs
    second.shell.home.set_runtime(_runtime((_paused(),)))
    assert PAUSED not in {view.run_id for view in second.shell.home.running_views()}


def test_the_desktop_saves_a_dismiss_off_the_gui_thread(qtbot: Any, tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(factory, defer_startup_work=True)
    qtbot.addWidget(window)
    window.shell.home.dismiss_run(PAUSED)

    def saved() -> bool:
        with factory() as session:
            return PAUSED in HomeInterfaceStateRepository(session).load().dismissed_runs

    qtbot.waitUntil(saved, timeout=10_000)


def test_the_document_keeps_valid_run_ids_and_the_newest_ones(tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    ids = tuple(f"{index:032x}" for index in range(MAX_DISMISSED_RUNS + 5))
    with factory.begin() as session:
        HomeInterfaceStateRepository(session).save(HomeInterfaceState(dismissed_runs=ids))
    with factory() as session:
        kept = HomeInterfaceStateRepository(session).load().dismissed_runs
    assert kept == ids[-MAX_DISMISSED_RUNS:]
    from beatneat.db.models import AppSettingModel
    from beatneat.db.ui_state_repository import HOME_INTERFACE_KEY

    with factory.begin() as session:
        model = session.get(AppSettingModel, HOME_INTERFACE_KEY)
        assert model is not None
        model.value = json.dumps({"dismissed_runs": ["ok_1", "../bad", 7, "ok_1"]})
    with factory() as session:
        assert HomeInterfaceStateRepository(session).load().dismissed_runs == ("ok_1",)


def test_a_run_cards_note_shows_on_its_item() -> None:
    # 0.8.64 review (T1013d): why an overnight run waits, or what a running one waits for.
    from beatneat.application.overnight_measure import USER_PAUSE_NOTE

    paused = replace(_paused(), note=USER_PAUSE_NOTE)
    assert server_view(paused).detail == USER_PAUSE_NOTE
    # What the run reports doing comes first.
    assert server_view(paused, current="Reading the share").detail == "Reading the share"
    assert server_view(_paused()).detail == ""
