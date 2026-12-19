"""Two programs, one repair: whatever the other one writes into the journal, a song never stays away
from its folder. The same for every repair that puts a new file in a song's place."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.exc import OperationalError
from tests.unit.audio import duration_header_fixtures as dh
from tests.unit.automation import audio_trim_support as support
from tests.unit.automation import repair_bench
from tests.unit.automation.repair_bench import Bench

from beatneat.application.transaction_recovery import recover_media_transactions

fingerprints = support.fingerprints


@pytest.fixture(params=repair_bench.KINDS)
def bench(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Bench]:
    with repair_bench.opened(str(request.param), tmp_path, monkeypatch) as made:
        yield made


# -- the writer, when the journal refuses its next step --------------------------------------------


def test_the_original_goes_back_when_the_journal_refuses_the_step_after_the_move(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = bench.module.take_off

    def taking(swap: Any) -> None:
        real(swap)
        bench.another_program_journals("FAILED")

    monkeypatch.setattr(bench.module, "take_off", taking)
    outcome = bench.repair()
    assert bench.song.read_bytes() == bench.original
    assert bench.files() == ["Song.mp3"]
    assert outcome["state"] == "FAILED" and outcome["restored"] is True
    assert "Another BeatNeat program" in outcome["error"] and "Illegal" not in outcome["error"]
    assert "The original is back at its place." in outcome["error"]


def test_the_original_goes_back_when_the_library_cannot_be_written_after_the_move(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    append = type(bench.operations)._append

    def busy(self: Any, entry: str, event: str, *args: Any, **kwargs: Any) -> None:
        if event == "ORIGINAL_RECOVERED":
            raise OperationalError("INSERT", {}, Exception("database is locked"))
        append(self, entry, event, *args, **kwargs)

    monkeypatch.setattr(type(bench.operations), "_append", busy)
    outcome = bench.repair()
    assert bench.song.read_bytes() == bench.original
    assert bench.files() == ["Song.mp3"]
    assert outcome["state"] == "FAILED" and outcome["restored"] is True
    assert "INSERT" not in outcome["error"]
    entry = bench.entry()
    assert entry.state == "FAILED" and entry.outcome["restored"] is True


def test_a_refused_step_before_the_move_leaves_no_hidden_file(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    append = type(bench.operations)._append

    def late(self: Any, entry: str, event: str, *args: Any, **kwargs: Any) -> None:
        if event == "STAGED":
            bench.another_program_journals("FAILED")
        append(self, entry, event, *args, **kwargs)

    monkeypatch.setattr(type(bench.operations), "_append", late)
    outcome = bench.repair()
    assert outcome["state"] == "FAILED" and "Illegal" not in outcome["error"]
    assert bench.song.read_bytes() == bench.original
    assert bench.files() == ["Song.mp3"]


# -- a program that is still working ---------------------------------------------------------------

_CHILD = r"""
import json
import sys
from pathlib import Path

from tests.platform_path_isolation import isolate_app_data

isolate_app_data()

from beatneat.automation import media_repairs as repairs
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths


def main():
    base, name, request = Path(sys.argv[1]), sys.argv[2], json.loads(sys.argv[3])
    step = getattr(repairs, name)

    def waiting(*args, **kwargs):
        done = step(*args, **kwargs)
        print("waiting", flush=True)
        sys.stdin.readline()
        return done

    service = AutomationService.open(AppPaths.from_base(base / "app"))
    confirmed = service.invoke("audio.trim.preview", {"requests": [request]})["confirmation_id"]
    setattr(repairs, name, waiting)
    work = {"requests": [request], "confirmation_id": confirmed}
    result = service.invoke("audio.trim.execute", work)["results"][0]
    print("RESULT " + json.dumps([result["state"], str(result.get("error") or "")]), flush=True)
    service.close()


if __name__ == "__main__":
    main()
"""


@pytest.mark.skipif(not dh.has_lame(), reason="ffmpeg with libmp3lame is missing")
@pytest.mark.parametrize(
    "step",
    [
        "copy_to_backup",
        "take_off",
        "put_in_place",
    ],
)
def test_a_start_and_an_undo_leave_a_trim_alone_while_its_program_works(
    tmp_path: Path, step: str
) -> None:
    song = support.write_song(tmp_path / "Music" / "Album")
    original = song.read_bytes()
    service = support.open_library(tmp_path)
    child = subprocess.Popen(
        [sys.executable, "-c", _CHILD, str(tmp_path), step, json.dumps(support.request(song))],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        cwd=Path(__file__).parents[3],
        env={**os.environ, "PYTHONPATH": str(Path(__file__).parents[3])},
    )
    try:
        assert child.stdout is not None
        line = child.stdout.readline()
        assert line.strip() == "waiting", line + child.communicate(timeout=30)[1][-2000:]
        assert recover_media_transactions(service.session_factory).repairs_examined == 0
        (entry,) = service.lossless_repairs_journal()["entries"]
        (refused,) = service.invoke("audio.trim.undo", {"repair_ids": [entry["id"]]})["results"]
        assert refused["state"] == entry["state"] != "UNDONE"
        assert "still working" in refused["error"]
        out, problems = child.communicate("go on\n", timeout=120)
        assert 'RESULT ["REPAIRED", ""]' in out, out + problems[-2000:]
        assert support.names(song.parent) == ["Song.mp3"] and song.read_bytes() != original
        (done,) = service.invoke("audio.trim.undo", {"repair_ids": [entry["id"]]})["results"]
        assert done["state"] == "UNDONE" and song.read_bytes() == original
    finally:
        if child.poll() is None:
            child.kill()
            child.communicate()
        service.close()
