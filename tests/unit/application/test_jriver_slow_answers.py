"""A give back with one late JRiver answer, at each of its requests in turn.

CI run 49077623482 ended with 5 plays instead of 2 on a busy runner, and its test did not say what
the send had reported. Whatever answer is late, a send may only say "completed" when the history
went back; otherwise it says why, and the next try finishes it.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

import pytest
from tests.unit.application import test_jriver_phase2_review as phase2
from tests.unit.application import test_jriver_removed_copies as jriver
from tests.unit.application.test_jriver_phase2_review import SECOND, _carry, _give_back

from beatneat.providers import media_server_http

world = phase2.world
pytestmark = pytest.mark.allow_loopback

LATER_REMOVAL = "d" * 32
# More than one give back sends today. The last ones are never reached, and then nothing is late.
REQUESTS = 18


def _after_the_first_give_back(world: jriver.World) -> int:
    _, kept = jriver._two_copies(world)
    world.fake.add(world.server_path(*SECOND), plays=3)
    _carry(world, [jriver.SONG, SECOND])
    first = _give_back(world, [jriver.SONG], jriver.RESTORE_RECEIPT)
    assert first["status"] == "completed", first
    assert world.fake.entries[kept].plays == 5
    return kept


def _counted(
    world: jriver.World, monkeypatch: pytest.MonkeyPatch, hold: Callable[[int], None]
) -> list[str]:
    """Do JRiver's own work on each request, then call ``hold`` before it answers."""
    seen: list[str] = []
    real_answer = world.fake.answer

    def answer(path: str, *args: Any, **kwargs: Any) -> Any:
        seen.append(path)
        number = len(seen)
        answered = real_answer(path, *args, **kwargs)
        hold(number)
        return answered

    monkeypatch.setattr(world.fake, "answer", answer)
    return seen


def test_every_request_of_a_give_back_is_covered(
    world: jriver.World, monkeypatch: pytest.MonkeyPatch
) -> None:
    kept = _after_the_first_give_back(world)
    seen = _counted(world, monkeypatch, lambda _: None)
    second = _give_back(world, [SECOND], LATER_REMOVAL)
    assert second["status"] == "completed", second
    assert world.fake.entries[kept].plays == 2
    assert 0 < len(seen) <= REQUESTS, "Raise REQUESTS: one give back now sends more."


@pytest.mark.parametrize("late", range(1, REQUESTS + 1))
def test_a_late_answer_is_reported_and_finished_by_the_next_try(
    world: jriver.World, monkeypatch: pytest.MonkeyPatch, late: int
) -> None:
    kept = _after_the_first_give_back(world)
    client_gave_up = threading.Event()

    def hold(number: int) -> None:
        if number == late:
            client_gave_up.wait(10)  # JRiver did the work, but its answer comes too late.

    real_send = media_server_http.MediaServerRequester.send

    def send(self: Any, *args: Any, **kwargs: Any) -> Any:
        mine = len(seen) + 1 == late
        if mine:
            kwargs.update(timeout=0.3, deadline=0.6)
        try:
            return real_send(self, *args, **kwargs)
        finally:
            if mine:
                client_gave_up.set()

    with monkeypatch.context() as patched:
        seen = _counted(world, patched, hold)
        patched.setattr(media_server_http.MediaServerRequester, "send", send)
        try:
            result = _give_back(world, [SECOND], LATER_REMOVAL)
        except (
            media_server_http.MediaServerRequestError
        ) as error:  # A preview that cannot reach JRiver.
            result = {"status": "refused", "message": str(error)}
        finally:
            client_gave_up.set()
    if len(seen) < late:
        assert result["status"] == "completed" and world.fake.entries[kept].plays == 2
        return
    if result["status"] == "completed":
        assert world.fake.entries[kept].plays == 2, result
        return
    assert result.get("message") or result.get("reason"), result
    again = (
        world.engine.continue_stopped()
        if result["status"] == "paused"
        else world.engine.send(world.engine.preview()["confirmation_id"])
    )
    assert again["status"] == "completed", (result, again)
    assert world.fake.entries[kept].plays == 2, (result, again)
