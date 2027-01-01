"""The check of the Sound workshop: every song gets one honest answer, and nothing is written."""

from __future__ import annotations

from collections.abc import Sequence
from collections.abc import Set as AbstractSet
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from tests.sound_fixtures import RATE, FakeSoundEngine, loudness, write_tone

from beatneat.application.format_conversion_preview import (
    ConversionCandidate,
    ConversionLocation,
    ConversionPlacement,
)
from beatneat.application.sound_check import AlbumKey, CheckChoice, CheckSong, Claims, SoundCheck
from beatneat.application.sound_readings import READING, Reading, Silence, SongFacts
from beatneat.application.sound_rows import WORK, SoundWork
from beatneat.audio.sound_engine import SoundEngineError
from beatneat.db.inventory_scope import normalize_path
from beatneat.domain.audio_leveling import LevelingMode, LevelingOptions
from beatneat.domain.edge_silence import EdgeQuiet, EdgeSilence
from beatneat.domain.format_conversion import ConversionTarget
from beatneat.domain.sound_chain import (
    CutStep,
    LimiterStep,
    LoudnessStep,
    RumbleStep,
    SaveStep,
    SoundChain,
    SoundStep,
)

BESIDE = ConversionPlacement()
RIGHT = -14.3  # a tone that measures about -18 LUFS


class Shelf:
    """A small Library of synthetic songs and one check after the other."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder / "music"
        self.recovery = folder / "recovery"
        self.engine = FakeSoundEngine()
        self.songs: list[CheckSong] = []
        self.silence: dict[str, Silence] = {}
        self.said: list[str] = []
        self.kept: dict[str, dict[str, Any]] = {}

    def song(
        self,
        name: str,
        level_db: float = -12,
        *,
        number: int | None = None,
        title: str | None = None,
        seconds: float = 1.0,
        **shape: float,
    ) -> Path:
        path = write_tone(self.folder / name, seconds, level_db=level_db, **shape)  # type: ignore[arg-type]
        folder = normalize_path(path.parent)
        album = path.parent.name if number is not None else None
        key: AlbumKey | None = None if album is None else (folder, (album, "band"))
        self.songs.append(
            CheckSong(
                ConversionCandidate(path, self.folder),
                normalize_path(path),
                folder,
                SongFacts(title or path.stem, number=number),
                "Band",
                album,
                key,
                None if album is None else f"alb-{album}",
            )
        )
        return path

    def check(
        self,
        *steps: SoundStep,
        placement: ConversionPlacement = BESIDE,
        whole: str | None = None,
        stop_after: int | None = None,
        earlier: dict[str, Reading] | None = None,
        claims: Claims | None = None,
        **choice: Any,
    ) -> dict[str, dict[str, Any]]:
        found: dict[str, dict[str, Any]] = {}

        def is_whole(key: AlbumKey, members: AbstractSet[str]) -> str | None:
            return whole

        def save(songs: Sequence[tuple[str, dict[str, Any]]]) -> None:
            found.update({Path(document["row"]["path"]).name: document for _key, document in songs})

        def silence(path: Path, _stop: object) -> Silence:
            return self.silence.get(path.name, Silence(EdgeQuiet(), EdgeQuiet(), -20, -20))

        chain = SoundChain(steps=steps)
        self.ended = SoundCheck(
            self.engine,
            silence,
            CheckChoice(chain, placement, self.recovery, **choice),
            whole_album=is_whole,
            workers=2,
            should_stop=lambda: stop_after is not None and len(self.said) >= stop_after,
            said=lambda path: self.said.append(path.name),
        ).run(
            sorted(self.songs, key=lambda song: (song.folder, song.key)),
            save,
            earlier=lambda keys: {
                key: (earlier or {})[key] for key in keys if key in (earlier or {})
            },
            claims=claims,
        )
        self.kept = found
        return {name: document["row"] for name, document in found.items()}

    def work(self, name: str) -> SoundWork:
        return WORK.validate_python(self.kept[name]["work"])


@pytest.fixture
def shelf(tmp_path: Path) -> Shelf:
    return Shelf(tmp_path)


def test_every_song_gets_a_row_with_its_plan_and_nothing_is_written(shelf: Shelf) -> None:
    quiet, right = shelf.song("quiet.wav", -30), shelf.song("right.wav", RIGHT)
    before = {path: path.read_bytes() for path in (quiet, right)}
    rows = shelf.check(loudness(-18), LimiterStep(), SaveStep())
    assert shelf.ended and sorted(shelf.said) == ["quiet.wav", "right.wav"]
    row = rows["quiet.wav"]
    assert (row["status"], row["tick"], row["can_undo"]) == ("ready", True, True)
    assert row["target"] == str(quiet.with_suffix(".flac"))
    assert [step["step"] for step in row["steps"]] == ["loudness", "save"]
    assert row["steps"][0]["detail"] == f"{row['gain_db']:+.1f} dB"
    assert row["left_out"] == [
        {"step": "limiter", "reason": "Its peaks are below the limit already."}
    ]
    assert row["before"]["format"] == "PCM" and row["after"]["format"] == "FLAC"
    assert row["after"]["loudness_lufs"] == pytest.approx(-18, abs=0.1)
    # The other one is loud enough, and becomes FLAC all the same.
    assert [step["step"] for step in rows["right.wav"]["steps"]] == ["save"]
    assert {path: path.read_bytes() for path in before} == before
    assert {path.name for path in shelf.folder.iterdir()} == {"quiet.wav", "right.wav"}
    work = shelf.work("quiet.wav")
    assert row["change"] == work.key() and work.plan is not None
    assert work.item.source_identity is not None and work.item.source_identity.path == quiet


def test_in_place_a_song_that_needs_nothing_is_left_alone(shelf: Shelf) -> None:
    shelf.song("right.wav", RIGHT)
    place = ConversionPlacement(ConversionLocation.REPLACE, recovery_root=shelf.recovery)
    row = shelf.check(loudness(-18), LimiterStep(), placement=place)["right.wav"]
    assert (row["status"], row["target"], row["change"], row["tick"]) == (
        "unneeded",
        None,
        None,
        False,
    )


def test_a_copy_folder_gets_every_song(shelf: Shelf, tmp_path: Path) -> None:
    shelf.song("One/right.wav", RIGHT)
    shelf.song("One/quiet.wav", -30)
    place = ConversionPlacement(ConversionLocation.MIRROR_TREE, tmp_path / "car")
    rows = shelf.check(loudness(-18), placement=place)
    assert rows["right.wav"]["status"] == "copy" and rows["quiet.wav"]["status"] == "ready"
    assert rows["right.wav"]["target"] == str(tmp_path / "car" / "One" / "right.wav")
    assert rows["right.wav"]["reason"].startswith("Copied as it is. It is at ")
    assert shelf.work("right.wav").plan is None


def test_a_file_that_is_in_the_way_or_unreadable_says_so(shelf: Shelf) -> None:
    taken = shelf.song("taken.wav")
    taken.with_suffix(".flac").write_bytes(b"another file")
    shelf.song("broken.wav")
    shelf.song("gone.wav").unlink()
    shelf.engine.fail = {"look": ("broken.wav",)}
    rows = shelf.check(SaveStep())
    assert rows["taken.wav"]["reason"] == "The destination already exists."
    assert {row["status"] for row in rows.values()} == {"refused"}
    assert {name: one["why"] for name, one in shelf.kept.items()} == {
        "taken.wav": "",
        "broken.wav": "unreadable",
        "gone.wav": "unreadable",
    }


@pytest.mark.parametrize(
    ("said", "shown"),
    [
        (
            "The song can't be read without errors. FFmpeg says: [flac @ 00000213aad631c0] invalid "
            "residual",
            "The song can't be read without errors. FFmpeg says: invalid residual",
        ),
        (
            "[mp3 @ 0x55d0c1] Failed to find two consecutive MPEG audio frames.",
            "The file can't be read: Failed to find two consecutive MPEG audio frames.",
        ),
    ],
)
def test_a_reason_never_shows_the_addresses_of_ffmpeg(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch, said: str, shown: str
) -> None:
    def look(*_arguments: object, **_more: object) -> None:
        raise SoundEngineError(said)

    shelf.song("broken.wav")
    monkeypatch.setattr(shelf.engine, "look", look)
    assert shelf.check(SaveStep())["broken.wav"]["reason"] == shown


def test_a_song_that_changes_while_it_is_checked_is_counted_apart(shelf: Shelf) -> None:
    path = shelf.song("moving.wav")

    def edit(call: str, source: Path) -> None:
        if call == "measure":
            source.write_bytes(source.read_bytes() + b"\0\0")

    shelf.engine.before = edit
    rows = shelf.check(loudness(-18), SaveStep())
    assert rows[path.name]["status"] == "refused"
    assert shelf.kept[path.name]["why"] == "changed"


def test_two_songs_never_get_one_target(shelf: Shelf, tmp_path: Path) -> None:
    shelf.song("a/same.wav")
    shelf.song("b/same.wav")
    place = ConversionPlacement(ConversionLocation.EXPORT_ONLY, tmp_path / "out")
    found: list[str] = []
    shelf.check(SaveStep(), placement=place)
    # Both have one name in the test's answer, so look at the last one only.
    found.append(shelf.kept["same.wav"]["row"]["reason"])
    assert found == ["Another selected track uses this path."]


def _album(shelf: Shelf, *levels: float) -> list[Path]:
    return [
        shelf.song(f"Album/{number}.wav", level, number=number)
        for number, level in enumerate(levels, 1)
    ]


def _by_album(target: int = -18) -> LoudnessStep:
    return LoudnessStep.of(LevelingOptions(mode=LevelingMode.ALBUM, target_lufs=target))  # type: ignore[arg-type]


def test_an_album_gets_one_gain_and_goes_together(shelf: Shelf) -> None:
    _album(shelf, -30, -26, -34)
    rows = shelf.check(_by_album(), LimiterStep(), SaveStep())
    assert {row["status"] for row in rows.values()} == {"ready"}
    assert len({row["gain_db"] for row in rows.values()}) == 1
    assert {row["album_group"] for row in rows.values()} == {"alb-Album"}
    assert shelf.work("2.wav").together


def test_an_album_that_is_not_whole_is_held(shelf: Shelf) -> None:
    _album(shelf, -30, -26)
    rows = shelf.check(_by_album(), SaveStep(), whole="Select and measure every track.")
    assert {row["status"] for row in rows.values()} == {"held"}
    assert rows["1.wav"]["reason"] == "Select and measure every track."


@pytest.mark.parametrize("call", ["look", "measure"])
def test_one_bad_song_holds_its_album_and_only_its_album(shelf: Shelf, call: str) -> None:
    _album(shelf, -30, -26, -34)
    shelf.song("Other/1.x.wav", -30, number=1)
    shelf.engine.fail = {call: ("2.wav",)}
    rows = shelf.check(_by_album(), SaveStep())
    assert rows["2.wav"]["status"] == "refused"
    assert rows["1.wav"]["status"] == rows["3.wav"]["status"] == "held"
    assert "“2.wav” can't be done" in rows["1.wav"]["reason"]
    assert rows["1.wav"]["change"] is None and not rows["1.wav"]["tick"]
    assert rows["1.x.wav"]["status"] == "ready"


def test_by_song_a_bad_song_stops_no_other(shelf: Shelf) -> None:
    _album(shelf, -30, -26, -34)
    shelf.engine.fail = {"look": ("2.wav",)}
    rows = shelf.check(loudness(-18), SaveStep())
    assert [rows[f"{number}.wav"]["status"] for number in (1, 2, 3)] == [
        "ready",
        "refused",
        "ready",
    ]
    assert rows["1.wav"]["album_group"] is None


def test_steps_that_hear_the_song_beside_get_the_whole_album(shelf: Shelf) -> None:
    _album(shelf, -20, -20, -20)
    shelf.check(RumbleStep(), SaveStep())
    seen = {
        path.name: context for call, path, context in shelf.engine.contexts if call == "measure"
    }
    third = seen["3.wav"].before
    assert third is not None and third.path.name == "2.wav"
    assert third.before is not None and third.before.path.name == "1.wav"
    assert seen["1.wav"].after is not None and seen["1.wav"].after.path.name == "2.wav"


def _quiet_end(seconds: float) -> Silence:
    return Silence(EdgeQuiet(), EdgeQuiet(EdgeSilence(seconds, "digital", -96.0)), -20, -96)


def test_a_cut_needs_silence_and_never_moves_the_times_of_lyrics(shelf: Shelf) -> None:
    shelf.song("plain.wav", seconds=6, quiet_end=4)
    shelf.song("sung.wav", seconds=6, quiet_end=4)
    shelf.song("full.wav")
    shelf.silence = {"plain.wav": _quiet_end(4), "sung.wav": _quiet_end(4)}
    (shelf.folder / "sung.lrc").write_text("[00:08.50]Late line", encoding="utf-8")
    rows = shelf.check(CutStep(least_seconds=3, keep_seconds=0.5), SaveStep())
    assert rows["plain.wav"]["steps"][0] == {
        "step": "cut",
        "name": "Cut silence",
        "detail": "3.5 s at the end",
    }
    assert rows["plain.wav"]["after"]["seconds"] == pytest.approx(6.5, abs=0.02)
    assert rows["sung.wav"]["status"] == "held" and "sung.lrc" in rows["sung.wav"]["reason"]
    assert (
        rows["full.wav"]["left_out"][0]["reason"] == "It has no long silence at its start or end."
    )


def test_the_next_check_takes_the_readings_of_the_last_one(shelf: Shelf) -> None:
    path = shelf.song("quiet.wav", -30)
    first = shelf.check(loudness(-18), SaveStep())["quiet.wav"]
    kept = {
        normalize_path(path): READING.validate_python(shelf.kept["quiet.wav"]["reading"]),
    }
    shelf.engine.calls.clear()
    second = shelf.check(loudness(-16), SaveStep(), earlier=kept)["quiet.wav"]
    assert shelf.engine.calls == []
    assert second["gain_db"] == pytest.approx(first["gain_db"] + 2, abs=0.02)
    assert shelf.check(loudness(-18), SaveStep(), earlier=kept)["quiet.wav"] == first
    old = {key: replace(reading, modified_time_ns=1) for key, reading in kept.items()}
    shelf.check(loudness(-18), SaveStep(), earlier=old)
    assert shelf.engine.calls


def test_a_stop_saves_whole_folders_only(shelf: Shelf) -> None:
    for folder in range(4):
        for number in range(20):
            shelf.song(f"{folder}/{number:02}.wav", seconds=0.05)
    rows = shelf.check(SaveStep(), stop_after=70)
    assert not shelf.ended
    assert len(shelf.kept) == 20 and len(rows) == 20  # the names repeat in every folder
    assert {Path(one["row"]["path"]).parent.name for one in shelf.kept.values()} == {"2"}


def test_a_flac_needs_no_look_to_stay_flac(shelf: Shelf) -> None:
    shelf.song("done.flac")
    rows = shelf.check(SaveStep())
    assert rows["done.flac"]["status"] == "unneeded" and shelf.engine.calls == []
    assert rows["done.flac"]["reason"] == "It has this format already."


def test_the_same_format_has_no_place_beside_the_song(shelf: Shelf) -> None:
    shelf.song("loud.flac")
    rows = shelf.check(loudness(-18), SaveStep())
    assert rows["loud.flac"]["status"] == "refused"
    assert "name of the song itself" in rows["loud.flac"]["reason"]


def test_a_format_that_beatneat_can_t_write_asks_for_save_as(shelf: Shelf) -> None:
    path = shelf.song("old.ape")
    place = ConversionPlacement(ConversionLocation.REPLACE, recovery_root=shelf.recovery)
    shelf.engine.codecs = {".ape": ("ape", True, None)}
    row = shelf.check(loudness(-18), placement=place)[path.name]
    assert row["status"] == "refused" and row["reason"].endswith("Add “Save as”.")


def test_files_from_lossy_songs_are_marked(shelf: Shelf) -> None:
    shelf.song("small.wav")
    shelf.engine.codecs = {".wav": ("mp3", False, 128)}
    row = shelf.check(SaveStep())["small.wav"]
    assert row["made_from_lossy"] and "doesn't get better" in row["notes"][0]
    assert row["after"]["bits"] == 16 and row["before"]["lossless"] is False
    again = shelf.check(SaveStep(target=ConversionTarget.OPUS, bitrate_kbps=128))["small.wav"]
    assert again["mark"] == "changes" and "once more" in again["notes"][0]


def test_a_minute_of_silence_has_no_loudness(shelf: Shelf) -> None:
    shelf.song("silent.wav", -200)
    row = shelf.check(loudness(-18), SaveStep())["silent.wav"]
    assert row["left_out"][0]["reason"] == "It is too quiet to have a loudness."
    assert row["before"]["loudness_lufs"] is None
    assert row["before"]["sample_rate_hz"] == RATE
