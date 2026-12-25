"""Home after a JRiver playlist repair that didn't end well (0.9.9).

Home reads what was saved last. It never says "Clear, Nothing waiting" while the Overview names a
playlist that misses songs: not after a repair or an Undo that stopped, was cancelled or was killed,
and not after the hourly retry. Once nothing is left, it says so. Every name is made up.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_jriver_playlist_repair import Repair
from tests.unit.automation.test_v099h_jriver_cut_off import (  # noqa: F401
    REBUILD,
    _cut,
    _keys,
    _run,
    _two,
    _well,
    fake,
    repair,
    verified,
)

from beatneat.application.home_status import read_home_provider_health
from beatneat.application.media_server_health import read_media_server_health
from beatneat.automation.jriver_operations import JRiverOperations
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings
from beatneat.providers import media_server_jriver as jriver
from beatneat.ui.home_configuration import _media_rows

pytestmark = [pytest.mark.allow_loopback, pytest.mark.usefixtures("jriver_verified_fake_build")]


class _Home:
    """JRiver's operations over the repair's own follow-up, and Home's row about it."""

    def __init__(self, repair: Repair, folder: Path) -> None:  # noqa: F811
        self.repair, self.folder = repair, folder
        self.operations = JRiverOperations(
            repair.world.engine._factory,
            self.settings,
            health_data_directory=folder,
            follow_up=repair.world.engine,
        )
        self.operations.save_health("clear")

    def settings(self) -> UserSettings:
        return UserSettings.model_validate(self.repair.world.settings)

    def state(self) -> str:
        (health,) = read_media_server_health(self.settings(), self.folder)
        return health.state

    def row(self) -> tuple[str, str]:
        rows: list[Any] = []
        providers = read_home_provider_health(self.settings(), self.folder)
        _media_rows(rows, providers, 0, datetime.now(UTC))
        row = next(row for row in rows if row.label == "JRiver")
        return row.state, row.detail

    def cancel(self, confirmation: str, sent: dict[str, Any]) -> None:
        """As the run's Cancel does: in its own transaction."""

        with self.repair.world.engine._factory() as session:
            receipt = self.operations.discard_send(
                session.connection(), {"confirmation_id": confirmation}, dict(sent)
            )
            session.commit()
        assert receipt["status"] == "cancelled"


CLEAR = ("Clear", "Nothing waiting")


def _nothing_queued(repair: Repair) -> None:  # noqa: F811
    """Without the removed copy's old entry, which waits after a repair."""

    engine = repair.world.engine
    for entry in engine.journal.open_entries(engine.view().scope):
        engine.journal.cancel_open(entry)


@pytest.fixture
def home(repair: Repair, tmp_path: Path) -> _Home:  # noqa: F811
    found = _Home(repair, tmp_path)
    assert found.row() == CLEAR
    return found


@pytest.mark.parametrize("how", ["repair stopped", "repair cancelled", "undo stopped"])
@pytest.mark.parametrize("mode", ["on_request", "with_apply"])
def test_home_never_says_clear_while_a_playlist_is_short(
    home: _Home,
    monkeypatch: pytest.MonkeyPatch,
    how: str,
    mode: str,
) -> None:
    own, world = home.repair, home.repair.world
    world.settings["jriver_update_mode"] = mode
    before, _after, second = _two(own)
    if how == "undo stopped":
        confirmation, sent = _run(own)
        _cut(monkeypatch, second, 1)
        assert own.engine.undo(sent["operation_id"])["status"] == "stopped"
    else:
        _cut(monkeypatch, second, 1)
        confirmation, sent = _run(own)
        if how == "repair cancelled":
            home.cancel(confirmation, sent)
    assert world.engine.waiting()["unfinished_playlists"] == ["Second"]
    waits = ("Waiting", "1 change waiting to be sent")
    assert home.row() == waits
    home.operations.test()  # JRiver answers well
    assert home.row() == waits
    if how == "repair cancelled":  # nothing is left to send by itself
        assert home.operations.retry_tick() == {"status": "waiting"}
        assert home.row() == waits
    _well(monkeypatch)
    # Its Undo fills the playlist: now nothing is left.
    assert own.engine.undo(sent["operation_id"])["status"] == "undone"
    assert _keys(own) == before
    _nothing_queued(own)
    home.operations.retry_tick()
    assert home.row() == CLEAR


@pytest.mark.parametrize("undo", [False, True])
def test_a_killed_program_leaves_home_waiting(
    home: _Home, monkeypatch: pytest.MonkeyPatch, undo: bool
) -> None:
    """What Home reads at the next start was saved before the first write."""

    own, seen = home.repair, []
    _two(own)

    def rebuild(self: Any, playlist_id: int, *arguments: Any, **options: Any) -> None:
        seen.append(home.state())
        REBUILD(self, playlist_id, *arguments, **options)

    sent = _run(own)[1] if undo else {}
    if undo:
        _nothing_queued(own)
        home.operations.save_health("clear")
        assert home.row() == CLEAR
    monkeypatch.setattr(jriver.JRiverClient, "rebuild_playlist", rebuild)
    if undo:
        own.engine.undo(sent["operation_id"])
        assert home.row() == CLEAR
    else:
        _run(own)
    assert seen == ["waiting", "waiting"]


@pytest.mark.parametrize("short", [False, True])
def test_the_cancel_of_a_stopped_repair_says_what_is_left(
    home: _Home, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, short: bool
) -> None:
    """Through the service's own Cancel of the run."""

    own, factory = home.repair, home.repair.world.engine._factory
    _before, after, second = _two(own)
    first = next(iter(after))
    if short:
        _cut(monkeypatch, second, 1)
    confirmation = own.engine.preview()["confirmation_id"]
    own.engine.execute(
        confirmation_id=confirmation,
        is_cancelled=lambda: not short and _keys(own)[first] == after[first],
    )
    assert home.state() == "waiting"  # it can go on
    service = AutomationService(
        paths=AppPaths(
            tmp_path, tmp_path / "cache", tmp_path / "logs", tmp_path / "inventory.sqlite3"
        ),
        engine=factory.kw["bind"],
        session_factory=factory,
    )
    service.media_server_operations.jriver = home.operations
    discard = service.operation_runs._discard_hooks["media_servers.jriver.playlists.repair.execute"]
    with factory.kw["bind"].begin() as connection:
        assert discard(connection, {"confirmation_id": confirmation}, {})["status"] == "cancelled"
    assert own.world.engine.waiting()["unfinished_playlists"] == (["Second"] if short else [])
    assert home.state() == ("waiting" if short else "clear")


def test_a_refused_repair_and_a_named_problem_leave_home_as_it_was(
    home: _Home, monkeypatch: pytest.MonkeyPatch
) -> None:
    own = home.repair
    _before, _after, second = _two(own)
    confirmation = own.engine.preview()["confirmation_id"]
    own.world.fake.playlists[second].keys.append(own.world.fake.playlists[second].keys[0])
    with pytest.raises(ValueError):
        own.engine.execute(confirmation_id=confirmation)
    assert home.row() == CLEAR
    home.operations.save_health("tag_settings")
    _cut(monkeypatch, second, 1)
    _run(own)
    assert home.state() == "tag_settings"
