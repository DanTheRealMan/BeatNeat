"""How long and how large a sound change gets, before a song is read."""

from __future__ import annotations

from pathlib import Path, PurePosixPath

import pytest

from beatneat.application import sound_estimate
from beatneat.application.sound_estimate import (
    SongSize,
    Speed,
    estimate,
    new_size,
    no_room,
    no_room_now,
    work_seconds,
)
from beatneat.domain.sound_chain import from_document

MINUTE = 60 * 44_100 * 4
_SHAPES = ((44_100, 2), (96_000, 2), (48_000, 6))


def chain(*steps: dict[str, object], **more: object):  # type: ignore[no-untyped-def]
    return from_document({"steps": list(steps), **more})


def test_sizes_follow_the_format_and_the_length() -> None:
    song = SongSize(".wav", MINUTE, 60, 44_100, 2)
    assert new_size(chain({"step": "save"}), song) == round(MINUTE * 0.62)
    assert new_size(chain({"step": "save", "target": "wav"}), song) == MINUTE
    mp3 = chain({"step": "save", "target": "mp3", "mp3_preset": "cbr_320"})
    assert new_size(mp3, song) == 60 * 320 * 125
    opus = chain({"step": "save", "target": "opus", "bitrate_kbps": 128})
    assert new_size(opus, song) == 60 * 128 * 125
    assert new_size(chain({"step": "loudness"}, place="replace"), song) == MINUTE


def test_a_song_without_a_length_is_judged_by_its_size() -> None:
    assert SongSize(".wav", MINUTE).length == pytest.approx(60)
    assert SongSize(".flac", round(MINUTE * 0.62)).length == pytest.approx(60, abs=0.1)
    assert SongSize(".mp3", 60 * 245 * 125).length == pytest.approx(60)
    assert SongSize(".flac").length == 240


def test_a_song_with_too_many_channels_does_not_stop_the_count_of_the_others() -> None:
    """One 5.1 song in the Library kept a person from checking any song as MP3."""

    mp3 = chain({"step": "save", "target": "mp3", "mp3_preset": "cbr_320"})
    songs = [SongSize(".flac", MINUTE, 60, rate, channels) for rate, channels in _SHAPES]
    assert [new_size(mp3, song) for song in songs] == [60 * 320 * 125, 60 * 320 * 125, 0]
    assert estimate(mp3, songs, workers=1).new_bytes == 2 * 60 * 320 * 125


def test_only_replaced_songs_need_the_backup() -> None:
    songs = [SongSize(".wav", MINUTE, 60)] * 3
    beside = estimate(chain({"step": "save"}), songs, workers=2)
    replaced = estimate(chain({"step": "save"}, place="replace"), songs, workers=2)
    assert (beside.backup_bytes, replaced.backup_bytes) == (0, 3 * MINUTE)
    assert beside.new_bytes == replaced.new_bytes
    assert set(beside.document()) == {
        "check_seconds",
        "write_seconds",
        "new_bytes",
        "backup_bytes",
        "workers",
        "measured",
        "free_bytes",
    }


def test_more_steps_take_longer_and_more_workers_less() -> None:
    few, many = {"step": "save"}, [{"step": "loudness"}, {"step": "limiter"}, {"step": "save"}]
    songs = [SongSize(".wav", 10 * MINUTE, 600)] * 40
    plain = estimate(chain(few), songs, workers=4)
    whole = estimate(chain(*many), songs, workers=4)
    assert whole.check_seconds > plain.check_seconds and whole.write_seconds > plain.write_seconds
    assert estimate(chain(few), songs, workers=8).write_seconds < plain.write_seconds


def test_a_short_song_takes_its_time_too() -> None:
    song = SongSize(".wav", 9 * 44_100 * 4, 9, 44_100, 2)
    found = estimate(chain({"step": "save"}), [song], workers=1)
    assert (found.check_seconds, found.write_seconds) == (1, 1)
    many = estimate(chain({"step": "save"}), [song] * 200, workers=1)
    assert 30 <= many.check_seconds <= 80 and 100 <= many.write_seconds <= 200
    assert estimate(chain({"step": "save"}), [], workers=1).write_seconds == 0
    assert work_seconds("write", chain({"step": "save"}), ".wav", 0) == pytest.approx(0.6)


def test_a_change_of_rate_bits_or_channels_changes_the_size() -> None:
    wav = SongSize(".wav", 9 * 48_000 * 3, 9, 48_000, 1)
    raised = chain({"step": "save", "target": "wav", "raise_rate_to_hz": 192_000})
    assert new_size(raised, wav) == 4 * wav.size_bytes == 5_184_000
    less = {"step": "save", "target": "wav", "sample_bits_cap": 16, "sample_rate_cap_hz": 24_000}
    assert new_size(chain(less), wav) == 9 * 24_000 * 2
    side = SongSize(".wav", MINUTE, 60, 44_100, 2)
    mono = {"step": "channels", "channels": 1}
    assert new_size(chain(mono, {"step": "save", "target": "wav"}), side) == MINUTE / 2
    assert new_size(chain(mono, place="replace"), side) == MINUTE / 2
    # A packed file that stays as it is keeps its size; with half of the tones it takes half.
    packed = SongSize(".flac", 40_000_000, 100, 96_000, 2)
    assert new_size(chain({"step": "save"}), packed) == packed.size_bytes
    half = chain({"step": "save", "sample_rate_cap_hz": 48_000})
    assert new_size(half, packed) == packed.size_bytes / 2


def test_the_next_estimate_uses_what_this_computer_took() -> None:
    slow = Speed().learned("write", took=60, expected=20)
    assert (slow.write, slow.check, slow.measured) == (3.0, 1.0, True)
    assert slow.learned("write", took=20, expected=20).write == 2.0
    assert Speed().learned("write", took=1, expected=20) == Speed()
    songs = [SongSize(".wav", 10 * MINUTE, 600)] * 40
    asked = chain({"step": "save"})
    usual = estimate(asked, songs, workers=1).write_seconds
    assert estimate(asked, songs, workers=1, speed=slow).write_seconds == pytest.approx(
        3 * usual, abs=2
    )


def test_a_replaced_song_leaves_room_only_when_its_original_goes_to_another_drive() -> None:
    def full(recovery: Path | None, free: int | None = 500_000_000) -> str | None:
        return no_room(
            900_000_000,
            replaced_bytes=700_000_000,
            target=Path("E:/Music/one.flac"),
            recovery=recovery,
            free=free,
        )

    assert full(Path("F:/Kept")) is None
    assert full(Path("E:/Kept")) == (
        "The drive E: has 500 MB free, and the new files need about 900 MB."
    )
    assert full(None) is not None and full(None, free=None) is None


@pytest.mark.parametrize(("here", "there"), [("E:", "F:"), ("/mnt/e", "/mnt/f")])
def test_every_drive_needs_its_own_room(
    monkeypatch: pytest.MonkeyPatch, here: str, there: str
) -> None:
    """On Linux every path begins with the same "/", also on another drive."""

    if here.startswith("/"):
        monkeypatch.setattr(
            sound_estimate,
            "volume_root_finder",
            lambda: lambda path: PurePosixPath("/", *path.parts[1:3]),
        )
    places = [(Path(here, "Music"), 300_000_000), (Path(there, "Kept"), 700_000_000)]

    def free(folder: Path) -> int:
        return 900_000_000 if folder.name == "Music" else 500_000_000

    assert no_room_now(places, free) == (
        f"The drive {there} has 500 MB free, and this needs about 700 MB."
    )
    assert no_room_now(places[:1], free) is None
