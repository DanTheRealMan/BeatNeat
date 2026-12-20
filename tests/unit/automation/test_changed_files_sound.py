"""Synthetic concurrent writes and comparison continuity (T1166 review)."""

import os
from pathlib import Path

import pytest
from mutagen.apev2 import APEv2
from sqlalchemy import text
from tests.unit.audio.test_native_audio_formats import _aiff
from tests.unit.automation.test_changed_files import engine, replace, song
from tests.unit.automation.test_changed_files import library as _fixture

from beatneat.application import comparison_reader as reader
from beatneat.audio import synthetic_media as synthetic

library = _fixture


@pytest.mark.parametrize("suffix", [".mp3", ".mp2"])
def test_mpeg_comparisons_do_not_mix_their_ape_free_sound_with_duplicates(library, suffix):
    from beatneat.application.file_checks import FileCheckMemory, check_version, identity_of
    from beatneat.audio.id3_writer import mp3_audio_payload_digest

    data = synthetic.mpeg_frames(layer=3 if suffix == ".mp3" else 2)
    path = library.paths.data_dir / "Music" / ("saved" + suffix)
    path.write_bytes(data)
    tag = APEv2()
    tag["Title"] = "New title"
    tag.save(path)
    path = song(library, path.name, data=path.read_bytes())
    legacy = mp3_audio_payload_digest(path)
    memory = FileCheckMemory(library.session_factory, may_store=True)
    assert memory.remember(
        str(path), "audio_payload", {"digest": legacy.hex()}, identity_of(str(path))
    )
    memory.flush()
    check = engine(library)
    assert check.run()["counts"] == {"audio_same": 1}
    assert check.run(remember=True)["counts"] == {"remembered": 1}
    with library.session_factory() as session:
        version, sound = session.execute(
            text("select audio_version,audio_sha256 from file_comparisons")
        ).one()
    assert version != check_version("audio_payload", str(path))
    assert sound != legacy
    path.write_bytes(data)
    assert check.run()["counts"] == {"tags": 1}


def test_new_whole_mp3_record_has_its_own_sound_version(library):
    from beatneat.application.file_checks import check_version

    path = song(library)
    engine(library).run(remember=True)
    with library.session_factory() as session:
        version = session.scalar(text("select audio_version from file_comparisons"))
    assert version != check_version("audio_payload", str(path))


def test_locked_file_keeps_last_finding_until_a_successful_check(library, monkeypatch):
    path = song(library)
    check = engine(library)
    check.run(remember=True)
    replace(path, b"other")
    assert check.run()["counts"] == {"different": 1}
    with monkeypatch.context() as patch:
        patch.setattr(reader, "read_file", lambda *a: reader.Read(problem="unreadable"))
        assert check.run()["counts"] == {"unreadable": 1}
        (item,) = check.results(outcome="needs_look")["items"]
        assert item["outcome"] == "different" and item["last_problem"] == "unreadable"
        assert not item["accept"]
    replace(path, b"music")
    assert check.run()["counts"] == {"same": 1}
    assert not check.results(outcome="needs_look")["items"]


def test_content_before_date_and_tags_before_sound(library):
    payload = b"\xff\xfb\x90\x64" + b"music" * 100
    path = song(library, data=payload)
    check = engine(library)
    check.run(remember=True)
    when = path.stat().st_mtime_ns + 2_000_000_000
    os.utime(path, ns=(when, when))
    assert check.run()["counts"] == {"same": 1}
    with library.session_factory() as session:
        row = session.execute(
            text("select modified_time_ns,audio_sha256,sha256 from file_comparisons")
        ).one()
        assert row[0] == when and row[1] == row[2] and row[1]
    path.write_bytes(payload + b"TAG" + bytes(125))
    assert check.run()["counts"] == {"tags": 1}
    assert (
        check.results(outcome="saved_since")["items"][0]["result"]
        == "Only the tags or the cover changed. That is normal after a save. "
        "BeatNeat can't tell a damaged tag from a changed one."
    )
    replace(path, b"X" + path.read_bytes()[1:])
    assert check.run()["counts"] == {"sound_saved": 1}
    (item,) = check.results(outcome="needs_look")["items"]
    assert item["result"] == "Needs a look: the sound changed with a save"
    assert item["comparison"] == "Whole file"
    assert check.run()["counts"] == {"sound_saved": 1}


def test_wave_and_mp3_remember_both_checksums_in_one_read_and_unknown_stays_whole(library):
    import hashlib
    import wave

    from beatneat.audio.media import media_audio_payload_digest

    wav = library.paths.data_dir / "Music" / "song.wav"
    with wave.open(str(wav), "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(8000)
        stream.writeframes(bytes(12 * reader.CHUNK))
    song(library, wav.name, data=wav.read_bytes())
    mp3 = song(
        library,
        "larger.mp3",
        data=b"\xff\xfb\x90\x64" + bytes(13 * reader.CHUNK) + b"TAG" + bytes(125),
    )
    bad = song(library, "broken.wav", data=b"no header")
    run = engine(library).run(remember=True)
    assert run["bytes_read"] == sum(p.stat().st_size for p in [mp3, wav, bad])
    with library.session_factory() as session:
        for path, whole, sound in session.execute(
            text(
                "select i.path,c.sha256,c.audio_sha256 from inventory_records i "
                "join file_comparisons c on c.inventory_record_id=i.id"
            )
        ):
            p = Path(path)
            assert whole == hashlib.sha256(p.read_bytes()).digest()
            if p == bad:
                assert sound is None
            else:
                assert sound == media_audio_payload_digest(p)
    results = engine(library).results()["items"]
    assert [r["path"] for r in results if r["sound_recorded"] is False] == [str(bad)]


def _seven_formats(folder: Path) -> dict[str, bytes]:
    return {
        "mp3": synthetic.mpeg_frames(layer=3),
        "flac": synthetic.flac_bytes(),
        "ogg": synthetic.ogg_vorbis_bytes(),
        "opus": synthetic.write_ogg_opus(folder / "fixture.opus", comments={}).read_bytes(),
        "wav": synthetic.wav_bytes(),
        "aiff": _aiff(folder / "fixture.aiff").read_bytes(),
        "m4a": synthetic.mp4_aac_bytes(),
    }


@pytest.mark.parametrize("damage", ["sound byte", "cut in half", "broken header"])
def test_seven_formats_with_damage_cannot_be_accepted_as_ordinary_saves(library, damage):
    check = engine(library)
    tracks = {
        suffix: song(library, f"track.{suffix}", data=data)
        for suffix, data in _seven_formats(library.paths.data_dir).items()
    }
    assert check.run(remember=True)["counts"] == {"remembered": 7}
    assert all(row["sound_recorded"] for row in check.results()["items"])
    for suffix, path in tracks.items():
        data = bytearray(path.read_bytes())
        if damage == "cut in half":
            del data[len(data) // 2 :]
        elif damage == "sound byte":
            data[-9] ^= 1
        else:
            data[4 if suffix == "m4a" else 0] ^= 1
        stamp = path.stat().st_mtime_ns + 2_000_000_000
        path.write_bytes(data)
        os.utime(path, ns=(stamp, stamp))
    check.run()
    results = {Path(item["path"]).suffix[1:]: item for item in check.results()["items"]}
    outcomes = {suffix: row["outcome"] for suffix, row in results.items()}
    assert set(outcomes.values()) <= {"sound_saved", "sound_lost"}, outcomes
    for row in results.values():
        if row["outcome"] == "sound_lost":
            assert row["result"] == "The sound could be read before and can't be read now."
    assert len(check.results(outcome="needs_look")["items"]) == 7
    assert check.preview(use_filter="everything")["use_count"] == 0


def test_ogg_comments_are_excluded_and_shorter_unreadable_streams_are_named(library):
    original = {"TITLE": ["Before"]}
    edited = {"TITLE": ["Changed title"]}
    opus = synthetic.write_ogg_opus(library.paths.data_dir / "first.opus", comments=original)
    one = song(library, "one.opus", data=opus.read_bytes())
    two = song(library, "two.ogg", data=synthetic.ogg_vorbis_bytes(comments=original))
    unknown = song(library, "unrecognized.ogg", data=b"unknown stream")
    check = engine(library)
    check.run(remember=True)
    new_opus = synthetic.write_ogg_opus(library.paths.data_dir / "next.opus", comments=edited)
    one.write_bytes(new_opus.read_bytes())
    two.write_bytes(synthetic.ogg_vorbis_bytes(comments=edited))
    unknown.write_bytes(b"cut")
    assert check.run()["counts"] == {"tags": 2, "sound_uncertain": 1}
    assert check.preview(use_filter="everything")["use_count"] == 2
    (item,) = check.results(outcome="needs_look")["items"]
    assert item["path"] == str(unknown) and "can't separate the sound" in item["result"]


@pytest.mark.parametrize("id3v1", [False, True])
def test_ape_tag_after_mp3_sound_is_a_tag_change(library, id3v1):
    path = song(library, data=synthetic.mpeg_frames(layer=3))
    check = engine(library)
    check.run(remember=True)
    tags = APEv2()
    tags["Title"] = "Behind the gate"
    tags.save(path)
    if id3v1:
        with path.open("ab") as stream:
            stream.write(b"TAG" + bytes(125))
    assert check.run()["counts"] == {"tags": 1}
