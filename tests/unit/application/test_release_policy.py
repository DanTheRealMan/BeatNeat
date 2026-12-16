"""Deterministic original-release policy tests."""

from dataclasses import replace
from decimal import Decimal
from itertools import product

import pytest

from beatneat.application.release_policy import (
    DEFAULT_ALBUM_CHOICE_POLICY,
    ORIGINAL_ALBUM_VERIFICATION_MARKER,
    AlbumChoicePolicy,
    earlier_compilation_debut,
    earlier_current_soundtrack_context,
    has_original_album_context,
    is_chronologically_plausible_original_album,
    is_compilation_context,
    is_original_single_context,
    looks_like_compilation_title,
    original_album_rank_bonus,
    proposal_requires_original_album_recheck,
    rank_release_contexts,
    release_belongs_to_recording_artist,
)
from beatneat.providers.musicbrainz import MusicBrainzRelease


@pytest.mark.parametrize("policy", ["earliest_album", "earliest_release", "prefer_user_edition"])
def test_release_confidence_sums_exact_decimal_policy_weights(policy):
    # Exact identity makes the user-edition similarity term exactly 0.13. Exercise every
    # chronology/status combination, including the historically mis-stored 0.45 boundary.
    for official, dated, group_dated in product((False, True), repeat=3):
        release = _release(
            release_id="fixture",
            title="Original Album",
            date="1979" if dated else None,
            group_date="1979" if group_dated else None,
            primary_type="Album",
        )
        release = replace(release, status="Official" if official else None)
        expected = Decimal("0.24") + Decimal("0.04") * (official + dated + group_dated)
        expected += Decimal("0.08") * dated if policy == "earliest_release" else Decimal("0.13")
        ranked = rank_release_contexts((release,), policy=policy, current_album="Original Album")
        assert ranked[0].confidence == float(min(Decimal("0.49"), expected))


@pytest.mark.parametrize("status", ["Bootleg", "pseudo-release", "Promotion", "Cancelled"])
@pytest.mark.parametrize("primary_type", ["Album", None])
def test_non_original_status_cannot_supply_original_album_authority(status, primary_type):
    official = _release(
        release_id="official",
        title="Original LP",
        date="1993",
        group_date="1993",
        primary_type="Album",
        artist_credit="Fixture Artist",
    )
    blocked = replace(
        official,
        release_id="blocked",
        title="Opaque Package",
        status=status,
        date="1990",
        release_group_first_release_date="1990",
        primary_type=primary_type,
    )
    assert is_compilation_context(blocked, recording_artist="Fixture Artist")
    assert original_album_rank_bonus(blocked) == 0.0
    assert not has_original_album_context((blocked,))
    ranked = rank_release_contexts((blocked, official), policy="earliest_album", current_album=None)
    assert ranked[0].release == official
    assert "non-primary context" in ranked[1].summary
    # It remains available to deliberate human edition selection, not silently discarded.
    assert (
        rank_release_contexts(
            (official, blocked), policy="prefer_user_edition", current_album="Opaque Package"
        )[0].release
        == blocked
    )


def test_original_release_policies_rank_album_release_and_user_edition_differently() -> None:
    original_album = _release(
        release_id="00000000-0000-4000-8000-000000000001",
        title="Original LP",
        date="1974-09-13",
        group_date="1974-09-13",
        primary_type="Album",
    )
    earlier_single = _release(
        release_id="00000000-0000-4000-8000-000000000002",
        title="Original Single",
        date="1973-12-01",
        group_date="1973-12-01",
        primary_type="Single",
    )
    later_compilation = _release(
        release_id="00000000-0000-4000-8000-000000000003",
        title="Later Compilation",
        date="1999-01-01",
        group_date="1999-01-01",
        primary_type="Album",
        secondary_types=("Compilation",),
    )
    releases = (later_compilation, earlier_single, original_album)

    earliest_album = rank_release_contexts(
        releases,
        policy="earliest_album",
        current_album="Later Compilation",
    )
    earliest_release = rank_release_contexts(
        releases,
        policy="earliest_release",
        current_album="Later Compilation",
    )
    user_edition = rank_release_contexts(
        releases,
        policy="prefer_user_edition",
        current_album="Later Compilation",
    )

    assert earliest_album[0].release == original_album
    assert earliest_release[0].release == earlier_single
    assert user_edition[0].release == later_compilation
    assert earliest_album[0].confidence > earliest_album[-1].confidence
    assert "primary album" in earliest_album[0].summary.casefold()
    assert "existing album" in user_edition[0].summary.casefold()


def test_compilation_title_is_rejected_when_provider_type_metadata_is_incomplete() -> None:
    release = _release(
        release_id="00000000-0000-4000-8000-000000000009",
        title="Songs of the Seventies: Greatest Hits",
        date="1979-01-01",
        group_date="1979-01-01",
        primary_type=None,
        secondary_types=(),
    )

    assert is_compilation_context(release)


@pytest.mark.parametrize(
    "title",
    [
        "Live in Sample City '91",
        "LIVE AT EXAMPLE HALL",
        "Live from Sample Arena",
        "Album (Live at Sample Hall)",
    ],
)
@pytest.mark.parametrize("group_title_only", [False, True])
def test_live_venue_title_cannot_supply_studio_authority_when_secondary_type_is_missing(
    title: str, group_title_only: bool
) -> None:
    release = _release(
        release_id="live-context",
        title="Opaque Edition" if group_title_only else title,
        date="1999",
        group_date="1999",
        primary_type="Album",
        artist_credit="Fixture Artist",
    )
    release = replace(release, release_group_title=title)
    assert is_compilation_context(release, recording_artist="Fixture Artist")
    assert original_album_rank_bonus(release, recording_artist="Fixture Artist") == 0.0
    assert not has_original_album_context((release,), recording_artist="Fixture Artist")
    assert proposal_requires_original_album_recheck(
        title,
        f"{ORIGINAL_ALBUM_VERIFICATION_MARKER}, canonical primary Album release context",
        provider="musicbrainz-deep-research",
    )
    ranked = rank_release_contexts((release,), policy="earliest_album", current_album=None)
    assert "non-primary context" in ranked[0].summary
    # This is an automatic studio-authority hold, not removal from human edition review.
    assert (
        rank_release_contexts(
            (release,), policy="prefer_user_edition", current_album=release.title
        )[0].release
        == release
    )


@pytest.mark.parametrize(
    "title",
    ["Live Through This", "Live a Little", "Live It Up", "Live and Let Die", "Long Live Rock"],
)
def test_live_word_without_performance_context_is_not_a_studio_hold(title: str) -> None:
    assert not looks_like_compilation_title(title)


@pytest.mark.parametrize("secondary", ["Interview", "interview", "INTERVIEW"])
def test_interview_secondary_type_cannot_supply_studio_authority(secondary: str) -> None:
    studio = _release(
        release_id="studio",
        title="Studio LP",
        date="2007",
        group_date="2007",
        primary_type="Album",
        artist_credit="Fixture Artist",
    )
    interview = replace(
        studio,
        release_id="interview",
        title="Opaque Sessions",
        date="2006",
        release_group_first_release_date="2006",
        secondary_types=(secondary,),
    )
    assert is_compilation_context(interview)
    assert original_album_rank_bonus(interview) == 0
    assert not has_original_album_context((interview,))
    assert (
        rank_release_contexts(
            (interview, studio), policy="earliest_album", current_album=interview.title
        )[0].release
        == studio
    )
    assert (
        rank_release_contexts(
            (studio, interview), policy="prefer_user_edition", current_album=interview.title
        )[0].release
        == interview
    )


@pytest.mark.parametrize(
    "title",
    [
        "iTunes Originals: Fixture Artist",
        "ITUNES ORIGINALS - Fixture Artist",
        "iTunes Originals \u2013 Fixture Artist",
        "iTunes Originals",
    ],
)
@pytest.mark.parametrize("group_title_only", [False, True])
def test_itunes_originals_series_without_secondary_type_requires_review(
    title: str,
    group_title_only: bool,
) -> None:
    release = _release(
        release_id="interview-series",
        title="Opaque Edition" if group_title_only else title,
        date="2014",
        group_date="2008",
        primary_type="Album",
    )
    release = replace(release, release_group_title=title)
    assert is_compilation_context(release)
    assert not has_original_album_context((release,))
    assert proposal_requires_original_album_recheck(
        title,
        f"{ORIGINAL_ALBUM_VERIFICATION_MARKER}; canonical primary Album release context",
        provider="musicbrainz-deep-research",
    )


@pytest.mark.parametrize("title", ["Interview", "The Interview", "Originals", "Original Sin"])
def test_interview_word_or_originals_without_series_or_type_is_not_blocked(title: str) -> None:
    assert not looks_like_compilation_title(title)


def test_pre_interview_policy_automatic_proof_requires_recheck_but_manual_does_not() -> None:
    proof = "original-album verification v14; canonical primary Album release context"
    assert proposal_requires_original_album_recheck(
        "Opaque Sessions", proof, provider="musicbrainz-deep-research"
    )
    assert not proposal_requires_original_album_recheck("Opaque Sessions", proof, provider="manual")


def test_various_artists_release_is_rejected_when_compilation_type_is_missing() -> None:
    release = _release(
        release_id="00000000-0000-4000-8000-000000000019",
        title="Feelings 18",
        date="1992",
        group_date="1992",
        primary_type="Album",
        secondary_types=(),
        artist_credit="Various Artists",
    )

    assert is_compilation_context(release)
    assert original_album_rank_bonus(release) == 0.0


def test_icon_budget_compilation_is_rejected_without_secondary_type_metadata() -> None:
    release = _release(
        release_id="00000000-0000-4000-8000-000000000012",
        title="Icon (Universal/Geffen budget line)",
        date="2010",
        group_date="2010",
        primary_type="Album",
        secondary_types=(),
    )

    assert is_compilation_context(release)
    assert original_album_rank_bonus(release) == 0.0


@pytest.mark.parametrize(
    "title",
    (
        "The Essential Patty Smyth",
        "Gold: The Best of MAGIC!",
        "The Complete Singles Collection",
    ),
)
def test_catalogue_collection_titles_do_not_outrank_original_artist_albums(
    title: str,
) -> None:
    release = _release(
        release_id="00000000-0000-4000-8000-000000000099",
        title=title,
        date="2005",
        group_date="2005",
        primary_type="Album",
        secondary_types=(),
    )

    assert is_compilation_context(release)
    assert original_album_rank_bonus(release) == 0.0


@pytest.mark.parametrize(
    "title",
    (
        "The Best of Patty Smyth featuring Scandal",
        "Don't Ask Me Questions: The Best Of",
        "These Dreams Will Never Sleep: The Best of Graham Parker 1976/2015",
        "Anarchy: The Best of New Wave",
        "40 Single Hits, Volume 1",
        "Classic Masters",
        "The Definitive Collection",
        "20th Century Masters: The Millennium Collection",
        "Touch: The Complete Works",
        "The Complete Recordings",
        "Career Retrospective Box Set",
        "The Complete Albums 1993-2002",
        "Premier Hits",
        "The Platinum Collection",
        "Essential Classics, Vol. 69: The Coasters",
        "Les années 80 c'etait mieux avant, vol. 2",
        "1996-10-31: Copps Coliseum, Hamilton, ON, Canada",
        "Cold Sweat & Other Soul Classics: James Brown",
        "Rock Classics: The Collection",
        "Batman Forever: Original Motion Picture Soundtrack",
        "Music From and Inspired by the Motion Picture Spider-Man",
        "The Bodyguard: Original Soundtrack Album",
        "Crash Landing on You OST Part 2",
        "Hamilton: Original Broadway Cast Recording",
        "Atlantic Soul Compilation, Volume 2",
        "16 Biggest Hits",
        "From the Original Master Tapes",
        "Golden Oldies",
        "10 From 6",
        "Smashes, Thrashes & Hits",
        "Portrait of a Legend",
        "For Collectors Only",
        "A Man and His Music",
        "Ultimate Survivor",
    ),
)
def test_collection_catalogue_phrases_trigger_original_album_research(title: str) -> None:
    assert looks_like_compilation_title(title)


@pytest.mark.parametrize(
    "title",
    (
        "Greatest Hits",
        "Greatest Hits of the 80's",
        "The Motown Collection",
        "Greatest Country Hits of the Year",
        "'80s Retro",
        "NOW 100 Hits Legends",
        "Billboard Top Hits: 1980",
        "Ultimate Dance Party 1997",
        "Greatest",
        "Chronology",
        "The Collection",
        "Best of Rock",
        "The Complete Motown Anthology",
        "Billboard Hot R&B Hits",
        "Billboard Presents: Soul Classics",
        "Only Dance 1980-1984",
        "Only Dance 1980\u20131984",
        "1000 Original Hits: 1980",
        "The Biggest And The Best",
        "The Singles 1986-1995",
        "Rock On: 1976",
        "Top 40 Hitdossier 1979-1980",
        "20 Power Hits, Vol. 2",
        "18 Modern Rock Classics",
        "Billboard Top Dance Hits",
        "Jukebox Hits of 1965",
        "100 Most Beautiful Songs",
        "NRJ Summer Hits Only 2007",
        "Pure Gold Collection",
        "100 Greatest Ballads - Pure Gold Collection",
        "Ultimate Collection",
        "Tour Of Duty: Top 100",
        "Power Hits, Vol. 3",
        "Summer Hits Only 2007",
        "The Greatest No. 1 Singles",
        "The Best of Rockline",
        "This History Of Pop Music",
        "Disco Fever 2: 21 All-Time Disco Hits",
        "RCA Country Legends",
        "Classic Love Songs of Rock 'N' Roll",
        "The Next Voice You Hear: The Best Of Jackson Browne",
        "BBQ Classics: Best Of 70s 80s 90s",
        "Design Of A Decade: 1986/1996",
        "200 Original Mega Jukebox Hits: Hot Dogs, Hits & Happy Days",
        "The 60'S Collection",
        "Billboard Top Rock'n'Roll Hits: 1963",
        "100 All Time Classic Dance Hits Of The 1970s",
        "The 80's: Pop Explosion",
        "Soul! The Very Best Of Motown",
        "Ultimate 80s",
        "Total Dance Explosion",
        "Sounds Of The Sixties: 1965",
        "Sounds Of The Sixties\u2236 1965",
        "Billboard Hottest Hits 1950-1990",
        "Billboard Top 100 of 1968",
        "\u201987 Hots Up",
        "The Very Best of Sheryl Crow",
        "The 80's Pop Explosion",
        "Sounds of the Seventies: 1973",
        "Jukebox Hits Of 1960, Volume 2",
        "70 Ounces of Gold: Rock & Gold",
        "Teenage Crush, Volume 3",
        "The Coasters' Greatest Hits",
        "American Graffiti Hits Of The 50s",
        "Hits Of The 60'S",
        "Sounds Of The Seventies: AM Pop Classics",
        "The Greatest Hits",
        "Ultimate 80s: 1980 - 1984",
    ),
)
def test_reported_collection_titles_are_rejected_even_without_catalog_type(title: str) -> None:
    assert looks_like_compilation_title(title)


def test_original_artist_album_with_soundtrack_in_its_name_is_not_a_false_positive() -> None:
    assert not looks_like_compilation_title("Soundtrack to Your Escape")


def test_original_artist_album_with_hits_as_a_verb_is_not_a_false_positive() -> None:
    assert not looks_like_compilation_title("The Genius Hits the Road")


def test_bare_gold_requires_structured_proof_without_becoming_a_hard_title_rejection() -> None:
    assert not looks_like_compilation_title("Gold")
    assert proposal_requires_original_album_recheck(
        "Gold",
        "Legacy proposal without a classified release group.",
        provider="musicbrainz-deep-research",
    )
    assert not proposal_requires_original_album_recheck(
        "Gold",
        (
            f"{ORIGINAL_ALBUM_VERIFICATION_MARKER}, canonical primary Album release context. "
            "Human review remains required."
        ),
        provider="musicbrainz-deep-research",
    )
    assert not proposal_requires_original_album_recheck(
        "Gold",
        (
            f"{ORIGINAL_ALBUM_VERIFICATION_MARKER}, plus independent structured catalog "
            "evidence and exact MusicBrainz artist-album classification."
        ),
        provider="musicbrainz-deep-research",
    )


def test_single_year_album_title_is_not_rejected_as_a_retrospective_range() -> None:
    assert not looks_like_compilation_title("1984")


def test_touch_black_star_prefers_the_1979_self_titled_album_over_complete_works() -> None:
    original = _release(
        release_id="00000000-0000-4000-8000-000000000201",
        title="Touch",
        date="1979-09-29",
        group_date="1979-09-29",
        primary_type="Album",
    )
    collection = _release(
        release_id="00000000-0000-4000-8000-000000000202",
        title="The Complete Works",
        date="1998",
        group_date="1998",
        primary_type="Album",
    )

    ranked = rank_release_contexts(
        (collection, original),
        policy="earliest_album",
        current_album="The Complete Works",
    )

    assert is_compilation_context(collection)
    assert ranked[0].release.title == "Touch"
    assert original_album_rank_bonus(ranked[0].release) >= 0.10


def test_puddle_of_mudd_spaceship_prefers_original_studio_album_over_budget_compilation() -> None:
    original_album = _release(
        release_id="00000000-0000-4000-8000-000000000013",
        title="Volume 4: Songs in the Key of Love & Hate",
        date="2009",
        group_date="2009",
        primary_type="Album",
    )
    budget_compilation = _release(
        release_id="00000000-0000-4000-8000-000000000014",
        title="Icon (Universal/Geffen budget line)",
        date="2010",
        group_date="2010",
        primary_type="Album",
    )

    ranked = rank_release_contexts(
        (budget_compilation, original_album),
        policy="earliest_album",
        current_album="Icon",
    )

    assert ranked[0].release.title == "Volume 4: Songs in the Key of Love & Hate"
    assert "primary album" in ranked[0].summary.casefold()


def test_original_single_chronology_under_the_old_single_policy_rejects_later_album(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The earlier policy capped the single-to-album gap at five years.

    0.7.73: a setting (``album_choice_single_later_album=original_single``), read through the
    policy; the module constant is only the documented default.
    """

    del monkeypatch
    test_original_single_chronology_accepts_a_later_album_under_user_policy(
        expect=False, policy=AlbumChoicePolicy(single_later_album="original_single")
    )


def test_original_single_chronology_keeps_the_single_under_ruling_r() -> None:
    """0.7.84 (ruling r, the default ``album_choice_single_much_later_album=keep_single``): the
    act's album carrying the single's own recording 27 years later does not take it."""

    test_original_single_chronology_accepts_a_later_album_under_user_policy(
        expect=False, policy=DEFAULT_ALBUM_CHOICE_POLICY
    )


def test_original_single_chronology_accepts_a_later_album_under_user_policy(
    expect: bool = True,
    policy: AlbumChoicePolicy = AlbumChoicePolicy(single_much_later_album="later_album"),  # noqa: B008
) -> None:
    """User policy: a single later collected on an album takes that album, however late.

    A gap over five years is still flagged by Deep Research (single collected on a much later
    album) and stays in Review unless a catalog places the song on that album. 0.7.84: only under
    ``album_choice_single_much_later_album=later_album`` (ruling r keeps the single by default).
    """
    original_single = _release(
        release_id="00000000-0000-4000-8000-000000000301",
        title="Original Single / B-Side",
        date="1961",
        group_date="1961",
        primary_type="Single",
        artist_credit="Example Artist",
    )
    opaque_retrospective = _release(
        release_id="00000000-0000-4000-8000-000000000302",
        title="A Little Bit of Gold",
        date="1988",
        group_date="1988",
        primary_type="Album",
        artist_credit="Example Artist",
    )

    assert (
        is_chronologically_plausible_original_album(
            opaque_retrospective,
            releases=(opaque_retrospective, original_single),
            recording_artist="Example Artist",
            policy=policy,
        )
        is expect
    )


_ORIGINAL_ALBUM_GROUP = "10000000-0000-4000-8000-000000000501"
_SINGLE_GROUP = "10000000-0000-4000-8000-000000000502"


def test_late_deluxe_bonus_track_does_not_inherit_original_album_date() -> None:
    deluxe_reissue = replace(
        _release(
            release_id="00000000-0000-4000-8000-000000000511",
            title="Grave Dancers Union",
            date="2022-09-30",
            group_date="1992-10-06",
            primary_type="Album",
            artist_credit="Soul Asylum",
        ),
        release_group_id=_ORIGINAL_ALBUM_GROUP,
    )

    assert not is_chronologically_plausible_original_album(
        deluxe_reissue,
        releases=(deluxe_reissue,),
        recording_artist="Soul Asylum",
    )


def test_album_track_on_original_edition_survives_later_remaster() -> None:
    original = replace(
        _release(
            release_id="00000000-0000-4000-8000-000000000521",
            title="Tinderbox",
            date="1986-04-21",
            group_date="1986-04-21",
            primary_type="Album",
            artist_credit="Siouxsie and the Banshees",
        ),
        release_group_id=_ORIGINAL_ALBUM_GROUP,
    )
    remaster = replace(original, release_id="00000000-0000-4000-8000-000000000522", date="2009")

    for release in (original, remaster):
        assert is_chronologically_plausible_original_album(
            release,
            releases=(remaster, original),
            recording_artist="Siouxsie and the Banshees",
        )


def test_undated_or_same_era_edition_keeps_benefit_of_the_doubt() -> None:
    undated = replace(
        _release(
            release_id="00000000-0000-4000-8000-000000000531",
            title="Gideon",
            date="1980",
            group_date="1980",
            primary_type="Album",
            artist_credit="Kenny Rogers",
        ),
        release_group_id=_ORIGINAL_ALBUM_GROUP,
        date=None,
    )
    regional = replace(undated, release_id="00000000-0000-4000-8000-000000000532", date="1981")
    two_years_later = replace(
        regional, release_id="00000000-0000-4000-8000-000000000533", date="1982"
    )

    assert is_chronologically_plausible_original_album(undated, releases=(undated,))
    assert is_chronologically_plausible_original_album(regional, releases=(regional,))
    # Stone Roses "Fools Gold" / Pseudo Echo "Funky Town": added to a later edition only.
    assert not is_chronologically_plausible_original_album(
        two_years_later, releases=(two_years_later,)
    )


def test_expanded_edition_edit_falls_back_to_original_single_context() -> None:
    expanded = replace(
        _release(
            release_id="00000000-0000-4000-8000-000000000541",
            title="Cheryl Lynn",
            date="2012",
            group_date="1978",
            primary_type="Album",
            artist_credit="Cheryl Lynn",
        ),
        release_group_id=_ORIGINAL_ALBUM_GROUP,
    )
    single = replace(
        _release(
            release_id="00000000-0000-4000-8000-000000000542",
            title="Got to Be Real",
            date="1978",
            group_date="1978",
            primary_type="Single",
            artist_credit="Cheryl Lynn",
        ),
        release_group_id=_SINGLE_GROUP,
    )

    assert not is_chronologically_plausible_original_album(
        expanded, releases=(expanded, single), recording_artist="Cheryl Lynn"
    )
    assert is_original_single_context(single, recording_artist="Cheryl Lynn")


_TRIBUTE_GROUP = "10000000-0000-4000-8000-000000000503"


def _compilation(date: str, *, secondary: tuple[str, ...] = ("Compilation",)) -> MusicBrainzRelease:
    return replace(
        _release(
            release_id="00000000-0000-4000-8000-000000000551",
            title="Two Rooms: Celebrating the Songs of Elton John & Bernie Taupin",
            date=date,
            group_date=date,
            primary_type="Album",
            secondary_types=secondary,
            artist_credit="Various Artists",
        ),
        release_group_id=_TRIBUTE_GROUP,
    )


def test_recording_debuting_on_an_earlier_tribute_is_flagged() -> None:
    album = replace(
        _release(
            release_id="00000000-0000-4000-8000-000000000552",
            title="Shadows and Light",
            date="1992",
            group_date="1992-01-01",
            primary_type="Album",
            artist_credit="Wilson Phillips",
        ),
        release_group_id=_ORIGINAL_ALBUM_GROUP,
    )
    tribute = _compilation("1991")
    found = earlier_compilation_debut(
        "1992-01-01",
        (album, tribute),
        recording_artist="Wilson Phillips",
        candidate_release_group_id=_ORIGINAL_ALBUM_GROUP,
    )
    assert found == tribute


def test_same_year_hit_compilation_and_later_compilations_are_not_a_debut() -> None:
    for date in ("1983", "1990"):
        assert (
            earlier_compilation_debut(
                "1983-04-11", (_compilation(date),), recording_artist="Bonnie Tyler"
            )
            is None
        )


def test_song_level_proof_lifts_late_edition_guard_under_parent_album_policy() -> None:
    expanded = replace(
        _release(
            release_id="00000000-0000-4000-8000-000000000553",
            title="Gap Band IV",
            date="2014",
            group_date="1982",
            primary_type="Album",
            artist_credit="The Gap Band",
        ),
        release_group_id=_ORIGINAL_ALBUM_GROUP,
    )
    assert not is_chronologically_plausible_original_album(expanded, releases=(expanded,))
    assert is_chronologically_plausible_original_album(
        expanded, releases=(expanded,), song_on_original_album_proven=True
    )


def test_exact_recording_chronology_detects_current_soundtrack_debut_before_artist_album() -> None:
    soundtrack = _release(
        release_id="00000000-0000-4000-8000-000000000303",
        title="Spawn: The Album",
        date="1997-07-29",
        group_date="1997-07-29",
        primary_type="Album",
        secondary_types=("Soundtrack", "Compilation"),
        artist_credit="Various Artists",
    )
    later_artist_album = _release(
        release_id="00000000-0000-4000-8000-000000000304",
        title="Vegas",
        date="1997-08-26",
        group_date="1997-08-26",
        primary_type="Album",
        artist_credit="The Crystal Method",
    )

    assert (
        earlier_current_soundtrack_context(
            later_artist_album,
            releases=(later_artist_album, soundtrack),
            current_album="Spawn - The Album",
        )
        == soundtrack
    )
    assert (
        earlier_current_soundtrack_context(
            later_artist_album,
            releases=(later_artist_album, soundtrack),
            current_album=None,
        )
        == soundtrack
    )


def test_soundtrack_guard_requires_clear_date_order_and_current_title_match() -> None:
    soundtrack = _release(
        release_id="00000000-0000-4000-8000-000000000305",
        title="Unrelated Film",
        date="1997",
        group_date="1997",
        primary_type="Album",
        secondary_types=("Soundtrack",),
        artist_credit="Various Artists",
    )
    artist_album = _release(
        release_id="00000000-0000-4000-8000-000000000306",
        title="Artist Album",
        date="1997-08-26",
        group_date="1997-08-26",
        primary_type="Album",
        artist_credit="Example Artist",
    )

    assert (
        earlier_current_soundtrack_context(
            artist_album,
            releases=(soundtrack, artist_album),
            current_album="Different Soundtrack",
        )
        is None
    )

    assert (
        earlier_current_soundtrack_context(
            artist_album,
            releases=(soundtrack, artist_album),
            current_album=None,
        )
        is None
    )


def test_bare_icon_catalogue_title_is_treated_as_a_compilation() -> None:
    release = _release(
        release_id="00000000-0000-4000-8000-000000000015",
        title="Icon",
        date="2010",
        group_date="2010",
        primary_type="Album",
    )

    assert is_compilation_context(release)
    assert looks_like_compilation_title(" Icon ")


def test_legitimate_bare_gold_album_is_not_treated_as_a_compilation() -> None:
    assert not looks_like_compilation_title("Gold")


def test_compound_anniversary_deluxe_edition_is_treated_as_a_collection() -> None:
    assert looks_like_compilation_title("Duets (20th Anniversary Deluxe Edition)")


@pytest.mark.parametrize(
    ("track", "original_album", "collection"),
    (
        ("The Warrior", "Warrior", "Greatest Hits"),
        (
            "Hey Lord, Don't Ask Me Questions",
            "Howlin' Wind",
            "Don't Ask Me Questions: The Best Of",
        ),
    ),
)
def test_reported_tracks_rank_their_original_artist_album_ahead_of_collection(
    track: str,
    original_album: str,
    collection: str,
) -> None:
    original = _release(
        release_id="20000000-0000-4000-8000-000000000001",
        title=original_album,
        date="1976" if "Questions" in track else "1984",
        group_date="1976" if "Questions" in track else "1984",
        primary_type="Album",
    )
    later_collection = _release(
        release_id="20000000-0000-4000-8000-000000000002",
        title=collection,
        date="1998",
        group_date="1998",
        primary_type="Album",
        secondary_types=("Compilation",),
    )

    ranked = rank_release_contexts(
        (later_collection, original),
        policy="earliest_album",
        current_album=collection,
    )

    assert ranked[0].release.title == original_album
    assert is_compilation_context(ranked[-1].release)


def test_original_artist_album_receives_bounded_cross_recording_rank_bonus() -> None:
    album = _release(
        release_id="00000000-0000-4000-8000-000000000010",
        title="Artist Album",
        date="1980",
        group_date="1980",
        primary_type="Album",
    )
    compilation = _release(
        release_id="00000000-0000-4000-8000-000000000011",
        title="Later Hits",
        date="1999",
        group_date="1999",
        primary_type="Album",
        secondary_types=("Compilation",),
    )

    assert original_album_rank_bonus(album) == 0.14
    assert original_album_rank_bonus(compilation) == 0.0
    assert has_original_album_context((compilation, album))
    assert not has_original_album_context((compilation,))


def test_unrelated_release_artist_cannot_own_the_recording_original_album() -> None:
    songwriter_album = _release(
        release_id="00000000-0000-4000-8000-000000000301",
        title="Greetings From Asbury Park, N.J.",
        date="1973",
        group_date="1973",
        primary_type="Album",
        artist_credit="Bruce Springsteen",
    )

    assert not release_belongs_to_recording_artist(songwriter_album, "Manfred Mann's Earth Band")
    assert is_compilation_context(
        songwriter_album,
        recording_artist="Manfred Mann's Earth Band",
    )
    assert (
        original_album_rank_bonus(
            songwriter_album,
            recording_artist="Manfred Mann's Earth Band",
        )
        == 0.0
    )


def test_primary_release_artist_can_own_featured_recording_credit() -> None:
    album = _release(
        release_id="00000000-0000-4000-8000-000000000302",
        title="The War Inside",
        date="2021",
        group_date="2021",
        primary_type="Album",
        artist_credit="Tom Morello",
    )

    assert release_belongs_to_recording_artist(album, "Tom Morello feat. Chris Stapleton")


def test_legacy_deep_research_album_requires_recheck_but_verified_album_does_not() -> None:
    assert proposal_requires_original_album_recheck(
        "First Album (Deluxe Edition)",
        "Deep Research completed original-album verification v16.",
        provider="musicbrainz-deep-research",
    )
    assert proposal_requires_original_album_recheck(
        "Feelings 18",
        "Deep Research used older release chronology.",
        provider="musicbrainz-deep-research",
    )
    assert proposal_requires_original_album_recheck(
        "Living Years",
        "Deep Research completed original-album verification v6.",
        provider="musicbrainz-deep-research",
    )
    assert proposal_requires_original_album_recheck(
        "Living Years",
        "Deep Research completed original-album verification v8.",
        provider="musicbrainz-deep-research",
    )
    assert proposal_requires_original_album_recheck(
        "Living Years",
        "Deep Research completed original-album verification v12.",
        provider="musicbrainz-deep-research",
    )
    assert proposal_requires_original_album_recheck(
        "Living Years",
        "Deep Research completed original-album verification v13.",
        provider="musicbrainz-deep-research",
    )
    assert proposal_requires_original_album_recheck(
        "Living Years",
        "Deep Research completed original-album verification v14.",
        provider="musicbrainz-deep-research",
    )
    assert not proposal_requires_original_album_recheck(
        "Living Years",
        "Deep Research completed original-album verification v18.",
        provider="musicbrainz-deep-research",
    )
    assert proposal_requires_original_album_recheck(
        "Living Years",
        "Deep Research completed original-album verification v15.",
        provider="musicbrainz-deep-research",
    )


@pytest.mark.parametrize(
    "title",
    (
        "Super Hits",
        "Original Hits",
        "The Number Ones",
        "Hit Singles",
        "100 Years of Bill Haley",
        "Here You Are: The Music of My Life",
        "Hank Williams 100",
        "Reflection - EP",
        "Original Brunswick Hit Recordings",
        "The Great Rock & Roll Time Machine Volume 3",
        "Everything in Place (Bonus Track)",
    ),
)
def test_generic_hit_catalogue_titles_are_not_original_albums(title: str) -> None:
    assert looks_like_compilation_title(title)


def _release(
    *,
    release_id: str,
    title: str,
    date: str,
    group_date: str,
    primary_type: str | None,
    secondary_types: tuple[str, ...] = (),
    artist_credit: str | None = None,
) -> MusicBrainzRelease:
    return MusicBrainzRelease(
        release_id=release_id,
        title=title,
        date=date,
        country="US",
        status="Official",
        release_group_id="10000000-0000-4000-8000-000000000001",
        release_group_title=title,
        release_group_first_release_date=group_date,
        secondary_types=secondary_types,
        primary_type=primary_type,
        artist_credit=artist_credit,
    )
