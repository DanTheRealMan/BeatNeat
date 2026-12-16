"""0.8.1 (unreleased): placeholder tags and the folder-artist rule.

Example: of the Plex albums whose poster Plex had lost, 35 embed no cover and most carry wrong or
placeholder tags. Each such example is a case here; the paths are synthetic strings (nothing is
read).
"""

from __future__ import annotations

from pathlib import PureWindowsPath

import pytest

from beatneat.domain.placeholder_tags import (
    DEFAULT_LIBRARY_CONTAINER_FOLDERS,
    FileTags,
    album_folder,
    folder_artist,
    folder_artists,
    misidentified_reasons,
    names_agree,
    placeholder_fields,
    placeholder_value,
    titles_agree,
)

ROOT = "M:\\Music"


def _reasons(*files: FileTags, check: str = "folder_and_placeholders") -> dict[str, dict]:
    return {
        reason["reason"]: reason
        for reason in misidentified_reasons(list(files), check=check, root=ROOT)
    }


@pytest.mark.parametrize(
    "value",
    [
        "[Unknown Album]",
        "Unknown Album",
        "Unknown Artist",
        "[unknown]",
        "<Unknown>",
        "title",
        "Title",
        "Track 01",
        "Track 7",
        "track01",
        "Audio Track 03",
        "untitled",
        "Untitled 2",
        "artist",
        "",
        "   ",
        "?",
        None,
    ],
)
def test_placeholder_values(value: str | None) -> None:
    assert placeholder_value(value)


@pytest.mark.parametrize(
    "value",
    ["Ride the Lightning", "Title Fight", "Track and Field", "The Artist", "Unknown Pleasures"],
)
def test_real_values_are_not_placeholders(value: str) -> None:
    assert not placeholder_value(value)


def test_placeholder_fields_skip_an_absent_album_artist() -> None:
    tags = FileTags("M:\\Music\\a.mp3", "title", "Canibus & Eminem", "The Slim Shady LP", None)
    assert placeholder_fields(tags) == ("title",)
    assert placeholder_fields(
        FileTags("M:\\Music\\a.mp3", "Song", "Act", None, "Unknown Artist")
    ) == ("album", "album_artist")


def test_names_agree_is_identity_or_whole_word_containment() -> None:
    assert not names_agree("Al Caiola", "Al Di Meola")
    assert not names_agree("Al Di Meola", "Al Caiola")
    assert names_agree("Eminem", "Canibus & Eminem")
    assert names_agree("The Beatles", "Beatles, The")
    assert names_agree("Metallica", "Metallica feat. Lou Reed")
    assert names_agree("Run-D.M.C.", "Run DMC")
    assert names_agree("Guns N' Roses", "Guns N Roses")
    assert names_agree("Earth, Wind & Fire", "Earth Wind and Fire")
    assert not names_agree("Metallica", "Sodomia")
    assert not names_agree("Frank Marino", "Bokomaru")
    # Containment is of whole words: "Eminem" is not in "Eminemesque".
    assert not names_agree("Eminem", "Eminemesque Tribute")


def test_titles_agree_for_compilation_folders() -> None:
    assert not titles_agree("Mystica Mysteria", "Billboard 1961")
    assert titles_agree("Billboard Top Hits: 1961", "VA - Billboard Top Hits 1961")
    assert titles_agree("Billboard Top Hits 1961", "Billboard 1961")


def test_album_folder_skips_disc_folders() -> None:
    assert album_folder("M:\\Music\\Main Library\\Metallica\\Load\\CD1\\01.mp3") == PureWindowsPath(
        "M:\\Music\\Main Library\\Metallica\\Load"
    )
    assert album_folder("/music/Main Library/Metallica/Load/01.mp3").name == "Load"


def test_folder_artist_stops_at_library_containers_and_the_root() -> None:
    # A personal collection folder ("<Name>'s Music") is a container without being listed.
    assert not any("'s Music" in name for name in DEFAULT_LIBRARY_CONTAINER_FOLDERS)
    assert folder_artist("D:\\Music\\Backups\\Alex's Music\\Load\\01.mp3") is None
    found = folder_artist("M:\\Music\\Main Library\\Metallica\\Load\\01.mp3", root=ROOT)
    assert found is not None and found.name == "Metallica" and found.source == "artist_folder"
    # The album folder sits in a container: no artist folder.
    assert folder_artist("M:\\Music\\Unsorted\\Dirty Work 13\\01.mp3", root=ROOT) is None
    assert folder_artist("X:\\Audio\\Archive\\Listener's Music\\Release\\01.mp3") is None
    for container in DEFAULT_LIBRARY_CONTAINER_FOLDERS:
        assert folder_artist(PureWindowsPath("X:/Audio", container, "Release", "01.mp3")) is None
    # Nothing at or above the root counts.
    assert folder_artist("M:\\Library\\Load\\01.mp3", root="M:\\Library") is None
    # "Artist - Album" names its artist; a leading year does not.
    prefix = folder_artists("M:\\Music\\Unsorted\\Frank Marino - Juggernaut\\01.mp3")
    assert [(item.name, item.source) for item in prefix] == [
        ("Frank Marino", "album_folder_prefix")
    ]
    assert folder_artists("M:\\Music\\1996 - Load\\01.mp3") == ()


def test_unknown_album_by_bokomaru_in_a_frank_marino_folder() -> None:
    reasons = _reasons(
        FileTags(
            "M:\\Music\\Main Library\\Frank Marino\\[Unknown Album]\\01 Intro.mp3",
            "Intro",
            "Bokomaru",
            "[Unknown Album]",
        )
    )
    assert reasons["placeholder_tags"]["fields"] == [
        {"field": "album", "value": "[Unknown Album]", "files": 1}
    ]
    assert reasons["folder_artist_disagrees"]["folder_artist"] == "Frank Marino"
    assert reasons["folder_artist_disagrees"]["tag_artists"] == ["Bokomaru"]


def test_title_title_by_canibus_and_eminem() -> None:
    reasons = _reasons(
        FileTags(
            "M:\\Music\\Main Library\\Eminem\\The Slim Shady LP\\05.mp3",
            "title",
            "Canibus & Eminem",
            "The Slim Shady LP",
            "Eminem",
        )
    )
    assert set(reasons) == {"placeholder_tags"}
    assert reasons["placeholder_tags"]["fields"][0] == {
        "field": "title",
        "value": "title",
        "files": 1,
    }


def test_sodomia_track_in_a_metallica_folder() -> None:
    reasons = _reasons(
        FileTags(
            "M:\\Music\\Main Library\\Metallica\\Kill 'Em All\\03.mp3",
            "Satanic Rites",
            "Sodomia",
            "Satanic Rites",
            "Sodomia",
        )
    )
    assert set(reasons) == {"folder_artist_disagrees"}
    assert reasons["folder_artist_disagrees"]["folder_artist"] == "Metallica"


def test_al_caiola_in_an_al_di_meola_folder() -> None:
    reasons = _reasons(
        FileTags(
            "M:\\Music\\Main Library\\Al Di Meola\\Elegant Gypsy\\02.mp3",
            "Bonanza",
            "Al Caiola",
            "Golden Guitar",
        )
    )
    assert reasons["folder_artist_disagrees"]["folder_artist"] == "Al Di Meola"
    assert reasons["folder_artist_disagrees"]["tag_artists"] == ["Al Caiola"]


def test_mystica_mysteria_in_billboard_1961() -> None:
    reasons = _reasons(
        FileTags(
            "M:\\Music\\Main Library\\Billboard\\Billboard 1961\\07.mp3",
            "Mystica",
            "Some Act",
            "Mystica Mysteria",
            "Various Artists",
        )
    )
    assert set(reasons) == {"folder_album_disagrees"}
    assert reasons["folder_album_disagrees"]["folder_album"] == "Billboard 1961"
    assert reasons["folder_album_disagrees"]["tag_albums"] == ["Mystica Mysteria"]
    # The folder's album agrees: nothing to say (the artist folder "Billboard" is not compared
    # for a Various Artists album).
    assert (
        _reasons(
            FileTags(
                "M:\\Music\\Main Library\\Billboard\\Billboard 1961\\08.mp3",
                "Hit",
                "Some Act",
                "Billboard Top Hits 1961",
                "Various Artists",
            )
        )
        == {}
    )


def test_dirty_work_13_mixtape_track_titles() -> None:
    files = [
        FileTags(
            f"M:\\Music\\Unsorted\\Dirty Work 13\\{number:02d}.mp3",
            f"Track {number:02d}",
            artist,
            "Dirty Work 13",
        )
        for number, artist in ((1, "DJ Kay Slay"), (2, "Fat Joe"), (3, "Cam'ron"))
    ]
    reasons = _reasons(*files)
    assert set(reasons) == {"placeholder_tags"}
    assert [field["value"] for field in reasons["placeholder_tags"]["fields"]] == [
        "Track 01",
        "Track 02",
        "Track 03",
    ]


def test_a_well_tagged_album_is_not_misidentified() -> None:
    files = [
        FileTags(
            "M:\\Music\\Main Library\\Al Di Meola\\Elegant Gypsy\\01.mp3",
            "Flight Over Rio",
            "Al Di Meola",
            "Elegant Gypsy",
        ),
        FileTags(
            "M:\\Music\\Main Library\\Eminem\\Collabs\\02.mp3",
            "Bite It",
            "Canibus & Eminem",
            "Collabs",
        ),
    ]
    assert _reasons(*files) == {}


def test_checks_choose_the_rules() -> None:
    tags = FileTags(
        "M:\\Music\\Main Library\\Frank Marino\\[Unknown Album]\\01.mp3",
        "Intro",
        "Bokomaru",
        "[Unknown Album]",
    )
    assert set(_reasons(tags, check="placeholders_only")) == {"placeholder_tags"}
    assert _reasons(tags, check="off") == {}
    with pytest.raises(ValueError, match="check is one of"):
        misidentified_reasons([tags], check="loose")
