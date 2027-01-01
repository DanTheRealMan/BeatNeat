"""0.9.10: a song that somebody changed while a repair waited goes back to its name at once, also
when a player opens it for a moment. If it can't, the message names the person's own file."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation import audio_trim_support as support
from tests.unit.automation import repair_bench
from tests.unit.automation.repair_bench import Bench

from beatneat.application import metadata_mutation
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.automation import recovery_transaction

fingerprints = support.fingerprints


@pytest.fixture(params=["header", "trim", "flac"])
def bench(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Bench]:
    monkeypatch.setattr(metadata_mutation, "_POST_PROMOTION_ACCESS_RETRY_DELAYS", (0.0, 0.0, 0.0))
    with repair_bench.opened(str(request.param), tmp_path, monkeypatch) as made:
        yield made


def _changed_while_it_waits(bench: Bench, monkeypatch: pytest.MonkeyPatch, held: int) -> bytes:
    """Another program rewrites the song right before the repair takes it off its place, and a
    player has it open for the next ``held`` tries to give it its name back."""

    other = b"OTHER" + bench.original[5:-7] + b"program"
    take_off, publish, left = bench.module.take_off, recovery_transaction, [held]
    real = publish._publish_without_replace

    def taking(swap: Any) -> None:
        bench.song.write_bytes(other)
        take_off(swap)

    def publishing(hidden: Path, place: Path, *more: Any) -> None:
        if ".original" in hidden.name and left[0] > 0:
            left[0] -= 1
            raise PermissionError(13, "Permission denied", str(hidden))
        real(hidden, place, *more)

    monkeypatch.setattr(bench.module, "take_off", taking)
    monkeypatch.setattr(publish, "_publish_without_replace", publishing)
    return other


def test_a_player_that_holds_the_changed_song_for_a_moment_costs_nothing(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = _changed_while_it_waits(bench, monkeypatch, held=2)
    outcome = bench.repair()
    assert bench.files() == [bench.song.name] and bench.song.read_bytes() == other
    assert outcome["state"] == "FAILED" and "Nothing was repaired" in outcome["error"]


def test_a_held_song_is_named_and_comes_back_at_the_next_start(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    with monkeypatch.context() as patch:
        other = _changed_while_it_waits(bench, patch, held=99)
        outcome = bench.repair()
    (hidden,) = (name for name in bench.files() if ".original" in name)
    assert (bench.song.parent / hidden).read_bytes() == other
    # The older copy in the backup folder is not what this person looks for.
    assert f"hidden name for now: {bench.song.parent / hidden}" in outcome["error"]
    assert "Do not delete it" in outcome["error"]
    assert "backup folder" not in outcome["error"]
    assert bench.entry().message == outcome["error"]
    recover_media_transactions(bench.service.session_factory)
    assert bench.files() == [bench.song.name] and bench.song.read_bytes() == other
    assert bench.entry().state == "FAILED"


def test_a_start_waits_for_nobody(bench: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    with monkeypatch.context() as patch:
        _changed_while_it_waits(bench, patch, held=99)
        bench.repair()
    waited: list[float] = []
    with monkeypatch.context() as patch:
        patch.setattr(metadata_mutation, "_POST_PROMOTION_ACCESS_RETRY_DELAYS", (5.0,))
        patch.setattr(metadata_mutation.time, "sleep", waited.append)
        patch.setattr(
            recovery_transaction,
            "_publish_without_replace",
            lambda *_paths: (_ for _ in ()).throw(PermissionError(13, "Permission denied")),
        )
        recover_media_transactions(bench.service.session_factory)
    assert waited.count(5.0) == 0
