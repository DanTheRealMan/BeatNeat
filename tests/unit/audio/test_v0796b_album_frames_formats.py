"""0.7.96 part B: the (cl) album frames with a stale-frames audit's examples: Abraxas tracks with
original dates 1990-03, 2001 and 2004 on the 1970-09-23 album; Secrets 1991/2003 on 1979 (FLAC);
Matchbox 20 with TCMP=1 and TSO2 "Various Artists"; an M4A whose mutagen ``cpil`` is a bool (430
files the audit called unreadable); WMA attributes (120 files); and a cleared date removing the
original-date frames."""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import pytest
from mutagen.asf import ASF
from mutagen.id3 import ID3, TALB, TCMP, TDOR, TIT2, TPE1, TPE2, TSO2, TXXX
from mutagen.mp4 import MP4

from beatneat.audio.album_frames import frames_status, read_album_frames, stale_kinds
from beatneat.audio.id3_writer import ManagedID3Values, stage_id3_copy
from beatneat.audio.media import inspect_media
from beatneat.audio.synthetic_media import asf_bytes, write_flac, write_m4a
from beatneat.domain.album_frames import AlbumFramePlan, plan_album_frames


def _mp3(path: Path, frames: list[Any]) -> Path:
    from beatneat.audio.synthetic_media import mpeg_frames

    path.write_bytes(mpeg_frames(layer=3, frames=80))
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Samba Pa Ti"]))
    tags.add(TPE1(encoding=3, text=["Santana"]))
    tags.add(TPE2(encoding=3, text=["Santana"]))
    tags.add(TALB(encoding=3, text=["Abraxas"]))
    for frame in frames:
        tags.add(frame)
    tags.save(path, v2_version=3)
    return path


def _values(path: Path, plan: AlbumFramePlan | None, *, date: str | None) -> ManagedID3Values:
    metadata = inspect_media(path).metadata
    return ManagedID3Values(
        title=metadata.title or "Untitled",
        artist="; ".join(metadata.artists) or "Santana",
        album_artist=metadata.album_artist or "Santana",
        album=metadata.album or "Abraxas",
        track_number=metadata.track_number,
        track_total=metadata.track_total,
        disc_number=metadata.disc_number,
        disc_total=metadata.disc_total,
        date=date,
        genre=metadata.genre,
        album_frames=plan,
    )


@pytest.mark.parametrize("original", ["1990-03", "2001", "2004"])
def test_abraxas_original_dates_take_the_album_date(tmp_path: Path, original: str) -> None:
    source = _mp3(
        tmp_path / "abraxas.mp3",
        [
            cast(Any, TDOR)(encoding=1, text=[original]),
            cast(Any, TXXX)(encoding=1, desc="originalyear", text=[original[:4]]),
        ],
    )
    before = read_album_frames(source) or {}
    assert stale_kinds(before, date="1970-09-23", album_artist="Santana") == {
        "original_date": [f"TDOR={original}", f"TXXX:originalyear={original[:4]}"]
    }
    staged = tmp_path / "staged.mp3"
    stage_id3_copy(source, staged, _values(source, AlbumFramePlan("1970-09-23"), date="1970-09-23"))
    after = read_album_frames(staged) or {}
    assert after["original_date"] == ["TDOR=1970-09-23", "TXXX:originalyear=1970"]
    assert stale_kinds(after, date="1970-09-23", album_artist="Santana") == {}


def test_matchbox_twenty_compilation_flag_and_sort_go(tmp_path: Path) -> None:
    source = _mp3(
        tmp_path / "push.mp3",
        [
            cast(Any, TDOR)(encoding=1, text=["1996-10-01"]),
            cast(Any, TCMP)(encoding=1, text=["1"]),
            cast(Any, TSO2)(encoding=1, text=["Various Artists"]),
        ],
    )
    stale = stale_kinds(
        read_album_frames(source) or {}, date="1996-10-01", album_artist="matchbox 20"
    )
    assert set(stale) == {"compilation", "album_artist_sort"}
    staged = tmp_path / "staged.mp3"
    stage_id3_copy(source, staged, _values(source, AlbumFramePlan("1996-10-01"), date="1996-10-01"))
    tags = ID3(staged)
    assert not tags.getall("TCMP") and not tags.getall("TSO2")
    assert [str(text) for text in tags.getall("TDOR")[0].text] == ["1996-10-01"]


def test_secrets_flac_original_dates_and_flags(tmp_path: Path) -> None:
    source = write_flac(
        tmp_path / "secrets.flac",
        comments={
            "title": ["Bad Case of Loving You"],
            "artist": ["Robert Palmer"],
            "album": ["Secrets"],
            "originaldate": ["1991"],
            "originalyear": ["2003"],
            "compilation": ["1"],
            "albumartistsort": ["Various Artists"],
        },
    )
    stale = stale_kinds(read_album_frames(source) or {}, date="1979", album_artist="Robert Palmer")
    assert set(stale) == {"original_date", "compilation", "album_artist_sort"}
    staged = tmp_path / "staged.flac"
    stage_id3_copy(source, staged, _values(source, AlbumFramePlan("1979"), date="1979"))
    assert stale_kinds(read_album_frames(staged) or {}, date="1979", album_artist="x") == {}


def test_an_m4a_with_a_bool_cpil_is_read_and_aligned(tmp_path: Path) -> None:
    source = write_m4a(tmp_path / "source.m4a", title="Oye Como Va")
    audio = MP4(source)
    if audio.tags is None:
        audio.add_tags()
    tags = cast(Any, audio.tags)
    tags["\xa9ART"] = ["Santana"]
    tags["\xa9alb"] = ["Abraxas"]
    tags["cpil"] = True
    tags["soaa"] = ["Various Artists"]
    tags["----:com.apple.iTunes:originalyear"] = [b"1990"]
    tags["----:com.apple.iTunes:originaldate"] = [b"1990-03"]
    audio.save()
    assert isinstance(cast(Any, MP4(source).tags)["cpil"], bool)
    frames = read_album_frames(source)
    assert frames is not None  # 0.7.95 returned None: 'bool' object is not iterable
    assert frames["compilation"] == ["cpil=1"]
    stale = stale_kinds(frames, date="1970-09-23", album_artist="Santana")
    assert set(stale) == {"original_date", "compilation", "album_artist_sort"}
    staged = tmp_path / "staged.m4a"
    stage_id3_copy(source, staged, _values(source, AlbumFramePlan("1970-09-23"), date="1970-09-23"))
    written = cast(Any, MP4(staged).tags)
    assert "cpil" not in written and "soaa" not in written
    assert list(written["----:com.apple.iTunes:originalyear"]) == [b"1970"]
    assert stale_kinds(read_album_frames(staged) or {}, date="1970-09-23", album_artist="x") == {}


def test_a_wma_is_read_aligned_and_verified(tmp_path: Path) -> None:
    source = tmp_path / "push.wma"
    source.write_bytes(
        asf_bytes(
            tags={
                "Title": "Push",
                "Author": "Matchbox 20",
                "WM/AlbumTitle": "Yourself or Someone Like You",
                "WM/AlbumArtist": "Matchbox 20",
                "WM/OriginalReleaseYear": "2003",
                "WM/OriginalReleaseTime": "2003-05-01",
                "WM/IsCompilation": "1",
                "WM/AlbumArtistSortOrder": "Various Artists",
            }
        )
    )
    assert frames_status(source) == "readable"
    frames = read_album_frames(source)
    assert frames is not None
    stale = stale_kinds(frames, date="1996-10-01", album_artist="Matchbox 20")
    assert set(stale) == {"original_date", "compilation", "album_artist_sort"}
    assert plan_album_frames(
        "align", album_written=True, date="1996-10-01", album_artist="x", suffix=".wma"
    ) == AlbumFramePlan("1996-10-01")
    staged = tmp_path / "staged.wma"
    stage_id3_copy(source, staged, _values(source, AlbumFramePlan("1996-10-01"), date="1996-10-01"))
    written = cast(Any, ASF(staged).tags)
    assert [str(value) for value in written["WM/OriginalReleaseYear"]] == ["1996"]
    assert [str(value) for value in written["WM/OriginalReleaseTime"]] == ["1996-10-01"]
    assert "WM/IsCompilation" not in written and "WM/AlbumArtistSortOrder" not in written
    assert stale_kinds(read_album_frames(staged) or {}, date="1996-10-01", album_artist="x") == {}


def test_a_cleared_date_removes_the_original_date_frames(tmp_path: Path) -> None:
    source = _mp3(
        tmp_path / "tone.mp3",
        [
            cast(Any, TDOR)(encoding=1, text=["2012-12-21"]),
            cast(Any, TXXX)(encoding=1, desc="originalyear", text=["2012"]),
            cast(Any, TCMP)(encoding=1, text=["1"]),
        ],
    )
    plan = plan_album_frames(
        "align", album_written=False, date=None, album_artist="Various Artists", date_cleared=True
    )
    assert plan == AlbumFramePlan(None, clear_compilation=False, clear_various_artists_sort=False)
    staged = tmp_path / "staged.mp3"
    stage_id3_copy(source, staged, _values(source, plan, date=None))
    frames = read_album_frames(staged) or {}
    assert frames["original_date"] == []
    assert frames["compilation"] == ["TCMP=1"]  # a Various Artists grouping keeps it


def test_formats_without_album_frames_are_unsupported(tmp_path: Path) -> None:
    assert frames_status(tmp_path / "x.ape") == "unsupported_format"
    assert frames_status(tmp_path / "x.wav") == "unsupported_format"
    assert frames_status(tmp_path / "x.flac") == "readable"
