"""0.9.7: a scan keeps the BPM, key and mood facts of playlist rules current."""

from __future__ import annotations

import json
import shutil
from contextlib import closing
from pathlib import Path

from mutagen.id3 import ID3, TBPM, TKEY, TMOO
from sqlalchemy import select

from beatneat.application.playlist_audio_facts import (
    PlaylistAudioFacts,
    read_playlist_audio_facts,
)
from beatneat.application.plex_playlist_selection import select_playlist_tracks
from beatneat.application.uat_seed import _write_synthetic_wma, seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.db.models import InventoryRecordModel
from beatneat.db.track_measurements import MeasurementOutcome, TrackMeasurements
from beatneat.domain.plex_playlist_recipe import PlaylistRecipeInput, PlaylistRule


def _library(tmp_path: Path) -> tuple[Path, Path, Path, Path, object]:
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-playlist-tags")
    untagged = seed.source_path
    tagged = seed.media_directory / "Tagged song.mp3"
    shutil.copy2(untagged, tagged)
    tags = ID3(tagged)
    tags.add(TBPM(encoding=3, text=["126"]))
    tags.add(TKEY(encoding=3, text=["F#m"]))
    tags.add(TMOO(encoding=3, text=["Quiet", "Focused"]))
    tags.save(tagged)
    windows = seed.media_directory / "Windows song.wma"
    _write_synthetic_wma(windows)
    return seed.media_directory, untagged, tagged, windows, seed.app_paths


def _facts(service: AutomationService) -> dict[str, tuple[object, ...]]:
    model = InventoryRecordModel
    with service.session_factory() as session:
        return {
            Path(row.path).name: (
                row.playlist_audio_ready,
                row.playlist_bpm,
                row.playlist_musical_key,
                json.loads(row.playlist_moods) if row.playlist_moods else None,
            )
            for row in session.execute(
                select(
                    model.path,
                    model.playlist_audio_ready,
                    model.playlist_bpm,
                    model.playlist_musical_key,
                    model.playlist_moods,
                )
            )
        }


def test_a_scan_fills_the_playlist_tag_facts_of_every_file_it_reads(tmp_path: Path) -> None:
    root, untagged, tagged, windows, app_paths = _library(tmp_path)
    with closing(AutomationService.open(app_paths)) as service:  # type: ignore[arg-type]
        service.scan(roots=[root])
        facts = _facts(service)
    assert facts[tagged.name] == (True, 126.0, "f#m", ["quiet", "focused"])
    assert facts[untagged.name] == (True, None, None, [])
    # A format whose BPM, key and mood tags BeatNeat does not read has none to read: the rules
    # use BeatNeat's own measurements for it instead of waiting for a read that never comes.
    assert facts[windows.name] == (True, None, None, [])


def test_a_format_without_readable_tags_counts_as_read_without_reading_the_file(
    tmp_path: Path,
) -> None:
    _root, _untagged, _tagged, windows, _paths = _library(tmp_path)
    assert read_playlist_audio_facts(windows) == PlaylistAudioFacts()
    # An unknown suffix is no media file: nothing is claimed for it.
    other = windows.with_suffix(".txt")
    other.write_text("not audio", encoding="utf-8")
    assert read_playlist_audio_facts(other) is None


def test_a_format_without_readable_tags_matches_by_its_measurement(tmp_path: Path) -> None:
    root, _untagged, _tagged, windows, app_paths = _library(tmp_path)
    with closing(AutomationService.open(app_paths)) as service:  # type: ignore[arg-type]
        service.scan(roots=[root])
        model = InventoryRecordModel
        with service.session_factory.begin() as session:
            track = session.scalars(select(model).where(model.path == str(windows))).one()
            TrackMeasurements(session).save(
                "tempo_key",
                [
                    MeasurementOutcome(
                        track.id, track.size_bytes, track.modified_time_ns, "measured", 98.0, "Am"
                    )
                ],
                run_id=None,
            )
            identifier = track.id
        recipe = PlaylistRecipeInput(
            name="Slow in A minor", rule=PlaylistRule(bpm_min=95, bpm_max=100, musical_key="Am")
        )
        with service.session_factory() as session:
            found = select_playlist_tracks(session, recipe, root)
    assert [row.id for row in found.tracks] == [identifier]
    assert found.unindexed == 0


def _aiff(path: Path) -> Path:
    """A short 16-bit mono AIFF without tags."""

    import struct

    frames = 800
    rate = bytes.fromhex("400cfa00000000000000")  # 8,000 Hz as an 80-bit extended float
    common = struct.pack(">HIH", 1, frames, 16) + rate

    def chunk(name: bytes, data: bytes) -> bytes:
        return name + struct.pack(">I", len(data)) + data + (b"\0" if len(data) % 2 else b"")

    body = b"AIFF" + chunk(b"COMM", common) + chunk(b"SSND", b"\0" * 8 + b"\0" * frames * 2)
    path.write_bytes(b"FORM" + struct.pack(">I", len(body)) + body)
    return path


def test_wav_and_aiff_tempo_key_and_mood_frames_are_read(tmp_path: Path) -> None:
    """0.9.7 review: WAV and AIFF keep these tags in an ID3 chunk (DJ libraries): a tag
    always wins, so they are read like an MP3's."""

    from mutagen.aiff import AIFF
    from mutagen.wave import WAVE

    from beatneat.audio.synthetic_media import write_wav

    wav = write_wav(tmp_path / "Tagged wave.wav")
    aiff = _aiff(tmp_path / "Tagged form.aiff")
    for path, kind in ((wav, WAVE), (aiff, AIFF)):
        audio = kind(path)
        audio.add_tags()
        audio.tags.add(TBPM(encoding=3, text=["128"]))
        audio.tags.add(TKEY(encoding=3, text=["Am"]))
        audio.tags.add(TMOO(encoding=3, text=["Calm"]))
        audio.save()
        assert read_playlist_audio_facts(path) == PlaylistAudioFacts(128.0, "am", ("calm",))
    plain = write_wav(tmp_path / "Plain wave.wav")
    assert read_playlist_audio_facts(plain) == PlaylistAudioFacts()
    plain_aiff = _aiff(tmp_path / "Plain form.aif")
    assert read_playlist_audio_facts(plain_aiff) == PlaylistAudioFacts()


def test_the_scan_reads_an_id3_chunks_tempo_key_and_mood_with_the_inspection(
    tmp_path: Path, monkeypatch
) -> None:
    """0.9.7 review (speed): a WAV or AIFF file is opened once by the scan's inspector; its
    playlist facts come from the tag the inspection read, the same as a second read gives."""

    from mutagen.aiff import AIFF
    from mutagen.wave import WAVE

    from beatneat.application import playlist_audio_facts
    from beatneat.application.playlist_audio_facts import inspect_with_playlist_tags
    from beatneat.audio.synthetic_media import write_wav

    wav = write_wav(tmp_path / "Tagged wave.wav")
    aiff = _aiff(tmp_path / "Tagged form.aiff")
    plain = write_wav(tmp_path / "Plain wave.wav")
    for path, kind in ((wav, WAVE), (aiff, AIFF)):
        audio = kind(path)
        audio.add_tags()
        audio.tags.add(TBPM(encoding=3, text=["128"]))
        audio.tags.add(TKEY(encoding=3, text=["Am"]))
        audio.tags.add(TMOO(encoding=3, text=["Calm"]))
        audio.save()
    expected = {path: read_playlist_audio_facts(path) for path in (wav, aiff, plain)}

    def second_read(_path: Path) -> None:
        raise AssertionError("The scan opened the file a second time for its playlist facts.")

    monkeypatch.setattr(playlist_audio_facts, "read_playlist_audio_facts", second_read)
    for path, facts in expected.items():
        inspected = inspect_with_playlist_tags(path)
        assert facts is not None
        assert inspected.playlist_audio_fields == facts.document()
        assert inspected.musical_tag_values is None  # never carried back from a worker


def test_the_inspections_musical_texts_equal_a_snapshots(tmp_path: Path) -> None:
    """The texts the inspection takes from its parsed tag are those a snapshot of the file
    gives (``read_musical_tags``), for plain and unusual tags alike."""

    from mutagen.id3 import TXXX
    from mutagen.wave import WAVE

    from beatneat.audio import tag_preservation
    from beatneat.audio.media import inspect_media
    from beatneat.audio.musical_tags import read_musical_tags
    from beatneat.audio.synthetic_media import write_wav

    variants = {
        "plain": [],
        "tempo key mood": [
            TBPM(encoding=3, text=["128"]),
            TKEY(encoding=3, text=["Am"]),
            TMOO(encoding=3, text=["Calm", "Warm"]),
        ],
        "described mood": [TXXX(encoding=1, desc="Mood", text=["Bright"])],
        "other described text": [TXXX(encoding=1, desc="Label", text=["Synthetic"])],
        "empty tempo": [TBPM(encoding=3, text=[""])],
    }
    for version in (3, 4):
        for name, frames in variants.items():
            path = write_wav(tmp_path / f"{name} v2.{version}.wav")
            audio = WAVE(path)
            audio.add_tags()
            for frame in frames:
                audio.tags.add(frame)
            audio.save(v2_version=version)
            expected = read_musical_tags(path, tag_preservation.capture(path), include_mood=True)
            assert inspect_media(path).musical_tag_values == expected, (name, version)
