"""v0.7.31 same-year album rules (resolver 26) from a review of research proposals.

Task A. Kelly Clarkson "Miss Independent" (Totally Hits 2003) was proposed strong on the full
route for "Breakaway" dated "2003". The song's album is "Thankful" (2003-04-15); "Breakaway" came
out on 2004-11-30, and its standard edition does not carry the song. MusicBrainz (production cache
and one release lookup): the recording sits on three "Breakaway" editions, "2003" (4b50f8e8: a US
digital release by the reissue label Collectables, 16 tracks with two of the Japanese edition's
"AOL Live" bonus tracks), 2004-11-30 and 2005-07-15, and the group's first release is "2003",
from that one mis-dated edition. "Thankful" has eight 2003 editions, first 2003-04-15. Compared as
text, "2003" sorted before "2003-04-15", and the three "Breakaway" editions filled the shortlist.

Task B. Cream "Politician" was proposed twice for "Wheels of Fire: In the Studio" (1968) while the
tags name "Wheels of Fire" (1968-06-14), the double album whose two LPs were also issued apart. The
file's AcoustID recording (61f81cc2) sits only on the part; the double album's track is another
MusicBrainz recording (bc36b357).

Every case is synthetic catalog data shaped like the production cache; no provider is contacted.
"""

from __future__ import annotations

import dataclasses
from contextlib import nullcontext
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import beatneat.application.library_processing as processing
from beatneat.application import deep_research_service as research
from beatneat.application.deep_research_service import (
    DEEP_RESEARCH_RESOLVER_VERSION,
    DeepResearchService,
    _ranked_proposal,
    _song_originals_from_candidates,
    album_part_may_change,
    same_year_albums_may_change,
    settled_deep_research_resolver_versions,
    year_only_album_may_change,
)
from beatneat.application.library_processing import LibraryProcessingService
from beatneat.application.release_policy import (
    ACCURACY_ENGINE_POLICY_MARKER,
    ALBUM_BEFORE_SINGLE_POLICY_MARKER,
    ALBUM_CHOICE_POLICY_MARKER,
    ALBUM_PART_MARKER,
    ALBUM_PART_PARENT_LEAD_SOURCE,
    DATE_PRECISION_REDUCED_MARKER,
    EARLIER_ALBUM_GUARDS_POLICY_MARKER,
    HITS_COLLECTION_POLICY_MARKER,
    LATER_ALBUM_GUARDS_POLICY_MARKER,
    OFFICIAL_FIRST_RELEASE_POLICY_MARKER,
    ORIGINAL_ALBUM_VERIFICATION_MARKER,
    ORIGINAL_SINGLE_MARKER,
    PRECISION_GUARDS_POLICY_MARKER,
    RELEASE_RULES_POLICY_MARKER,
    SAME_YEAR_ALBUM_POLICY_MARKER,
    STANDARD_EDITION_BONUS_POLICY_MARKER,
    TAGGED_LIVE_ALBUM_POLICY_MARKER,
    VA_ORIGINAL_MARKER,
    album_part_parent_titles,
    rank_release_contexts,
    release_date_order,
    uncorroborated_year_only_groups,
)
from beatneat.automation.service import (
    _catalog_album_evidence_is_sufficient,
    _full_auto_candidate_has_canonical_original_release,
    _full_auto_same_album_original_date,
)
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import CandidateRecord
from beatneat.domain.pipeline import IdentificationState, ReviewState
from beatneat.providers.musicbrainz import (
    MusicBrainzEdition,
    MusicBrainzEditionTrack,
    MusicBrainzRecording,
    MusicBrainzRelease,
    MusicBrainzReleaseGroupClassification,
    MusicBrainzSearchHit,
)


def _album_choice_ran(candidates: Any) -> list[Any]:
    """These saved proposals ran resolver 29's album-choice rules (0.7.73), which would research
    a VA original, a soundtrack debut or a bonus track among others once more
    (``album_choice_rules_may_change``, test_v0773_album_choice_rules.py)."""

    stamped: list[Any] = []
    for candidate in candidates:
        summary = (
            f"{candidate.query_summary} {ALBUM_CHOICE_POLICY_MARKER}."
            f" {RELEASE_RULES_POLICY_MARKER}. {ACCURACY_ENGINE_POLICY_MARKER}."
        )
        if dataclasses.is_dataclass(candidate) and not isinstance(candidate, type):
            stamped.append(dataclasses.replace(candidate, query_summary=summary))
        else:
            stamped.append(SimpleNamespace(**{**vars(candidate), "query_summary": summary}))
    return stamped


_NOW = datetime(2026, 10, 1, tzinfo=UTC)
_KELLY = "Kelly Clarkson"
_CREAM = "Cream"


# ---- synthetic catalog --------------------------------------------------------------------------


def _release(
    release_id: str,
    title: str,
    date: str | None,
    *,
    group: str,
    group_date: str,
    artist: str = _KELLY,
    country: str | None = "US",
    status: str | None = "Official",
    primary: str = "Album",
    secondary: tuple[str, ...] = (),
) -> MusicBrainzRelease:
    return MusicBrainzRelease(
        release_id, title, date, country, status, group, title, group_date, secondary, primary,
        artist,
    )  # fmt: skip


def _recording(
    recording_id: str,
    title: str,
    *releases: MusicBrainzRelease,
    artist: str = _KELLY,
    length_ms: int = 214_746,
) -> MusicBrainzRecording:
    return MusicBrainzRecording(recording_id, title, artist, length_ms, releases, _NOW, False)


def _breakaway(release_id: str, date: str, country: str = "US") -> MusicBrainzRelease:
    return _release(
        release_id, "Breakaway", date, group="0d0ddce6", group_date="2003", country=country
    )


def _thankful(release_id: str, date: str, country: str = "US") -> MusicBrainzRelease:
    return _release(
        release_id, "Thankful", date, group="26af8334", group_date="2003-04-15", country=country
    )


# The production dossier of e3edd3a2 "Miss Independent", without its compilations.
_MISS_INDEPENDENT = _recording(
    "e3edd3a2",
    "Miss Independent",
    _breakaway("4b50f8e8", "2003"),
    _breakaway("1a405c84", "2004-11-30"),
    _breakaway("5e041bc5", "2005-07-15", "IE"),
    _thankful("4ba99052", "2003"),
    _thankful("cb70dd0f", "2003", "GB"),
    _thankful("ef234725", "2003", "AU"),
    _thankful("245f7ca2", "2003-04-15", "CA"),
    _thankful("2861f01c", "2003-04-15"),
    _thankful("9ee2e484", "2003-07-23", "JP"),
    _thankful("0309f585", "2003-09-29", "XE"),
    _release(
        "cf12f5bf", "Promo Only: Mainstream Radio, May 2003", "2003-04", group="260a3588",
        group_date="2003-04", artist="Various Artists", status="Promotion",
        secondary=("Compilation",),
    ),
)  # fmt: skip


# ---- Task A: dates compare at the precision both share ------------------------------------------


def test_a_year_only_date_is_not_earlier_than_a_precise_date_of_its_year() -> None:
    assert release_date_order("2003") > release_date_order("2003-04-15")
    assert release_date_order("2003-04") > release_date_order("2003-04-15")
    assert release_date_order("2003") > release_date_order("2003-12")
    # A date clearly earlier at the shared precision still comes first.
    assert release_date_order("2003-02") < release_date_order("2003-04-15")
    assert release_date_order("2002") < release_date_order("2003-01-10")
    assert release_date_order("2003-04-15") < release_date_order("2004")
    # Missing or invalid dates come last.
    assert release_date_order(None) > release_date_order("9998")
    assert release_date_order("unknown") == release_date_order(None)
    assert release_date_order("2003-13") == release_date_order(None)


def test_one_mis_dated_edition_does_not_corroborate_its_groups_year() -> None:
    assert uncorroborated_year_only_groups(_MISS_INDEPENDENT.releases) == frozenset({"0d0ddce6"})
    # Two editions of the year agree; a precise group date needs none.
    agreeing = (
        _breakaway("a", "2003"),
        _breakaway("b", "2003", "GB"),
        _thankful("c", "2003"),
    )
    assert uncorroborated_year_only_groups(agreeing) == frozenset()


def test_miss_independent_ranks_thankful_before_breakaway() -> None:
    ranked = rank_release_contexts(
        _MISS_INDEPENDENT.releases,
        policy="earliest_album",
        current_album="Totally Hits 2003",
        recording_artist=_KELLY,
    )
    titles = [item.release.release_group_title for item in ranked[:3]]
    assert titles == ["Thankful", "Thankful", "Thankful"]
    # The edition dated like its group comes first, a year-only edition after its year's dates.
    assert [item.release.date for item in ranked[:4]] == [
        "2003-04-15",
        "2003-04-15",
        "2003-07-23",
        "2003-09-29",
    ]
    breakaway = [item.release.release_id for item in ranked if item.release.title == "Breakaway"]
    assert breakaway == ["4b50f8e8", "1a405c84", "5e041bc5"]


@pytest.mark.parametrize("policy", ["earliest_release", "prefer_user_edition"])
def test_the_other_policies_order_edition_dates_the_same_way(policy: str) -> None:
    ranked = rank_release_contexts(
        (_thankful("year-only", "2003"), _thankful("dated", "2003-04-15")),
        policy=policy,  # type: ignore[arg-type]
        current_album="Thankful",
        recording_artist=_KELLY,
    )
    assert [item.release.release_id for item in ranked] == ["dated", "year-only"]


def test_a_clearly_earlier_year_only_album_still_comes_first() -> None:
    ranked = rank_release_contexts(
        (
            _release("later", "Later", "2003-01-10", group="later", group_date="2003-01-10"),
            _release("debut", "Debut", "2002", group="debut", group_date="2002"),
        ),
        policy="earliest_album",
        current_album=None,
        recording_artist=_KELLY,
    )
    assert ranked[0].release.title == "Debut"


def test_two_year_only_albums_of_one_year_prefer_the_one_its_editions_agree_on() -> None:
    corroborated = (
        _release("z1", "Zeta", "1982", group="zeta", group_date="1982"),
        _release("z2", "Zeta", "1982", group="zeta", group_date="1982", country="GB"),
    )
    ranked = rank_release_contexts(
        (_release("a1", "Alpha", "1982", group="alpha", group_date="1982"), *corroborated),
        policy="earliest_album",
        current_album=None,
        recording_artist=_KELLY,
    )
    assert ranked[0].release.title == "Zeta"


def test_two_lone_year_only_albums_keep_their_old_order() -> None:
    """Taco "Puttin' on the Ritz": "After Eight" (1982, then 1983 and 2022 editions) and the
    one-edition "Puttin' On The Ritz!" (1982). Later editions alone prove nothing: an LP dated by
    its year and then reissued looks the same, so neither date is corroborated and the order
    stays as before (by title)."""

    taco = "Taco"
    releases = (
        _release("e3841119", "After Eight", "1982", group="630c979e", group_date="1982",
                 artist=taco),
        _release("d4afde86", "Puttin' On The Ritz!", "1982", group="b4c06076",
                 group_date="1982", artist=taco, country=None),
        _release("4d9b3758", "After Eight", "1983", group="630c979e", group_date="1982",
                 artist=taco, country="XE"),
        _release("e1e755f1", "After Eight (40th Anniversary Edition)", "2022-11-18",
                 group="630c979e", group_date="1982", artist=taco, country="XW"),
    )  # fmt: skip
    ranked = rank_release_contexts(
        releases, policy="earliest_album", current_album=None, recording_artist=taco
    )
    assert ranked[0].release.release_id == "e3841119"


# ---- research -----------------------------------------------------------------------------------


class _Catalog:
    """MusicBrainz stand-in. Search returns the ``searchable`` recordings; any is opened."""

    def __init__(
        self,
        searchable: tuple[MusicBrainzRecording, ...],
        *others: MusicBrainzRecording,
        albums: dict[str, tuple[MusicBrainzReleaseGroupClassification, ...]] | None = None,
        editions: dict[str, tuple[MusicBrainzEdition, ...]] | None = None,
    ) -> None:
        self._searchable = searchable
        self._recordings = {item.recording_id: item for item in (*searchable, *others)}
        self._albums = albums or {}
        self._editions = editions or {}
        self.lookups: list[str] = []
        self.album_searches: list[tuple[str, str]] = []

    def search_recordings(self, **_kwargs: object) -> tuple[MusicBrainzSearchHit, ...]:
        return tuple(
            MusicBrainzSearchHit(
                item.recording_id, item.title, item.artist_credit, item.duration_ms, 1.0, _NOW,
                False, original_album_hint=True,
            )
            for item in self._searchable
        )  # fmt: skip

    def recording(self, recording_id: str, **_kwargs: object) -> MusicBrainzRecording:
        self.lookups.append(recording_id)
        return self._recordings[recording_id]

    def search_original_album_release_groups(
        self, *, artist: str, album: str, **_kwargs: object
    ) -> tuple[MusicBrainzReleaseGroupClassification, ...]:
        self.album_searches.append((artist, album))
        return self._albums.get(album, ())

    def release_group_editions(
        self, group_id: str, **_kwargs: object
    ) -> tuple[MusicBrainzEdition, ...]:
        return self._editions.get(group_id, ())


def _database(tmp_path: Path) -> SessionFactory:
    return create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


def _research(
    tmp_path: Path,
    catalog: _Catalog,
    *,
    title: str,
    artist: str,
    album: str,
    date: str,
    seconds: float,
    album_artist: str = "Various Artists",
) -> list[CandidateRecord]:
    path = tmp_path / f"{artist} - {title}.mp3"
    factory = _database(tmp_path)
    with factory() as session:
        repository = InventoryRepository(session)
        inventory = repository.upsert_discovered_file(
            path=path, size_bytes=4096, modified_time_ns=1, status="ok"
        )
        repository.mark_inspected(
            path=path, status="ok", error_message=None, title=title, artist=artist, album=album,
            album_artist=album_artist, track_number=None, track_total=None, disc_number=None,
            disc_total=None, year=None, date=date, genre=None, artwork_count=0,
            duration_seconds=seconds, bitrate=192000, sample_rate=44100, channels=2,
        )  # fmt: skip
        IdentificationWorkRepository(session).attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=seconds,
            generated_at=_NOW,
        )
        session.commit()
    DeepResearchService(session_factory=factory, musicbrainz=catalog, now=lambda: _NOW).identify(
        path
    )
    with factory() as session:
        return IdentificationReviewRepository(session).list_current_candidates(path, limit=10)


def test_research_proposes_thankful_for_miss_independent(tmp_path: Path) -> None:
    candidates = _research(
        tmp_path,
        _Catalog((_MISS_INDEPENDENT,)),
        title="Miss Independent",
        artist=_KELLY,
        album="Totally Hits 2003",
        date="2003-10-07",
        seconds=213.6,
    )

    assert [item.album for item in candidates] == ["Thankful", "Thankful", "Thankful"]
    # The edition dated like the album (no catalog was asked to corroborate its month and day).
    assert candidates[0].release_date == "2003-04-15"
    assert candidates[0].original_release_date == "2003"
    assert all(SAME_YEAR_ALBUM_POLICY_MARKER in item.query_summary for item in candidates)
    assert not same_year_albums_may_change(candidates)


# Cream "Politician": the AcoustID recording on the part, the double album's own recording.
_IN_THE_STUDIO = _release(
    "0a7eba9e", "Wheels of Fire: In the Studio", "1968", group="ebd3f09d", group_date="1968",
    artist=_CREAM, country="GB",
)  # fmt: skip
_PART_RECORDING = _recording(
    "61f81cc2", "Politician", _IN_THE_STUDIO, artist=_CREAM, length_ms=251_000
)
_WHEELS_OF_FIRE = _release(
    "c0739ed8", "Wheels of Fire", "1968-06-14", group="d4cd45f8", group_date="1968-06-14",
    artist=_CREAM,
)  # fmt: skip
_ALBUM_RECORDING = _recording(
    "bc36b357",
    "Politician",
    _WHEELS_OF_FIRE,
    _release("c2c286d9", "Wheels of Fire", "1968-08-09", group="d4cd45f8",
             group_date="1968-06-14", artist=_CREAM, country="GB"),
    artist=_CREAM,
    length_ms=255_160,
)  # fmt: skip
_WHEELS_CLASSIFICATION = MusicBrainzReleaseGroupClassification(
    "d4cd45f8", "Wheels of Fire", _CREAM, "1968-06-14", "Album", (), _NOW, True
)
_WHEELS_EDITIONS = (
    MusicBrainzEdition(
        "c0739ed8",
        "1968-06-14",
        "US",
        2,
        (
            MusicBrainzEditionTrack(1, 9, 1, "White Room", "white-room"),
            MusicBrainzEditionTrack(1, 9, 6, "Politician", "bc36b357"),
            MusicBrainzEditionTrack(2, 4, 1, "Crossroads", "crossroads"),
        ),
    ),
)


def _cream_catalog(*others: MusicBrainzRecording, **changes: Any) -> _Catalog:
    values: dict[str, Any] = {
        "albums": {"Wheels of Fire": (_WHEELS_CLASSIFICATION,)},
        "editions": {"d4cd45f8": _WHEELS_EDITIONS},
    }
    values.update(changes)
    return _Catalog((_PART_RECORDING,), _ALBUM_RECORDING, *others, **values)


def _research_politician(tmp_path: Path, catalog: _Catalog) -> list[CandidateRecord]:
    return _research(
        tmp_path,
        catalog,
        title="Politician",
        artist=_CREAM,
        album="Wheels Of Fire",
        date="1968-06-14",
        seconds=253.7,
        album_artist=_CREAM,
    )


def test_research_opens_the_double_album_and_ranks_it_above_its_part(tmp_path: Path) -> None:
    catalog = _cream_catalog()

    candidates = _research_politician(tmp_path, catalog)

    assert candidates[0].album == "Wheels of Fire"
    assert candidates[0].release_date == "1968-06-14"
    assert ALBUM_PART_PARENT_LEAD_SOURCE in candidates[0].query_summary
    assert ALBUM_PART_MARKER not in candidates[0].query_summary
    part = next(item for item in candidates if item.album == "Wheels of Fire: In the Studio")
    assert ALBUM_PART_MARKER in part.query_summary
    assert part.confidence_score < candidates[0].confidence_score
    assert not _full_auto_candidate_has_canonical_original_release(part)
    # One album search, one editions browse and one more recording.
    assert catalog.album_searches == [(_CREAM, "Wheels of Fire")]
    assert catalog.lookups == ["61f81cc2", "bc36b357"]


def _proposal(recording: MusicBrainzRecording, release: MusicBrainzRelease) -> Any:
    return research.CandidateProposal(
        provider="musicbrainz-deep-research",
        provider_recording_id=recording.recording_id,
        provider_release_id=release.release_id,
        title=recording.title,
        artist=recording.artist_credit,
        album=release.release_group_title,
        release_group_id=release.release_group_id,
        release_date=release.date,
        original_release_date=release.release_group_first_release_date,
        edition=None,
        source_url=None,
        confidence_score=0.99,
        rank=1,
        query_summary=(
            f"Deep Research ({ORIGINAL_ALBUM_VERIFICATION_MARKER}), canonical primary Album "
            "release context. Human review remains required."
        ),
        retrieved_at=_NOW,
    )


def _opened(*recordings: MusicBrainzRecording) -> list[Any]:
    return [(recording, None, None, 1.0) for recording in recordings]


def test_an_opened_or_proposed_double_album_outranks_its_part() -> None:
    part = _proposal(_PART_RECORDING, _IN_THE_STUDIO)
    album = replace(_proposal(_ALBUM_RECORDING, _WHEELS_OF_FIRE), confidence_score=0.97)

    ranked = research._with_album_part_policy(
        [(1.0, 0, part), (0.98, 0, album)],
        recordings=_opened(_PART_RECORDING, _ALBUM_RECORDING),
    )

    assert [item[2].album for item in ranked] == ["Wheels of Fire", "Wheels of Fire: In the Studio"]
    assert ALBUM_PART_MARKER in ranked[1][2].query_summary
    assert ranked[1][2].confidence_score < ranked[0][2].confidence_score
    assert ranked[1][2].recording_confidence_score == 0.99
    # The album only opened, not proposed: the marker holds the part where it is.
    (alone,) = research._with_album_part_policy(
        [(1.0, 0, part)], recordings=_opened(_PART_RECORDING, _ALBUM_RECORDING)
    )
    assert ALBUM_PART_MARKER in alone[2].query_summary
    # Without the album in sight, nothing changes.
    assert research._with_album_part_policy(
        [(1.0, 0, part)], recordings=_opened(_PART_RECORDING)
    ) == [(1.0, 0, part)]


def test_an_album_of_that_title_from_another_year_or_act_is_not_the_parent() -> None:
    part = _proposal(_PART_RECORDING, _IN_THE_STUDIO)
    later = _release(
        "later", "Wheels of Fire", "1969", group="later", group_date="1969", artist=_CREAM
    )
    other_act = _release(
        "other", "Wheels of Fire", "1968", group="other", group_date="1968",
        artist="Another Band",
    )  # fmt: skip
    for release, artist in ((later, _CREAM), (other_act, "Another Band")):
        recording = _recording("other-politician", "Politician", release, artist=artist)
        ranked = research._with_album_part_policy(
            [(1.0, 0, part), (0.98, 0, _proposal(recording, release))],
            recordings=_opened(_PART_RECORDING, recording),
        )
        assert ranked[0][2].album == "Wheels of Fire: In the Studio"
        assert ALBUM_PART_MARKER not in ranked[0][2].query_summary


@pytest.mark.parametrize(
    "changes",
    [
        # The album of that title is another year's.
        {
            "albums": {
                "Wheels of Fire": (
                    MusicBrainzReleaseGroupClassification(
                        "d4cd45f8", "Wheels of Fire", _CREAM, "1969", "Album", (), _NOW, True
                    ),
                )
            }
        },
        # Its editions do not carry the song.
        {
            "editions": {
                "d4cd45f8": (
                    MusicBrainzEdition(
                        "c0739ed8",
                        "1968-06-14",
                        "US",
                        1,
                        (MusicBrainzEditionTrack(1, 9, 1, "White Room", "white-room"),),
                    ),
                )
            }
        },
        # No album of the act has that title (the exact search answers nothing).
        {"albums": {}},
    ],
)
def test_without_the_acts_same_year_album_carrying_the_song_the_part_stands(
    tmp_path: Path, changes: dict[str, Any]
) -> None:
    catalog = _cream_catalog(**changes)

    candidates = _research_politician(tmp_path, catalog)

    assert candidates[0].album == "Wheels of Fire: In the Studio"
    assert ALBUM_PART_MARKER not in candidates[0].query_summary
    assert "bc36b357" not in catalog.lookups


def test_a_parent_track_of_another_length_is_not_opened(tmp_path: Path) -> None:
    longer = _recording("bc36b357", "Politician", _WHEELS_OF_FIRE, artist=_CREAM, length_ms=400_000)
    catalog = _Catalog(
        (_PART_RECORDING,),
        longer,
        albums={"Wheels of Fire": (_WHEELS_CLASSIFICATION,)},
        editions={"d4cd45f8": _WHEELS_EDITIONS},
    )

    candidates = _research_politician(tmp_path, catalog)

    assert [item.album for item in candidates] == ["Wheels of Fire: In the Studio"]


def test_album_part_titles() -> None:
    assert album_part_parent_titles("Wheels of Fire: In the Studio") == ("Wheels of Fire",)
    assert album_part_parent_titles("Wheels of Fire - Live at the Fillmore") == ("Wheels of Fire",)
    assert album_part_parent_titles("Album (Disc 2)") == ("Album",)
    assert album_part_parent_titles("Album, Disc One") == ("Album",)
    assert album_part_parent_titles("Album - Disc 1") == ("Album",)
    assert album_part_parent_titles("A: B: C") == ("A: B", "A")
    # Another bracketed part names a version, an edition or the song's other title.
    for title in ("Car Wash (soundtrack)", "Rumours (Deluxe Edition)", "Whoomp! (There It Is)"):
        assert album_part_parent_titles(title) == (), title
    assert album_part_parent_titles("Rumours") == ()
    assert album_part_parent_titles(None) == ()
    assert research._same_album_title("Wheels Of Fire", "wheels of fire")
    assert not research._same_album_title("Wheels of Fire", "Wheels of Fire: In the Studio")
    assert not research._same_album_title("Wheels of Fire", None)


def test_the_marked_part_is_no_saved_original_album() -> None:
    saved = SimpleNamespace(
        title="Politician",
        artist=_CREAM,
        album="Wheels of Fire: In the Studio",
        original_release_date="1968",
        release_date="1968",
        release_group_id="ebd3f09d",
        edition="GB · Official",
        query_summary=(
            "Deep Research (original-album verification v18), canonical primary Album release "
            f"context; {ALBUM_PART_MARKER}. Human review remains required."
        ),
    )
    assert not _song_originals_from_candidates(
        [saved],  # type: ignore[list-item]
        title="Politician",
        artist=_CREAM,
    )


# ---- Full Auto: no route writes a part ----------------------------------------------------------


_FRESH = (
    f"Deep Research used canonical recording data and original-release chronology "
    f"({ORIGINAL_ALBUM_VERIFICATION_MARKER}), canonical primary Album release context; "
    f"{ALBUM_PART_MARKER}. Human review remains required. {PRECISION_GUARDS_POLICY_MARKER}. "
    f"{SAME_YEAR_ALBUM_POLICY_MARKER}."
)


def _candidate(summary: str = _FRESH, **changes: object) -> Any:
    values: dict[str, object] = {
        "id": "candidate",
        "provider": "musicbrainz-deep-research",
        "provider_recording_id": "61f81cc2",
        "provider_release_id": "0a7eba9e",
        "release_group_id": "ebd3f09d",
        "title": "Politician",
        "artist": _CREAM,
        "album": "Wheels of Fire: In the Studio",
        "release_date": "1968",
        "original_release_date": "1968",
        "edition": "GB · Official",
        "confidence_score": 0.99,
        "recording_confidence_score": 0.99,
        "release_confidence_score": 0.49,
        "query_summary": summary,
    }
    values.update(changes)
    return SimpleNamespace(**values)


def test_full_auto_refuses_every_album_route_for_a_part() -> None:
    context = {
        "current_album": "Wheels Of Fire",
        "current_album_artist": _CREAM,
        "current_date": "1968-06-14",
    }
    unmarked = _candidate(_FRESH.replace(f"; {ALBUM_PART_MARKER}", ""))
    assert _full_auto_candidate_has_canonical_original_release(unmarked, **context)

    marked = _candidate()
    assert not _full_auto_candidate_has_canonical_original_release(marked, **context)
    evidence = [
        SimpleNamespace(kind="original_album_web_search", supports=True, source="Apple", summary="")
    ]
    assert not _catalog_album_evidence_is_sufficient(
        marked,  # type: ignore[arg-type]
        evidence,
        current_artist=_CREAM,
        current_album="Wheels of Fire: In the Studio",
        local_seconds=251.5,
    )
    assert (
        _full_auto_same_album_original_date(
            marked,  # type: ignore[arg-type]
            current_album="Wheels of Fire: In the Studio",
            current_album_artist=_CREAM,
            current_date="1998",
        )
        is None
    )


# ---- resolver 26: only runs the rules can change are researched again ---------------------------

_SAVED = (
    f"Deep Research ({ORIGINAL_ALBUM_VERIFICATION_MARKER}), canonical primary Album release "
    f"context. Human review remains required. {PRECISION_GUARDS_POLICY_MARKER}. "
    f"{LATER_ALBUM_GUARDS_POLICY_MARKER}. {EARLIER_ALBUM_GUARDS_POLICY_MARKER}. "
    f"{STANDARD_EDITION_BONUS_POLICY_MARKER}. {ALBUM_BEFORE_SINGLE_POLICY_MARKER}. "
    f"{HITS_COLLECTION_POLICY_MARKER}."
)


def _saved(
    album: str, date: str, group: str, summary: str = _SAVED, **changes: object
) -> SimpleNamespace:
    values: dict[str, object] = {
        "provider": "musicbrainz-deep-research",
        "album": album,
        "title": "Miss Independent",
        "artist": _KELLY,
        "release_group_id": group,
        "original_release_date": date,
        "release_date": date,
        "query_summary": summary,
        "release_disc_number": 1,
        "release_track_total": 14,
        "status": "proposed",
        "confidence_score": 0.99,
        "recording_confidence_score": 0.99,
        "release_confidence_score": 0.49,
    }
    values.update(changes)
    return SimpleNamespace(**values)


def _with(summary: str, marker: str) -> str:
    return summary.replace(". Human review", f"; {marker}. Human review", 1)


def test_resolver_26_repeats_only_runs_the_rules_can_change() -> None:
    # 0.7.32 bumped it to 27 (test_v0732_official_first_release.py).
    # 0.7.33 bumped it to 28 (test_v0733_tagged_live_album.py).
    # 0.7.73 bumped it to 29 (test_v0773_album_choice_rules.py).
    assert DEEP_RESEARCH_RESOLVER_VERSION == "42-identification-fixes"
    breakaway = [_saved("Breakaway", "2003", "0d0ddce6") for _ in range(3)]
    troggs = [
        _saved("Wild Thing", "1966", "32838886"),
        _saved("From Nowhere", "1966", "230618d5", _with(_SAVED, DATE_PRECISION_REDUCED_MARKER)),
    ]
    part = [_saved("Wheels of Fire: In the Studio", "1968", "ebd3f09d")]
    for run in (breakaway, troggs, part):
        assert same_year_albums_may_change(run)
        assert settled_deep_research_resolver_versions(240.0, 239.2, run) == (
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
            "27-official-first-release",
            "26-same-year-albums",
        )
    assert year_only_album_may_change(breakaway[0])
    assert album_part_may_change(part[0])

    lone = [_saved("Breakaway", "2003", "0d0ddce6"), _saved("Breakaway", "2004-11-30", "0d0ddce6")]
    unchanged = [
        lone,
        # Another year's album beside it.
        [_saved("Breakaway", "2003", "0d0ddce6"), _saved("My December", "2007", "december")],
        # A precise date, or a year a catalog reduced from a precise group date.
        [_saved("Thankful", "2003-04-15", "26af8334") for _ in range(3)],
        [
            _saved("Thankful", "2003", "26af8334", _with(_SAVED, DATE_PRECISION_REDUCED_MARKER))
            for _ in range(3)
        ],
        # Stamped, not an act's album, or not Deep Research.
        [
            _saved("Breakaway", "2003", "0d0ddce6", f"{_SAVED} {SAME_YEAR_ALBUM_POLICY_MARKER}.")
            for _ in range(3)
        ],
        [
            _saved("Miss Independent", "2003", "single", _with(_SAVED, ORIGINAL_SINGLE_MARKER))
            for _ in range(3)
        ],
        [_saved("The Film: Music From", "2003", "va", _with(_SAVED, VA_ORIGINAL_MARKER))],
        [
            _saved("Breakaway", "2003", "0d0ddce6", provider="acoustid+musicbrainz")
            for _ in range(3)
        ],
    ]
    for run in unchanged:
        assert not same_year_albums_may_change(run), run[0].album
        assert settled_deep_research_resolver_versions(240.0, 239.2, _album_choice_ran(run)) == (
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
            "27-official-first-release",
            "26-same-year-albums",
            "25-hits-collection",
            "24-album-before-single",
            "23-standard-edition-bonus",
            "22-earlier-album-same-song",
            "21-later-album-guards",
            "20-decoded-duration",
            "19-duration-priority",
        )


def test_research_stamps_the_rules() -> None:
    proposal = research.CandidateProposal(
        provider="musicbrainz-deep-research",
        provider_recording_id="e3edd3a2",
        provider_release_id="245f7ca2",
        title="Miss Independent",
        artist=_KELLY,
        album="Thankful",
        release_group_id="26af8334",
        release_date="2003-04-15",
        original_release_date="2003-04-15",
        edition="CA · Official",
        source_url=None,
        confidence_score=0.99,
        rank=1,
        query_summary=_SAVED.split(" Human review")[0] + " Human review remains required.",
        retrieved_at=_NOW,
    )
    ranked = _ranked_proposal(proposal, 1, 0.0)
    assert ranked.query_summary.endswith(
        f" {HITS_COLLECTION_POLICY_MARKER}. {SAME_YEAR_ALBUM_POLICY_MARKER}."
        f" {OFFICIAL_FIRST_RELEASE_POLICY_MARKER}."
        f" {TAGGED_LIVE_ALBUM_POLICY_MARKER}."
        f" {ALBUM_CHOICE_POLICY_MARKER}."
        f" {RELEASE_RULES_POLICY_MARKER}. {ACCURACY_ENGINE_POLICY_MARKER}."
    )
    assert not same_year_albums_may_change([ranked, ranked, ranked])


def _library(
    monkeypatch: pytest.MonkeyPatch, run: list[Any], decision: object | None = None
) -> LibraryProcessingService:
    class Review:
        def __init__(self, _session: object) -> None:
            pass

        def list_current_candidates(self, _path: Path, *, limit: int) -> tuple[object, ...]:
            return tuple(run[:limit])

        def get_latest_decision(self, _path: Path) -> object | None:
            return decision

    class Work:
        def __init__(self, _session: object) -> None:
            pass

        def current_run_discogs_answers(self, _record_id: int) -> tuple[object, ...]:
            # 0.7.79: the run's stored Discogs catalog answers (none here).
            return ()

        def current_run_is_settled_research(
            self, _record_id: int, *, resolver_version: str, scoring_policy_version: str
        ) -> bool:
            return resolver_version == "25-hits-collection"

    monkeypatch.setattr(processing, "IdentificationReviewRepository", Review)
    monkeypatch.setattr(processing, "IdentificationWorkRepository", Work)
    monkeypatch.setattr(processing, "_candidate_has_unreviewed_metadata_changes", lambda *_: False)
    service = LibraryProcessingService(
        session_factory=lambda: nullcontext(object()),  # type: ignore[arg-type]
        fingerprint=object(),  # type: ignore[arg-type]
        identification_factory=lambda: None,  # type: ignore[arg-type,return-value]
        deep_research_factory=lambda: None,  # type: ignore[arg-type,return-value]
        deep_research_policy_version="deep-v12-earliest_album-primary_only-feat",
    )
    monkeypatch.setattr(service, "_provider_retry_is_due", lambda _record: True)
    return service


def _record(tmp_path: Path, state: IdentificationState) -> Any:
    return SimpleNamespace(
        id=1,
        path=tmp_path / "Kelly Clarkson - Miss Independent.mp3",
        candidate_count=3,
        identification_state=state,
        review_state=ReviewState.REQUIRED,
        confidence_score=0.99,
        album="Totally Hits 2003",
        album_artist="Various Artists",
        artist=_KELLY,
        title="Miss Independent",
        duration_seconds=213.6,
        fingerprint_duration_seconds=213.6,
    )


@pytest.mark.parametrize("state", [IdentificationState.AMBIGUOUS, IdentificationState.IDENTIFIED])
def test_library_processing_researches_a_changed_run_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, state: IdentificationState
) -> None:
    record = _record(tmp_path, state)
    run = [_saved("Breakaway", "2003", "0d0ddce6") for _ in range(3)]

    service = _library(monkeypatch, run)
    assert service._research_is_settled(record) is False
    assert service._needs_deep_research(record) is True

    stamped = [
        _saved("Thankful", "2003-04-15", "26af8334", f"{_SAVED} {SAME_YEAR_ALBUM_POLICY_MARKER}.")
    ]
    settled = _library(monkeypatch, stamped)
    assert settled._research_is_settled(record) is True  # resolver 25 still settles it
    assert settled._needs_deep_research(record) is False

    lone = _library(monkeypatch, [_saved("Breakaway", "2003", "0d0ddce6")])
    assert lone._research_is_settled(record) is True
    assert lone._needs_deep_research(record) is False

    if state is IdentificationState.IDENTIFIED:
        # A reviewer's decision stays authoritative.
        manual = _library(
            monkeypatch, run, decision=SimpleNamespace(origin="manual", decision="approved")
        )
        assert manual._needs_deep_research(record) is False


def test_a_copys_year_only_album_needs_the_stamp_where_the_rules_could_change_it() -> None:
    inventory = SimpleNamespace(
        path=Path("Kelly Clarkson - Miss Independent.mp3"),
        title="Miss Independent",
        artist=_KELLY,
        album="Totally Hits 2003",
        album_artist="Various Artists",
    )

    def copy(release_id: str, summary: str) -> Any:
        return SimpleNamespace(
            provider="musicbrainz-deep-research",
            provider_recording_id="e3edd3a2",
            provider_release_id=release_id,
            release_group_id="0d0ddce6",
            title="Miss Independent",
            artist=_KELLY,
            album="Breakaway",
            confidence_score=0.99,
            recording_confidence_score=0.99,
            release_confidence_score=0.49,
            query_summary=summary,
            edition="US · Official",
            release_date="2003",
            original_release_date="2003",
            source_url=None,
            rank=1,
            retrieved_at=_NOW,
            genre=None,
            composer=None,
            producer=None,
            publisher=None,
        )

    old = [copy(release_id, _SAVED) for release_id in ("4b50f8e8", "1a405c84", "5e041bc5")]
    assert not research._retained_fingerprint_proposals(inventory, old, scope="audio_cohort")
    # One saved edition alone shows nothing the rules could change.
    ((_score, _rank, alone),) = research._retained_fingerprint_proposals(
        inventory, old[:1], scope="audio_cohort"
    )
    assert alone.query_summary.endswith(
        f" {SAME_YEAR_ALBUM_POLICY_MARKER}. {OFFICIAL_FIRST_RELEASE_POLICY_MARKER}."
        f" {TAGGED_LIVE_ALBUM_POLICY_MARKER}."
    )
    stamped = [
        copy(release_id, f"{_SAVED} {SAME_YEAR_ALBUM_POLICY_MARKER}.")
        for release_id in ("4b50f8e8", "1a405c84", "5e041bc5")
    ]
    assert len(research._retained_fingerprint_proposals(inventory, stamped, scope="audio_cohort"))
