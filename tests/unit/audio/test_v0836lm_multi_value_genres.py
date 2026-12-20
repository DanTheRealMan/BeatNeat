"""0.8.36 part LM: several genres read from and written to every format.

Real-format fixtures: an ID3v2.4 TCON with NUL-separated values, ID3v2.3 joined with ";" and
with "/", an ID3v1 code, FLAC and Ogg with several GENRE fields, an M4A with several ``©gen``
values, a WMA with several ``WM/Genre`` attributes and an APEv2 item
with several values. Each write stores the genres in the form ``genre_multi_value_format`` names
and reads them back; an unchanged first genre keeps every genre the file holds.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import pytest
from mutagen.apev2 import APEv2
from mutagen.asf import ASF
from mutagen.flac import FLAC
from mutagen.id3 import ID3, TALB, TCON, TIT2, TPE1
from mutagen.mp4 import MP4

from beatneat.audio.ape_media import stage_ape_metadata_copy
from beatneat.audio.asf_media import stage_asf_metadata_copy
from beatneat.audio.flac_media import stage_flac_metadata_copy
from beatneat.audio.id3_writer import ManagedID3Values, stage_id3_copy
from beatneat.audio.media import inspect_media
from beatneat.audio.mp4_writer import stage_mp4_metadata_copy
from beatneat.audio.ogg_media import stage_ogg_metadata_copy
from beatneat.audio.synthetic_media import (
    asf_bytes,
    mpeg_frames,
    write_ape,
    write_flac,
    write_m4a,
    write_ogg_vorbis,
)
from beatneat.domain.genre_values import (
    genres_document,
    genres_from_document,
    read_back_genres,
    split_genre_values,
    stored_genre_values,
    value_form,
    writable_genres_refusal,
)

BASE = {"TITLE": "Ventura Highway", "ARTIST": "America", "ALBUM": "Homecoming"}


def _mp3(path: Path, genres: list[str], *, version: int = 3) -> Path:
    path.write_bytes(mpeg_frames(layer=3, frames=80))
    tags = ID3()
    tags.add(cast(Any, TIT2)(encoding=3, text=["Ventura Highway"]))
    tags.add(cast(Any, TPE1)(encoding=3, text=["America"]))
    tags.add(cast(Any, TALB)(encoding=3, text=["Homecoming"]))
    tags.add(cast(Any, TCON)(encoding=3, text=genres))
    tags.save(path, v2_version=version, v23_sep=None)
    return path


def _flac(path: Path, genres: list[str]) -> Path:
    return write_flac(path, comments={**BASE, "GENRE": genres})


def _ogg(path: Path, genres: list[str]) -> Path:
    return write_ogg_vorbis(path, comments={**BASE, "GENRE": genres})


def _m4a(path: Path, genres: list[str]) -> Path:
    write_m4a(path)
    audio = MP4(path)
    if audio.tags is None:
        audio.add_tags()
    tags = cast(Any, audio.tags)
    tags["\N{COPYRIGHT SIGN}nam"] = ["Ventura Highway"]
    tags["\N{COPYRIGHT SIGN}ART"] = ["America"]
    tags["\N{COPYRIGHT SIGN}alb"] = ["Homecoming"]
    tags["\N{COPYRIGHT SIGN}gen"] = genres
    audio.save()
    return path


def _wma(path: Path, genres: list[str]) -> Path:
    path.write_bytes(asf_bytes(tags={"Title": "Ventura Highway", "Author": "America"}))
    audio = ASF(path)
    tags = cast(Any, audio.tags)
    tags["WM/AlbumTitle"] = ["Homecoming"]
    tags["WM/Genre"] = genres
    audio.save()
    return path


def _ape(path: Path, genres: list[str]) -> Path:
    write_ape(path, tags={"Title": "Ventura Highway", "Artist": "America", "Album": "Homecoming"})
    tags = APEv2(path)
    tags["Genre"] = genres
    tags.save(path)
    return path


WRITERS = {
    ".mp3": (_mp3, stage_id3_copy),
    ".flac": (_flac, stage_flac_metadata_copy),
    ".ogg": (_ogg, stage_ogg_metadata_copy),
    ".m4a": (_m4a, stage_mp4_metadata_copy),
    ".wma": (_wma, stage_asf_metadata_copy),
    ".ape": (_ape, stage_ape_metadata_copy),
}
CONTAINER = {".mp3": "id3v23", ".flac": "vorbis", ".ogg": "vorbis"}
CONTAINER.update({".m4a": "mp4", ".wma": "asf", ".ape": "ape"})


def _values(path: Path, genre: str | None, **changes: Any) -> ManagedID3Values:
    metadata = inspect_media(path).metadata
    return ManagedID3Values(
        title=metadata.title,
        artist="; ".join(metadata.artists) or None,
        album_artist=metadata.album_artist,
        album=metadata.album,
        track_number=metadata.track_number,
        track_total=metadata.track_total,
        disc_number=metadata.disc_number,
        disc_total=metadata.disc_total,
        date=metadata.date,
        genre=genre,
        **changes,
    )


# -- the pure rules ----------------------------------------------------------------------------


def test_split_keeps_order_and_splits_only_at_semicolons_and_nul() -> None:
    assert split_genre_values(["Rock;Pop", "Soul\x00Funk", " Rock ", "", "Hip-Hop/Rap"]) == (
        "Rock",
        "Pop",
        "Soul",
        "Funk",
        "Hip-Hop/Rap",
    )


@pytest.mark.parametrize(
    ("setting", "container", "form"),
    [
        ("plex", "id3v24", "separate"),
        ("plex", "id3v23", "semicolon"),
        ("plex", "vorbis", "separate"),
        ("plex", "mp4", "semicolon"),
        ("plex", "asf", "semicolon"),
        ("plex", "ape", "separate"),
        ("separate", "id3v23", "slash"),
        ("separate", "mp4", "separate"),
        ("semicolon", "vorbis", "semicolon"),
        ("unknown", "id3v23", "semicolon"),
    ],
)
def test_each_container_form(setting: str, container: Any, form: str) -> None:
    assert value_form(setting, container) == form


def test_joined_forms_put_a_name_starting_with_a_digit_after_another() -> None:
    assert stored_genre_values(("80s", "Rock"), "semicolon") == ("Rock;80s",)
    assert stored_genre_values(("Rock", "Pop"), "slash") == ("Rock/Pop",)
    # A "/" join of a name holding "/" would read back as another list: ";" instead.
    assert stored_genre_values(("Hip-Hop/Rap", "R&B"), "slash") == ("Hip-Hop/Rap;R&B",)
    assert read_back_genres(("Rock", "Pop"), "slash") == ("Rock/Pop",)
    assert read_back_genres(("Rock", "Pop"), "semicolon") == ("Rock", "Pop")


def test_writable_genres() -> None:
    assert writable_genres_refusal(("Rock", "Pop")) is None
    assert writable_genres_refusal(("Rock",)) is not None
    assert writable_genres_refusal(("Rock", "Rock")) is not None
    assert writable_genres_refusal(("Rock;Pop", "Soul")) is not None
    assert writable_genres_refusal(("Rock ", "Pop")) is not None


def test_the_inventory_document_round_trips() -> None:
    assert genres_from_document(genres_document(("Rock", "Pop"))) == ("Rock", "Pop")
    assert genres_from_document(None, "Rock;Pop") == ("Rock", "Pop")
    assert genres_from_document("[]", "Rock") == ()


# -- reading -----------------------------------------------------------------------------------


def test_id3v24_nul_separated_values_are_every_genre(tmp_path: Path) -> None:
    path = _mp3(tmp_path / "a.mp3", ["Soft Rock", "Folk Rock"], version=4)
    metadata = inspect_media(path).metadata
    assert metadata.genre == "Soft Rock"
    assert metadata.genres == ("Soft Rock", "Folk Rock")


@pytest.mark.parametrize(
    ("stored", "genres"),
    [
        (["Soft Rock;Folk Rock"], ("Soft Rock", "Folk Rock")),
        (["Soft Rock/Folk Rock"], ("Soft Rock/Folk Rock",)),
        (["(17)"], ("Rock",)),
        (["Hip-Hop/Rap"], ("Hip-Hop/Rap",)),
    ],
)
def test_id3v23_conventions(tmp_path: Path, stored: list[str], genres: tuple[str, ...]) -> None:
    path = _mp3(tmp_path / "a.mp3", stored)
    metadata = inspect_media(path).metadata
    assert metadata.genres == genres
    # The first stored value, as every earlier version read it.
    assert metadata.genre == (genres[0] if stored != ["Soft Rock;Folk Rock"] else stored[0])


@pytest.mark.parametrize("suffix", [".flac", ".ogg", ".m4a", ".wma", ".ape"])
def test_several_values_of_every_other_format(tmp_path: Path, suffix: str) -> None:
    make, _stage = WRITERS[suffix]
    path = make(tmp_path / f"a{suffix}", ["Soft Rock", "Folk Rock"])
    metadata = inspect_media(path).metadata
    assert metadata.genre == "Soft Rock"
    assert metadata.genres == ("Soft Rock", "Folk Rock")
    assert inspect_media(path).to_record()["genres"] == ["Soft Rock", "Folk Rock"]


# -- writing -----------------------------------------------------------------------------------


@pytest.mark.parametrize("suffix", sorted(WRITERS))
@pytest.mark.parametrize("setting", ["plex", "separate", "semicolon"])
def test_several_genres_are_written_and_read_back(
    tmp_path: Path, suffix: str, setting: str
) -> None:
    make, stage = WRITERS[suffix]
    source = make(tmp_path / f"source{suffix}", ["BadMusic"])
    staged = tmp_path / f"staged{suffix}"
    genres = ("Soft Rock", "Folk Rock", "70s")
    stage(source, staged, _values(source, genres[0], genres=genres, genre_format=setting))
    form = value_form(setting, cast(Any, CONTAINER[suffix]))
    metadata = inspect_media(staged).metadata
    assert metadata.genres == read_back_genres(genres, form)
    assert metadata.genre == stored_genre_values(genres, form)[0]


def test_id3v23_plex_default_is_one_semicolon_value(tmp_path: Path) -> None:
    source = _mp3(tmp_path / "s.mp3", ["Rock"])
    staged = tmp_path / "staged.mp3"
    stage_id3_copy(source, staged, _values(source, "80s", genres=("80s", "Pop Rock")))
    frame = ID3(staged)["TCON"]
    assert list(frame.text) == ["Pop Rock;80s"]
    assert inspect_media(staged).metadata.genres == ("Pop Rock", "80s")


def test_flac_plex_default_is_one_field_per_genre(tmp_path: Path) -> None:
    source = _flac(tmp_path / "s.flac", ["Rock"])
    staged = tmp_path / "staged.flac"
    stage_flac_metadata_copy(source, staged, _values(source, "Rock", genres=("Rock", "Pop")))
    assert FLAC(staged).tags["GENRE"] == ["Rock", "Pop"]


@pytest.mark.parametrize("suffix", sorted(WRITERS))
def test_an_unchanged_first_genre_keeps_every_genre(tmp_path: Path, suffix: str) -> None:
    make, stage = WRITERS[suffix]
    stored = ["Soft Rock;Folk Rock"] if suffix == ".mp3" else ["Soft Rock", "Folk Rock"]
    source = make(tmp_path / f"source{suffix}", stored)
    first = inspect_media(source).metadata.genre
    staged = tmp_path / f"staged{suffix}"
    stage(source, staged, _values(source, first))
    assert inspect_media(staged).metadata.genres == ("Soft Rock", "Folk Rock")


@pytest.mark.parametrize("suffix", sorted(WRITERS))
def test_a_changed_single_genre_replaces_every_genre(tmp_path: Path, suffix: str) -> None:
    make, stage = WRITERS[suffix]
    source = make(tmp_path / f"source{suffix}", ["BadMusic"])
    staged = tmp_path / f"staged{suffix}"
    stage(source, staged, _values(source, "Soft Rock"))
    assert inspect_media(staged).metadata.genres == ("Soft Rock",)


def test_invalid_several_genres_are_refused() -> None:
    def values(**changes: Any) -> ManagedID3Values:
        base: dict[str, Any] = {
            "title": "T",
            "artist": "A",
            "album_artist": None,
            "album": None,
            "track_number": None,
            "track_total": None,
            "disc_number": None,
            "disc_total": None,
            "date": None,
            "genre": "Rock",
        }
        return ManagedID3Values(**{**base, **changes})

    with pytest.raises(ValueError, match="start with the managed genre"):
        values(genres=("Pop", "Rock"))
    with pytest.raises(ValueError, match="';'"):
        values(genres=("Rock", "Pop;Soul"))
    with pytest.raises(ValueError, match="genre_format"):
        values(genres=("Rock", "Pop"), genre_format="slashes")


@pytest.mark.parametrize("suffix", sorted(WRITERS))
def test_read_every_genre_reads_the_tag_of_every_format(tmp_path: Path, suffix: str) -> None:
    """``library.genres.read``'s reader (tags only) finds what the readers find."""

    from beatneat.application.genre_reading import read_file_genres

    make, _stage = WRITERS[suffix]
    stored = ["Soft Rock", "Folk Rock"]
    path = make(tmp_path / f"a{suffix}", stored)
    if suffix == ".mp3":
        path = _mp3(tmp_path / "b.mp3", stored, version=4)
    assert read_file_genres(path) == ("Soft Rock", "Folk Rock")
    assert read_file_genres(path) == inspect_media(path).metadata.genres
