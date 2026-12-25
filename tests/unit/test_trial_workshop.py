"""The trial's workshop on its own: its songs, how they sound, their faults, the made-up moods."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from scripts.trial import audio_faults, audio_sounds, workshop
from scripts.trial.audio_sounds import RATE, Music

ROOT = Path(__file__).resolve().parents[2]


def loudness(sound: np.ndarray) -> float:
    return float(20 * np.log10(np.sqrt(np.square(sound).mean())))


def test_every_file_of_the_demo_has_a_place_of_its_own() -> None:
    paths = [str(song.path).casefold() for song in workshop.ALL_FILES]
    assert len(paths) == len(set(paths))
    assert {song.folder.partition("/")[0] for song in workshop.SONGS} == {workshop.WORKSHOP}
    assert all(song.music is not None for song in workshop.SONGS)
    assert {song.fault for song in workshop.SONGS} - {""} <= set(audio_faults.FAULTS)


def test_a_song_is_always_the_same_and_as_loud_as_asked() -> None:
    music = Music("One", seconds=3, bpm=120, key="A minor", level=-24.0)
    first = audio_sounds.play(music)
    assert len(first) == 3 * RATE
    assert np.array_equal(first, audio_sounds.play(music))
    assert loudness(first) == pytest.approx(-24.0, abs=0.01)
    assert not np.array_equal(first, audio_sounds.play(Music("Two", 3, 120, "A minor", -24.0)))


def test_what_lies_around_a_song() -> None:
    music = Music("One", seconds=2, before=(("silence", 1.0),), after=(("hiss", 1.0),))
    sound = audio_sounds.play(music)
    assert len(sound) == 4 * RATE
    assert not sound[:RATE].any()
    assert loudness(sound[-RATE:]) == pytest.approx(-72.0, abs=0.5)
    with pytest.raises(ValueError, match="nonsense"):
        audio_sounds.play(Music("One", after=(("nonsense", 1.0),)))


def flac(sound: bytes) -> bytes:
    """A FLAC file's skeleton: the facts about its sound, one block of padding, the sound."""

    facts = bytes(range(34))
    return b"fLaC\x00\x00\x00\x22" + facts + b"\x81\x00\x00\x04" + bytes(4) + sound


def test_faults_of_flac_files_leave_the_sound_whole() -> None:
    sound = b"\xff\xf8" + bytes(range(256)) * 8
    whole = flac(sound)
    start = len(whole) - len(sound)
    for fault in ("lost block", "junk", "other checksum"):
        spoiled = audio_faults.FAULTS[fault](whole)
        assert spoiled.endswith(sound)
        assert len(spoiled) > len(whole)
        # Only the last one changes what the file says about its sound: the checksum.
        assert (spoiled[:start] == whole[:start]) == (fault != "other checksum")
        assert spoiled[:26] == whole[:26]
        assert spoiled[42:start] == whole[42:start]
    scratched = audio_faults.scratched(whole)
    assert len(scratched) == len(whole)
    assert scratched != whole


def test_the_made_up_moods_need_no_add_on() -> None:
    """In a program of its own: the stand-in changes modules for good."""

    code = f"""
import sys
sys.path.insert(0, {str(ROOT)!r})
from scripts.trial import audio_sounds, mood_stand_in
mood_stand_in.watch_for_imports()
import numpy as np
from pathlib import Path
from beatneat.audio import mood_detector, mood_signal
assert mood_signal._RUNTIME == {{}}
energy = mood_detector.load_mood_detector(Path())
feel = mood_detector.load_essentia_detector(Path())
def heard(bpm, key):
    sound = audio_sounds.play(audio_sounds.Music("One", 24, bpm, key))
    rate = mood_signal.SAMPLE_RATE
    places = np.arange(24 * rate) * audio_sounds.RATE / rate
    pcm = np.interp(places, np.arange(len(sound)), sound).astype("<f4").tobytes()
    return energy.scores(pcm)[0], feel.scores(pcm).emomusic[1]
fast, glad = heard(140, "C major")
slow, sad = heard(84, "A minor")
assert fast > slow and glad > sad
"""
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
