"""One new file: its sound, its second try and its tags."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from mutagen import File as MutagenFile
from mutagen.id3 import TIT2, TXXX
from mutagen.wave import WAVE
from tests.sound_fixtures import FakeSoundEngine, loudness, song_plan, write_tone

from beatneat.application.sound_new_file import (
    AlbumLoudness,
    SongMaker,
    SongStopped,
    copy_as_it_is,
    sha256_of,
)
from beatneat.audio.whole_tags import loudness_of
from beatneat.domain.format_conversion import ConversionTarget
from beatneat.domain.sound_chain import LimiterStep, SaveStep

WAV = SaveStep(target=ConversionTarget.WAV)


def _song(folder: Path, name: str = "song.wav", *, tags: bool = True) -> Path:
    path = write_tone(folder / name, 1, level_db=-30)
    if tags:
        wave = WAVE(path)
        wave.add_tags()
        wave.tags.add(TIT2(encoding=3, text=["Title"]))
        wave.tags.add(TXXX(encoding=3, desc="REPLAYGAIN_ALBUM_GAIN", text=["-9.00 dB"]))
        wave.tags.add(TXXX(encoding=3, desc="Mine", text=["kept"]))
        wave.save()
    return path


def _maker(engine: FakeSoundEngine, **more: object) -> SongMaker:
    return SongMaker(engine, -18, **more)  # type: ignore[arg-type]


def test_the_new_file_has_all_tags_and_only_new_loudness(tmp_path: Path) -> None:
    engine, song, stage = FakeSoundEngine(), _song(tmp_path), tmp_path / "new.wav"
    plan = song_plan(engine, song, loudness(), WAV, gain_db=6)
    maker = _maker(engine)
    proof = maker.make_alone(song, stage, plan)
    maker.tag(song, stage, plan, proof)
    maker.recheck(stage, proof)
    tags = str(MutagenFile(stage).tags)
    assert "Title" in tags and "kept" in tags
    assert set(loudness_of(stage)) == {"REPLAYGAIN_TRACK_GAIN", "REPLAYGAIN_TRACK_PEAK"}


def test_the_songs_own_sound_keeps_its_loudness_tags(tmp_path: Path) -> None:
    engine, song, stage = FakeSoundEngine(), _song(tmp_path), tmp_path / "new.wav"
    plan = song_plan(engine, song, WAV)
    proof = _maker(engine).make_alone(song, stage, plan)
    assert proof.method == "identical_pcm"
    _maker(engine).tag(song, stage, plan, proof)
    assert loudness_of(stage) == {"REPLAYGAIN_ALBUM_GAIN": "-9.00 dB"}


def test_a_whole_album_gets_its_own_loudness_too(tmp_path: Path) -> None:
    engine = FakeSoundEngine()
    songs = [_song(tmp_path, f"{name}.wav") for name in ("one", "two")]
    stages = [tmp_path / f"new {song.name}" for song in songs]
    plans = [song_plan(engine, song, loudness(), WAV, gain_db=6) for song in songs]
    maker = _maker(engine)
    proofs = [maker.make(*parts) for parts in zip(songs, stages, plans, strict=True)]
    album = AlbumLoudness.of(proofs, stages)
    for song, stage, plan, proof in zip(songs, stages, plans, proofs, strict=True):
        maker.tag(song, stage, plan, proof, album)
    first, second = (loudness_of(stage) for stage in stages)
    assert first == second and len(first) == 5
    assert first["REPLAYGAIN_ALBUM_GAIN"] == first["REPLAYGAIN_TRACK_GAIN"] != "-9.00 dB"


def test_a_song_that_never_had_loudness_tags_gets_none_from_a_plain_step(tmp_path: Path) -> None:
    engine, song, stage = FakeSoundEngine(), _song(tmp_path, tags=False), tmp_path / "new.wav"
    plan = song_plan(engine, song, LimiterStep(), WAV)
    maker = _maker(engine)
    maker.tag(song, stage, plan, maker.make_alone(song, stage, plan))
    assert loudness_of(stage) == {}


def test_a_file_that_is_too_loud_is_made_once_more_and_then_refused(tmp_path: Path) -> None:
    engine, song = FakeSoundEngine(overshoot_db=0.5), _song(tmp_path)
    steps = loudness(), SaveStep(target=ConversionTarget.OPUS, bitrate_kbps=128)
    plan = song_plan(engine, song, *steps, gain_db=28.8)
    proof = _maker(engine).make_alone(song, tmp_path / "one.opus", plan)
    assert [call for call, _name in engine.calls].count("render") == 2
    assert proof.measure.true_peak_dbtp == pytest.approx(-1.7, abs=0.05)
    engine.overshoot_db = 5
    with pytest.raises(ValueError, match=r"above -1 dB, also when it is made 3.0 dB quieter"):
        _maker(engine).make_alone(song, tmp_path / "two.opus", plan)


def test_the_second_try_is_as_much_quieter_as_the_first_was_too_loud(tmp_path: Path) -> None:
    # The limit is the one that was chosen, and a lossy format lifts the peaks by 1.6 dB.
    engine, song = FakeSoundEngine(overshoot_db=1.6), _song(tmp_path)
    steps = LimiterStep(ceiling_dbtp=-2), SaveStep(target=ConversionTarget.OPUS)
    plan = replace(song_plan(engine, song, loudness(), *steps, gain_db=30), ceiling_dbtp=-2)
    proof = _maker(engine).make_alone(song, tmp_path / "one.opus", plan)
    assert [call for call, _name in engine.calls].count("render") == 2
    assert proof.measure.true_peak_dbtp == pytest.approx(-2.1, abs=0.02)
    engine.overshoot_db = 5
    with pytest.raises(ValueError, match=r"above -2 dB, also when it is made 3.0 dB quieter"):
        _maker(engine).make_alone(song, tmp_path / "two.opus", plan)


def test_what_the_engine_refuses_or_stops_is_told_apart(tmp_path: Path) -> None:
    engine, song = FakeSoundEngine(fail={"prove": ("song.wav",)}), _song(tmp_path)
    plan = song_plan(engine, song, loudness(), WAV, gain_db=6)
    with pytest.raises(ValueError, match=r"song.wav can't be done"):
        _maker(engine).make(song, tmp_path / "one.wav", plan)
    with pytest.raises(SongStopped):
        _maker(engine, should_stop=lambda: True).make(song, tmp_path / "two.wav", plan)


def test_a_copy_is_the_same_file(tmp_path: Path) -> None:
    song = _song(tmp_path)
    digest = copy_as_it_is(song, tmp_path / "copy.wav")
    assert (tmp_path / "copy.wav").read_bytes() == song.read_bytes()
    assert digest == sha256_of(song)
