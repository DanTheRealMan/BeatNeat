"""0.9.9: the Undo of a trim of several songs copies every original, so it is an operation run
too: it counts the songs, and a stop comes between two of them.

Generated audio only (ffmpeg); skipped where ffmpeg is not installed.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.audio import duration_header_fixtures as dh
from tests.unit.automation import audio_trim_support as support
from tests.unit.automation.audio_trim_support import Library

from beatneat.application.run_names import run_kind
from beatneat.automation.runs import RUN_SPECS
from beatneat.automation.service import AutomationService

pytestmark = pytest.mark.skipif(not dh.has_lame(), reason="ffmpeg with libmp3lame is missing")
library = support.library
fingerprints = support.fingerprints
UNDO = "audio.trim.undo"


def _trimmed(service: AutomationService, first: Path) -> tuple[str, list[Path], list[bytes]]:
    second = support.write_song(first.parent, "Second.mp3", quality="5")
    service.scan(selected_files=[second])
    songs = [first, second]
    before = [song.read_bytes() for song in songs]
    done = support.execute(service, *(support.request(song) for song in songs))
    assert [item["state"] for item in done["results"]] == ["REPAIRED", "REPAIRED"]
    return str(done["run_id"]), songs, before


def test_the_undo_of_a_trim_is_a_run_that_counts_songs(library: Library) -> None:
    service, song = library
    trim, songs, before = _trimmed(service, song)
    submitted = service.submit_operation_run(UNDO, {"run_id": trim})
    run = service.get_operation_run(submitted["run_id"])
    assert run["status"] == "completed", run
    assert (run["progress"]["done"], run["progress"]["total"]) == (2, 2)
    assert run["result"]["undone_count"] == 2
    assert [one.read_bytes() for one in songs] == before
    assert RUN_SPECS[UNDO].stop == "between_items"
    assert run_kind(UNDO).writes and run_kind("audio.repair.undo").writes


def test_a_stopped_undo_of_a_trim_goes_on_with_the_rest(library: Library) -> None:
    service, song = library
    trim, songs, before = _trimmed(service, song)
    after = [one.read_bytes() for one in songs]
    seen: list[tuple[int, int]] = []
    part = service.undo_audio_trim(
        run_id=trim,
        is_cancelled=lambda: len(seen) > 1,
        progress=lambda done, total, _text: seen.append((done, total)),
    )
    assert part["cancelled"] is True and part["undone_count"] == 1
    assert seen == [(0, 2), (1, 2)]
    back = [one.read_bytes() == was for one, was in zip(songs, before, strict=True)]
    assert sorted(back) == [False, True]
    left = songs[back.index(False)]
    assert left.read_bytes() == after[back.index(False)]
    rest = service.undo_audio_trim(run_id=trim)
    assert rest["undone_count"] == 1 and "cancelled" not in rest
    assert [one.read_bytes() for one in songs] == before
