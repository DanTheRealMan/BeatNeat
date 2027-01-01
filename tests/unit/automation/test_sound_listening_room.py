"""0.9.11: the samples of a check: which songs to hear, and what a person hears of them."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from tests.sound_fixtures import FakeListeningEngine
from tests.sound_workshop import Workshop, open_workshop
from tests.unit.automation.test_sound_writes import LOUD

from beatneat.application.sound_readings import Silence
from beatneat.application.sound_samples import Why, samples_root
from beatneat.automation import sound_listening, sound_operations
from beatneat.automation.sound_listening import ListeningRoom
from beatneat.config import UserSettings
from beatneat.db.sound_facts_repository import known_songs
from beatneat.domain.edge_silence import EdgeQuiet, EdgeSilence
from beatneat.domain.sound_chain import from_document
from beatneat.domain.sound_plan import SoundCancelled, SoundEngineError

FLAC = {"step": "save", "target": "flac"}


@pytest.fixture
def workshop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Workshop]:
    with open_workshop(tmp_path, monkeypatch) as made:
        yield made


@pytest.fixture
def room(
    workshop: Workshop, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[ListeningRoom]:
    monkeypatch.setattr(sound_listening, "listening_engine", lambda _settings: ENGINE)
    made = ListeningRoom(workshop.service.session_factory, tmp_path / "cache", UserSettings)
    yield made
    made.close()
    assert not any(samples_root(tmp_path / "cache").glob("*"))


ENGINE = FakeListeningEngine()


def test_the_check_itself_says_which_songs_show_the_most(
    workshop: Workshop, room: ListeningRoom, monkeypatch: pytest.MonkeyPatch
) -> None:
    quiet = {"01.wav": 0.5, "02.wav": 4.25, "03.wav": 1.0}

    def silence(path: Path, _stop: object) -> Silence:
        end = EdgeSilence(quiet.get(path.name, 0.0), "digital", -90.0)
        return Silence(EdgeQuiet(), EdgeQuiet(end, EdgeSilence(0.25, "near", -70.0)), -20, -20)

    monkeypatch.setattr(sound_operations, "read_silence", lambda _settings: silence)
    songs = workshop.album(-30, -24, -20)
    workshop.song("Not in the Library.wav", level_db=-34)
    cut = {"step": "cut"}
    run_id = workshop.check(cut, LOUD, FLAC)["run_id"]

    with workshop.service.session_factory() as session:
        known = {song.path.name: song for song in known_songs(session, check_run_id=run_id)}
        assert all(song.silence_seconds is None for song in known_songs(session, songs))
    assert len(known) == 4 and known["Not in the Library.wav"].title == ""
    assert known["02.wav"].silence_seconds == 4.25 and known["02.wav"].title == "Song 2"
    levels = [known[name].loudness_lufs for name in ("01.wav", "02.wav", "03.wav")]
    assert None not in levels and levels == sorted(levels)

    chain = from_document({"steps": [cut, LOUD, FLAC]})
    found = {one.why: one.song.path.name for one in room.typical(run_id, chain)}
    assert found[Why.LOUDEST] == "03.wav" and found[Why.QUIETEST] == "Not in the Library.wav"
    assert found[Why.LONGEST_SILENCE] == "02.wav"
    rest = room.typical(run_id, chain, leave_out=[songs[2]])
    assert "03.wav" not in {one.song.path.name for one in rest}


def test_a_sample_comes_from_the_plan_of_the_check(
    workshop: Workshop, room: ListeningRoom, tmp_path: Path
) -> None:
    (song,) = workshop.album(-30)
    before = song.read_bytes()
    run_id = workshop.check(LOUD, FLAC)["run_id"]
    sample = room.sample(run_id, song)
    assert sample.path.is_file() and samples_root(tmp_path / "cache") in sample.path.parents
    assert sample.louder_by_lu is not None and sample.louder_by_lu > 10
    assert song.read_bytes() == before and [*song.parent.iterdir()] == [song]
    with pytest.raises(SoundCancelled):
        room.sample(run_id, song, is_cancelled=lambda: True)

    # Another song by now: the plan names samples of the one that was checked.
    song.write_bytes(before + b"\0\0")
    with pytest.raises(SoundEngineError, match="changed after the check"):
        room.sample(run_id, song)
    with pytest.raises(SoundEngineError, match="Check the songs again"):
        room.sample("another-check", song)
    song.unlink()
    with pytest.raises(SoundEngineError, match="can't be read"):
        room.sample(run_id, song)


def test_a_song_that_is_copied_as_it_is_has_nothing_to_compare(
    workshop: Workshop, room: ListeningRoom, tmp_path: Path
) -> None:
    (song,) = workshop.album(-30)
    away = {"place": "mirror_tree", "folder": str(tmp_path / "Car")}
    done = workshop.check({"step": "cut"}, **away)
    assert workshop.rows(done["run_id"])["items"][0]["status"] == "copy"
    with pytest.raises(SoundEngineError, match="Nothing is done to the sound"):
        room.sample(done["run_id"], song)
    assert room.typical(done["run_id"], from_document({"steps": [{"step": "cut"}]})) == ()
