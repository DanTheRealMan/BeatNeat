"""v0.7.44: which Plex album containers hold the same album, and when they may be merged.

Counts from a read-only analysis of a Plex music library: 2,648 groups of
two or more albums under one artist; the Beatles "Revolver" in six containers (four MP3 folders,
AAC, FLAC) with one agent match; DJ Skribble "Essential Dance 2000" twice in one folder; 49
groups of different releases that share a title.
"""

from __future__ import annotations

import pytest

from beatneat.domain.plex_album_duplicates import (
    ContainerFacts,
    TrackTags,
    agent_album_guid,
    album_title_identity,
    artist_identity_key,
    choose_primary,
    decide_group,
    rating_key_order,
    tag_disagreements,
)

REVOLVER = "plex://album/5d07c170403c6402908456a7"
OTHER = "plex://album/5d07c1aa403c6402908ffff0"


def container(
    key: str,
    title: str = "Revolver",
    *,
    year: int | None = 1966,
    guid: str | None = REVOLVER,
    tracks: int = 14,
    folders: tuple[str, ...] | None = None,
    tags: tuple[TrackTags, ...] = (),
) -> ContainerFacts:
    return ContainerFacts(
        rating_key=key,
        title=title,
        year=year,
        guid=guid,
        track_count=tracks,
        folders=folders if folders is not None else (f"M:\\Music\\{key}",),
        tracks=tags,
    )


def tag(
    path: str,
    album_artist: str | None = "The Beatles",
    album: str | None = "Revolver",
    year: int | None = 1966,
    release_group: str | None = None,
) -> TrackTags:
    return TrackTags(
        path=path,
        album_artist=album_artist,
        album=album,
        year=year,
        musicbrainz_release_group_id=release_group,
        musicbrainz_read=release_group is not None,
    )


@pytest.mark.parametrize(
    ("title", "key", "editions", "disc"),
    [
        ("Revolver", "revolver", (), False),
        ("REVOLVER", "revolver", (), False),
        ("Revolver (Disc 1)", "revolver", (), True),
        ("Revolver CD2", "revolver", (), True),
        ("Revolver [CD 1]", "revolver", (), True),
        ("Revolver [Disc 1]", "revolver", (), True),
        ("Revolver - Disc 2", "revolver", (), True),
        ("Lyve From Steel Town, Disc 1", "lyvefromsteeltown", (), True),
        ("Hits (Disc One of 2)", "hits", (), True),
        ("Revolver (Remastered)", "revolver", ("remaster",), False),
        ("Revolver [Mono]", "revolver", ("mono",), False),
        ("Abbey Road \u2013 Remastered 2009", "abbeyroad", ("remaster",), False),
        ("Fragile (deluxe edition)", "fragile", ("deluxe",), False),
        ("Rush Street - Tour Edition", "rushstreet", ("edition",), False),
        ("Dirty Deeds Done Dirt Cheap (live)", "dirtydeedsdonedirtcheap", ("live",), False),
        ("Paranoid - Single", "paranoid", ("single",), False),
        # A qualifier without an edition word is part of the title: different albums.
        ("Greatest Hits (1971-1975)", "greatesthits19711975", (), False),
        # Edition words outside a qualifier are the title itself.
        ("Live at Leeds", "liveatleeds", (), False),
        ("Remasters", "remasters", (), False),
        ("Discovery", "discovery", (), False),
        ("The Wall", "wall", (), False),
    ],
)
def test_album_title_identity(title: str, key: str, editions: tuple[str, ...], disc: bool) -> None:
    identity = album_title_identity(title)
    assert (identity.key, tuple(sorted(identity.editions)), identity.disc_suffix) == (
        key,
        editions,
        disc,
    )
    assert identity.placeholder is False


@pytest.mark.parametrize(
    ("left", "right"),
    [
        ("A Fever You Can\u2019t Sweat Out", "A Fever You Can't Sweat Out"),
        ("Daisy A Day / The Searchers", "Daisy A Day \u2044 The Searchers"),
        ("The Heart of Chicago: Greatest Hits", "The Heart Of Chicago\u2236 Greatest Hits"),
        ("Take Off Your Pants and Jacket", "Take Off Your Pants And Jacket"),
        ("Rock & Roll", "Rock and Roll"),
        ("1962\u20131966", "1962-1966"),
        ("No\u00e9mi", "Noemi"),
    ],
)
def test_spelling_variants_share_one_key(left: str, right: str) -> None:
    assert album_title_identity(left).key == album_title_identity(right).key


def test_placeholder_titles() -> None:
    assert album_title_identity("[Unknown Album]").placeholder is True
    assert album_title_identity("").placeholder is True
    assert album_title_identity("Unknown Pleasures").placeholder is False


def test_artist_identity_folds_articles_and_punctuation() -> None:
    assert artist_identity_key("The Beatles") == artist_identity_key("Beatles, The")
    assert artist_identity_key("Eagles") == artist_identity_key("The Eagles")
    assert artist_identity_key("Simon & Garfunkel") == artist_identity_key("Simon and Garfunkel")
    assert artist_identity_key("AC/DC") == artist_identity_key("AC\u2044DC")
    assert artist_identity_key("Dan O'Day") != artist_identity_key("Alan O\u2019Day")
    assert artist_identity_key("The The") == "the"


def test_agent_guids_and_rating_key_order() -> None:
    assert agent_album_guid(REVOLVER) == REVOLVER
    assert agent_album_guid("mbid://123") == "mbid://123"
    assert agent_album_guid("local://36895") is None
    assert agent_album_guid(None) is None
    assert sorted(["150702", "36895", "96595", "x"], key=rating_key_order) == [
        "36895",
        "96595",
        "150702",
        "x",
    ]


def test_revolver_six_containers_one_agent_match_consolidate() -> None:
    containers = [
        container("36895", tracks=28),
        container("96595"),
        container("149843"),
        container("150099"),
        container("150702"),
        container("240805"),
    ]
    decision = decide_group(containers, artist_title="The Beatles")
    assert decision.status == "consolidate"
    assert decision.cause == "same_agent_match_folders_only"
    assert decision.agent_identity == "one_agent_match"
    assert decision.primary_rating_key == "36895"
    assert decision.duplicate_rating_keys == ("96595", "149843", "150099", "150702", "240805")
    assert decision.folders_disjoint is True
    assert decision.proof == ("one_agent_match",)


def test_primary_is_agent_matched_then_most_tracks_then_oldest() -> None:
    stray = container("10", guid="local://10", tracks=40)
    matched_small = container("30", tracks=5)
    matched_large = container("20", tracks=12)
    matched_same = container("15", tracks=12)
    assert choose_primary([stray, matched_small, matched_large], REVOLVER) == "20"
    assert choose_primary([stray, matched_large, matched_same], REVOLVER) == "15"
    assert choose_primary([stray, container("5", guid="local://5", tracks=3)], None) == "10"
    decision = decide_group([stray, matched_small, matched_large], artist_title="The Beatles")
    assert decision.agent_identity == "agent_match_with_unmatched"
    assert decision.primary_rating_key == "20"


def test_two_containers_in_one_folder_are_no_visible_difference() -> None:
    folder = ("M:\\Music\\Main Library\\Club Style",)
    decision = decide_group(
        [
            container(
                "285842", "Essential Dance 2000", year=None, guid="local://1", folders=folder
            ),
            container(
                "285843", "Essential Dance 2000", year=None, guid="local://2", folders=folder
            ),
        ],
        artist_title="DJ Skribble",
    )
    assert (decision.status, decision.cause, decision.primary_rating_key) == (
        "consolidate",
        "no_visible_difference",
        "285842",
    )
    assert decision.agent_identity == "all_unmatched"


def test_causes_name_why_plex_keeps_albums_apart() -> None:
    spelling = decide_group(
        [container("1", "A Hard Day\u2019s Night"), container("2", "A Hard Day's Night")],
        artist_title="The Beatles",
    )
    assert spelling.cause == "title_spelling_differs" and spelling.status == "consolidate"
    discs = decide_group(
        [container("1", "Remasters"), container("2", "Remasters Disc 2")],
        artist_title="Led Zeppelin",
    )
    assert discs.cause == "disc_suffix_differs" and discs.status == "consolidate"
    missing_year = decide_group(
        [container("1"), container("2", year=None, guid="local://2")],
        artist_title="The Beatles",
    )
    assert missing_year.cause == "year_missing"
    folders_only = decide_group(
        [container("1", guid="local://1"), container("2", guid="local://2")],
        artist_title="The Beatles",
    )
    assert folders_only.cause == "folders_only_no_agent_match"
    artists = decide_group(
        [
            container("1", tags=(tag("a", "Eagles", "On the Border"),)),
            container("2", tags=(tag("b", "The Eagles", "On the Border"),)),
        ],
        artist_title="Eagles",
    )
    assert artists.cause == "album_artist_tag_differs"
    assert artists.status == "consolidate"  # "Eagles" and "The Eagles" are one artist


def test_different_agent_releases_stay_separate() -> None:
    decision = decide_group(
        [
            container("1", "Greatest Hits", year=1981),
            container("2", "Greatest Hits", year=1981, guid=OTHER),
        ],
        artist_title="Queen",
    )
    assert decision.status == "keep_separate"
    assert decision.keep_separate_reasons == ("different_agent_releases",)
    assert decision.primary_rating_key is None and decision.duplicate_rating_keys == ()


def test_album_artists_that_are_not_aliases_stay_separate() -> None:
    def tracks(prefix: str, artist: str, count: int = 3) -> tuple[TrackTags, ...]:
        return tuple(tag(f"{prefix}{index}", artist, "Escape") for index in range(count))

    conflict = decide_group(
        [
            container("1", "Escape", tags=tracks("a", "Journey")),
            container("2", "Escape", tags=tracks("b", "Enrique Iglesias")),
        ],
        artist_title="Journey",
    )
    assert conflict.keep_separate_reasons == ("album_artist_conflict",)
    # One stray file with another album artist does not change what a container is.
    stray = decide_group(
        [
            container("1", "Escape", tags=(*tracks("a", "Journey"), tag("x", "Sinner"))),
            container("2", "Escape", tags=tracks("b", "Journey")),
        ],
        artist_title="Journey",
    )
    assert stray.status == "consolidate" and stray.cause == "album_artist_tag_differs"
    # A provider alias (same artist under another name) is one artist.
    alias = decide_group(
        [
            container("1", "Nilsson Schmilsson", tags=tracks("a", "Nilsson")),
            container("2", "Nilsson Schmilsson", tags=tracks("b", "Harry Nilsson")),
        ],
        artist_title="Harry Nilsson",
        same_artist=lambda left, right: {left, right} == {"Nilsson", "Harry Nilsson"},
    )
    assert alias.status == "consolidate"


def test_conflicting_editions_stay_separate_unless_one_agent_match_proves_them_equal() -> None:
    unproven = decide_group(
        [
            container("1", "Copperhead Road (Deluxe Edition)", guid="local://1"),
            container("2", "Copperhead Road"),
        ],
        artist_title="Steve Earle",
    )
    assert unproven.keep_separate_reasons == ("edition_conflict",)
    assert unproven.cause == "edition_differs"
    proven = decide_group(
        [container("1", "Fragile (deluxe edition)"), container("2", "Fragile")],
        artist_title="Yes",
    )
    assert proven.status == "consolidate" and proven.proof == ("one_agent_match",)


def test_release_groups_prove_or_separate_containers() -> None:
    def sampled(prefix: str, release_group: str) -> tuple[TrackTags, ...]:
        return tuple(tag(f"{prefix}{index}", release_group=release_group) for index in range(3))

    conflict = decide_group(
        [
            container("1", guid="local://1", tags=sampled("a", "rg-1")),
            container("2", guid="local://2", tags=sampled("b", "rg-2")),
        ],
        artist_title="Madonna",
    )
    assert conflict.keep_separate_reasons == ("release_group_conflict",)
    # Years 1971 and 1998 conflict unless one release group proves one album.
    unproven = decide_group(
        [
            container("1", "The Point!", year=1971, guid="local://1"),
            container("2", "The Point!", year=1998, guid="local://2"),
        ],
        artist_title="Harry Nilsson",
    )
    assert unproven.keep_separate_reasons == ("year_conflict_unproven",)
    proven = decide_group(
        [
            container("1", "The Point!", year=1971, guid="local://1", tags=sampled("a", "rg")),
            container("2", "The Point!", year=1998, guid="local://2", tags=sampled("b", "rg")),
        ],
        artist_title="Harry Nilsson",
    )
    assert proven.status == "consolidate" and proven.proof == ("one_musicbrainz_release_group",)
    near = decide_group(
        [
            container("1", year=1966, guid="local://1"),
            container("2", year=1967, guid="local://2"),
        ],
        artist_title="The Beatles",
    )
    assert near.status == "consolidate" and near.cause == "year_differs"


def test_various_artists_and_placeholders_need_proof() -> None:
    compilation = decide_group(
        [
            container("1", "Greatest Hits", year=None, guid="local://1"),
            container("2", "Greatest Hits", year=None, guid="local://2"),
        ],
        artist_title="Various Artists",
    )
    assert compilation.keep_separate_reasons == ("various_artists_unproven",)
    matched = decide_group(
        [container("1", "Now 5"), container("2", "Now 5")], artist_title="Various Artists"
    )
    assert matched.status == "consolidate"
    placeholder = decide_group(
        [
            container("1", "[Unknown Album]", year=None, guid="local://1"),
            container("2", "[Unknown Album]", year=None, guid="local://2"),
        ],
        artist_title="The Beatles",
    )
    assert placeholder.keep_separate_reasons == ("placeholder_title",)
    with pytest.raises(ValueError, match="at least two"):
        decide_group([container("1")], artist_title="The Beatles")


def test_tag_disagreements_and_the_harmonization_plan() -> None:
    primary = container(
        "36895",
        tags=(
            tag("M:\\a\\1.mp3", "The Beatles", "Revolver", 1966, "rg"),
            tag("M:\\a\\2.mp3", "The Beatles", "Revolver", 1966),
        ),
    )
    duplicate = container(
        "96595",
        tags=(
            tag("M:\\b\\1.mp3", "Beatles, The", "Revolver (Remastered)", 2009, "rg"),
            TrackTags(
                path="M:\\b\\2.mp3", album_artist=None, album=None, year=None, source="unknown"
            ),
        ),
    )
    result = tag_disagreements([primary, duplicate], primary_rating_key="36895")
    fields = result["fields"]
    assert isinstance(fields, dict)
    assert result["disagreeing_fields"] == ["album", "album_artist", "year"]
    assert fields["album_artist"]["target"] == "The Beatles"
    assert fields["album_artist"]["files_to_change"] == 1
    assert fields["year"]["values"] == [
        {"value": "1966", "count": 2},
        {"value": "2009", "count": 1},
    ]
    assert "musicbrainz_release_group_id" not in fields  # both sampled files agree
    assert result["unknown_tag_files"] == 1
    plan = result["plan"]
    assert isinstance(plan, dict) and plan["write_media"] is False
    assert {(item["path"], item["field"], item["target"]) for item in plan["files"]} == {
        ("M:\\b\\1.mp3", "album_artist", "The Beatles"),
        ("M:\\b\\1.mp3", "album", "Revolver"),
        ("M:\\b\\1.mp3", "year", "1966"),
    }
    assert plan["file_count"] == 3 and plan["truncated"] is False


def test_one_agent_match_covers_release_group_differences_but_not_an_unmatched_stray() -> None:
    def sampled(prefix: str, release_group: str) -> tuple[TrackTags, ...]:
        return tuple(tag(f"{prefix}{index}", release_group=release_group) for index in range(3))

    # Black Sabbath "Paranoid": both containers matched to one Plex album; a stray's files
    # carry a compilation's release group. Plex's match proves one album; the release group
    # is a tag disagreement to harmonize.
    matched = decide_group(
        [
            container("1", "Paranoid", tags=sampled("a", "rg-album")),
            container("2", "Paranoid", tags=sampled("b", "rg-compilation")),
        ],
        artist_title="Black Sabbath",
    )
    assert matched.status == "consolidate"
    # An unmatched stray with another release group than the matched album stays apart...
    stray = decide_group(
        [
            container("1", "Dirty Rotten", tags=sampled("a", "rg-album")),
            container("2", "Dirty Rotten", guid="local://2", tags=sampled("b", "rg-other")),
        ],
        artist_title="Warrant",
    )
    assert stray.keep_separate_reasons == ("release_group_conflict",)
    # ...while one that shares a release group with a matched container joins it.
    joined = decide_group(
        [
            container("1", "Kick", tags=sampled("a", "rg-album")),
            container("2", "Kick", tags=sampled("b", "rg-remaster")),
            container("3", "Kick", guid="local://3", tags=sampled("c", "rg-remaster")),
        ],
        artist_title="INXS",
    )
    assert joined.status == "consolidate" and joined.primary_rating_key == "1"
