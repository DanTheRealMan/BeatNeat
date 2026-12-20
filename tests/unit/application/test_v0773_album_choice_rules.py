"""0.7.73: the album-choice rules, each a setting (resolver 29).

The rules decide how a track's album is chosen, and each answer is the default of a setting
"like all other decisions". docs/album-choice-rules.md maps
every rule to its code and setting. The fixtures are synthetic MusicBrainz data shaped like the
real cases: Taylor Swift "Crazier" (a lead single days before Hannah Montana: The Movie), Weezer
"Susanne" (a B-side before Mallrats), Aimee Mann "Magnolia", The Bodyguard, South Pacific, Harold
Faltermeyer's 2024 Top Gun score, The Last Emperor, Peabo Bryson & Regina Belle "A Whole New World",
Ronnie Milsap "Smoky Mountain Rain" and Aaliyah "Try Again". No provider is contacted.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from tests.temporary_inventory import temporary_inventory

from beatneat.application.deep_research_service import (
    DEEP_RESEARCH_RESOLVER_VERSION,
    DeepResearchService,
    _single_policy_markers,
    album_choice_rules_may_change,
    curation_rules_may_change,
    deep_research_scoring_policy_version,
    release_rules_may_change,
    settled_deep_research_resolver_versions,
)
from beatneat.application.provider_runtime import album_choice_policy
from beatneat.application.release_policy import (
    ALBUM_CHOICE_POLICY_MARKER,
    ALBUM_CHOICE_RESEARCH_FIELDS,
    ARCHIVAL_SCORE_MARKER,
    ARTIST_SOUNDTRACK_MARKER,
    B_SIDE_SINGLE_MARKER,
    BONUS_EDITION_TRACK_MARKER,
    BONUS_ONLY_ARTIST_ALBUM_MARKER,
    DEFAULT_ALBUM_CHOICE_POLICY,
    DUET_PARTNER_ALBUM_MARKER,
    EARLIER_ALBUM_SAME_SONG_MARKER,
    HITS_COLLECTION_DEBUT_MARKER,
    LEAD_SINGLE_BEFORE_SOUNDTRACK_MARKER,
    MIXED_CREDIT_SOUNDTRACK_MARKER,
    ORIGINAL_SINGLE_MARKER,
    SINGLE_MUCH_LATER_ALBUM_MARKER,
    SINGLE_SOUNDTRACK_ORDER_UNPROVEN_MARKER,
    SOUNDTRACK_BEFORE_SINGLE_MARKER,
    SOUNDTRACK_CREDIT_UNVERIFIED_MARKER,
    SOUNDTRACK_DEBUT_MARKER,
    VA_ORIGINAL_KEPT_MARKER,
    VA_ORIGINAL_MARKER,
    VARIOUS_ARTISTS,
    AlbumChoicePolicy,
    is_chronologically_plausible_original_album,
    proposal_requires_original_album_recheck,
    soundtrack_group_credit,
    soundtrack_release_credit,
)
from beatneat.application.written_twin import research_policy_matches
from beatneat.config import UserSettings
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import CandidateRecord
from beatneat.providers.musicbrainz import (
    MusicBrainzArtistIdentity,
    MusicBrainzEdition,
    MusicBrainzEditionTrack,
    MusicBrainzRecording,
    MusicBrainzRelease,
    MusicBrainzSearchHit,
    _lenient_artist_credit_names,
    _normalized_cache_payload,
    _parse_recording,
)

_NOW = datetime(2026, 10, 18, tzinfo=UTC)
_counter = [0]


def _release(
    title: str,
    date: str,
    *secondary: str,
    primary: str = "Album",
    credit: str,
    group: str | None = None,
    country: str = "US",
    names: tuple[str, ...] | None = None,
    release_id: str | None = None,
) -> MusicBrainzRelease:
    _counter[0] += 1
    return MusicBrainzRelease(
        release_id or f"00000000-0000-4000-8000-{_counter[0]:012d}",
        title,
        date,
        country,
        "Official",
        group or f"group-{title}",
        title,
        date,
        secondary,
        primary,
        credit,
        artist_credit_names=names,
    )


def _recording(
    number: int,
    title: str,
    artist: str,
    *releases: MusicBrainzRelease,
    names: tuple[str, ...] | None = None,
) -> MusicBrainzRecording:
    return MusicBrainzRecording(
        f"11111111-0000-4000-8000-{number:012d}",
        title,
        artist,
        240_000,
        releases,
        _NOW,
        False,
        artist_identities=tuple(
            MusicBrainzArtistIdentity(f"22222222-0000-4000-8{index:03d}-{number:012d}", n, n, n)
            for index, n in enumerate(names or (artist,))
        ),
    )


class _Catalog:
    """MusicBrainz stand-in: search returns every recording; editions by release group."""

    def __init__(
        self,
        *recordings: MusicBrainzRecording,
        editions: dict[str, tuple[MusicBrainzEdition, ...]] | None = None,
    ) -> None:
        self.recordings = {item.recording_id: item for item in recordings}
        self.editions = editions or {}

    def search_recordings(self, **_kwargs: object) -> tuple[MusicBrainzSearchHit, ...]:
        return tuple(
            MusicBrainzSearchHit(
                item.recording_id,
                item.title,
                item.artist_credit,
                item.duration_ms,
                1.0,
                _NOW,
                False,
                artist_identities=item.artist_identities,
                original_album_hint=True,
            )
            for item in self.recordings.values()
        )

    def recording(self, recording_id: str, **_kwargs: object) -> MusicBrainzRecording:
        return self.recordings[recording_id]

    def release_group_editions(self, group: str, **_kwargs: object) -> tuple[Any, ...]:
        return self.editions.get(group, ())

    def artist_singles(self, *_args: object, **_kwargs: object) -> tuple[Any, ...]:
        return ()


class _NoCatalogs:
    def search_original_albums(self, **_kwargs: object) -> tuple[Any, ...]:
        return ()


def _research(
    catalog: _Catalog,
    *,
    title: str,
    artist: str,
    album: str,
    album_artist: str | None = "Various Artists",
    date: str | None = None,
    policy: AlbumChoicePolicy = DEFAULT_ALBUM_CHOICE_POLICY,
) -> list[CandidateRecord]:
    """Research one synthetic file; its proposals in research rank order."""

    with temporary_inventory() as (folder, factory):
        path = folder / f"{artist} - {title}.mp3"
        with factory() as session:
            repository = InventoryRepository(session)
            record = repository.upsert_discovered_file(
                path=path, size_bytes=4096, modified_time_ns=1, status="ok"
            )
            repository.mark_inspected(
                path=path, status="ok", error_message=None, title=title, artist=artist, album=album,
                album_artist=album_artist, track_number=1, track_total=12, disc_number=None,
                disc_total=None, year=None, date=date, genre=None, artwork_count=1,
                duration_seconds=240.0, bitrate=192000, sample_rate=44100, channels=2,
            )  # fmt: skip
            IdentificationWorkRepository(session).attach_fingerprint(
                inventory_record_id=record.id,
                fingerprint_payload="fingerprint",
                duration_seconds=240.0,
                generated_at=_NOW,
            )
            session.commit()
        DeepResearchService(
            session_factory=factory,
            musicbrainz=catalog,
            original_album_web=_NoCatalogs(),  # type: ignore[arg-type]
            now=lambda: _NOW,
            album_choice_policy=policy,
        ).identify(path)
        with factory() as session:
            reviews = IdentificationReviewRepository(session)
            candidates = reviews.list_current_candidates(path, limit=10)
            queue = reviews.get_queue_item(path)
        ranked = sorted(candidates, key=lambda item: item.rank or 99)
        # Review shows the proposal research ranked first (0.7.73 keeps the two in step). A file
        # whose tags already match it has no Review row.
        if queue is not None:
            assert queue.top_candidate_id == ranked[0].id
        return ranked


def _albums(candidates: list[CandidateRecord]) -> list[str | None]:
    return [item.album for item in candidates]


# ---- the policy, the stamp and the settings ---------------------------------------------------


def test_the_defaults_are_the_curation_rules_and_keep_the_stamp() -> None:
    assert album_choice_policy(UserSettings()) == DEFAULT_ALBUM_CHOICE_POLICY == AlbumChoicePolicy()
    assert DEFAULT_ALBUM_CHOICE_POLICY.research_stamp() == ""
    # 0.7.77 bumped it to 30 (test_v0777_release_rules.py).
    assert DEEP_RESEARCH_RESOLVER_VERSION == "42-identification-fixes"
    default = deep_research_scoring_policy_version(
        "earliest_album", "primary_only", "feat.", DEFAULT_ALBUM_CHOICE_POLICY
    )
    assert default == "deep-v12-earliest_album-primary_only-feat"
    changed = AlbumChoicePolicy(duet_album="earliest_album")
    stamp = deep_research_scoring_policy_version(
        "earliest_release", "include_featured", "featuring", changed
    )
    assert stamp.startswith("deep-v12-ac") and len(stamp) <= 64
    assert stamp.endswith("-earliest_release-include_featured-featuring")
    # Only research's fields change the stamp; Full Auto's single year does not.
    assert AlbumChoicePolicy(single_only_automatic_last_year=1970).research_stamp() == ""
    assert "single_only_automatic_last_year" not in ALBUM_CHOICE_RESEARCH_FIELDS
    # A written twin researched under other album-choice settings is not today's research.
    common = {
        "original_album_policy": "earliest_release",
        "featured_artist_policy": "include_featured",
        "featured_artist_join_style": "featuring",
    }
    assert research_policy_matches(stamp, **common)
    assert research_policy_matches(stamp, **common, album_choice_stamp=changed.research_stamp())
    assert not research_policy_matches(stamp, **common, album_choice_stamp="")
    assert research_policy_matches(default, **{**common, "original_album_policy": "earliest_album",
                                               "featured_artist_policy": "primary_only",
                                               "featured_artist_join_style": "feat."},
                                   album_choice_stamp="")  # fmt: skip


def test_every_setting_reaches_the_policy() -> None:
    chosen = UserSettings(
        album_choice_single_later_album="original_single",
        album_choice_much_later_album_years=9,
        album_choice_va_original_later_album="keep_va_original",
        album_choice_bonus_track_album="review",
        album_choice_late_edition_years=4,
        album_choice_duet_album="earliest_album",
        album_choice_hits_collection_debut="single",
        album_choice_hits_collection_album="artist_album",
        album_choice_b_side_before_soundtrack="soundtrack",
        album_choice_lead_single_before_soundtrack="soundtrack",
        album_choice_artist_soundtrack="soundtrack",
        album_choice_composer_soundtrack_artist="release_credit",
        album_choice_archival_score="artist_album",
        album_choice_archival_score_years=30,
        album_choice_several_name_soundtrack_artist="joint_credit",
        album_choice_mixed_credit_soundtrack="various_artists",
        album_choice_edit_album="exact_version",
        full_auto_single_only_automatic_last_year=1972,
    )
    policy = album_choice_policy(chosen)
    assert policy == AlbumChoicePolicy(
        single_later_album="original_single",
        much_later_album_years=9,
        va_original_later_album="keep_va_original",
        bonus_track_album="review",
        late_edition_years=4,
        duet_album="earliest_album",
        hits_collection_debut="single",
        hits_collection_album="artist_album",
        b_side_before_soundtrack="soundtrack",
        lead_single_before_soundtrack="soundtrack",
        artist_soundtrack="soundtrack",
        composer_soundtrack_artist="release_credit",
        archival_score="artist_album",
        archival_score_years=30,
        several_name_soundtrack_artist="joint_credit",
        mixed_credit_soundtrack="various_artists",
        edit_album="exact_version",
        single_only_automatic_last_year=1972,
    )
    assert policy.research_stamp() != ""


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("album_choice_much_later_album_years", 0),
        ("album_choice_much_later_album_years", 31),
        ("album_choice_late_edition_years", 11),
        ("album_choice_archival_score_years", 0),
        ("full_auto_single_only_automatic_last_year", 1899),
        ("album_choice_duet_album", "either"),
    ],
)
def test_out_of_range_values_are_refused(field: str, value: object) -> None:
    with pytest.raises(ValueError):
        UserSettings(**{field: value})


# ---- ruling d: a lead single before the soundtrack it promotes ---------------------------------


def _crazier(single: str = "2009-03-17", soundtrack: str = "2009-03-24") -> _Catalog:
    return _Catalog(
        _recording(
            1,
            "Crazier",
            "Taylor Swift",
            _release("Crazier", single, primary="Single", credit="Taylor Swift"),
            _release("Hannah Montana: The Movie", soundtrack, "Soundtrack", credit=VARIOUS_ARTISTS),
        )
    )


def _research_crazier(catalog: _Catalog, **kwargs: Any) -> list[CandidateRecord]:
    return _research(
        catalog, title="Crazier", artist="Taylor Swift", album="Hannah Montana: The Movie",
        date="2009", **kwargs,
    )  # fmt: skip


def test_crazier_takes_the_single_released_days_before_the_soundtrack() -> None:
    (single,) = _research_crazier(_crazier())

    assert single.album == "Crazier"
    assert ORIGINAL_SINGLE_MARKER in single.query_summary
    assert LEAD_SINGLE_BEFORE_SOUNDTRACK_MARKER in single.query_summary
    # The file's soundtrack tags no longer mark the single as a soundtrack debut.
    assert SOUNDTRACK_DEBUT_MARKER not in single.query_summary
    assert ALBUM_CHOICE_POLICY_MARKER in single.query_summary


def test_under_the_soundtrack_choice_the_soundtrack_takes_its_lead_single() -> None:
    first, second = _research_crazier(
        _crazier(), policy=AlbumChoicePolicy(lead_single_before_soundtrack="soundtrack")
    )

    assert (first.album, first.album_artist) == ("Hannah Montana: The Movie", VARIOUS_ARTISTS)
    assert LEAD_SINGLE_BEFORE_SOUNDTRACK_MARKER in first.query_summary
    assert second.album == "Crazier"


def test_a_single_and_a_soundtrack_of_one_date_go_to_review_with_the_reason() -> None:
    # The single is dated to the month only: the shared precision cannot order them.
    # 0.7.90 (ruling al): only under album_choice_unordered_single_soundtrack=review; the default
    # gives the soundtrack (test_v0790a_curation_rules.py).
    candidates = _research_crazier(
        _crazier(single="2009-03"), policy=AlbumChoicePolicy(unordered_single_soundtrack="review")
    )

    # Both are offered, the soundtrack first as on a tie before, and both wait for Review.
    assert _albums(candidates) == ["Hannah Montana: The Movie", "Crazier"]
    for candidate in candidates:
        assert SINGLE_SOUNDTRACK_ORDER_UNPROVEN_MARKER in candidate.query_summary


def test_a_soundtrack_provably_first_keeps_the_song() -> None:
    first, second = _research_crazier(_crazier(single="2009-04-01", soundtrack="2009-02-10"))

    assert first.album == "Hannah Montana: The Movie"
    assert VA_ORIGINAL_MARKER in first.query_summary
    assert SOUNDTRACK_BEFORE_SINGLE_MARKER in first.query_summary
    assert second.album == "Crazier"


# ---- the B-side rule: a B-side single before a soundtrack ------------------------------------


def _susanne() -> _Catalog:
    return _Catalog(
        _recording(
            2,
            "Susanne",
            "Weezer",
            _release("Buddy Holly", "1994-09-07", primary="Single", credit="Weezer"),
            _release("Mallrats", "1995-10-03", "Soundtrack", credit=VARIOUS_ARTISTS),
        )
    )


def test_susanne_takes_the_b_side_single_for_review() -> None:
    (single,) = _research(_susanne(), title="Susanne", artist="Weezer", album="Mallrats")

    assert (single.album, single.album_artist) == ("Buddy Holly", None)
    assert single.original_release_date == "1994-09-07"
    assert B_SIDE_SINGLE_MARKER in single.query_summary
    assert ORIGINAL_SINGLE_MARKER in single.query_summary


def test_under_the_soundtrack_choice_the_b_side_takes_the_soundtrack() -> None:
    (soundtrack,) = _research(
        _susanne(),
        title="Susanne",
        artist="Weezer",
        album="Mallrats",
        policy=AlbumChoicePolicy(b_side_before_soundtrack="soundtrack"),
    )

    assert (soundtrack.album, soundtrack.album_artist) == ("Mallrats", VARIOUS_ARTISTS)


# ---- ruling e: a soundtrack credited to the one artist who performs the song -------------------


def _magnolia(*, studio: bool = True) -> _Catalog:
    releases = [_release("Magnolia", "1999-12-07", "Soundtrack", credit="Aimee Mann")]
    if studio:
        releases.append(
            _release(
                "Bachelor No. 2 or, the Last Remains of the Dodo", "2000-05-02", credit="Aimee Mann"
            )
        )
    return _Catalog(_recording(3, "Save Me", "Aimee Mann", *releases))


def test_magnolia_is_aimee_manns_album() -> None:
    first, second = _research(
        _magnolia(), title="Save Me", artist="Aimee Mann", album="Magnolia", album_artist=None
    )

    assert (first.album, first.album_artist) == ("Magnolia", "Aimee Mann")
    assert ARTIST_SOUNDTRACK_MARKER in first.query_summary
    assert VA_ORIGINAL_MARKER not in first.query_summary
    # The later studio album is its later album, not the song's original.
    assert second.album == "Bachelor No. 2 or, the Last Remains of the Dodo"
    assert EARLIER_ALBUM_SAME_SONG_MARKER in second.query_summary
    assert not proposal_requires_original_album_recheck(
        first.album, first.query_summary, provider=first.provider
    )


def test_under_the_soundtrack_choice_the_later_studio_album_takes_the_song() -> None:
    choice = AlbumChoicePolicy(artist_soundtrack="soundtrack")
    candidates = _research(
        _magnolia(), title="Save Me", artist="Aimee Mann", album="Magnolia", policy=choice
    )
    assert candidates[0].album == "Bachelor No. 2 or, the Last Remains of the Dodo"
    assert SOUNDTRACK_DEBUT_MARKER in candidates[0].query_summary

    (alone,) = _research(
        _magnolia(studio=False), title="Save Me", artist="Aimee Mann", album="Magnolia",
        policy=choice,
    )  # fmt: skip
    # Without a studio album it is the VA-original proposal, credited to the artist as before.
    assert (alone.album, alone.album_artist) == ("Magnolia", "Aimee Mann")
    assert VA_ORIGINAL_MARKER in alone.query_summary


# ---- ruling i: a soundtrack credited to the artist and to Various Artists ----------------------


def _bodyguard(title: str, artist: str, *, single: bool = True) -> _Catalog:
    releases = [
        _release(
            "The Bodyguard: Original Soundtrack Album", "1992-11-17", "Soundtrack",
            credit="Whitney Houston", group="bodyguard",
        ),
        _release(
            "The Bodyguard: Original Soundtrack Album", "1992-11-17", "Soundtrack",
            credit=VARIOUS_ARTISTS, group="bodyguard", country="GB",
        ),
    ]  # fmt: skip
    if single:
        releases.insert(0, _release(title, "1992-11-03", primary="Single", credit=artist))
    return _Catalog(_recording(5, title, artist, *releases))


def test_the_bodyguard_is_whitney_houstons_album_for_her_songs() -> None:
    first = _research(
        _bodyguard("I Will Always Love You", "Whitney Houston"),
        title="I Will Always Love You",
        artist="Whitney Houston",
        album="The Bodyguard",
    )[0]

    assert first.album == "The Bodyguard: Original Soundtrack Album"
    assert first.album_artist == "Whitney Houston"
    # No catalog corroborates the day, so the year is written (the date-precision rule).
    assert (first.release_date, first.original_release_date) == ("1992-11-17", "1992")
    assert MIXED_CREDIT_SOUNDTRACK_MARKER in first.query_summary
    # Its soundtrack title is the album's own title, not a reason to research it again.
    assert not proposal_requires_original_album_recheck(
        first.album, first.query_summary, provider=first.provider
    )


def test_the_other_singers_songs_on_the_bodyguard_stay_various_artists() -> None:
    (first,) = _research(
        _bodyguard("Even If My Heart Would Break", "Kenny G & Aaron Neville", single=False),
        title="Even If My Heart Would Break",
        artist="Kenny G & Aaron Neville",
        album="The Bodyguard",
    )

    assert (first.album_artist, VA_ORIGINAL_MARKER in first.query_summary) == (
        VARIOUS_ARTISTS,
        True,
    )


def test_under_the_various_artists_choice_the_bodyguard_is_not_her_album() -> None:
    candidates = _research(
        _bodyguard("I Will Always Love You", "Whitney Houston"),
        title="I Will Always Love You",
        artist="Whitney Houston",
        album="The Bodyguard",
        policy=AlbumChoicePolicy(mixed_credit_soundtrack="various_artists"),
    )

    assert not any(MIXED_CREDIT_SOUNDTRACK_MARKER in item.query_summary for item in candidates)
    assert all(item.album_artist != "Whitney Houston" for item in candidates)


# ---- ruling f: a cast album credited to its composers -----------------------------------------


def _south_pacific() -> _Catalog:
    return _Catalog(
        _recording(
            7,
            "Some Enchanted Evening",
            "Ezio Pinza",
            _release("South Pacific", "1949-04", "Soundtrack", credit="Rodgers & Hammerstein"),
        )
    )


@pytest.mark.parametrize(
    ("choice", "album_artist"),
    [("various_artists", VARIOUS_ARTISTS), ("release_credit", "Rodgers & Hammerstein")],
)
def test_south_pacific_takes_various_artists_or_its_composers(
    choice: str, album_artist: str
) -> None:
    (first,) = _research(
        _south_pacific(),
        title="Some Enchanted Evening",
        artist="Ezio Pinza",
        album="South Pacific",
        policy=AlbumChoicePolicy(composer_soundtrack_artist=choice),  # type: ignore[arg-type]
    )

    assert (first.album, first.album_artist) == ("South Pacific", album_artist)


# ---- ruling g: a decades-later archival score album --------------------------------------------


def _top_gun() -> _Catalog:
    return _Catalog(
        _recording(
            8,
            "Memories",
            "Harold Faltermeyer",
            _release("Top Gun", "1986-05-13", "Soundtrack", credit=VARIOUS_ARTISTS),
            _release(
                "Top Gun: Original Motion Picture Score",
                "2024-05-10",
                "Soundtrack",
                credit="Harold Faltermeyer",
            ),
        )
    )


def _research_top_gun(**kwargs: Any) -> list[CandidateRecord]:
    return _research(
        _top_gun(), title="Memories", artist="Harold Faltermeyer", album="Top Gun", **kwargs
    )


def test_faltermeyers_2024_score_does_not_replace_the_1986_soundtrack() -> None:
    (first,) = _research_top_gun()

    assert (first.album, first.album_artist) == ("Top Gun", VARIOUS_ARTISTS)
    assert ARCHIVAL_SCORE_MARKER in first.query_summary


@pytest.mark.parametrize(
    "policy",
    [
        # 0.7.94 (ruling ca): a score cue first on a VA song soundtrack keeps it whatever the
        # composer's later score album; score_album lets ruling g's alternatives decide again.
        AlbumChoicePolicy(archival_score="artist_album", score_cue_soundtrack="score_album"),
        # 38 years later is not archival under a 40-year boundary.
        AlbumChoicePolicy(archival_score_years=40, score_cue_soundtrack="score_album"),
    ],
)
def test_when_the_score_counts_it_is_the_artists_much_later_album(
    policy: AlbumChoicePolicy,
) -> None:
    first = _research_top_gun(policy=policy)[0]

    assert first.album == "Top Gun: Original Motion Picture Score"
    assert ARTIST_SOUNDTRACK_MARKER in first.query_summary
    # Decades after the soundtrack it debuted on, it is held for Review.
    assert SOUNDTRACK_DEBUT_MARKER in first.query_summary
    assert SINGLE_MUCH_LATER_ALBUM_MARKER in first.query_summary


# ---- ruling h: a soundtrack credited to several names -----------------------------------------


_EMPEROR_CREDIT = "Ryuichi Sakamoto, David Byrne & Cong Su"


def _last_emperor(names: tuple[str, ...] | None) -> _Catalog:
    return _Catalog(
        _recording(
            9,
            "Rain (I Want a Divorce)",
            "Ryuichi Sakamoto",
            _release(
                "The Last Emperor", "1987-11", "Soundtrack", credit=_EMPEROR_CREDIT, names=names
            ),
        )
    )


@pytest.mark.parametrize(
    "names", [("Ryuichi Sakamoto", "David Byrne", "Cong Su"), None], ids=["names", "old-cache"]
)
@pytest.mark.parametrize(
    ("choice", "album_artist"),
    [("various_artists", VARIOUS_ARTISTS), ("joint_credit", _EMPEROR_CREDIT)],
)
def test_the_last_emperor_is_various_artists_or_the_joint_credit(
    names: tuple[str, ...] | None, choice: str, album_artist: str
) -> None:
    (first,) = _research(
        _last_emperor(names),
        title="Rain (I Want a Divorce)",
        artist="Ryuichi Sakamoto",
        album="The Last Emperor",
        policy=AlbumChoicePolicy(several_name_soundtrack_artist=choice),  # type: ignore[arg-type]
    )

    assert first.album_artist == album_artist


def test_a_credit_that_may_name_one_act_keeps_it_and_says_so() -> None:
    catalog = _Catalog(
        _recording(
            10,
            "When Doves Cry",
            "Prince",
            _release("Purple Rain", "1984-06-25", "Soundtrack", credit="Prince and The Revolution"),
        )
    )
    (first,) = _research(catalog, title="When Doves Cry", artist="Prince", album="Purple Rain")

    # An old cache cannot tell the band from two names: the credit stays, for Review.
    assert first.album_artist == "Prince and The Revolution"
    assert SOUNDTRACK_CREDIT_UNVERIFIED_MARKER in first.query_summary


def test_the_credit_classification() -> None:
    def kind(credit: str, artist: str, names: tuple[str, ...] | None = None) -> str:
        return soundtrack_release_credit(
            _release("Album", "2000", "Soundtrack", credit=credit, names=names), artist
        )

    assert kind(VARIOUS_ARTISTS, "Whitney Houston") == "various_artists"
    assert kind("Whitney Houston", "Whitney Houston") == "performer"
    assert kind("Aimee Mann", "aimee mann") == "performer"
    assert kind("Prince and The Revolution", "Prince", ("Prince and The Revolution",)) == (
        "performer"
    )
    assert kind(_EMPEROR_CREDIT, "Ryuichi Sakamoto", ("Ryuichi Sakamoto", "David Byrne", "Cong Su"))
    assert kind(_EMPEROR_CREDIT, "Ryuichi Sakamoto") == "joint"
    assert kind("Rodgers & Hammerstein", "Mary Martin") == "other"
    assert kind("Prince and The Revolution", "Prince") == "unknown"
    assert kind("Bob Marley & The Wailers", "Bob Marley") == "unknown"
    group = (
        _release("Bodyguard", "1992", "Soundtrack", credit="Whitney Houston"),
        _release("Bodyguard", "1992", "Soundtrack", credit=VARIOUS_ARTISTS),
    )
    assert soundtrack_group_credit(group, "Whitney Houston")[0] == "mixed"
    assert soundtrack_group_credit(group, "Kenny G")[0] == "various_artists"


def test_musicbrainz_credit_names_are_kept_and_cached() -> None:
    raw = [
        {"name": "Ryuichi Sakamoto", "joinphrase": ", ", "artist": {"name": "Ryuichi Sakamoto"}},
        {"name": "David Byrne", "joinphrase": " & ", "artist": {"name": "David Byrne"}},
        {"name": "Cong Su", "joinphrase": "", "artist": {"name": "Cong Su"}},
    ]
    assert _lenient_artist_credit_names(None, raw) == ("Ryuichi Sakamoto", "David Byrne", "Cong Su")
    # A cache written before 0.7.73 kept the joined credit only: unknown.
    assert _lenient_artist_credit_names(None, [{"name": _EMPEROR_CREDIT}]) is None
    recording = _recording(
        11,
        "Rain",
        "Ryuichi Sakamoto",
        _release(
            "The Last Emperor", "1987", "Soundtrack", credit=_EMPEROR_CREDIT,
            names=("Ryuichi Sakamoto", "David Byrne", "Cong Su"),
            release_id="5e1a5b5c-0000-4000-8000-000000000011",
            group="5e1a5b5c-0000-4000-8000-000000000012",
        ),
    )  # fmt: skip
    cached = _parse_recording(
        _normalized_cache_payload(recording),
        _NOW,
        expected_recording_id=recording.recording_id,
        from_cache=True,
    )
    assert cached.releases[0].artist_credit == _EMPEROR_CREDIT
    assert cached.releases[0].artist_credit_names == ("Ryuichi Sakamoto", "David Byrne", "Cong Su")


# ---- ruling b: a duet takes the credited primary artist's first album --------------------------


def _duet() -> _Catalog:
    return _Catalog(
        _recording(
            12,
            "A Whole New World",
            "Peabo Bryson & Regina Belle",
            _release("Aladdin", "1992-11-10", "Soundtrack", credit=VARIOUS_ARTISTS),
            _release("Passion", "1993-07", credit="Regina Belle"),
            _release("Through the Fire", "1994-05", credit="Peabo Bryson"),
            names=("Peabo Bryson", "Regina Belle"),
        )
    )


def _research_duet(**kwargs: Any) -> list[CandidateRecord]:
    return _research(
        _duet(), title="A Whole New World", artist="Peabo Bryson & Regina Belle",
        album="Aladdin", date="1992", **kwargs,
    )  # fmt: skip


def test_a_duet_takes_the_primary_artists_first_album() -> None:
    first, second = _research_duet()

    assert first.album == "Through the Fire"
    assert EARLIER_ALBUM_SAME_SONG_MARKER not in first.query_summary
    assert second.album == "Passion"
    assert DUET_PARTNER_ALBUM_MARKER in second.query_summary


def test_under_the_earliest_album_choice_a_duet_takes_either_singers_first_album() -> None:
    candidates = _research_duet(policy=AlbumChoicePolicy(duet_album="earliest_album"))

    assert candidates[0].album == "Passion"
    assert not any(DUET_PARTNER_ALBUM_MARKER in item.query_summary for item in candidates)


# ---- ruling c: a brand-new song first released on the act's own hits collection ---------------


def _smoky(single: str = "1980-10") -> _Catalog:
    return _Catalog(
        _recording(
            13,
            "Smoky Mountain Rain",
            "Ronnie Milsap",
            _release("Greatest Hits", "1980-09", "Compilation", credit="Ronnie Milsap"),
            _release("Smoky Mountain Rain", single, primary="Single", credit="Ronnie Milsap"),
        )
    )


def _research_smoky(catalog: _Catalog, **kwargs: Any) -> list[CandidateRecord]:
    return _research(
        catalog, title="Smoky Mountain Rain", artist="Ronnie Milsap", album="Greatest Hits",
        album_artist="Ronnie Milsap", **kwargs,
    )  # fmt: skip


def test_smoky_mountain_rain_takes_the_hits_collection_it_debuted_on() -> None:
    first, second = _research_smoky(_smoky())

    assert (first.album, first.original_release_date) == ("Greatest Hits", "1980-09")
    assert HITS_COLLECTION_DEBUT_MARKER in first.query_summary
    assert not proposal_requires_original_album_recheck(
        first.album, first.query_summary, provider=first.provider
    )
    assert second.album == "Smoky Mountain Rain"


def test_a_lead_single_a_year_before_is_still_a_brand_new_song_but_older_is_not() -> None:
    # 0.7.77 (ruling j): by default a lead single shortly before the collection is the album
    # (test_v0777_release_rules.py); ruling c's answer is the setting's alternative.
    collection = AlbumChoicePolicy(single_before_hits_collection="hits_collection")
    assert _research_smoky(_smoky(single="1979-09"), policy=collection)[0].album == "Greatest Hits"
    candidates = _research_smoky(_smoky(single="1977-05"))
    assert _albums(candidates) == ["Smoky Mountain Rain"]


def test_under_the_single_choice_the_song_keeps_its_lead_single() -> None:
    candidates = _research_smoky(_smoky(), policy=AlbumChoicePolicy(hits_collection_debut="single"))

    assert _albums(candidates) == ["Smoky Mountain Rain"]


# ---- ruling a: an album carrying the song only as a bonus track -------------------------------


def _edition(release_id: str, date: str, *titles: str) -> MusicBrainzEdition:
    return MusicBrainzEdition(
        release_id,
        date,
        "XE",
        1,
        tuple(
            MusicBrainzEditionTrack(1, len(titles), position, title, f"rec-{release_id}-{position}")
            for position, title in enumerate(titles, start=1)
        ),
    )


_AALIYAH_TRACKS = (
    "We Need a Resolution", "Loose Rap", "Rock the Boat", "More Than a Woman", "Never No More",
    "I Care 4 U", "Extra Smooth", "Read Between the Lines", "U Got Nerve", "I Refuse",
)  # fmt: skip
_UK_EDITION = "a1a1a1a1-0000-4000-8000-000000000002"


def _try_again() -> _Catalog:
    album = _release(
        "Aaliyah", "2001-07-16", credit="Aaliyah", group="aaliyah", country="GB",
        release_id=_UK_EDITION,
    )  # fmt: skip
    recording = _recording(
        14,
        "Try Again",
        "Aaliyah",
        _release("Romeo Must Die: The Album", "2000-03-07", "Soundtrack", credit=VARIOUS_ARTISTS),
        album,
    )
    standard = _edition("a1a1a1a1-0000-4000-8000-000000000001", "2001-07-07", *_AALIYAH_TRACKS)
    bonus = _edition(_UK_EDITION, "2001-07-16", *_AALIYAH_TRACKS, "Try Again")
    # The UK edition's track is the recording research opened.
    bonus = replace(
        bonus,
        tracks=(*bonus.tracks[:-1], replace(bonus.tracks[-1], recording_id=recording.recording_id)),
    )
    return _Catalog(recording, editions={"aaliyah": (standard, bonus)})


def _research_try_again(**kwargs: Any) -> list[CandidateRecord]:
    return _research(
        _try_again(), title="Try Again", artist="Aaliyah", album="Romeo Must Die", date="2000",
        **kwargs,
    )  # fmt: skip


def test_try_again_keeps_romeo_must_die_over_a_bonus_track_album() -> None:
    first, second = _research_try_again()

    assert (first.album, first.album_artist) == ("Romeo Must Die: The Album", VARIOUS_ARTISTS)
    assert BONUS_ONLY_ARTIST_ALBUM_MARKER in first.query_summary
    assert second.album == "Aaliyah"
    assert BONUS_EDITION_TRACK_MARKER in second.query_summary


def test_under_the_review_choice_the_bonus_track_album_stays_first() -> None:
    candidates = _research_try_again(policy=AlbumChoicePolicy(bonus_track_album="review"))

    assert candidates[0].album == "Aaliyah"
    assert BONUS_EDITION_TRACK_MARKER in candidates[0].query_summary


# ---- VA originals: the original kept over a later artist album ---------------------------------


def _soundtrack_then_album() -> _Catalog:
    return _Catalog(
        _recording(
            15,
            "Hit",
            "Act",
            _release("The Film", "1998-04-01", "Soundtrack", credit=VARIOUS_ARTISTS),
            _release("Act Album", "2000-05-01", credit="Act"),
        )
    )


@pytest.mark.parametrize(
    ("choice", "album"),
    [("first_artist_album", "Act Album"), ("keep_va_original", "The Film")],
)
def test_a_later_artist_album_takes_a_soundtrack_debut_or_the_original_stays(
    choice: str, album: str
) -> None:
    first = _research(
        _soundtrack_then_album(),
        title="Hit",
        artist="Act",
        album="The Film",
        policy=AlbumChoicePolicy(va_original_later_album=choice),  # type: ignore[arg-type]
    )[0]

    assert first.album == album
    assert (VA_ORIGINAL_KEPT_MARKER in first.query_summary) is (choice == "keep_va_original")


# ---- the year boundaries ----------------------------------------------------------------------


def test_the_much_later_album_boundary() -> None:
    def markers(years: int) -> str:
        return _single_policy_markers(
            is_single=False,
            single_only=False,
            album="Album",
            album_year=1970,
            single_year=1963,
            source_year=None,
            much_later_years=years,
        )

    assert SINGLE_MUCH_LATER_ALBUM_MARKER in markers(5)
    assert SINGLE_MUCH_LATER_ALBUM_MARKER not in markers(7)


@pytest.mark.parametrize(("years", "plausible"), [(0, False), (1, False), (2, True)])
def test_the_later_edition_boundary(years: int, plausible: bool) -> None:
    album = _release("Album", "1990-01-01", credit="Act", group="album")
    album = replace(album, release_group_first_release_date="1988-01-01")

    assert (
        is_chronologically_plausible_original_album(
            album, releases=(album,), policy=AlbumChoicePolicy(late_edition_years=years)
        )
        is plausible
    )


def test_catalog_proof_lifts_the_later_edition_rule_only_for_the_parent_album_policy() -> None:
    album = replace(
        _release("Album", "1995", credit="Act", group="album"),
        release_group_first_release_date="1988",
    )

    for edit, plausible in (("parent_album", True), ("exact_version", False)):
        assert (
            is_chronologically_plausible_original_album(
                album,
                releases=(album,),
                song_on_original_album_proven=True,
                policy=AlbumChoicePolicy(edit_album=edit),  # type: ignore[arg-type]
            )
            is plausible
        )


# ---- the settled runs (resolver 29) -----------------------------------------------------------


def _saved(summary: str, **changes: object) -> SimpleNamespace:
    values: dict[str, object] = {
        "provider": "musicbrainz-deep-research",
        "album": "Album",
        "title": "Song",
        "artist": "Act",
        "rank": 1,
        "release_group_id": "group",
        "query_summary": summary,
    }
    values.update(changes)
    return SimpleNamespace(**values)


_PLAIN = "Deep Research used tags, canonical primary album release context. Human review."


@pytest.mark.parametrize(
    ("run", "record", "changes"),
    [
        ([_saved(f"x; {VA_ORIGINAL_MARKER}.")], None, True),
        ([_saved(f"x; {SOUNDTRACK_DEBUT_MARKER}. {_PLAIN}")], None, True),
        ([_saved(f"{_PLAIN}; {BONUS_EDITION_TRACK_MARKER}."), _saved(_PLAIN, rank=2)], None, True),
        ([_saved(f"{_PLAIN}; {BONUS_EDITION_TRACK_MARKER}.")], None, False),
        # A single titled for the song without the original-single mark (ruling d).
        ([_saved("Deep Research used tags.", album="Song")], None, True),
        ([_saved(f"x; {ORIGINAL_SINGLE_MARKER}.", album="Song")], None, False),
        (
            [_saved(f"x; {ORIGINAL_SINGLE_MARKER}.", album="Song")],
            SimpleNamespace(album="Greatest Hits", album_artist="Act"),
            True,
        ),
        # A duet credit with two albums of the run (ruling b).
        (
            [_saved(_PLAIN, artist="A & B"), _saved(_PLAIN, artist="A & B", rank=2,
                                                    release_group_id="other")],
            None,
            True,
        ),
        ([_saved(_PLAIN, artist="A & B")], None, False),
        ([_saved(_PLAIN)], None, False),
        # Stamped, another provider.
        ([_saved(f"x; {VA_ORIGINAL_MARKER}. {ALBUM_CHOICE_POLICY_MARKER}.")], None, False),
        ([_saved(f"x; {VA_ORIGINAL_MARKER}.", provider="acoustid+musicbrainz")], None, False),
        # A run without proposals: only for a soundtrack or Various Artists file.
        ([], SimpleNamespace(album="Mallrats (Music From the Motion Picture)"), True),
        ([], SimpleNamespace(album="Album", album_artist="Various Artists"), True),
        ([], SimpleNamespace(album="Album", album_artist="Act"), False),
        ([], None, False),
    ],
)  # fmt: skip
def test_resolver_29_repeats_only_runs_the_rules_can_change(
    run: list[Any], record: Any, changes: bool
) -> None:
    assert album_choice_rules_may_change(run, record) is changes
    versions = settled_deep_research_resolver_versions(240.0, 239.2, run, record)
    # 0.7.84: resolver 33 repeats the runs rules (p)-(z) can change first; 0.7.77:
    # resolver 30 the runs its release rules can change.
    if curation_rules_may_change(run, record):
        assert versions == (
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
    elif release_rules_may_change(run, record):
        assert versions == (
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
            "32-discogs-credit-proof",
            "31-accuracy-engine",
            "30-release-rules",
        )
    elif changes:
        assert versions == (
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
            "32-discogs-credit-proof",
            "31-accuracy-engine",
            "30-release-rules",
            "29-album-choice-rules",
        )
    else:
        assert versions[:15] == (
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
            "32-discogs-credit-proof",
            "31-accuracy-engine",
            "30-release-rules",
            "29-album-choice-rules",
            "28-tagged-live-album",
        )
