"""A JRiver send interrupted by JRiver itself pauses its own run (0.8.64, bus 0108).

Every long job has Start, Pause, Continue and Cancel, and no Stop: a send that JRiver cuts off
(it stops answering, or refuses the sign-in twice in one entry) ends **paused** with a plain
reason, so Activity's and Home's Continue finish it under On request too, and the waiting
preview offers the paused batch. Against the fake MCWS server only.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Any

import pytest
from tests.fake_mcws import FakeMCWS
from tests.unit.application.test_jriver_removed_copies import World, _two_copies, _world

from beatneat.automation.activity import ActivityRegistry
from beatneat.automation.jriver_operations import JRiverOperations
from beatneat.automation.lanes import LanePolicy
from beatneat.automation.media_server_programs import MediaServerPrograms
from beatneat.automation.runs import OperationRunManager, self_paused

pytestmark = [pytest.mark.allow_loopback, pytest.mark.usefixtures("jriver_verified_fake_build")]
OLD = ("A", "01 - Song.mp3")
KEPT = ("A", "01 - Song.flac")
SEND = "media_servers.waiting.send"
STOP_WORD = re.compile(r"\bstop", re.IGNORECASE)


@pytest.fixture
def fake() -> Iterator[FakeMCWS]:
    server = FakeMCWS().start()
    try:
        yield server
    finally:
        server.close()


@pytest.fixture
def world(tmp_path: Path, fake: FakeMCWS) -> Iterator[World]:
    built, database = _world(tmp_path, fake)
    try:
        yield built
    finally:
        database.dispose()


def _queued(world: World) -> tuple[int, dict[str, Any]]:
    _old, kept = _two_copies(world)
    world.remove(OLD, KEPT)
    return kept, world.engine.preview()


def _texts(world: World, follow_up: str) -> list[str]:
    return [event.message for event in world.engine.journal.events(follow_up)]


def test_a_send_jriver_stops_answering_pauses_with_a_plain_reason(
    world: World, fake: FakeMCWS
) -> None:
    kept, preview = _queued(world)
    fake.drop_after_changes = 1  # the rating goes; the connection drops before the plays
    sent = world.engine.send(preview["confirmation_id"])
    assert sent["status"] == "paused" and sent["paused"] is True
    assert sent["stop_reason"] == "jriver_not_answering"
    assert sent["message"] == "JRiver didn't answer; Continue tries again."
    assert self_paused(sent) == "jriver_not_answering"  # the run pauses itself
    follow_up = sent["follow_ups"][0]["follow_up_id"]
    assert not any(STOP_WORD.search(text) for text in _texts(world, follow_up))
    assert world.engine.waiting()["items"][0]["state"] == "paused"
    fake.wait_closed()
    fake.drop_after_changes = None
    fake.reopen()
    # The waiting preview offers the paused batch, with its own confirmation, to Continue.
    offer = world.engine.preview()
    assert offer["status"] == "paused" and offer["confirmation_id"] == preview["confirmation_id"]
    assert [line["action"] for line in offer["lines"]] == ["carry"]
    assert offer["headline"] == "JRiver: 1 change paused. Continue sends it."
    assert not STOP_WORD.search(offer["headline"])
    continued = world.engine.send(offer["confirmation_id"], continuing=True)
    assert continued["status"] == "completed"
    entry = fake.entries[kept]
    assert (entry.rating, entry.plays, entry.last_played) == (4, 12, 1_600_000_000)
    assert world.engine.preview()["status"] == "no_changes"


def test_a_sign_in_refused_twice_pauses_with_its_own_reason(world: World, fake: FakeMCWS) -> None:
    fake.everyone_can_read = True
    _kept, preview = _queued(world)
    fake.anonymous_login_before_change = [1, 1]
    sent = world.engine.send(preview["confirmation_id"])
    assert sent["status"] == "paused" and sent["stop_reason"] == "jriver_sign_in_refused"
    assert sent["message"] == "JRiver refused the sign-in twice; Continue tries again."
    follow_up = sent["follow_ups"][0]["follow_up_id"]
    assert not any(STOP_WORD.search(text) for text in _texts(world, follow_up))


def test_a_pause_asked_for_is_a_pause_not_a_reason(world: World) -> None:
    _kept, preview = _queued(world)
    sent = world.engine.send(preview["confirmation_id"], is_cancelled=lambda: True)
    assert sent["status"] == "paused" and "stop_reason" not in sent and "paused" not in sent
    follow_up = sent["follow_ups"][0]["follow_up_id"]
    assert _texts(world, follow_up)[-1] == (
        "Paused before the next JRiver entry. Continue picks up here."
    )


def test_continue_while_jriver_still_doesnt_answer_stays_paused(
    world: World, fake: FakeMCWS
) -> None:
    _kept, preview = _queued(world)
    fake.drop_after_changes = 1
    world.engine.send(preview["confirmation_id"])
    fake.wait_closed()
    again = world.engine.send(preview["confirmation_id"], continuing=True)
    assert again["status"] == "paused" and again["stop_reason"] == "jriver_not_answering"


def test_the_programs_preview_offers_jrivers_paused_batch_first(
    world: World, fake: FakeMCWS
) -> None:
    _kept, preview = _queued(world)
    fake.drop_after_changes = 1
    world.engine.send(preview["confirmation_id"])
    fake.wait_closed()
    fake.drop_after_changes = None
    fake.reopen()
    operations = JRiverOperations(
        world.engine._factory, world.engine._settings, follow_up=world.engine
    )
    programs = MediaServerPrograms(operations, None)
    offer = programs.preview()
    assert (offer["status"], offer["server"]) == ("paused", "jriver")
    assert offer["confirmation_id"] == preview["confirmation_id"]
    sent = programs.send(offer["confirmation_id"])
    assert sent["status"] == "completed"


def _until(condition: Callable[[], bool], timeout: float = 15.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.02)
    return bool(condition())


def test_the_send_run_pauses_itself_and_continue_finishes_it(
    world: World, fake: FakeMCWS, tmp_path: Path
) -> None:
    kept, preview = _queued(world)
    operations = JRiverOperations(
        world.engine._factory, world.engine._settings, follow_up=world.engine
    )
    programs = MediaServerPrograms(operations, None)

    def invoke(operation: str, arguments: Mapping[str, Any], *, controls: Any = None) -> Any:
        assert operation == SEND
        return programs.send(
            str(arguments["confirmation_id"]), **dict(controls.hooks("media_server_send"))
        )

    effects = {SEND: "writes database", "operations.runs.submit": "writes media and database"}
    manager = OperationRunManager(
        engine=world.engine._factory.kw["bind"],
        activity=ActivityRegistry(effects=effects, lanes=LanePolicy()),
        invoke=invoke,
        catalog=lambda: frozenset(effects),
        retention_days=lambda: 30,
        flush_seconds=0.02,
    )
    manager.serve()
    try:
        fake.drop_after_changes = 1
        run_id = manager.submit(
            SEND, {"confirmation_id": preview["confirmation_id"]}, transport="http"
        )["run_id"]
        assert _until(lambda: manager.document(run_id)["status"] == "paused")
        paused = manager.document(run_id)
        assert paused["stop_reason"] == "jriver_not_answering", paused
        assert not STOP_WORD.search(str((paused.get("result") or {}).get("message")))
        fake.wait_closed()
        fake.drop_after_changes = None
        fake.reopen()
        continued = manager.resume(run_id)
        follow = continued.get("run_id") or run_id
        assert _until(lambda: manager.document(follow)["status"] == "completed")
        entry = fake.entries[kept]
        assert (entry.rating, entry.plays, entry.last_played) == (4, 12, 1_600_000_000)
    finally:
        manager.stop()
