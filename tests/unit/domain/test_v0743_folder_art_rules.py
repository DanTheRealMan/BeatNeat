"""v0.7.43: which folder images are album art, and when a folder holds more than one album."""

from __future__ import annotations

import pytest

from beatneat.domain.folder_art import (
    album_artist_key,
    album_title_key,
    classify_folder,
    folder_art_kind,
    summarize_albums,
)


@pytest.mark.parametrize(
    ("name", "kind"),
    [
        ("Folder.jpg", "plex_poster"),
        ("folder.JPEG", "plex_poster"),
        ("cover.png", "plex_poster"),
        ("Front.jpg", "plex_poster"),
        ("album.jpg", "plex_poster"),
        ("AlbumArt.jpg", "plex_poster"),
        ("poster.jpg", "plex_poster"),
        ("thumb.jpg", "plex_poster"),
        ("default.tbn", "plex_poster"),
        ("AlbumArtSmall.jpg", "wmp_album_art"),
        ("AlbumArt_{1FF4D809-D3D1-4814-84EE-1E90AFEFAE94}_Large.jpg", "wmp_album_art"),
        ("AlbumArt_{1ff4d809-d3d1-4814-84ee-1e90afefae94}_Small.jpg", "wmp_album_art"),
        ("fanart.jpg", "plex_background"),
        ("background.png", "plex_background"),
    ],
)
def test_folder_art_names_follow_plex_and_windows_media_player(name: str, kind: str) -> None:
    assert folder_art_kind(name) == kind


@pytest.mark.parametrize(
    "name",
    [
        "Folder.gif",
        "Dirty Vegas - Days Go By.mp3",
        "Sandstorm.jpg",
        "AlbumArt_{not-a-guid}_Large.jpg",
        "AlbumArt_{1FF4D809-D3D1-4814-84EE-1E90AFEFAE94}_Medium.jpg",
        "folder.jpg.mp3",
        "desktop.ini",
        "artist.jpg",
    ],
)
def test_other_files_are_not_folder_art(name: str) -> None:
    assert folder_art_kind(name) is None


def test_album_titles_fold_case_punctuation_and_disc_qualifiers() -> None:
    assert album_title_key("Essential Dance 2000") == album_title_key(
        "essential dance 2000 (Disc 2)"
    )
    assert album_title_key("Essential Dance 2000") == album_title_key("Essential Dance 2000 [CD 1]")
    assert album_title_key("Essential Dance 2000") == album_title_key("Essential Dance 2000 - CD2")
    assert album_title_key("Rock 2003") != album_title_key("Classic Trance Nation")
    assert album_title_key(None) == album_title_key("   ") == ""
    assert album_title_key("(untitled)") == "(untitled)"


def test_album_artist_falls_back_to_the_first_track_artist() -> None:
    assert album_artist_key(None, "Darude; Someone") == "darude"
    assert album_artist_key("Various Artists", "Darude") == "various artists"


def test_folders_are_mixed_only_when_two_album_titles_differ() -> None:
    assert classify_folder(audio_track_count=0, album_title_keys=[]) == "no_audio"
    assert classify_folder(audio_track_count=3, album_title_keys=["", ""]) == "no_album_tags"
    assert classify_folder(audio_track_count=3, album_title_keys=["rock 2003"]) == "single_album"
    assert (
        classify_folder(audio_track_count=3, album_title_keys=["rock 2003", "hop bec vol 7"])
        == "mixed_album"
    )


def test_one_album_title_by_several_album_artists_stays_one_album_folder() -> None:
    albums, untitled = summarize_albums(
        [
            (None, "Artist A", "Now Dance 2000", True),
            (None, "Artist B", "Now Dance 2000", False),
            (None, "Artist C", None, False),
        ]
    )
    assert untitled == 1
    assert len(albums) == 2  # Plex files them under two album artists ...
    assert {album.title_key for album in albums} == {"now dance 2000"}  # ... of one album title
    assert classify_folder(audio_track_count=3, album_title_keys=[a.title_key for a in albums]) == (
        "single_album"
    )
    assert [album.without_embedded_cover for album in albums] == [False, True]
