"""0.7.82 part B (roadmap 27): the Plex check's rules (no I/O)."""

from __future__ import annotations

from pathlib import PurePath, PureWindowsPath

import pytest

from beatneat.application.plex_check import (
    FolderEvidence,
    SplitMember,
    album_splits,
    classify,
    folder_suggestions,
    misfile_verdict,
    name_issues,
    names_related,
    part_analysis,
)


@pytest.mark.parametrize(
    ("left", "right"),
    [
        ("Brandy and Monica", "Brandy & Monica"),
        ("The Dave Brubeck Quartet", "Dave Brubeck Quartet"),
        ("Theory Of A Deadman", "Theory of a Deadman"),
        ("Bachman\u2013Turner Overdrive", "Bachman-Turner Overdrive"),
        ("Various Artists", "VA"),
    ],
)
def test_spellings_of_one_act_are_related(left: str, right: str) -> None:
    assert names_related(left, right, similarity=0.6)


@pytest.mark.parametrize(
    ("left", "right"),
    [
        ("C l i m a t e", "Mark-Almond"),
        ("Frou Frou", "Theory of a Deadman"),
        ("Various Artists", "Michael Bolton"),
        ("", "Band"),
    ],
)
def test_other_acts_are_not_related(left: str, right: str) -> None:
    assert not names_related(left, right, similarity=0.6)


def test_the_similarity_setting_decides_close_spellings() -> None:
    assert names_related("Jon Secada", "John Secada", similarity=0.6)
    assert not names_related("Jon Secada", "John Secada", similarity=1.0)


def _verdict(**changes: object) -> tuple[bool, str]:
    values: dict[str, object] = {
        "artist": "Michael Bolton",
        "album_artist": "Various Artists",
        "plex_artist": "Various Artists",
        "various_original": False,
        "similarity": 0.6,
        "va_originals_correct": True,
    }
    values.update(changes)
    verdict = misfile_verdict(**values)  # type: ignore[arg-type]
    return verdict.misfiled, verdict.reason


def test_various_artists_is_right_only_for_va_album_artists_and_va_originals() -> None:
    assert _verdict() == (False, "various_artists_tags")
    assert _verdict(various_original=True) == (False, "va_original")
    assert _verdict(various_original=True, va_originals_correct=False) == (
        True,
        "va_original_under_various_artists",
    )
    assert _verdict(album_artist="Theory of a Deadman", artist="Theory of a Deadman") == (
        True,
        "real_artist_under_various_artists",
    )
    # A soundtrack credited to its composer (ruling l) is the composer's album, original or not.
    assert _verdict(album_artist="Alan Menken", various_original=True) == (
        True,
        "real_artist_under_various_artists",
    )


def test_a_real_artist_is_right_when_it_names_the_album_artist_or_the_track_artist() -> None:
    # 0.7.89: a Various Artists album's track under its track artist is a va_split (enforce);
    # allow_track_artist keeps the 0.7.82 verdict.
    assert _verdict(plex_artist="Michael Bolton") == (True, "va_split")
    assert _verdict(plex_artist="Michael Bolton", va_tag_authority="allow_track_artist") == (
        False,
        "related_artist",
    )
    assert _verdict(plex_artist="Michael Bolton", album_artist="Michael Bolton") == (
        False,
        "related_album_artist",
    )
    assert _verdict(album_artist="Alan Menken", plex_artist="Alan Menken") == (
        False,
        "related_album_artist",
    )
    assert _verdict(plex_artist="Frou Frou") == (True, "va_split")
    assert _verdict(plex_artist="Frou Frou", album_artist="Michael Bolton") == (
        True,
        "unrelated_artist",
    )
    assert _verdict(plex_artist=None) == (False, "no_plex_artist")
    assert _verdict(artist=None, album_artist=None, plex_artist="X") == (False, "no_tags")


def test_parts_tell_a_stale_rename_from_another_file_sharing_the_item() -> None:
    def to_local(plex: str) -> PurePath:
        return PureWindowsPath("M:/Music") / plex.removeprefix("/music/")

    present = {str(to_local("/music/a/new.mp3")), str(to_local("/music/a/other.mp3"))}

    def exists(path: PurePath) -> bool:
        return str(path) in present

    stale = part_analysis(
        ["/music/a/old.mp3", "/music/a/new.mp3"],
        "/music/a/new.mp3",
        to_local=to_local,
        exists=exists,
    )
    assert stale.multi_part and stale.problem == "stale_parts"
    assert stale.this_part_index == 1 and stale.stale_parts == (str(to_local("/music/a/old.mp3")),)

    shared = part_analysis(
        ["/music/a/new.mp3", "/music/a/other.mp3"],
        "/music/a/new.mp3",
        to_local=to_local,
        exists=exists,
    )
    assert shared.problem == "shared_item"
    assert shared.shared_with == (str(to_local("/music/a/other.mp3")),)

    single = part_analysis(
        ["/music/a/new.mp3"], "/music/a/new.mp3", to_local=to_local, exists=exists
    )
    assert not single.multi_part and single.problem is None


def test_an_album_split_is_one_folders_album_in_several_containers() -> None:
    members = [
        SplitMember("f/1.mp3", "f", "Buddha", "Blink 182", "81"),
        SplitMember("f/2.mp3", "f", "Buddha (Disc 1)", "Blink-182", "81"),
        SplitMember("f/3.mp3", "f", "buddha", "Blink 182", "82"),
        SplitMember("f/4.mp3", "f", "Other", "Blink 182", "83"),
        SplitMember("g/1.mp3", "g", "Buddha", "Blink 182", "84"),
    ]
    splits = album_splits(members)
    (split,) = splits.values()
    assert split["folder"] == "f"
    assert [container["album_rating_key"] for container in split["containers"]] == ["81", "82"]


def test_the_status_precedence() -> None:
    def status(**changes: object) -> str:
        values: dict[str, object] = {
            "in_inventory": True,
            "comparison_status": "synchronized",
            "misfiled": False,
            "album_split": False,
            "differences": {},
        }
        values.update(changes)
        return classify(**values)  # type: ignore[arg-type]

    assert status() == "synchronized"
    assert status(differences={"title": {}}) == "different"
    assert status(album_split=True, differences={"title": {}}) == "album_split"
    assert status(misfiled=True, album_split=True) == "misfiled"
    assert status(comparison_status="not_in_plex", misfiled=True) == "not_in_plex"
    assert status(in_inventory=False) == "not_in_inventory"


def test_name_issues_find_what_the_nas_may_read_differently() -> None:
    assert name_issues("Home On The Range") == []
    assert name_issues("Album.") == ["trailing_space_or_dot"]
    assert "smb_private_use_character" in name_issues("What\uf03fNow")
    assert "not_nfc" in name_issues("Cafe\u0301")
    assert "longer_than_255_bytes" in name_issues("\u00e9" * 200)
    assert "hidden_dot_name" in name_issues(".hidden")


def test_folder_suggestions_follow_the_evidence() -> None:
    missing = FolderEvidence(folder="x", plex_folder=None, exists=False, is_directory=False)
    assert [item["code"] for item in folder_suggestions(missing)] == ["folder_missing"]
    outside = FolderEvidence(folder="x", plex_folder=None, exists=True, is_directory=True)
    assert [item["code"] for item in folder_suggestions(outside)] == ["outside_plex_mapping"]
    found = FolderEvidence(
        folder="x",
        plex_folder="/music/x",
        exists=True,
        is_directory=True,
        audio_files=[{"path": "x/a.mp3"}],
        plex_files_found=1,
    )
    assert folder_suggestions(found) == []
    lost = FolderEvidence(
        folder="x",
        plex_folder="/music/x",
        exists=True,
        is_directory=True,
        audio_files=[{"path": "x/a.mp3"}],
        in_library_locations=False,
        reparse_point=True,
        attribute_differences=[{"name": "x", "attributes": ["hidden"]}],
        damaged_files=["x/a.mp3"],
        scan_running=True,
    )
    codes = [item["code"] for item in folder_suggestions(lost)]
    assert codes == [
        "not_in_library_locations",
        "reparse_point",
        "attributes_differ",
        "damaged_audio",
        "scan_running",
        "scan_exact_folder",
        "refresh_folder_forced",
        "scanner_log",
        "rename_folder_round_trip",
    ]
