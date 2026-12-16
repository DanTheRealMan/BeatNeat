"""0.7.89: the rules of Various Artists albums in Plex and of a removed duplicate's playlist target.

The problem: "A number of tracks were tagged with 'The best of jukebox rock' as
separate albums but having the same name and cover"; and "When the system is removing duplicates,
it should also repair any playlists which point to the removed duplicates by updating the pointer
to the retained version, preferring the highest quality (lossless) version by default, but
optionally the smaller lossy version." Pure rules, no I/O.
"""

from __future__ import annotations

import pytest

from beatneat.application.plex_artist_audit import expected_album_artist
from beatneat.application.plex_check import classify, is_generic, misfile_verdict
from beatneat.domain.duplicate_playlist_target import RetainedCopy, choose_playlist_target
from beatneat.domain.plex_album_duplicates import (
    ContainerFacts,
    TrackTags,
    decide_group,
    one_folder_various_artists,
)
from beatneat.domain.various_artists import (
    plex_artist_is_various,
    various_artists_tagged,
)
from beatneat.domain.various_artists_splits import (
    SplitFact,
    album_summary,
    counts,
    group_splits,
    select_units,
)

FOLDER = "M:\\Music\\Main Library\\Oldies\\1957"
ALBUM = "The Best Of Jukebox Rock"


# -- which files are a Various Artists album's tracks ---------------------------------------------


@pytest.mark.parametrize(
    "album_artist",
    ["Various Artists", "VA", "V.A.", "Various", "Vários artistas", "Verschiedene Interpreten"],
)
def test_a_various_artists_tag_in_any_language_makes_a_various_artists_album(
    album_artist: str,
) -> None:
    assert various_artists_tagged(album_artist)
    assert various_artists_tagged(album_artist, compilation=False)


def test_the_compilation_flag_counts_only_without_an_album_artist() -> None:
    assert various_artists_tagged(None, compilation=True)
    assert various_artists_tagged("  ", compilation=True)
    assert not various_artists_tagged(None, compilation=False)
    assert not various_artists_tagged(None, compilation=None)
    # Ruling l: a soundtrack credited to its composer is the composer's album, flag or not.
    assert not various_artists_tagged("Alan Menken", compilation=True)
    assert not various_artists_tagged("Jodie Sands")


def test_plex_artist_items_that_are_various_artists() -> None:
    assert plex_artist_is_various("Various Artists")
    assert plex_artist_is_various("Vários artistas")
    assert plex_artist_is_various("x", "mbid://89ad4ac3-39f7-470e-963a-56509c546377")
    assert not plex_artist_is_various("Jodie Sands", "plex://artist/1")
    assert is_generic("Vários artistas") and is_generic("Various Artists")
    assert not is_generic("Guy Mitchell")


# -- the album artist plex.sync files a track under ------------------------------------------------


def test_enforce_files_a_various_artists_album_under_various_artists() -> None:
    assert expected_album_artist("Various Artists", "Jodie Sands", va_authority="enforce") == (
        "Various Artists"
    )
    assert expected_album_artist("VA", "Jodie Sands", va_authority="enforce") == "Various Artists"
    assert (
        expected_album_artist(None, "Jodie Sands", compilation=True, va_authority="enforce")
        == "Various Artists"
    )
    # A real album artist, a composer's soundtrack and a file without the flag keep theirs.
    assert expected_album_artist("Guy Mitchell", "Guy Mitchell", va_authority="enforce") == (
        "Guy Mitchell"
    )
    assert (
        expected_album_artist(
            "Alan Menken", "Michael Bolton", compilation=True, va_authority="enforce"
        )
        == "Alan Menken"
    )
    assert expected_album_artist(None, "Jodie Sands", va_authority="enforce") == "Jodie Sands"


def test_allow_track_artist_keeps_the_0788_rule() -> None:
    assert expected_album_artist("Various Artists", "Jodie Sands") == "Jodie Sands"
    assert (
        expected_album_artist("Various Artists", "Jodie Sands", va_authority="allow_track_artist")
        == "Jodie Sands"
    )
    assert expected_album_artist("Various Artists", "Patsy Cline", various_original=True) == (
        "Various Artists"
    )


# -- the check's verdict --------------------------------------------------------------------------


def _verdict(**changes: object) -> tuple[bool, str]:
    values: dict[str, object] = {
        "artist": "Jodie Sands",
        "album_artist": "Various Artists",
        "plex_artist": "Jodie Sands",
        "various_original": False,
        "similarity": 0.6,
    }
    values.update(changes)
    verdict = misfile_verdict(**values)  # type: ignore[arg-type]
    return verdict.misfiled, verdict.reason


def test_a_various_artists_album_under_its_track_artist_is_a_split() -> None:
    assert _verdict() == (True, "va_split")
    assert _verdict(plex_artist="Guy Mitchell") == (True, "va_split")
    assert _verdict(album_artist=None, compilation=True) == (True, "va_split")
    assert _verdict(various_original=True) == (True, "va_split")
    # Under Plex's Various Artists (in any language) it is where it belongs.
    assert _verdict(plex_artist="Various Artists") == (False, "various_artists_tags")
    assert _verdict(plex_artist="Vários artistas") == (False, "various_artists_tags")
    # allow_track_artist: the 0.7.82 rule (Plex's artist names the track artist).
    assert _verdict(va_tag_authority="allow_track_artist") == (False, "related_artist")


def test_composer_soundtracks_and_real_artist_albums_are_unchanged() -> None:
    # Ruling l: the composer's album under the composer, compilation flag or not.
    assert _verdict(
        artist="Michael Bolton", album_artist="Alan Menken", plex_artist="Alan Menken"
    ) == (False, "related_album_artist")
    assert _verdict(
        artist="Michael Bolton",
        album_artist="Alan Menken",
        plex_artist="Alan Menken",
        compilation=True,
    ) == (False, "related_album_artist")
    # A real artist's album under that artist, and under another one.
    assert _verdict(
        album_artist="Guy Mitchell", artist="Guy Mitchell", plex_artist="Guy Mitchell"
    ) == (
        False,
        "related_album_artist",
    )
    assert _verdict(
        album_artist="Guy Mitchell", artist="Guy Mitchell", plex_artist="Frou Frou"
    ) == (
        True,
        "unrelated_artist",
    )
    # No album artist and no flag: the track artist's own album.
    assert _verdict(album_artist=None, compilation=False) == (False, "related_artist")


def test_va_split_has_its_place_in_the_statuses() -> None:
    common = {"in_inventory": True, "comparison_status": "different", "differences": {"x": 1}}
    assert classify(misfiled=False, album_split=True, va_split=True, **common) == "va_split"  # type: ignore[arg-type]
    assert classify(misfiled=True, album_split=False, va_split=True, **common) == "misfiled"  # type: ignore[arg-type]
    assert classify(misfiled=False, album_split=False, va_split=False, **common) == "different"  # type: ignore[arg-type]


# -- one folder's Various Artists containers are one album ----------------------------------------


def _container(
    key: str, folder: str, album_artists: list[str | None], *, guid: str | None = None
) -> ContainerFacts:
    return ContainerFacts(
        rating_key=key,
        title=ALBUM,
        year=None,
        guid=guid or f"local://{key}",
        track_count=len(album_artists),
        folders=(folder,),
        tracks=tuple(
            TrackTags(
                path=f"{folder}\\{key}-{index}.mp3", album_artist=value, album=ALBUM, year=1957
            )
            for index, value in enumerate(album_artists)
        ),
    )


def test_one_folders_various_artists_tags_prove_its_containers_one_album() -> None:
    containers = [
        _container("203795", FOLDER, ["Various Artists", "Various Artists"]),
        _container("400001", FOLDER, ["VA"]),
        _container("400002", FOLDER, ["Various Artists"]),
    ]
    assert one_folder_various_artists(containers)
    unproven = decide_group(containers, artist_title="Various Artists")
    assert unproven.status == "keep_separate"
    assert "various_artists_unproven" in unproven.keep_separate_reasons
    proven = decide_group(
        containers, artist_title="Various Artists", various_artists_folder_proof=True
    )
    assert proven.status == "consolidate", proven
    assert "one_folder_various_artists_tags" in proven.proof
    assert proven.primary_rating_key == "203795"


def test_a_various_artists_album_plex_holds_for_two_folders_still_proves_the_folder() -> None:
    both = ContainerFacts(
        rating_key="203795",
        title=ALBUM,
        year=1957,
        guid="local://203795",
        track_count=2,
        folders=(FOLDER, FOLDER + "-1958"),
        tracks=(
            TrackTags(path="a", album_artist="Various Artists", album=ALBUM, year=1957),
            TrackTags(path="b", album_artist="Various Artists", album=ALBUM, year=1958),
        ),
    )
    containers = [both, _container("400001", FOLDER, ["Various Artists"])]
    assert one_folder_various_artists(containers)
    assert (
        decide_group(
            containers, artist_title="Various Artists", various_artists_folder_proof=True
        ).status
        == "consolidate"
    )


def test_two_folders_or_another_album_artist_prove_nothing() -> None:
    other_folder = [
        _container("1", FOLDER, ["Various Artists"]),
        _container("2", FOLDER + "-2", ["Various Artists"]),
    ]
    assert not one_folder_various_artists(other_folder)
    assert (
        decide_group(
            other_folder, artist_title="Various Artists", various_artists_folder_proof=True
        ).status
        == "keep_separate"
    )
    real_artist = [
        _container("1", FOLDER, ["Various Artists"]),
        _container("2", FOLDER, ["Guy Mitchell"]),
    ]
    assert not one_folder_various_artists(real_artist)
    # The proof is for an album under Various Artists only.
    assert (
        decide_group(
            [_container("1", FOLDER, ["Various Artists"]), _container("2", FOLDER, ["VA"])],
            artist_title="Jodie Sands",
            various_artists_folder_proof=True,
        ).proof
        == ()
    )


# -- the audit's grouping ------------------------------------------------------------------------


def _fact(
    name: str,
    artist: str,
    album_key: str,
    *,
    folder: str = FOLDER,
    album: str = ALBUM,
    under: bool = False,
) -> SplitFact:
    return SplitFact(
        path=f"{folder}\\{name}.mp3",
        folder=folder,
        album=album,
        album_artist="Various Artists",
        artist=artist,
        track_rating_key=f"t-{name}",
        album_rating_key=album_key,
        artist_rating_key=f"a-{artist}",
        plex_artist="Various Artists" if under else artist,
        under_various_artists=under,
    )


def test_splits_are_grouped_by_folder_album_with_the_album_already_under_various_artists() -> None:
    splits = [
        _fact("15 Jodie Sands", "Jodie Sands", "318511"),
        _fact("03 Guy Mitchell", "Guy Mitchell", "318512"),
        _fact("01 Del-Vikings", "The Del-Vikings", "318513"),
        _fact(
            "01 Other",
            "Other",
            "500",
            folder=FOLDER + "\\..\\1958",
            album="The Best Of Jukebox Rock 1958",
        ),
    ]
    filed = [_fact("09 Filed", "Filed", "203795", under=True)]
    units = group_splits(splits, filed)

    assert [unit.track_count for unit in units] == [3, 1]
    first = units[0].document({"318511": {"title": ALBUM, "artist": "Jodie Sands"}})
    assert first["plex_album_count"] == 3
    assert first["various_artists_albums"][0]["rating_key"] == "203795"
    assert sorted(first["plex_artists"]) == ["Guy Mitchell", "Jodie Sands", "The Del-Vikings"]
    totals = counts(units)
    assert totals == {
        "split_tracks": 4,
        "split_albums": 4,
        "split_album_titles": 2,
        "split_folders": 2,
        "split_artists": 4,
    }
    summary = album_summary(units)
    assert summary[0]["title"] == ALBUM and summary[0]["plex_album_count"] == 3


def test_a_pilot_takes_whole_folder_albums_up_to_its_limit() -> None:
    splits = [
        *(_fact(f"a{index}", f"A{index}", f"1{index}", folder="F:\\a") for index in range(5)),
        *(_fact(f"b{index}", f"B{index}", f"2{index}", folder="F:\\b") for index in range(2)),
        *(_fact(f"c{index}", f"C{index}", f"3{index}", folder="F:\\c") for index in range(3)),
    ]
    units = group_splits(splits)
    assert [unit.folder for unit in select_units(units, 5)] == ["F:\\b", "F:\\c"]
    assert [unit.folder for unit in select_units(units, 1)] == ["F:\\b"]
    # A folder album larger than the limit is taken whole when nothing smaller fits first.
    assert sum(unit.track_count for unit in select_units(group_splits(splits[:5]), 2)) == 5
    assert len(select_units(units, None)) == 3
    with pytest.raises(ValueError):
        select_units(units, 0)


# -- the playlist target of a removed duplicate ---------------------------------------------------

FLAC = RetainedCopy("M:\\Music\\Main Library\\B-52s\\Love Shack.flac", "lossless", 0)
MP3 = RetainedCopy("M:\\Music\\Main Library\\B-52s\\Love Shack.mp3", "lossy", 1)
ALBUM_MP3 = RetainedCopy("M:\\Music\\Albums\\Cosmic Thing\\08 Love Shack.mp3", "lossy", 2)


def test_lossless_points_to_the_best_retained_lossless_copy() -> None:
    choice = choose_playlist_target(
        "lossless", successor=MP3.path, retained=[MP3, FLAC], removed_class="lossy"
    )
    assert (choice.path, choice.reason) == (FLAC.path, "wanted_class")
    # Without a lossless copy: the copy it was removed for.
    only_lossy = choose_playlist_target(
        "lossless", successor=ALBUM_MP3.path, retained=[MP3, ALBUM_MP3], removed_class="lossy"
    )
    assert (only_lossy.path, only_lossy.reason) == (ALBUM_MP3.path, "fallback_successor")


def test_lossy_points_to_the_best_retained_lossy_copy_and_keeps_an_album_rules_choice() -> None:
    choice = choose_playlist_target(
        "lossy", successor=FLAC.path, retained=[FLAC, MP3, ALBUM_MP3], removed_class="lossless"
    )
    assert choice.path == MP3.path
    # The copy the removal named wins within the wanted class (a whole album's copy).
    named = choose_playlist_target(
        "lossy", successor=ALBUM_MP3.path, retained=[FLAC, MP3, ALBUM_MP3], removed_class="lossy"
    )
    assert named.path == ALBUM_MP3.path
    only_lossless = choose_playlist_target(
        "lossy", successor=FLAC.path, retained=[FLAC], removed_class="lossless"
    )
    assert (only_lossless.path, only_lossless.reason) == (FLAC.path, "fallback_successor")


def test_same_class_keeps_the_0788_successor() -> None:
    assert (
        choose_playlist_target(
            "same_class", successor=MP3.path, retained=[FLAC, MP3], removed_class="lossy"
        ).path
        == MP3.path
    )
    assert (
        choose_playlist_target(
            "same_class", successor=None, retained=[FLAC, MP3], removed_class="lossless"
        ).path
        == FLAC.path
    )
    assert (
        choose_playlist_target("same_class", successor=None, retained=[], removed_class=None).path
        is None
    )
    with pytest.raises(ValueError):
        choose_playlist_target("smallest", successor=None, retained=[FLAC])


def test_unranked_copies_sort_after_ranked_ones_and_paths_fold() -> None:
    unranked = RetainedCopy("M:/Music/x.flac", "lossless", None)
    choice = choose_playlist_target(
        "lossless", successor=None, retained=[unranked, FLAC], removed_class="lossy"
    )
    assert choice.path == FLAC.path
    named = choose_playlist_target(
        "lossless",
        successor="m:\\music\\X.FLAC",
        retained=[FLAC, unranked],
        removed_class="lossy",
    )
    assert named.path == unranked.path


# -- the Plex artist repair's view of a Various Artists album's track ------------------------------


def test_the_plex_artist_repair_sees_a_various_artists_album_track_as_various_artists() -> None:
    import os
    from pathlib import PurePath, PureWindowsPath

    from beatneat.application.plex_artist_audit import (
        IdentityResolver,
        InventoryIndex,
        InventoryTrack,
        track_facts,
    )
    from beatneat.application.plex_integration import PlexTrackMembership

    path = PureWindowsPath("C:/Music/Oldies/15 Jodie Sands - With All My Heart.mp3")

    class Mapper:
        def to_windows(self, plex_path: str) -> PurePath | None:
            return path

    def facts(authority: str) -> tuple[str | None, str | None]:
        index = InventoryIndex()
        index.by_path[os.path.normcase(os.path.abspath(str(path)))] = InventoryTrack(
            record_id=1,
            path=str(path),
            artist="Jodie Sands",
            album_artist="Various Artists",
            album=ALBUM,
            date="1957",
            va_authority=authority,
        )
        (fact,) = track_facts(
            [PlexTrackMembership("1", "31", "318511", ("/music/a.mp3",))],
            inventory=index,
            resolver=IdentityResolver(None),
            mapper=Mapper(),
        )
        return fact.value, fact.identity

    # enforce: the track's home is Various Artists (a stray Various Artists item keeps it).
    assert facts("enforce") == ("Various Artists", "variousartists")
    # allow_track_artist: the 0.7.62 rule (its home is its track artist).
    assert facts("allow_track_artist")[0] == "Jodie Sands"
