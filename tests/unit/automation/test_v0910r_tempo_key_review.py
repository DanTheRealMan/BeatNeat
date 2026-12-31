"""0.9.10: the saved BPM and key readings answer other choices without measuring again."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3
from tests.unit.automation.tempo_key_songs import TempoSongs

from beatneat.application.tempo_key_comparison import with_usual_tempo
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.automation.tempo_key_review import (
    CHANGED,
    MEASURE_AGAIN,
    TempoKeyReading,
    TempoKeyReview,
    preview_tempo_key,
)
from beatneat.domain.tempo_key_choice import TempoKeyBatchPreview, TempoKeyChoice

_KEEP = TempoKeyChoice(existing="keep")
_REPLACE = TempoKeyChoice(existing="replace")


@pytest.fixture
def songs(tmp_path: Path) -> Iterator[TempoSongs]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-tempo-review")
    with closing(AutomationService.open(seeded.app_paths)) as service:
        yield TempoSongs(service, seeded.source_path)


def _review(songs: TempoSongs) -> TempoKeyReview:
    return TempoKeyReview(songs.service.session_factory, songs.run_id)


def _listed(songs: TempoSongs, choice: TempoKeyChoice) -> dict[str, TempoKeyReading]:
    review = _review(songs)
    return {
        Path(reading.path).name: reading
        for places in review.sort(choice).places.values()
        for reading in review.rows(choice, places)
    }


def _preview(songs: TempoSongs, *paths: Path, **choice: Any) -> dict[str, Any]:
    return preview_tempo_key(
        songs.service,
        TempoKeyBatchPreview(run_id=songs.run_id, paths=tuple(map(str, paths)), **choice),
    )


def _library(songs: TempoSongs) -> None:
    songs.song("01 Empty.mp3", bpm=123.6, key="C minor")
    songs.song("02 Has both.mp3", bpm=98.0, key="F major", tags=("98", "F"))
    songs.song("03 Other tempo.mp3", bpm=132.0, key="A minor", tags=("90", ""))
    songs.song("04 No key.mp3", bpm=87.0)
    songs.song("05 Quiet.mp3", status="insufficient_signal")
    songs.song("06 Broken.mp3", status="decode_failed", failure_kind="no_audio")
    songs.finish()


def test_every_reading_is_in_one_group(songs: TempoSongs) -> None:
    _library(songs)
    listed = _listed(songs, _KEEP)
    assert {name: reading.group for name, reading in listed.items()} == {
        "01 Empty.mp3": "suggested",
        "02 Has both.mp3": "tagged",
        "03 Other tempo.mp3": "suggested",
        "04 No key.mp3": "suggested",
        "05 Quiet.mp3": "blank",
        "06 Broken.mp3": "failed",
    }
    first = listed["01 Empty.mp3"]
    assert dict(first.proposed) == {"bpm": 124, "initial_key": "Cm"}
    assert (first.windows, first.bpm_agreements, first.key_agreements) == (3, 3, 3)
    assert first.places == (0.0, 72.0, 144.0)
    assert dict(listed["03 Other tempo.mp3"].proposed) == {"initial_key": "Am"}
    assert listed["06 Broken.mp3"].reason == "decode_failed"
    assert listed["06 Broken.mp3"].detail


def test_other_tags_and_values_need_no_new_measurement(songs: TempoSongs) -> None:
    _library(songs)
    replaced = _listed(songs, _REPLACE)
    assert dict(replaced["03 Other tempo.mp3"].proposed) == {"bpm": 132, "initial_key": "Am"}
    # The tag says the measured value already.
    assert replaced["02 Has both.mp3"].group == "tagged"

    only_key = _listed(songs, TempoKeyChoice(tags=("initial_key",), existing="keep"))
    assert dict(only_key["01 Empty.mp3"].proposed) == {"initial_key": "Cm"}
    assert only_key["04 No key.mp3"].group == "blank"
    only_bpm = _listed(songs, TempoKeyChoice(tags=("bpm",), existing="keep"))
    assert only_bpm["03 Other tempo.mp3"].group == "tagged"


def test_the_same_value_in_another_spelling_is_no_change(songs: TempoSongs) -> None:
    songs.song("01 Same.mp3", bpm=120.2, key="C# minor", tags=("120.00", "Dbm"))
    songs.song("02 Wheel.mp3", bpm=120.0, key="C minor", tags=("120", "5A"))
    songs.song("03 Tempo.mp3", bpm=121.0, key="C# minor", tags=("120.00", "Dbm"))
    songs.song("04 Mode.mp3", bpm=120.0, key="C minor", tags=("120", "C"))
    songs.song("05 Near.mp3", bpm=120.0, key="C minor", tags=("120.4", "Cm"))
    songs.finish()
    found = _listed(songs, TempoKeyChoice(existing="replace"))
    assert {name: dict(reading.proposed) for name, reading in found.items()} == {
        "01 Same.mp3": {},
        "02 Wheel.mp3": {},
        "03 Tempo.mp3": {"bpm": 121},
        "04 Mode.mp3": {"initial_key": "Cm"},
        "05 Near.mp3": {"bpm": 120},
    }
    assert {found["01 Same.mp3"].group, found["02 Wheel.mp3"].group} == {"tagged"}
    # The preview agrees with the list, also for a reading that was saved with the change.
    both = [Path(path) for path in songs.paths[2:4]]
    assert _preview(songs, *both, existing="replace")["ready_count"] == 2


def test_an_older_reading_with_the_same_value_in_another_spelling_suggests_nothing() -> None:
    document = {
        "bpm": 120.0,
        "initial_key": "C# minor",
        "tag_comparison": {
            "current": {"bpm": ["120.00"], "initial_key": ["Dbm"]},
            "proposed": {"bpm": 120, "initial_key": "C#m"},
        },
    }
    assert with_usual_tempo(document)["tag_comparison"]["proposed"] == {}


def test_a_tag_that_settings_protects_stays_protected(songs: TempoSongs) -> None:
    _library(songs)
    songs.service.update_settings({"field_policy_bpm": "never_change"})
    replaced = _listed(songs, _REPLACE)
    assert dict(replaced["01 Empty.mp3"].proposed) == {"initial_key": "Cm"}
    assert dict(replaced["03 Other tempo.mp3"].proposed) == {"initial_key": "Am"}


def test_a_changed_file_and_an_old_reading_are_never_suggested(songs: TempoSongs) -> None:
    changed = songs.song("01 Changed.mp3", bpm=120.0)
    songs.song(
        "02 Old.mp3",
        bpm=120.0,
        tag_comparison={
            "current": {"bpm": [], "initial_key": []},
            "proposed": {"bpm": 120},
            "measurement_revision": None,
        },
    )
    songs.finish()
    changed.write_bytes(changed.read_bytes() + b"more")
    songs.service.scan(roots=[songs.folder])
    listed = _listed(songs, _KEEP)
    assert (listed["01 Changed.mp3"].group, listed["01 Changed.mp3"].reason) == ("failed", CHANGED)
    assert (listed["02 Old.mp3"].group, listed["02 Old.mp3"].reason) == ("failed", MEASURE_AGAIN)


def test_a_running_measurement_lists_what_it_has_read(songs: TempoSongs) -> None:
    for number in range(1, 5):
        songs.song(f"0{number} Song.mp3", bpm=100.0 + number)
    songs.begin()
    review = _review(songs)
    assert review.live(_KEEP, offset=0, limit=10) == []
    songs.hear(0, 3)
    names = [Path(reading.path).name for reading in review.live(_KEEP, offset=1, limit=10)]
    assert names == ["02 Song.mp3", "03 Song.mp3"]


def test_the_preview_plans_the_chosen_tags_and_the_write_follows_it(songs: TempoSongs) -> None:
    other = songs.song("01 Other tempo.mp3", bpm=132.0, key="A minor", tags=("90", ""))
    empty = songs.song("02 Empty.mp3", bpm=124.0, key="C minor")
    songs.finish()
    planned = _preview(songs, other, empty, tags=("bpm",), existing="replace")
    assert [item["status"] for item in planned["items"]] == ["ready", "ready"], planned
    assert [item["proposed"] for item in planned["items"]] == [{"bpm": 132}, {"bpm": 124}]
    assert planned["items"][0]["current"]["bpm"] == ["90"]
    run = songs.service.invoke(
        "library.tempo_key.batch.execute", {"confirmation_id": planned["confirmation_id"]}
    )
    assert run["result"]["written_count"] == 2, run
    assert ID3(other)["TBPM"].text == ["132"] and "TKEY" not in ID3(other)
    undo = run["result"]["items"][0]["operation_id"]
    songs.service.invoke("review.undo", {"operation_id": undo})
    assert ID3(other)["TBPM"].text == ["90"]


def test_a_preview_without_a_choice_follows_settings(songs: TempoSongs) -> None:
    path = songs.song(
        "01 Other tempo.mp3",
        bpm=132.0,
        key="A minor",
        tags=("90", ""),
    )
    songs.heard[0][1]["tag_comparison"]["proposed"] = {"initial_key": "Am"}
    songs.finish()
    planned = _preview(songs, path)
    assert planned["items"][0]["proposed"] == {"initial_key": "Am"}, planned
    # A song without a suggestion under this choice says so, and nothing is confirmed.
    kept = _preview(songs, path, tags=("bpm",), existing="keep")
    assert kept["confirmation_id"] is None
    assert kept["items"][0]["message"] == "The selected track has no measured tag change."


def test_a_change_in_settings_ends_the_confirmation(songs: TempoSongs) -> None:
    path = songs.song("01 Empty.mp3", bpm=124.0, key="C minor")
    songs.finish()
    planned = _preview(songs, path, existing="replace")
    songs.service.update_settings({"field_policy_initial_key": "never_change"})
    run = songs.service.invoke(
        "library.tempo_key.batch.execute", {"confirmation_id": planned["confirmation_id"]}
    )
    assert run["result"]["written_count"] == 0
    assert "TBPM" not in ID3(path)


def test_the_preview_reports_each_song_and_can_be_cancelled(songs: TempoSongs) -> None:
    paths = [songs.song(f"0{number} Song.mp3", bpm=124.0) for number in range(1, 4)]
    songs.finish()
    seen: list[tuple[int, int]] = []
    request = TempoKeyBatchPreview(
        run_id=songs.run_id, paths=tuple(map(str, paths)), existing="keep"
    )
    preview_tempo_key(
        songs.service, request, progress=lambda done, total, _path: seen.append((done, total))
    )
    assert seen == [(0, 3), (1, 3), (2, 3), (3, 3)]
    ended = preview_tempo_key(songs.service, request, is_cancelled=lambda: True)
    assert ended["status"] == "cancelled" and ended["confirmation_id"] is None
