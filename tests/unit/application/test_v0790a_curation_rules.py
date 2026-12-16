"""0.7.90 (part A): rules (aa)-(an), each the default of a setting.

"Every ruling must be a selectable setting with a clear informational." Each ruling's answer is
the default of an ``album_choice_*`` setting (docs/album-choice-rules.md, "The rulings of
0.7.90"); the fixtures are synthetic MusicBrainz data shaped like real library examples: The Best of
the Sir Douglas Quintet (aa), "The Race Is On" (ab), a reordered duet credit (ac), a UK title of an
album (ad), a retitled reissue (ae), "We Are the World" (ag), Buster / La Bamba (ah), "Shake Ya
Tailfeather" (ai), "Good Morning Beautiful" (aj), a catalog date against MusicBrainz's (ak), "Sweet
Freedom" (al) and Chess (am). No provider is contacted.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from tests.temporary_inventory import temporary_inventory
from tests.unit.application.test_v0784_curation_rules import (
    _NOW,
    _Catalog,
    _NoCatalogs,
    _recording,
    _release,
    _research,
)

from beatneat.application.deep_research_service import (
    DEEP_RESEARCH_RESOLVER_VERSION,
    DeepResearchService,
    _catalog_evidence_tier,
    _single_soundtrack_order,
    curation_rules_0790_may_change,
    name_tag_length_verdict,
    settled_deep_research_resolver_versions,
)
from beatneat.application.provider_runtime import album_choice_policy
from beatneat.application.release_policy import (
    ALBUM_CHOICE_RESEARCH_FIELDS,
    BEST_KNOWN_TITLE_MARKER,
    BONUS_EDITION_TRACK_MARKER,
    CATALOG_DATE_CONFLICT_MARKER,
    CATALOG_DATE_CONSENSUS_MARKER,
    CHARITY_ENSEMBLE_MARKER,
    CONCEPT_ALBUM_MARKER,
    DATE_SOURCE_ORDER_MARKER,
    DEBUT_BEST_OF_ALBUM_MARKER,
    DEFAULT_ALBUM_CHOICE_POLICY,
    DUET_CREDITED_ARTIST_ALBUM_MARKER,
    DUET_SECOND_ARTIST_ALBUM_MARKER,
    NAME_TAG_ARTIST_REVIEW_MARKER,
    NAME_TAG_LENGTH_EVIDENCE_MARKER,
    REGIONAL_TITLE_KEPT_MARKER,
    RELEASE_CREDIT_ORDER_MARKER,
    SINGLE_SOUNDTRACK_ORDER_UNPROVEN_MARKER,
    SOUNDTRACK_DEBUT_MARKER,
    TAG_CREDIT_ORDER_MARKER,
    UNORDERED_SOUNDTRACK_FIRST_MARKER,
    VA_ORIGINAL_ALBUM_EDITION_MARKER,
    VA_ORIGINAL_MARKER,
    VA_SOUNDTRACK_LEAD_ACT_MARKER,
    VARIOUS_ARTISTS,
    AlbumChoicePolicy,
    is_concept_album,
    is_debut_best_of_candidate,
)
from beatneat.config import UserSettings
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.curation_rules import (
    DEFAULT_DATE_SOURCE_ORDER,
    date_source_order,
    is_charity_ensemble,
    reordered_credit,
)
from beatneat.providers.musicbrainz import (
    MusicBrainzEdition,
    MusicBrainzEditionTrack,
    MusicBrainzRecording,
)
from beatneat.providers.musicbrainz_track_credits import (
    ReleaseTrackCredits,
    TrackCredit,
    lead_act,
)
from beatneat.providers.wikidata import WikidataOriginalAlbumMatch

# setting: (default, alternatives) of the research rulings.
RULINGS: dict[str, tuple[str, tuple[str, ...]]] = {
    "album_choice_debut_best_of_album": ("artist_album", ("compilation",)),
    "album_choice_name_tag_artist_conflict": ("evidence", ("review", "tags")),
    "album_choice_duet_credit_order": ("release_credit", ("tag_order",)),
    "album_choice_regional_title": ("keep_written", ("rewrite_original",)),
    "album_choice_retitled_reissue": ("best_known_title", ("original_title", "group_title")),
    "album_choice_charity_ensemble": ("various_artists", ("ensemble",)),
    "album_choice_va_soundtrack_lead_act": ("lead_act_album", ("various_artists",)),
    "album_choice_duet_credited_artist_album": ("any_credited_artist", ("second_artist_only",)),
    "album_choice_va_original_album_edition": ("album_edition", ("original_editions_only",)),
    "album_choice_unordered_single_soundtrack": ("soundtrack", ("review",)),
    "album_choice_concept_album": ("various_artists", ("release_credit", "not_counted")),
}


# ---- the settings and the stamp ------------------------------------------------------------------


def test_the_defaults_are_the_rulings_and_keep_the_stamp() -> None:
    settings = UserSettings()
    for field, (default, _alternatives) in RULINGS.items():
        assert getattr(settings, field) == default, field
    assert settings.album_choice_date_source_order == "musicbrainz, catalog_consensus"
    assert settings.album_choice_charity_ensemble_names == ""
    assert album_choice_policy(settings) == DEFAULT_ALBUM_CHOICE_POLICY
    assert DEFAULT_ALBUM_CHOICE_POLICY.research_stamp() == ""


@pytest.mark.parametrize(
    ("field", "value"),
    [
        *((field, value) for field, (_d, values) in RULINGS.items() for value in values),
        ("album_choice_date_source_order", "catalog_consensus"),
        ("album_choice_charity_ensemble_names", "Northern Lights"),
    ],
)
def test_every_alternative_reaches_research_and_changes_the_stamp(field: str, value: str) -> None:
    policy = album_choice_policy(UserSettings(**{field: value}))  # type: ignore[arg-type]
    attribute = field.removeprefix("album_choice_")
    assert getattr(policy, attribute) == value
    assert attribute in ALBUM_CHOICE_RESEARCH_FIELDS
    assert policy.research_stamp().startswith("ac")


# ---- ruling al: a single and a soundtrack that the day cannot order ------------------------------


def _sweet_freedom(single: str = "1986-06", soundtrack: str = "1986-06-27") -> _Catalog:
    return _Catalog(
        _recording(
            1,
            "Sweet Freedom",
            "Michael McDonald",
            _release(
                "Sweet Freedom", single, primary="Single", credit="Michael McDonald",
                group="group-sweet-freedom-single",
            ),
            _release(
                "Running Scared", soundtrack, "Soundtrack", credit=VARIOUS_ARTISTS,
                group="group-running-scared",
            ),
        )
    )  # fmt: skip


def _research_sweet_freedom(catalog: _Catalog, policy: AlbumChoicePolicy | None = None) -> Any:
    return _research(
        catalog,
        title="Sweet Freedom",
        artist="Michael McDonald",
        album="Sweet Freedom: The Best of Michael McDonald",
        album_artist="Michael McDonald",
        policy=policy or DEFAULT_ALBUM_CHOICE_POLICY,
    )


def test_ruling_al_a_tie_of_the_month_goes_to_the_soundtrack() -> None:
    candidates = _research_sweet_freedom(_sweet_freedom())

    first = candidates[0]
    assert (first.album, first.album_artist) == ("Running Scared", VARIOUS_ARTISTS)
    assert VA_ORIGINAL_MARKER in first.query_summary
    assert UNORDERED_SOUNDTRACK_FIRST_MARKER in first.query_summary
    for candidate in candidates:
        assert SINGLE_SOUNDTRACK_ORDER_UNPROVEN_MARKER not in candidate.query_summary


def test_ruling_al_under_review_both_wait_for_review() -> None:
    candidates = _research_sweet_freedom(
        _sweet_freedom(), AlbumChoicePolicy(unordered_single_soundtrack="review")
    )

    assert len(candidates) == 2
    for candidate in candidates:
        assert SINGLE_SOUNDTRACK_ORDER_UNPROVEN_MARKER in candidate.query_summary
        assert UNORDERED_SOUNDTRACK_FIRST_MARKER not in candidate.query_summary


def test_ruling_al_orders_ties_of_the_month_and_of_the_year() -> None:
    def order(single: str, soundtrack: str) -> str | None:
        catalog = _sweet_freedom(single=single, soundtrack=soundtrack)
        (recording,) = catalog.recordings.values()
        inventory: Any = type("I", (), {"title": "Sweet Freedom", "artist": "Michael McDonald"})
        return _single_soundtrack_order(inventory, (recording.releases[0],), recording, [], 1986)

    assert order("1986-06", "1986-06-27") == "unordered"
    assert order("1986-06", "1986-06") == "unordered"
    assert order("1986", "1986-06-27") == "unordered_year"
    assert order("1986-06-27", "1986-06-27") == "same_day"


# ---- ruling am: concept albums stay Various Artists like cast albums -----------------------------

_CHESS_CREDIT = "Benny Andersson, Tim Rice & Björn Ulvaeus"
_CHESS_NAMES = ("Benny Andersson", "Tim Rice", "Björn Ulvaeus")


def _chess(*extra: Any, title: str = "Pity the Child") -> _Catalog:
    return _Catalog(
        _recording(
            1,
            title,
            "Murray Head",
            _release(
                "Chess", "1984-10-29", credit=_CHESS_CREDIT, names=_CHESS_NAMES,
                group="group-chess",
            ),
            *extra,
        )
    )  # fmt: skip


def _research_chess(
    catalog: _Catalog, policy: AlbumChoicePolicy | None = None, title: str = "Pity the Child"
) -> Any:
    return _research(
        catalog, title=title, artist="Murray Head", album="Musicals Gold", album_artist=None,
        policy=policy or DEFAULT_ALBUM_CHOICE_POLICY,
    )  # fmt: skip


def test_ruling_am_a_concept_album_is_the_songs_original_under_various_artists() -> None:
    first = _research_chess(_chess())[0]

    assert (first.album, first.album_artist) == ("Chess", VARIOUS_ARTISTS)
    assert VA_ORIGINAL_MARKER in first.query_summary
    assert CONCEPT_ALBUM_MARKER in first.query_summary
    assert first.original_release_date == "1984-10-29"


def test_ruling_am_release_credit_and_not_counted() -> None:
    credited = _research_chess(_chess(), AlbumChoicePolicy(concept_album="release_credit"))[0]
    assert (credited.album, credited.album_artist) == ("Chess", _CHESS_CREDIT)
    before = _research_chess(_chess(), AlbumChoicePolicy(concept_album="not_counted"))
    assert all(candidate.album != "Chess" for candidate in before)


def test_ruling_am_the_single_after_the_concept_album_yields_to_it() -> None:
    later_single = _release(
        "One Night in Bangkok", "1984-11-12", primary="Single", credit="Murray Head",
        group="group-bangkok-single",
    )  # fmt: skip
    first = _research_chess(
        _chess(later_single, title="One Night in Bangkok"), title="One Night in Bangkok"
    )[0]
    assert (first.album, first.album_artist) == ("Chess", VARIOUS_ARTISTS)
    earlier_single = _release(
        "One Night in Bangkok", "1984-09-01", primary="Single", credit="Murray Head",
        group="group-bangkok-single",
    )  # fmt: skip
    single = _research_chess(
        _chess(earlier_single, title="One Night in Bangkok"), title="One Night in Bangkok"
    )[0]
    assert single.album.startswith("One Night in Bangkok")


def test_ruling_am_the_concept_album_test() -> None:
    chess = _release("Chess", "1984", credit=_CHESS_CREDIT, names=_CHESS_NAMES)
    superstar = _release("Jesus Christ Superstar", "1970", credit="Andrew Lloyd Webber & Tim Rice")
    duo = _release("Bookends", "1968", credit="Simon & Garfunkel")
    own = _release("Murray Head Album", "1972", credit="Murray Head")
    assert is_concept_album(chess, "Murray Head")
    assert is_concept_album(superstar, "Murray Head")  # an old cache's joined credit
    assert not is_concept_album(duo, "Paul Simon")  # one act's name with a joiner
    assert not is_concept_album(own, "Murray Head")
    compilation = _release("Chess Hits", "1990", "Compilation", credit=_CHESS_CREDIT)
    assert not is_concept_album(compilation, "Murray Head")


# ---- ruling aj: the act's album edition after the soundtrack debut (VA-originals rule) -----------


def _good_morning_beautiful(*, single: bool = True) -> _Catalog:
    releases = [
        _release(
            "Angel Eyes", "2001-05-15", "Soundtrack", credit=VARIOUS_ARTISTS,
            group="group-angel-eyes",
        ),
        # The 2002 reissue of the 2000 album "Blue Moon" added the song.
        _release(
            "Blue Moon", "2002-02-05", credit="Steve Holy", group="group-blue-moon",
            group_date="2000-10-31",
        ),
    ]  # fmt: skip
    if single:
        releases.append(
            _release(
                "Good Morning Beautiful", "2001-11-06", primary="Single", credit="Steve Holy",
                group="group-gmb-single",
            )
        )  # fmt: skip
    return _Catalog(_recording(1, "Good Morning Beautiful", "Steve Holy", *releases))


def _research_gmb(catalog: _Catalog, policy: AlbumChoicePolicy | None = None) -> Any:
    return _research(
        catalog, title="Good Morning Beautiful", artist="Steve Holy",
        album="Country Hits 2002", album_artist="Various Artists",
        policy=policy or DEFAULT_ALBUM_CHOICE_POLICY,
    )  # fmt: skip


@pytest.mark.parametrize("single", [True, False])
def test_ruling_aj_the_album_edition_after_the_soundtrack_debut_is_the_album(single: bool) -> None:
    # 0.7.96 (ruling db): without the single that promoted the reissued album (six months after
    # the soundtrack) the soundtrack stays; reissue_album keeps ruling aj's answer then too.
    policy = (
        DEFAULT_ALBUM_CHOICE_POLICY
        if single
        else AlbumChoicePolicy(reissue_soundtrack_song="reissue_album")
    )
    first = _research_gmb(_good_morning_beautiful(single=single), policy)[0]

    assert first.album == "Blue Moon"
    # The edition's own year (its day, uncorroborated by a catalog, is reduced to the year).
    assert first.original_release_date == "2002"
    assert first.album_artist is None
    assert VA_ORIGINAL_ALBUM_EDITION_MARKER in first.query_summary
    assert SOUNDTRACK_DEBUT_MARKER in first.query_summary
    assert BONUS_EDITION_TRACK_MARKER not in first.query_summary


def test_ruling_aj_original_editions_only_keeps_the_soundtrack() -> None:
    candidates = _research_gmb(
        _good_morning_beautiful(single=False),
        AlbumChoicePolicy(va_original_album_edition="original_editions_only"),
    )
    assert all(candidate.album != "Blue Moon" for candidate in candidates)
    assert candidates and candidates[0].album == "Angel Eyes"
    assert candidates[0].album_artist == VARIOUS_ARTISTS


# ---- ruling aa: the debut LP titled "The Best of ..." ------------------------------------------


def _sdq_editions(first_release: str = "1965") -> dict[str, tuple[MusicBrainzEdition, ...]]:
    tracks = tuple(
        MusicBrainzEditionTrack(1, 4, position, title, f"rec-{position}", first_release)
        for position, title in enumerate(
            ("She's About a Mover", "The Tracker", "In Time", "Bacon Fat"), start=1
        )
    )
    return {"group-best-of-sdq": (MusicBrainzEdition("edition-1", "1965", "US", 1, tracks),)}


def _sir_douglas(first_release: str = "1965") -> _Catalog:
    return _Catalog(
        _recording(
            1,
            "In Time",
            "Sir Douglas Quintet",
            _release(
                "The Best of the Sir Douglas Quintet", "1965", "Compilation",
                credit="Sir Douglas Quintet", group="group-best-of-sdq",
            ),
            _release(
                "The Mono Singles '64-'72", "2005", "Compilation", credit="Sir Douglas Quintet",
                group="group-mono-singles",
            ),
        ),
        editions=_sdq_editions(first_release),
    )  # fmt: skip


def _research_sdq(catalog: _Catalog, policy: AlbumChoicePolicy | None = None) -> Any:
    return _research(
        catalog, title="In Time", artist="Sir Douglas Quintet", album="Texas Tornado",
        album_artist="Sir Douglas Quintet", policy=policy or DEFAULT_ALBUM_CHOICE_POLICY,
    )  # fmt: skip


def test_ruling_aa_the_debut_best_of_lp_is_the_acts_album() -> None:
    first = _research_sdq(_sir_douglas())[0]

    assert first.album == "The Best of the Sir Douglas Quintet"
    assert first.original_release_date == "1965"
    assert DEBUT_BEST_OF_ALBUM_MARKER in first.query_summary


def test_ruling_aa_compilation_keeps_the_0789_rule() -> None:
    candidates = _research_sdq(_sir_douglas(), AlbumChoicePolicy(debut_best_of_album="compilation"))
    assert all(
        DEBUT_BEST_OF_ALBUM_MARKER not in candidate.query_summary for candidate in candidates
    )


def test_ruling_aa_a_best_of_that_collects_older_recordings_is_no_debut() -> None:
    candidates = _research_sdq(_sir_douglas(first_release="1959"))
    assert all(
        DEBUT_BEST_OF_ALBUM_MARKER not in candidate.query_summary for candidate in candidates
    )


def test_ruling_aa_the_candidate_test() -> None:
    best_of = _release(
        "The Best of the Sir Douglas Quintet", "1965", "Compilation", credit="Sir Douglas Quintet"
    )
    assert is_debut_best_of_candidate(best_of, "Sir Douglas Quintet")
    assert not is_debut_best_of_candidate(best_of, "Doug Sahm")  # another act's
    live = _release("The Best of Live", "1970", "Compilation", "Live", credit="Sir Douglas Quintet")
    assert not is_debut_best_of_candidate(live, "Sir Douglas Quintet")
    plain = _release("Mendocino", "1969", credit="Sir Douglas Quintet")
    assert not is_debut_best_of_candidate(plain, "Sir Douglas Quintet")


# ---- ruling ag: charity ensembles keep album artist Various Artists -----------------------------


def _we_are_the_world(artist: str = "USA for Africa") -> _Catalog:
    return _Catalog(
        _recording(
            1,
            "We Are the World",
            artist,
            _release(
                "We Are the World", "1985-03-07", primary="Single", credit=artist,
                group="group-watw-single",
            ),
        )
    )  # fmt: skip


def _research_watw(catalog: _Catalog, artist: str, policy: AlbumChoicePolicy) -> Any:
    return _research(
        catalog, title="We Are the World", artist=artist, album="Hits of 1985",
        album_artist=None, policy=policy,
    )  # fmt: skip


def test_ruling_ag_a_charity_ensemble_keeps_album_artist_various_artists() -> None:
    first = _research_watw(_we_are_the_world(), "USA for Africa", DEFAULT_ALBUM_CHOICE_POLICY)[0]

    assert first.artist == "USA for Africa"
    assert first.album_artist == VARIOUS_ARTISTS
    assert CHARITY_ENSEMBLE_MARKER in first.query_summary


def test_ruling_ag_the_ensemble_choice_and_the_extra_names() -> None:
    ensemble = _research_watw(
        _we_are_the_world(), "USA for Africa", AlbumChoicePolicy(charity_ensemble="ensemble")
    )[0]
    assert ensemble.album_artist is None
    assert CHARITY_ENSEMBLE_MARKER not in ensemble.query_summary
    canadian = _research_watw(
        _we_are_the_world("Northern Lights"), "Northern Lights", DEFAULT_ALBUM_CHOICE_POLICY
    )[0]
    assert canadian.album_artist is None  # not built in: also an ordinary band's name
    named = _research_watw(
        _we_are_the_world("Northern Lights"),
        "Northern Lights",
        AlbumChoicePolicy(charity_ensemble_names="Northern Lights"),
    )[0]
    assert named.album_artist == VARIOUS_ARTISTS
    assert is_charity_ensemble("Band Aid 20")
    assert is_charity_ensemble("U.S.A. for Africa")
    assert not is_charity_ensemble("Band of Horses")


# ---- ruling ai: the next credited artist's album, in credit order --------------------------------

_TAILFEATHER = ("Nelly", "P. Diddy", "Murphy Lee")


def _tailfeather(*extra: Any) -> _Catalog:
    return _Catalog(
        _recording(
            1,
            "Shake Ya Tailfeather",
            "Nelly, P. Diddy & Murphy Lee",
            _release(
                "Shake Ya Tailfeather", "2003-07-01", primary="Single",
                credit="Nelly, P. Diddy & Murphy Lee", group="group-tailfeather-single",
                names=_TAILFEATHER,
            ),
            _release("Murphy's Law", "2003-09-30", credit="Murphy Lee", group="group-murphys-law"),
            *extra,
            names=_TAILFEATHER,
        )
    )  # fmt: skip


def _research_tailfeather(catalog: _Catalog, policy: AlbumChoicePolicy | None = None) -> Any:
    return _research(
        catalog, title="Shake Ya Tailfeather", artist="Nelly, P. Diddy & Murphy Lee",
        album="Hip Hop Hits 2003", album_artist=None,
        policy=policy or DEFAULT_ALBUM_CHOICE_POLICY,
    )  # fmt: skip


def test_ruling_ai_the_third_credited_artists_album_takes_the_song() -> None:
    first = _research_tailfeather(_tailfeather())[0]

    assert (first.album, first.album_artist) == ("Murphy's Law", "Murphy Lee")
    assert DUET_CREDITED_ARTIST_ALBUM_MARKER in first.query_summary


def test_ruling_ai_the_credit_order_decides_between_credited_artists() -> None:
    diddy = _release("Press Play", "2006-10-17", credit="P. Diddy", group="group-press-play")
    first = _research_tailfeather(_tailfeather(diddy))[0]

    assert (first.album, first.album_artist) == ("Press Play", "P. Diddy")
    assert DUET_SECOND_ARTIST_ALBUM_MARKER in first.query_summary


def test_ruling_ai_second_artist_only_is_ruling_u() -> None:
    candidates = _research_tailfeather(
        _tailfeather(), AlbumChoicePolicy(duet_credited_artist_album="second_artist_only")
    )
    # 0.7.94 (A7): a proposal of Murphy Lee's own album carries the release's credit as its album
    # artist; what second_artist_only turns off is ruling ai's crediting and its marker.
    assert all(
        candidate.album_artist != "Murphy Lee" or candidate.album == "Murphy's Law"
        for candidate in candidates
    )
    assert all(
        DUET_CREDITED_ARTIST_ALBUM_MARKER not in candidate.query_summary for candidate in candidates
    )


# ---- ruling ah: a soundtrack credited only to Various Artists is its lead act's album ------------


class _Credits:
    """The release-credits gateway: each release's tracks and their credits."""

    def __init__(self, tracks: dict[str, tuple[TrackCredit, ...]]) -> None:
        self.tracks = tracks
        self.asked: list[str] = []

    def track_credits(self, release_id: str, **_kwargs: object) -> ReleaseTrackCredits:
        self.asked.append(release_id)
        return ReleaseTrackCredits(release_id, self.tracks.get(release_id, ()), _NOW, True)


def _research_with_credits(
    catalog: _Catalog,
    credits: _Credits | None,
    *,
    title: str,
    artist: str,
    album: str,
    policy: AlbumChoicePolicy = DEFAULT_ALBUM_CHOICE_POLICY,
    file_artist: str | None = None,
    seconds: float = 240.0,
) -> list[Any]:
    """Research one synthetic file named "<file_artist> - <title>.mp3" (the tags' artist by
    default), tagged ``artist``, ``seconds`` long; its proposals in research rank order."""

    with temporary_inventory() as (folder, factory):
        path = folder / f"{file_artist or artist} - {title}.mp3"
        with factory() as session:
            repository = InventoryRepository(session)
            record = repository.upsert_discovered_file(
                path=path, size_bytes=4096, modified_time_ns=1, status="ok"
            )
            repository.mark_inspected(
                path=path, status="ok", error_message=None, title=title, artist=artist, album=album,
                album_artist="Various Artists", track_number=1, track_total=12, disc_number=None,
                disc_total=None, year=None, date=None, genre=None, artwork_count=1,
                duration_seconds=seconds, bitrate=192000, sample_rate=44100, channels=2,
            )  # fmt: skip
            IdentificationWorkRepository(session).attach_fingerprint(
                inventory_record_id=record.id,
                fingerprint_payload="fingerprint",
                duration_seconds=seconds,
                generated_at=_NOW,
            )
            session.commit()
        DeepResearchService(
            session_factory=factory,
            musicbrainz=catalog,
            original_album_web=_NoCatalogs(),  # type: ignore[arg-type]
            now=lambda: _NOW,
            album_choice_policy=policy,
            musicbrainz_release_credits=credits,  # type: ignore[arg-type]
        ).identify(path)
        with factory() as session:
            candidates = IdentificationReviewRepository(session).list_current_candidates(
                path, limit=10
            )
        return sorted(candidates, key=lambda item: item.rank or 99)


def _la_bamba() -> tuple[_Catalog, _Credits]:
    soundtrack = _release(
        "La Bamba", "1987-06-30", "Soundtrack", credit=VARIOUS_ARTISTS, group="group-la-bamba"
    )
    catalog = _Catalog(_recording(1, "Ooh! My Head", "Los Lobos", soundtrack))
    tracks = tuple(
        TrackCredit(title, (artist,))
        for title, artist in (
            ("La Bamba", "Los Lobos"),
            ("Come On, Let's Go", "Los Lobos"),
            ("Ooh! My Head", "Los Lobos"),
            ("We Belong Together", "Los Lobos"),
            ("Framed", "Los Lobos"),
            ("Donna", "Los Lobos"),
            ("Lonely Teardrops", "Howard Huntsberry"),
            ("Crying, Waiting, Hoping", "Marshall Crenshaw"),
            ("Summertime Blues", "Brian Setzer"),
        )
    )
    return catalog, _Credits({soundtrack.release_id: tracks})


def test_ruling_ah_a_various_artists_soundtrack_is_its_lead_acts_album() -> None:
    catalog, credits = _la_bamba()
    first = _research_with_credits(
        catalog, credits, title="Ooh! My Head", artist="Los Lobos", album="Rock Classics"
    )[0]

    assert (first.album, first.album_artist) == ("La Bamba", "Los Lobos")
    assert VA_SOUNDTRACK_LEAD_ACT_MARKER in first.query_summary
    assert VA_ORIGINAL_MARKER not in first.query_summary
    assert len(credits.asked) == 1


def test_ruling_ah_various_artists_keeps_the_0789_credit() -> None:
    catalog, credits = _la_bamba()
    first = _research_with_credits(
        catalog, credits, title="Ooh! My Head", artist="Los Lobos", album="Rock Classics",
        policy=AlbumChoicePolicy(va_soundtrack_lead_act="various_artists"),
    )[0]  # fmt: skip
    assert (first.album, first.album_artist) == ("La Bamba", VARIOUS_ARTISTS)
    assert VA_SOUNDTRACK_LEAD_ACT_MARKER not in first.query_summary
    assert credits.asked == []


def test_ruling_ah_another_singer_of_the_soundtrack_keeps_various_artists() -> None:
    catalog, credits = _la_bamba()
    (recording,) = catalog.recordings.values()
    other = _Catalog(_recording(2, "Summertime Blues", "Brian Setzer", *recording.releases))
    first = _research_with_credits(
        other, credits, title="Summertime Blues", artist="Brian Setzer", album="Rock Classics"
    )[0]
    assert (first.album, first.album_artist) == ("La Bamba", VARIOUS_ARTISTS)


def test_ruling_ah_the_lead_act_rule() -> None:
    def tracks(*names: str) -> tuple[TrackCredit, ...]:
        return tuple(TrackCredit(f"t{index}", (name,)) for index, name in enumerate(names))

    assert lead_act(tracks("Phil Collins", "Phil Collins", "Four Tops", "The Hollies")) == (
        "Phil Collins"
    )
    assert lead_act(tracks("A", "B", "C", "D")) is None  # nobody on two tracks
    assert lead_act(tracks("A", "A", "B", "B")) is None  # a tie
    many = tracks("A", "A", *(f"other {index}" for index in range(10)))
    assert lead_act(many) is None  # under a quarter of the tracks
    duet = (TrackCredit("Take a Chance", ("Olivia Newton-John", "John Travolta")),)
    assert lead_act((*duet, *tracks("Olivia Newton-John", "Journey"))) == "Olivia Newton-John"


# ---- ruling ac: a duet's credit order ------------------------------------------------------------


def _duet_single(release_credit: str) -> _Catalog:
    return _Catalog(
        _recording(
            1,
            "Don't Let the Sun Go Down on Me",
            "George Michael & Elton John",
            _release(
                "Don't Let the Sun Go Down on Me", "1991-11-25", primary="Single",
                credit=release_credit, group="group-duet-single",
            ),
            names=("George Michael", "Elton John"),
        )
    )  # fmt: skip


def _research_duet_order(
    catalog: _Catalog, tags: str, policy: AlbumChoicePolicy | None = None
) -> Any:
    return _research(
        catalog, title="Don't Let the Sun Go Down on Me", artist=tags, album="Love Songs",
        album_artist=None, policy=policy or DEFAULT_ALBUM_CHOICE_POLICY,
    )  # fmt: skip


def test_ruling_ac_the_credit_takes_the_releases_order() -> None:
    first = _research_duet_order(
        _duet_single("Elton John & George Michael"), "George Michael & Elton John"
    )[0]

    assert first.artist == "Elton John & George Michael"
    assert RELEASE_CREDIT_ORDER_MARKER in first.query_summary


def test_ruling_ac_tag_order_keeps_the_files_order() -> None:
    first = _research_duet_order(
        _duet_single("George Michael & Elton John"),
        "Elton John & George Michael",
        AlbumChoicePolicy(duet_credit_order="tag_order"),
    )[0]

    assert first.artist == "Elton John & George Michael"
    assert TAG_CREDIT_ORDER_MARKER in first.query_summary
    same = _research_duet_order(
        _duet_single("George Michael & Elton John"), "Elton John & George Michael"
    )[0]
    assert same.artist == "George Michael & Elton John"  # the release's own order
    assert RELEASE_CREDIT_ORDER_MARKER not in same.query_summary


def test_ruling_ac_a_reordered_credit_is_the_same_names() -> None:
    assert reordered_credit("Elton John & George Michael", "George Michael & Elton John")
    assert not reordered_credit("Hall & Oates", "Hall & Oates")
    assert not reordered_credit("Elton John", "George Michael")


# ---- ruling ab: the file name and the tags name different acts, no fingerprint -------------------


def _race_is_on() -> _Catalog:
    return _Catalog(
        _recording(
            1,
            "The Race Is On",
            "George Jones",
            _release(
                "The Race Is On", "1964-09", primary="Single", credit="George Jones",
                group="group-george-race",
            ),
            _release("The Race Is On", "1964-11", credit="George Jones", group="group-george-lp"),
            duration_ms=125_000,
        ),
        _recording(
            2,
            "The Race Is On",
            "Jack Jones",
            _release(
                "The Race Is On", "1965-02", primary="Single", credit="Jack Jones",
                group="group-jack-race",
            ),
            _release("Dear Heart", "1965-03", credit="Jack Jones", group="group-jack-lp"),
            duration_ms=151_000,
        ),
    )  # fmt: skip


def _research_race(seconds: float, policy: AlbumChoicePolicy | None = None) -> list[Any]:
    """The file is named George Jones, tagged Jack Jones, without an AcoustID match."""

    return _research_with_credits(
        _race_is_on(), None, title="The Race Is On", artist="Jack Jones",
        file_artist="George Jones", album="Country Gold", seconds=seconds,
        policy=policy or DEFAULT_ALBUM_CHOICE_POLICY,
    )  # fmt: skip


def test_ruling_ab_the_length_chooses_the_tags_act() -> None:
    candidates = _research_race(151.0)

    assert candidates and candidates[0].artist == "Jack Jones"
    assert NAME_TAG_LENGTH_EVIDENCE_MARKER in candidates[0].query_summary
    assert all(candidate.artist != "George Jones" for candidate in candidates)


def test_ruling_ab_the_length_chooses_the_file_names_act() -> None:
    candidates = _research_race(125.0)

    assert candidates and candidates[0].artist == "George Jones"
    assert NAME_TAG_LENGTH_EVIDENCE_MARKER in candidates[0].query_summary


def test_ruling_ab_an_undecided_length_waits_for_review() -> None:
    candidates = _research_race(138.0)  # 13 s from both

    assert candidates
    for candidate in candidates:
        assert NAME_TAG_ARTIST_REVIEW_MARKER in candidate.query_summary


def test_ruling_ab_review_and_tags() -> None:
    held = _research_race(151.0, AlbumChoicePolicy(name_tag_artist_conflict="review"))
    assert held and all(
        NAME_TAG_ARTIST_REVIEW_MARKER in candidate.query_summary for candidate in held
    )
    assert held[0].artist == "George Jones"  # the file name decides research, as before
    tags = _research_race(151.0, AlbumChoicePolicy(name_tag_artist_conflict="tags"))
    assert tags and tags[0].artist == "Jack Jones"


def test_ruling_ab_the_verdict() -> None:
    assert name_tag_length_verdict(125.0, 0.5, 26.0) == "file_name"
    assert name_tag_length_verdict(151.0, 26.0, 0.0) == "tags"
    assert name_tag_length_verdict(138.0, 13.0, 13.0) == "undecided"
    assert name_tag_length_verdict(200.0, None, 2.0) == "tags"
    assert name_tag_length_verdict(200.0, None, None) == "undecided"


# ---- rulings ae and ad: retitled reissues and regional titles ------------------------------------


def _retitled() -> _Catalog:
    group = {"group": "group-retitled", "group_date": "1975-06", "group_title": "Ten Years Gone"}
    return _Catalog(
        _recording(
            1,
            "Highway Song",
            "The Rovers",
            # The original UK edition; the US editions and reissues retitled it.
            replace(
                _release("Ten Years Gone", "1975-06", credit="The Rovers", **group), country="GB"
            ),
            _release("Highway Songs", "1976-02", credit="The Rovers", **group),
            _release("Highway Songs", "1984", credit="The Rovers", **group),
            _release("Highway Songs (Deluxe Edition)", "1999", credit="The Rovers", **group),
        )
    )


def _research_retitled(policy: AlbumChoicePolicy | None = None, album: str = "Gold") -> Any:
    return _research(
        _retitled(), title="Highway Song", artist="The Rovers", album=album,
        album_artist="The Rovers", policy=policy or DEFAULT_ALBUM_CHOICE_POLICY,
    )  # fmt: skip


def test_ruling_ae_the_title_the_album_is_generally_issued_under() -> None:
    first = _research_retitled()[0]

    assert first.album == "Highway Songs"
    assert BEST_KNOWN_TITLE_MARKER in first.query_summary


def test_ruling_ae_the_original_title_and_the_group_title() -> None:
    original = _research_retitled(AlbumChoicePolicy(retitled_reissue="original_title"))[0]
    assert original.album == "Ten Years Gone"
    group = _research_retitled(AlbumChoicePolicy(retitled_reissue="group_title"))[0]
    assert group.album == "Ten Years Gone"
    assert BEST_KNOWN_TITLE_MARKER not in group.query_summary


def test_ruling_ad_a_file_written_under_another_editions_title_keeps_it() -> None:
    policy = AlbumChoicePolicy(retitled_reissue="original_title")
    kept = _research_retitled(policy, album="Highway Songs")[0]
    assert kept.album == "Highway Songs"
    assert REGIONAL_TITLE_KEPT_MARKER in kept.query_summary
    rewritten = _research_retitled(
        AlbumChoicePolicy(retitled_reissue="original_title", regional_title="rewrite_original"),
        album="Highway Songs",
    )[0]
    assert rewritten.album == "Ten Years Gone"
    assert REGIONAL_TITLE_KEPT_MARKER not in rewritten.query_summary


# ---- ruling ak: the date-source order (MusicBrainz first) ----------------------------------------


def _date_tier(date: str, catalogs: list[tuple[str, str]], order: str | None = None) -> Any:
    recording = MusicBrainzRecording("r1", "Song", "ZZ Top", 180000, (), _NOW, False)
    matches = tuple(
        WikidataOriginalAlbumMatch(
            f"{provider}-song",
            "Song",
            "ZZ Top",
            f"{provider}-album",
            "Tejas",
            None,
            _NOW,
            False,
            release_date=value,
            provider_key=provider,
        )
        for provider, value in catalogs
    )
    return _catalog_evidence_tier(
        recording=recording,
        album="Tejas",
        release_group_id="group-1",
        original_release_date=date,
        local_seconds=None,
        matches=matches,
        musicbrainz_dated=True,
        date_sources=DEFAULT_DATE_SOURCE_ORDER if order is None else date_source_order(order),
    )


def test_ruling_ak_musicbrainz_wins_a_date_disagreement() -> None:
    # Tejas: 1976-11-29 by MusicBrainz and Apple, 1977 by Wikipedia's data and Discogs.
    tier = _date_tier(
        "1976-11-29", [("itunes", "1976-11-29"), ("wikidata", "1977-01"), ("discogs", "1977")]
    )
    assert DATE_SOURCE_ORDER_MARKER in tier.markers
    assert CATALOG_DATE_CONFLICT_MARKER not in tier.markers
    assert tier.original_release_date == "1976-11-29"
    # Uncorroborated by any catalog of its year: MusicBrainz's year.
    alone = _date_tier("2007-07-24", [("wikidata", "2008-05-13")])
    assert DATE_SOURCE_ORDER_MARKER in alone.markers
    assert alone.original_release_date == "2007"


def test_ruling_ak_the_order_is_a_setting() -> None:
    catalogs = [("wikidata", "1977-01"), ("discogs", "1977")]
    wikipedia_first = _date_tier("1976-11-29", catalogs, "wikidata, musicbrainz")
    assert wikipedia_first.original_release_date == "1977-01"
    assert DATE_SOURCE_ORDER_MARKER in wikipedia_first.markers
    consensus = _date_tier("1976-11-29", catalogs, "catalog_consensus")
    assert consensus.original_release_date == "1977"
    assert CATALOG_DATE_CONSENSUS_MARKER in consensus.markers
    held = _date_tier("1976-11-29", [("wikidata", "1977-01")], "catalog_consensus")
    assert CATALOG_DATE_CONFLICT_MARKER in held.markers
    assert _date_tier("1976-11-29", catalogs, "").markers.count(CATALOG_DATE_CONFLICT_MARKER) == 1
    with pytest.raises(ValueError):
        UserSettings(album_choice_date_source_order="musicbrainz, allmusic")
    assert UserSettings(
        album_choice_date_source_order="Wikipedia, iTunes"
    ).album_choice_date_source_order == ("wikidata, apple")


# ---- resolver 35 --------------------------------------------------------------------------------


def _saved35(summary: str = "x", **changes: object) -> Any:
    values: dict[str, object] = {
        "provider": "musicbrainz-deep-research",
        "album": "Album",
        "title": "Song",
        "artist": "Act",
        "rank": 1,
        "release_group_id": "group",
        "album_artist": None,
        "query_summary": summary,
    }
    values.update(changes)
    return SimpleNamespace(**values)


@pytest.mark.parametrize(
    ("run", "changes"),
    [
        ([_saved35(f"x; {SINGLE_SOUNDTRACK_ORDER_UNPROVEN_MARKER}.")], True),  # al
        ([_saved35(f"x; {CATALOG_DATE_CONFLICT_MARKER}.")], True),  # ak
        ([_saved35(f"x; {CATALOG_DATE_CONSENSUS_MARKER}.")], True),  # ak
        ([_saved35(f"x; {VA_ORIGINAL_MARKER}.", album_artist=VARIOUS_ARTISTS)], True),  # ah, aj
        ([_saved35(f"x; {VA_ORIGINAL_MARKER}.", album_artist="Randy Newman")], False),
        ([_saved35(f"x; {DUET_SECOND_ARTIST_ALBUM_MARKER}.")], True),  # ai
        ([_saved35(artist="Nelly, P. Diddy & Murphy Lee")], True),  # ai
        ([_saved35(artist="Peabo Bryson & Regina Belle")], False),
        ([_saved35(artist="USA for Africa")], True),  # ag
        ([_saved35(album="The Best of the Sir Douglas Quintet")], True),  # aa
        ([_saved35()], False),
        ([_saved35(f"x; {VA_ORIGINAL_MARKER}.", provider="acoustid+musicbrainz")], False),
        ([], False),
    ],
)
def test_resolver_35_repeats_only_runs_the_rulings_can_change(
    run: list[Any], changes: bool
) -> None:
    assert DEEP_RESEARCH_RESOLVER_VERSION == "42-identification-fixes"
    assert curation_rules_0790_may_change(run) is changes
    versions = settled_deep_research_resolver_versions(240.0, 239.2, run)
    if changes:
        assert versions == (
            "42-identification-fixes",
            "41-recording-signals-0797",
            "40-owner-rulings-0796",
            "39-owner-rulings-0795",
            "38-owner-rulings-0794",
            "37-owner-rulings-0792",
            "36-owner-rulings-1031",
            "35-owner-rulings-1030",
        )
    else:
        assert versions[:10] == (
            "42-identification-fixes",
            "41-recording-signals-0797",
            "40-owner-rulings-0796",
            "39-owner-rulings-0795",
            "38-owner-rulings-0794",
            "37-owner-rulings-0792",
            "36-owner-rulings-1031",
            "35-owner-rulings-1030",
            "34-counted-duration",
            "33-owner-rulings",
        )


def test_resolver_35_researches_a_file_whose_name_and_tags_name_two_acts() -> None:
    record = SimpleNamespace(
        path=Path("M:/Music/George Jones - The Race Is On.mp3"),
        title="The Race Is On",
        artist="Jack Jones",
        album="Gold",
        album_artist=None,
    )
    assert curation_rules_0790_may_change([], record)
    agreeing = SimpleNamespace(**{**vars(record), "artist": "George Jones"})
    assert not curation_rules_0790_may_change([], agreeing)
