"""A trim, or its Undo, that a stop left unfinished: the Library follows at the next start, also
when the process really ended. ``test_v0910_repair_kills`` stops each repair at every step."""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from tests.unit.audio import duration_header_fixtures as dh
from tests.unit.audio import trim_fixtures as fx
from tests.unit.automation import audio_trim_support as support
from tests.unit.automation.audio_trim_support import Library

from beatneat.application import audio_trim as trim_preview
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.automation import audio_repair_operations as repairs
from beatneat.automation import media_repairs
from beatneat.automation.repair_recovery import recover_repairs

pytestmark = pytest.mark.skipif(not dh.has_lame(), reason="ffmpeg with libmp3lame is missing")
library = support.library
fingerprints = support.fingerprints


class Stopped(BaseException):
    """The program ends here: nothing after this line runs."""


def _stop_at(monkeypatch: pytest.MonkeyPatch, place: str) -> None:
    """End the program at one named place of the transaction."""

    steps = {"move": "take_off", "promotion": "put_in_place"}
    when, _, what = place.partition(" ")
    if what in steps:
        step: Callable[..., Any] = getattr(media_repairs, steps[what])

        def moving(*args: Any, **kwargs: Any) -> Any:
            if when == "after":
                step(*args, **kwargs)
            raise Stopped

        monkeypatch.setattr(media_repairs, steps[what], moving)
        return
    if place == "half written":

        def partly(_path: Path, staged: Path, *_args: Any, **_kwargs: Any) -> dict[str, Any]:
            staged.write_bytes(b"half a song")
            raise Stopped

        monkeypatch.setattr(trim_preview, "stage_trim", partly)
        return
    append = repairs.AudioRepairOperations._append

    def journaling(self: Any, entry: str, kind: str, *args: Any, **kwargs: Any) -> None:
        if kind == what and when == "before":
            raise Stopped
        append(self, entry, kind, *args, **kwargs)
        if kind == what:
            raise Stopped

    monkeypatch.setattr(repairs.AudioRepairOperations, "_append", journaling)


def _entry(service: Any) -> dict[str, Any]:
    (entry,) = service.lossless_repairs_journal()["entries"]
    return dict(entry)


@pytest.mark.parametrize(
    ("place", "ends"),
    [
        ("after STARTED", "FAILED"),
        ("half written", "FAILED"),
        ("before STAGED", "FAILED"),
        ("after STAGED", "FAILED"),
        ("before move", "FAILED"),
        ("after move", "FAILED"),
        ("after ORIGINAL_RECOVERED", "FAILED"),
        ("before promotion", "FAILED"),
        ("after promotion", "REPAIRED"),
        ("before REPAIRED", "REPAIRED"),
        ("after REPAIRED", "REPAIRED"),
    ],
)
def test_a_trim_that_stopped_is_settled_at_the_next_start(
    library: Library, monkeypatch: pytest.MonkeyPatch, place: str, ends: str
) -> None:
    service, song = library
    original, row = song.read_bytes(), support.measure(service, song)
    sound, _ = fx.pcm(song)
    request = support.request(song)
    with monkeypatch.context() as stopping:
        _stop_at(stopping, place)
        with pytest.raises(Stopped):
            support.execute(service, request)

    summary = recover_media_transactions(service.session_factory)
    assert summary.repairs_examined == (0 if place == "after REPAIRED" else 1)

    entry = _entry(service)
    assert entry["state"] == ends, entry
    assert support.names(song.parent) == ["Song.mp3"]
    record = support.record(service, song)
    assert record.id == row.id and record.size_bytes == song.stat().st_size
    if ends == "FAILED":
        assert song.read_bytes() == original
        assert support.measured(service, row.id)
        # The same cut can simply be asked for again.
        assert support.execute(service, request)["repaired_count"] == 1
        return
    assert fx.pcm(song)[0] == fx.samples(sound, 2, 30_000, request["keep_to"])
    assert record.duration_seconds == pytest.approx(2.866, abs=0.07)
    assert not support.measured(service, row.id)
    assert Path(entry["outcome"]["recovery_path"]).read_bytes() == original
    assert recover_repairs(service.session_factory) == 0
    service.invoke("audio.trim.undo", {"repair_ids": [entry["id"]]})
    assert song.read_bytes() == original


def test_an_undo_that_stopped_is_finished_at_the_next_start(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, song = library
    original = song.read_bytes()
    trimmed = support.execute(service, support.request(song))["results"][0]
    with monkeypatch.context() as stopping:
        _stop_at(stopping, "before UNDONE")
        with pytest.raises(Stopped):
            service.invoke("audio.trim.undo", {"repair_ids": [trimmed["repair_id"]]})
    assert recover_repairs(service.session_factory) == 1
    entry = _entry(service)
    assert entry["state"] == "UNDONE", entry
    assert song.read_bytes() == original
    record = support.record(service, song)
    assert record.size_bytes == len(original)
    assert record.duration_seconds == pytest.approx(4.0, abs=0.05)
    assert recover_repairs(service.session_factory) == 0


def test_a_trim_this_process_is_writing_is_left_alone(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, song = library
    looked: list[int] = []
    append = repairs.AudioRepairOperations._append

    def looking(self: Any, entry: str, kind: str, *args: Any, **kwargs: Any) -> None:
        append(self, entry, kind, *args, **kwargs)
        if kind in {"STARTED", "STAGED", "ORIGINAL_RECOVERED"}:
            looked.append(recover_repairs(service.session_factory))

    monkeypatch.setattr(repairs.AudioRepairOperations, "_append", looking)
    assert support.execute(service, support.request(song))["repaired_count"] == 1
    assert looked == [0, 0, 0]


# -- the process really ends -----------------------------------------------------------------------

_CHILD = r"""
import json
import os
import sys
from pathlib import Path

from beatneat.automation import media_repairs
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths


def main():
    base, place, work = Path(sys.argv[1]), sys.argv[2], json.loads(sys.argv[3])
    name, when = place.split(":")
    step = getattr(media_repairs, name)

    def ending(*args, **kwargs):
        if when == "after":
            step(*args, **kwargs)
        os._exit(31)

    service = AutomationService.open(AppPaths.from_base(base / "app"))
    if "requests" in work:
        preview = service.invoke("audio.trim.preview", work)
        work["confirmation_id"] = preview["confirmation_id"]
    setattr(media_repairs, name, ending)
    operation = "audio.trim.execute" if "requests" in work else "audio.trim.undo"
    print(json.dumps(service.invoke(operation, work)))


if __name__ == "__main__":
    main()
"""


def _killed(base: Path, place: str, work: dict[str, Any]) -> None:
    done = subprocess.run(
        [sys.executable, "-c", _CHILD, str(base), place, json.dumps(work)],
        capture_output=True,
        text=True,
        check=False,
        timeout=180,
    )
    assert done.returncode == 31, done.stdout[-2000:] + done.stderr[-2000:]


@pytest.mark.parametrize(
    ("place", "ends"),
    [
        ("require_publication_without_replace:before", "FAILED"),
        ("take_off:after", "FAILED"),
        ("put_in_place:after", "REPAIRED"),
    ],
)
def test_a_trim_whose_process_was_ended(tmp_path: Path, place: str, ends: str) -> None:
    song = support.write_song(tmp_path / "Music" / "Album")
    original, request = song.read_bytes(), support.request(song)
    support.open_library(tmp_path).close()
    _killed(tmp_path, place, {"requests": [request]})
    assert support.names(song.parent) != ["Song.mp3"] or song.read_bytes() != original
    service = support.reopen_library(tmp_path)
    try:
        assert recover_media_transactions(service.session_factory).repairs_examined == 1
        assert _entry(service)["state"] == ends
        assert support.names(song.parent) == ["Song.mp3"]
        if ends == "REPAIRED":
            assert song.read_bytes() != original
            service.invoke("audio.trim.undo", {"repair_ids": [_entry(service)["id"]]})
        assert song.read_bytes() == original
    finally:
        service.close()


@pytest.mark.parametrize(
    "place",
    ["copy_to_backup:after", "take_off:after", "put_in_place:after"],
)
def test_an_undo_whose_process_was_ended(tmp_path: Path, place: str) -> None:
    song = support.write_song(tmp_path / "Music" / "Album")
    original = song.read_bytes()
    service = support.open_library(tmp_path)
    try:
        trimmed = support.execute(service, support.request(song))["results"][0]
    finally:
        service.close()
    _killed(tmp_path, place, {"repair_ids": [trimmed["repair_id"]]})
    service = support.reopen_library(tmp_path)
    try:
        assert recover_media_transactions(service.session_factory).repairs_examined == 1
        assert _entry(service)["state"] == "UNDONE"
        assert song.read_bytes() == original
        # The hidden copy the ended Undo had made is gone too.
        assert support.names(song.parent) == ["Song.mp3"]
        assert support.record(service, song).size_bytes == len(original)
    finally:
        service.close()
