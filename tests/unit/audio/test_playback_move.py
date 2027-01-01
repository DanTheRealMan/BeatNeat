"""Going on at another place of the file that plays: the switch of the listening samples."""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from tests.unit.audio.test_v0747_playback_engine import FakeBackend, wait_for

from beatneat.audio.playback import PlaybackEngine, PlaybackRequest

LENGTH, APART = 30.0, 31.0


@pytest.fixture
def backend() -> FakeBackend:
    return FakeBackend()


@pytest.fixture
def engine(backend: FakeBackend, tmp_path: Path) -> Iterator[PlaybackEngine]:
    made = PlaybackEngine(temp_root=tmp_path / "temp", backend_factory=lambda: backend)
    yield made
    made.close()


@pytest.fixture
def sample(tmp_path: Path) -> Path:
    path = tmp_path / "one.sample.wav"
    path.write_bytes(b"audio")
    return path


def play(engine: PlaybackEngine, sample: Path, start: float = 0.0) -> None:
    status = engine.play(
        PlaybackRequest(sample, start_seconds=start, preview_seconds=LENGTH, duration_seconds=124)
    )
    assert status["state"] == "playing"


def test_it_goes_on_at_the_same_moment_of_the_other_stretch(
    engine: PlaybackEngine, backend: FakeBackend, sample: Path
) -> None:
    play(engine, sample)
    # The place is read when it moves, not from the last report.
    backend.set_position(12.34)
    assert engine.move(sample, by_seconds=APART)
    wait_for(lambda: ("seek", 12.34 + APART) in backend.calls)

    assert backend.kinds() == ["load", "play", "seek"]
    status = engine.status()
    assert (status["state"], status["position_seconds"]) == ("playing", 43.34)
    assert (status["start_seconds"], status["ends_at_seconds"]) == (31, 61)

    # It stops at the end of the new stretch, not of the old one.
    backend.set_position(APART + LENGTH - 0.2)
    time.sleep(0.15)
    assert engine.status()["state"] == "playing"
    backend.set_position(APART + LENGTH)
    assert engine.wait_until_settled(3)["state"] == "finished"


def test_the_sound_card_is_told_at_once(
    engine: PlaybackEngine, backend: FakeBackend, sample: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    told: list[float] = []
    monkeypatch.setattr(backend, "seek", lambda _seconds: told.append(time.perf_counter()))
    play(engine, sample)
    waited = []
    for by in (APART, APART, -APART, -APART):
        asked = time.perf_counter()
        assert engine.move(sample, by_seconds=by)
        wait_for(lambda: len(told) > len(waited))
        waited.append(told[-1] - asked)
    # The best one: a busy computer may hold any single one up. The real sound card needs up to
    # 0.06 seconds more, so a switch stays far below 0.2 seconds.
    assert min(waited) < 0.05


def test_two_quick_switches_do_not_lose_the_moment(
    engine: PlaybackEngine, backend: FakeBackend, sample: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    play(engine, sample, 2 * APART)
    backend.set_position(2 * APART + 5)

    # A backend that reports the old place for a while after it was moved.
    def late(seconds: float) -> None:
        backend.calls.append(("seek", seconds))

    monkeypatch.setattr(backend, "seek", late)
    assert engine.move(sample, by_seconds=-2 * APART)
    assert engine.move(sample, by_seconds=APART)
    wait_for(lambda: len(backend.kinds()) == 5)
    time.sleep(0.15)

    assert [place for kind, place in backend.calls if kind == "seek"] == [62, 5, 36]
    # The old place lies behind the end of the new stretch, and yet nothing stops.
    status = engine.status()
    assert (status["state"], status["position_seconds"]) == ("playing", 36)
    backend.set_position(36.1)
    wait_for(lambda: engine.status()["position_seconds"] == 36.1)


def test_a_paused_sample_stays_paused(
    engine: PlaybackEngine, backend: FakeBackend, sample: Path
) -> None:
    play(engine, sample)
    backend.set_position(3)
    engine.pause()
    assert engine.move(sample, by_seconds=APART)
    wait_for(lambda: engine.status()["position_seconds"] == 34)
    assert engine.status()["state"] == "paused"
    assert backend.kinds()[-1] == "seek"


def test_a_place_within_the_stretch(
    engine: PlaybackEngine, backend: FakeBackend, sample: Path
) -> None:
    play(engine, sample, APART)
    assert engine.move(sample, to_seconds=APART + 20)
    wait_for(lambda: engine.status()["position_seconds"] == APART + 20)
    assert engine.status()["ends_at_seconds"] == APART + LENGTH
    # Back again, before the place where it began.
    assert engine.move(sample, to_seconds=APART + 1)
    wait_for(lambda: engine.status()["position_seconds"] == APART + 1)
    # Behind the end is the end.
    assert engine.move(sample, to_seconds=500)
    backend.set_position(APART + LENGTH)
    assert engine.wait_until_settled(3)["state"] == "finished"


def test_a_switch_while_it_loads_begins_in_the_new_stretch(
    engine: PlaybackEngine, backend: FakeBackend, sample: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def load(media: Path) -> None:
        backend.calls.append(("load", media))
        backend.media, backend.state = media, "loading"

    monkeypatch.setattr(backend, "load", load)
    request = PlaybackRequest(sample, start_seconds=4, preview_seconds=26, duration_seconds=124)
    assert engine.play(request, wait_seconds=0)["state"] in {"idle", "loading"}
    wait_for(lambda: engine.status()["state"] == "loading")
    assert engine.move(sample, by_seconds=APART)
    assert engine.move(sample, to_seconds=APART + 10)
    time.sleep(0.1)
    backend.state = "ready"
    wait_for(lambda: engine.status()["state"] == "playing")
    status = engine.status()
    assert (status["start_seconds"], status["ends_at_seconds"]) == (41, 61)


def test_only_the_file_that_plays_can_move(
    engine: PlaybackEngine, backend: FakeBackend, sample: Path, tmp_path: Path
) -> None:
    assert not engine.move(sample, by_seconds=1)
    play(engine, sample)
    assert not engine.move(tmp_path / "another.wav", by_seconds=1)
    engine.stop()
    assert not engine.move(sample, by_seconds=1)
    assert "seek" not in backend.kinds()
    engine.close()
    assert not engine.move(sample, by_seconds=1)
