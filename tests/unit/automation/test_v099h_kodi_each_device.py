"""0.9.9: each Kodi has its own last answer. One table: what each of two devices answered x how
they were asked x every place that shows it. One device never speaks for the other, and all is
well only when both answered. Every name is made up."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.fake_kodi import FakeKodi
from tests.ui.tool_pages import idle, open_page
from tests.unit.application.test_kodi_library import FAST, SERVER_ROOT, Password

from beatneat.application.kodi_follow_up import KodiFollowUp
from beatneat.application.media_server_health import (
    MediaServerHealth,
    read_media_server_health,
    save_media_server_health,
)
from beatneat.automation.kodi_operations import KodiOperations
from beatneat.automation.media_server_programs import MediaServerPrograms
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui import review_messages as words
from beatneat.ui.media_servers_page import MediaServersHome

pytestmark = pytest.mark.allow_loopback
NAMES = ("Den", "Attic")


class _World:
    """Two Kodis over one database, and the health records in a folder of the test."""

    def __init__(self, root: Path, fakes: list[FakeKodi]) -> None:
        self.root, self.fakes = root, fakes
        self.database = create_database(root / "inventory.sqlite3")
        factory = create_session_factory(self.database)
        mappings = [{"local_root": str(root / "Music"), "server_root": SERVER_ROOT}]
        self.values: dict[str, Any] = {
            "kodi_update_mode": "on_request",
            "media_server_kodi": [
                {
                    "enabled": True,
                    "name": name,
                    "url": fake.url,
                    "username": "kodi",
                    "mappings": mappings,
                }
                for name, fake in zip(NAMES, fakes, strict=True)
            ],
        }
        follow_up = KodiFollowUp(
            factory, self.settings, credentials=Password(), pace=lambda _rate: None, timing=FAST
        )
        self.kodi = KodiOperations(
            factory, self.settings, health_data_directory=root, follow_up=follow_up
        )
        self.programs = MediaServerPrograms(None, self.kodi, None)

    def settings(self) -> UserSettings:
        return UserSettings.model_validate(self.values)

    def test_kodi(self, *, device: str | None = None) -> dict[str, Any]:
        return self.kodi.test(device)

    def media_servers_waiting(self) -> dict[str, Any]:
        return self.programs.waiting()

    def states(self) -> dict[str, str]:
        found = read_media_server_health(self.settings(), self.root, each_device=True)
        return {item.device: item.state for item in found}

    def together(self) -> MediaServerHealth:
        (one,) = read_media_server_health(self.settings(), self.root)
        return one


@pytest.fixture
def world(tmp_path: Path) -> Iterator[_World]:
    fakes = [FakeKodi().start(), FakeKodi().start()]
    fakes[1].library.add(f"{SERVER_ROOT}/A/01.mp3")  # each has a library of its own
    built = _World(tmp_path, fakes)
    try:
        yield built
    finally:
        built.database.dispose()
        for fake in fakes:
            fake.close()


def _both(world: _World) -> None:
    for name in NAMES:
        world.kodi.test(name)


def _tick(world: _World) -> None:
    """The retry asks the devices only while something waits."""

    follow_up = world.kodi.follow_up
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(follow_up, "waiting", lambda: {"items": [{}], "change_count": 0})
        world.kodi.retry_tick()


ASKED: dict[str, tuple[Callable[[_World], None], tuple[str, ...]]] = {
    # How they are asked, and who.
    "nobody": (lambda _world: None, ()),
    "test of the first": (lambda world: world.kodi.test("Den"), ("Den",)),
    "test of the second": (lambda world: world.kodi.test("Attic"), ("Attic",)),
    "test without a name": (lambda world: world.kodi.test(), ("Den",)),
    "check of the second": (lambda world: world.kodi.check("Attic"), ("Attic",)),
    "both tested": (_both, NAMES),
    "the hourly retry": (_tick, NAMES),
}


@pytest.mark.parametrize("off", [(), ("Den",), ("Attic",), NAMES])
@pytest.mark.parametrize("how", ASKED)
def test_each_device_speaks_for_itself_only(
    qtbot: Any, world: _World, how: str, off: tuple[str, ...]
) -> None:
    ask, asked = ASKED[how]
    for name, fake in zip(NAMES, world.fakes, strict=True):
        if name in off:
            fake.close()
    ask(world)
    states = world.states()
    for name in NAMES:
        if name not in asked:
            assert states[name] == "unknown"
        elif name in off:
            assert states[name] == "not_answering"
        else:
            assert states[name] in {"ok", "clear", "waiting", "checked"}
    well = set(asked) == set(NAMES) and not off

    # Home and the refresh: one line for Kodi, and it is never well while one isn't.
    one = world.together()
    assert (one.checked_at is not None and one.state in {"ok", "clear", "waiting"}) is well
    failed = [name for name in NAMES if name in asked and name in off]
    unasked = [name for name in NAMES if name not in asked]
    assert one.device == ("" if well else ", ".join(failed or unasked))

    # The Overview has a row per device. 0.9.10: it asks each of them itself, whoever was asked
    # before, and one that is off never ends as all clear.
    home = MediaServersHome(
        lambda _service: read_media_server_health(world.settings(), world.root, each_device=True)
    )
    page, _specs = open_page(qtbot, world, home)
    page.audit_button.click()
    idle(qtbot, page, lambda: page._audit_summary is not None)
    assert (page.headline_label.text() == words.SERVERS_NOTHING()) is (not off)
    assert (page.left_open.unread, page.left_open.unsolved) == (len(off), 0)
    for name in off:
        assert name in page.note_label.text()
    assert [row.key for row in page.rows] == [f"Kodi \u00b7 {name}" for name in NAMES]


def test_a_later_answer_of_one_leaves_the_other_s(world: _World) -> None:
    world.fakes[0].close()
    _both(world)
    assert world.states()["Den"] == "not_answering"
    world.kodi.test("Attic")
    assert world.states()["Den"] == "not_answering" and world.together().device == "Den"
    # Nobody was asked: a write that left nothing for Kodi changes no answer.
    world.kodi.save_health("clear")
    assert world.states()["Den"] == "not_answering" and world.together().device == "Den"


@pytest.mark.parametrize("asked", ["Den", "den", None])
def test_a_connection_that_works_keeps_what_only_the_check_sees(
    world: _World, asked: str | None
) -> None:
    """Kodi scans at its start: a test of the connection doesn't look at that setting."""

    _both(world)
    world.kodi.save_health("startup_scan", device="Den")
    assert world.kodi.test(asked)["status"] == "ok" == world.kodi.test("Attic")["status"]
    assert world.states() == {"Den": "startup_scan", "Attic": "clear"}
    world.kodi.check("Den")  # it looks, and the setting is off now
    assert world.states() == dict.fromkeys(NAMES, "clear")


def test_a_new_or_replaced_device_was_not_asked_yet(world: _World) -> None:
    _both(world)
    assert world.together().state in {"ok", "clear"}
    world.values["media_server_kodi"][1]["url"] = "http://127.0.0.1:1"
    assert world.states() == {"Den": "clear", "Attic": "unknown"}
    assert (world.together().state, world.together().device) == ("unknown", "Attic")
    # With that one off again, the first still has its own answer.
    world.values["media_server_kodi"][1]["enabled"] = False
    assert world.together().state == "clear" and world.together().device == ""


@pytest.mark.parametrize("state", ["startup_scan", "not_answering", "failed"])
def test_a_job_that_fails_after_its_devices_answered_is_never_well(
    world: _World, state: str
) -> None:
    _both(world)
    client = world.kodi.follow_up
    client.connect(client.device("Attic"))
    world.kodi.save_health(state)
    assert world.states() == {"Den": "clear", "Attic": state}
    assert (world.together().state, world.together().device) == (state, "Attic")
    # Nobody knows which one it was: both.
    save_media_server_health(world.root, world.settings(), {"kodi": {"status": state}})
    assert world.states() == dict.fromkeys(NAMES, state)
