"""0.7.95, ruling (cl): an album write aligns the frames a compilation rip left.

Each format starts with the frames of a track ripped from a compilation (original date 1990, the
compilation flag, a "Various Artists" album-artist sort) plus unrelated keys, then a staged album
write with a plan gives the original-date frames the album's date, removes the flag and the sort
and keeps everything else; without a plan (``preserve``, a write that keeps the album, a Various
Artists original) every frame stays byte for byte. Synthetic fixtures only.
"""

from __future__ import annotations

import shutil
import subprocess  # nosec B404
from pathlib import Path, PureWindowsPath
from typing import Any, cast

import pytest
from mutagen.flac import FLAC
from mutagen.id3 import ID3, TCMP, TDOR, TORY, TSO2, TSOP, TXXX
from mutagen.mp4 import MP4
from mutagen.oggvorbis import OggVorbis

from beatneat.application.mutation_plan import (
    SourceIdentity,
    build_mutation_manifest,
    deserialize_mutation_manifest,
    serialize_mutation_manifest,
)
from beatneat.audio.album_frames import read_album_frames, stale_kinds
from beatneat.audio.id3_writer import ID3WriteError, ManagedID3Values, stage_id3_copy
from beatneat.audio.media import inspect_media
from beatneat.audio.synthetic_media import write_flac, write_mp2, write_ogg_vorbis
from beatneat.audio.tag_preservation import before_state_document, capture
from beatneat.domain.album_frames import (
    ALBUM_ARTIST_SORT,
    COMPILATION,
    ORIGINAL_DATE,
    AlbumFramePlan,
    plan_album_frames,
)

ALBUM_DATE = "1970-09-23"
PLAN = AlbumFramePlan(ALBUM_DATE)


def _mp3(tmp_path: Path, *, sort: str = "Various Artists") -> Path:
    path = write_mp2(
        tmp_path / "source.mp3",
        layer=3,
        tags={"title": "Oye Como Va", "artist": "Santana", "album": "Abraxas"},
    )
    tags = ID3(path)
    tags.add(cast(Any, TDOR)(encoding=1, text=["1990-05-01"]))
    tags.add(cast(Any, TORY)(encoding=1, text=["1990"]))
    tags.add(cast(Any, TXXX)(encoding=1, desc="originalyear", text=["1990"]))
    tags.add(cast(Any, TXXX)(encoding=1, desc="UNRELATED", text=["kept"]))
    tags.add(cast(Any, TCMP)(encoding=1, text=["1"]))
    tags.add(cast(Any, TSO2)(encoding=1, text=[sort]))
    tags.add(cast(Any, TSOP)(encoding=1, text=["Santana"]))
    tags.save(path, v2_version=3)
    return path


def _comments() -> dict[str, list[str]]:
    return {
        "title": ["Oye Como Va"],
        "artist": ["Santana"],
        "album": ["Abraxas"],
        "originaldate": ["1990-05-01"],
        "originalyear": ["1990"],
        "compilation": ["1"],
        "albumartistsort": ["Various Artists"],
        "unrelated": ["kept"],
    }


def _values(path: Path, plan: AlbumFramePlan | None) -> ManagedID3Values:
    metadata = inspect_media(path).metadata
    return ManagedID3Values(
        title=metadata.title,
        artist="; ".join(metadata.artists) or None,
        album_artist="Santana",
        album=metadata.album,
        track_number=metadata.track_number,
        track_total=metadata.track_total,
        disc_number=metadata.disc_number,
        disc_total=metadata.disc_total,
        date=ALBUM_DATE,
        genre=metadata.genre,
        album_frames=plan,
    )


def test_the_plan_follows_the_setting_the_album_write_and_the_album_artist() -> None:
    def plan(**overrides: Any) -> AlbumFramePlan | None:
        values: dict[str, Any] = {
            "album_written": True,
            "date": ALBUM_DATE,
            "album_artist": "Santana",
        }
        values.update(overrides)
        setting = str(values.pop("setting", "align"))
        return plan_album_frames(setting, **values)

    assert plan() == AlbumFramePlan(ALBUM_DATE)
    assert plan(setting="preserve") is None
    assert plan(album_written=False) is None
    # 0.7.99 (unreleased): without a date the compilation frames still go (album_frames_without_
    # date = clear_compilation_frames); the original-date frames are left as they are.
    assert plan(date=None) == AlbumFramePlan(None, align_original_date=False)
    assert plan(date=None).fields() == {COMPILATION, ALBUM_ARTIST_SORT}
    assert plan(date=None, without_date="skip") is None
    assert plan(date="23/09/1970") is None
    assert plan(album_artist="Various Artists") is None  # a Various Artists original keeps them
    assert plan(date="1970").fields() == {ORIGINAL_DATE, COMPILATION, ALBUM_ARTIST_SORT}
    assert PLAN.value_for("originalyear") == "1970"
    assert PLAN.value_for("ORIGINALDATE") == ALBUM_DATE
    with pytest.raises(ValueError):
        AlbumFramePlan("1970-9-23")


def test_an_mp3_album_write_aligns_the_frames_and_keeps_every_other(tmp_path: Path) -> None:
    source = _mp3(tmp_path)
    staged = tmp_path / "staged.mp3"

    stage_id3_copy(source, staged, _values(source, PLAN))

    tags = ID3(staged)
    assert [str(text) for text in tags.getall("TDOR")[0].text] == [ALBUM_DATE]
    assert list(tags["TXXX:originalyear"].text) == ["1970"]
    assert not tags.getall("TCMP") and not tags.getall("TSO2")
    assert list(tags["TXXX:UNRELATED"].text) == ["kept"]
    assert list(tags["TSOP"].text) == ["Santana"]
    assert (
        stale_kinds(read_album_frames(staged) or {}, date=ALBUM_DATE, album_artist="Santana") == {}
    )


def test_the_id3_frames_in_memory_take_the_date_or_the_year() -> None:
    from beatneat.audio.album_frames import apply_id3_album_frames, id3_album_frames_written

    tags = ID3()
    tags.add(cast(Any, TORY)(encoding=1, text=["1990"]))
    tags.add(cast(Any, TXXX)(encoding=1, desc="ORIGINALDATE", text=["1990-05-01"]))
    tags.add(cast(Any, TXXX)(encoding=1, desc="compilation", text=["1"]))
    tags.add(cast(Any, TXXX)(encoding=1, desc="ALBUMARTISTSORT", text=["VA"]))
    assert not id3_album_frames_written(tags, PLAN)

    apply_id3_album_frames(tags, PLAN)

    assert [str(text) for text in tags.getall("TORY")[0].text] == ["1970"]
    assert list(tags["TXXX:ORIGINALDATE"].text) == [ALBUM_DATE]
    assert not tags.getall("TXXX:compilation") and not tags.getall("TXXX:ALBUMARTISTSORT")
    assert not tags.getall("TDOR")  # none is added
    assert id3_album_frames_written(tags, PLAN)


def test_a_real_album_artist_sort_name_stays(tmp_path: Path) -> None:
    source = _mp3(tmp_path, sort="Santana")
    staged = tmp_path / "staged.mp3"

    stage_id3_copy(source, staged, _values(source, PLAN))

    tags = ID3(staged)
    assert list(tags["TSO2"].text) == ["Santana"]
    assert not tags.getall("TCMP")


def test_without_a_plan_every_frame_is_preserved(tmp_path: Path) -> None:
    source = _mp3(tmp_path)
    staged = tmp_path / "staged.mp3"

    stage_id3_copy(source, staged, _values(source, None))

    frames = read_album_frames(staged)
    assert frames == read_album_frames(source)
    assert frames is not None
    assert stale_kinds(frames, date=ALBUM_DATE, album_artist="Santana") == {
        # mutagen reads an ID3v2.3 TORY into TDOR.
        "original_date": ["TDOR=1990-05-01", "TXXX:originalyear=1990"],
        "compilation": ["TCMP=1"],
        "album_artist_sort": ["TSO2=Various Artists"],
    }
    # A Various Artists album keeps them: nothing is stale there.
    assert stale_kinds(frames, date=ALBUM_DATE, album_artist="Various Artists") == {}


def test_a_staged_copy_that_kept_a_stale_frame_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import beatneat.audio.id3_writer as id3_writer

    source = _mp3(tmp_path)
    monkeypatch.setattr(id3_writer, "apply_id3_album_frames", lambda _tags, _plan: None)

    with pytest.raises(ID3WriteError):
        stage_id3_copy(source, tmp_path / "staged.mp3", _values(source, PLAN))


@pytest.mark.parametrize("media_format", ["flac", "ogg"])
def test_vorbis_comments_are_aligned(tmp_path: Path, media_format: str) -> None:
    if media_format == "flac":
        source = write_flac(tmp_path / "source.flac", comments=_comments())
    else:
        source = write_ogg_vorbis(tmp_path / "source.ogg", comments=_comments())
    staged = tmp_path / f"staged.{media_format}"

    stage_id3_copy(source, staged, _values(source, PLAN))

    loaded = FLAC(staged) if media_format == "flac" else OggVorbis(staged)
    tags = cast(Any, loaded).tags
    assert list(tags["originaldate"]) == [ALBUM_DATE]
    assert list(tags["originalyear"]) == ["1970"]
    assert "compilation" not in tags and "albumartistsort" not in tags
    assert list(tags["unrelated"]) == ["kept"]


def test_mp4_atoms_are_aligned(tmp_path: Path) -> None:
    executable = shutil.which("ffmpeg")
    if executable is None:
        pytest.skip("ffmpeg is required for the synthetic M4A fixture")
    source = tmp_path / "source.m4a"
    subprocess.run(  # nosec B603
        [
            executable,
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=1",
            "-c:a",
            "aac",
            "-b:a",
            "96k",
            "-metadata",
            "title=Oye Como Va",
            "-metadata",
            "artist=Santana",
            "-metadata",
            "album=Abraxas",
            str(source),
        ],
        check=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    audio = MP4(source)
    tags = cast(Any, audio.tags)
    tags["cpil"] = True
    tags["soaa"] = ["Various Artists"]
    tags["----:com.apple.iTunes:ORIGINALDATE"] = [b"1990-05-01"]
    tags["----:com.apple.iTunes:UNRELATED"] = [b"kept"]
    audio.save()
    staged = tmp_path / "staged.m4a"

    stage_id3_copy(source, staged, _values(source, PLAN))

    written = cast(Any, MP4(staged).tags)
    assert list(written["----:com.apple.iTunes:ORIGINALDATE"]) == [ALBUM_DATE.encode()]
    assert "cpil" not in written and "soaa" not in written
    assert list(written["----:com.apple.iTunes:UNRELATED"]) == [b"kept"]


def test_the_manifest_carries_the_plan_only_when_set(tmp_path: Path) -> None:
    library = tmp_path / "library"
    library.mkdir()
    source = library / "song.mp3"
    source.write_bytes(b"x")
    identity = SourceIdentity(path=source, size_bytes=1, modified_time_ns=1, sha256_hex="a" * 64)

    def manifest(plan: AlbumFramePlan | None) -> Any:
        return build_mutation_manifest(
            decision_id="11111111-2222-4333-8444-555555555555",
            source=identity,
            managed_values=ManagedID3Values(
                title="Oye Como Va",
                artist="Santana",
                album_artist="Santana",
                album="Abraxas",
                track_number=None,
                track_total=None,
                disc_number=None,
                disc_total=None,
                date=ALBUM_DATE,
                genre=None,
                album_frames=plan,
            ),
            library_root=library,
            target_relative_path=PureWindowsPath("song.mp3"),
            backup_root=tmp_path / "backups",
        )

    plain = manifest(None)
    aligned = manifest(PLAN)
    document = serialize_mutation_manifest(aligned)

    assert '"album_frames"' not in serialize_mutation_manifest(plain)
    assert aligned.manifest_id != plain.manifest_id
    assert deserialize_mutation_manifest(document) == aligned
    with pytest.raises(ValueError):
        deserialize_mutation_manifest(document.replace('"clear_compilation"', '"clear_flag"'))


def test_the_journal_before_state_lists_the_frames_early(tmp_path: Path) -> None:
    source = _mp3(tmp_path)

    document = before_state_document(capture(source))

    items = cast(list[list[Any]], document["items"])
    fields = [item[2] for item in items]
    assert ORIGINAL_DATE in fields and COMPILATION in fields and ALBUM_ARTIST_SORT in fields
    unmanaged = fields.index(None) if None in fields else len(fields)
    assert max(fields.index(ORIGINAL_DATE), fields.index(COMPILATION)) < unmanaged
