"""0.9.10: checking the cuts and putting songs back are runs too, so both show how far they are and
stop between two songs. Generated audio only."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.unit.audio import duration_header_fixtures as dh
from tests.unit.automation import audio_trim_support as support

from beatneat.automation.service import AutomationService
from beatneat.ui.tool_server_service import ToolServerService

pytestmark = pytest.mark.skipif(not dh.has_lame(), reason="ffmpeg with libmp3lame is missing")
fingerprints = support.fingerprints

type Album = tuple[AutomationService, list[Path]]


@pytest.fixture
def album(tmp_path: Path) -> Iterator[Album]:
    folder = tmp_path / "Music" / "Album"
    songs = [support.write_song(folder, name) for name in ("01 Song.mp3", "02 Song.mp3")]
    service = support.open_library(tmp_path)
    try:
        yield service, songs
    finally:
        service.close()


def _run(service: AutomationService, operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
    submitted = service.submit_operation_run(operation, arguments)
    run = service.get_operation_run(submitted["run_id"])
    assert run["status"] == "completed", run
    return run


def test_the_check_and_the_undo_count_songs(album: Album) -> None:
    service, songs = album
    requests = [support.request(song) for song in songs]
    before = [song.read_bytes() for song in songs]
    checked = _run(service, "audio.trim.preview", {"requests": requests})
    assert (checked["progress"]["done"], checked["progress"]["total"]) == (2, 2)
    plan = checked["result"]
    # The trim checks the run's confirmation against a plan of its own.
    done = _run(
        service,
        "audio.trim.execute",
        {"requests": requests, "confirmation_id": plan["confirmation_id"]},
    )
    assert [song.read_bytes() for song in songs] != before
    undone = _run(service, "audio.trim.undo", {"run_id": done["result"]["run_id"]})
    assert (undone["progress"]["done"], undone["progress"]["total"]) == (2, 2)
    assert undone["result"]["undone_count"] == 2
    assert [song.read_bytes() for song in songs] == before


def test_a_cancel_comes_between_two_songs(album: Album) -> None:
    service, songs = album
    requests = [support.request(song) for song in songs]
    before = [song.read_bytes() for song in songs]
    seen: list[tuple[int, int, str]] = []

    def progress(done: int, total: int, text: str) -> None:
        seen.append((done, total, text))

    def second() -> bool:
        return len(seen) > 1

    stopped = service.preview_audio_trim(requests, is_cancelled=second, progress=progress)
    assert stopped["cancelled"] is True and stopped["confirmation_id"] is None
    assert seen == [(0, 2, songs[0].name), (1, 2, songs[1].name)]

    run_id = support.execute(service, *requests)["run_id"]
    trimmed = [song.read_bytes() for song in songs]
    seen.clear()
    part = service.undo_audio_trim(run_id=run_id, is_cancelled=second, progress=progress)
    assert part["cancelled"] is True and part["undone_count"] == 1
    now = [song.read_bytes() for song in songs]
    assert sum(new == old for new, old in zip(now, before, strict=True)) == 1
    assert sum(new == old for new, old in zip(now, trimmed, strict=True)) == 1
    # The same Undo again goes on with the song that is left.
    rest = service.undo_audio_trim(run_id=run_id)
    assert rest["undone_count"] == 1 and "cancelled" not in rest
    assert [song.read_bytes() for song in songs] == before


class _Server:
    def __init__(self) -> None:
        self.asked: list[tuple[str, str, object]] = []

    def call(self, operation: str, _arguments: object, **_options: object) -> dict[str, Any]:
        self.asked.append(("call", operation, None))
        return {}

    def run_operation(
        self, operation: str, _arguments: object, *, progress: Any, control: Any
    ) -> dict[str, Any]:
        progress(1, 2, "02 Song.mp3")
        self.asked.append(("run", operation, control()))
        return {}


class _Stop:
    discard_requested = True

    def asked(self) -> bool:
        return True


class _Controls:
    def __init__(self) -> None:
        self.seen: list[tuple[int, int, str]] = []
        self.is_cancelled = _Stop().asked

    def progress(self, done: int, total: int, text: str) -> None:
        self.seen.append((done, total, text))


@pytest.mark.parametrize("operation", ["audio.trim.preview", "audio.trim.undo"])
def test_the_server_does_both_as_a_run_that_can_be_cancelled(operation: str) -> None:
    server, controls = _Server(), _Controls()
    tools = ToolServerService(object(), server)  # type: ignore[arg-type]
    tools.invoke(operation, {}, controls=controls)
    assert server.asked == [("run", operation, "cancel")]
    assert controls.seen == [(1, 2, "02 Song.mp3")]
    # Without someone to tell, it stays one long call.
    tools.invoke(operation, {})
    assert server.asked[-1] == ("call", operation, None)
