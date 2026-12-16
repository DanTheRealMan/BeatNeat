"""v0.7.32 official first-release dates and same-length sibling recordings (resolver 27).

From a review of research proposals (research on v0.7.31, resolver 26):

Task A. Ne-Yo "So Sick", "Sexy Love" and "When You're Mad" were proposed for "In My Own Words"
dated "2005". MusicBrainz release group e197ccf5 has its first release date "2005" only because of
fdaae815 "In My Own Words (Album Sampler)", status Promotion; every official release is
2006-02-27 (GB) or 2006-02-28 (US), and the candidate's own edition eefc3bc4 is 2006-02-27. The
sampler does not carry "Sexy Love", so only the group's official releases can tell.

Task B. "Dwight Twilley Band - I'm On Fire-Copy(1).mp3" (Poptopia!, 1997, 197.9 s) went strong for
"The Great Lost Twilley Album" (1993). Research opened recording aff79ca0 (198.0 s, only on that
outtakes album) and stopped; recording e669499e (197.96 s, same act and title) is on "Sincerely"
(1976). Perry Como "The Christmas Song" stays on "Around the Christmas Tree" (1953): recording
412e5c33 is on the file's own 1956 album too, and his other recordings of it are another length.

Every case is synthetic catalog data shaped like the production cache; no provider is contacted.
"""

from __future__ import annotations

from contextlib import nullcontext
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import text

import beatneat.application.library_processing as processing
from beatneat.application import deep_research_service as research
from beatneat.application.deep_research_service import (
    DEEP_RESEARCH_RESOLVER_VERSION,
    DeepResearchService,
    _ranked_proposal,
    official_first_release_may_change,
    settled_deep_research_resolver_versions,
)
from beatneat.application.identification_service import (
    IdentificationService,
    official_first_release_recording,
)
from beatneat.application.library_processing import LibraryProcessingService
from beatneat.application.release_policy import (
    ACCURACY_ENGINE_POLICY_MARKER,
    ALBUM_BEFORE_SINGLE_POLICY_MARKER,
    ALBUM_CHOICE_POLICY_MARKER,
    EARLIER_ALBUM_GUARDS_POLICY_MARKER,
    EARLIER_ALBUM_SAME_SONG_MARKER,
    HITS_COLLECTION_POLICY_MARKER,
    LATER_ALBUM_GUARDS_POLICY_MARKER,
    OFFICIAL_FIRST_RELEASE_MARKER,
    OFFICIAL_FIRST_RELEASE_POLICY_MARKER,
    ORIGINAL_ALBUM_VERIFICATION_MARKER,
    ORIGINAL_SINGLE_MARKER,
    PRECISION_GUARDS_POLICY_MARKER,
    RELEASE_RULES_POLICY_MARKER,
    SAME_YEAR_ALBUM_POLICY_MARKER,
    SIBLING_RECORDING_LEAD_SOURCE,
    STANDARD_EDITION_BONUS_POLICY_MARKER,
    TAGGED_LIVE_ALBUM_POLICY_MARKER,
    official_date_unverified_groups,
    rank_release_contexts,
    recording_only_on_late_editions,
    with_official_first_release_dates,
)
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.repositories import InventoryRepository, ProviderCacheRecord
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import CandidateRecord
from beatneat.domain.pipeline import IdentificationState, ReviewState
from beatneat.providers.acoustid import AcoustIdLookup, AcoustIdMatch
from beatneat.providers.http import HttpRequest, ProviderHttpError
from beatneat.providers.musicbrainz import (
    MusicBrainzGateway,
    MusicBrainzRecording,
    MusicBrainzRelease,
    MusicBrainzSearchHit,
)

_NOW = datetime(2026, 10, 1, tzinfo=UTC)
_NE_YO = "Ne\N{HYPHEN}Yo"
_IN_MY_OWN_WORDS = "e197ccf5-96fc-3f99-bbcc-8d33be9bd498"


# ---- synthetic catalog --------------------------------------------------------------------------


def _release(
    release_id: str,
    title: str,
    date: str | None,
    *,
    group: str,
    group_date: str | None,
    artist: str = _NE_YO,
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
    artist: str = _NE_YO,
    length_ms: int | None = 220_453,
) -> MusicBrainzRecording:
    return MusicBrainzRecording(recording_id, title, artist, length_ms, releases, _NOW, False)


def _own_words(release_id: str, date: str | None, country: str = "US") -> MusicBrainzRelease:
    return _release(
        release_id, "In My Own Words", date, group=_IN_MY_OWN_WORDS, group_date="2005",
        country=country,
    )  # fmt: skip


# The production dossier of 58108281 "Sexy Love", shortened. The promotional "Album Sampler"
# (fdaae815) that dates the group "2005" does not carry the song.
_SEXY_LOVE = _recording(
    "58108281-e67f-4549-b878-696b5f673876",
    "Sexy Love",
    _own_words("eefc3bc4-637c-4789-b6bd-6563c849284e", "2006-02-27", "GB"),
    _own_words("328191ce-ea50-443c-abd2-d1bb4d7d9109", "2006-02-28"),
    _own_words("6b4de8a2-42f3-4c9f-9f14-464150666169", "2006-02-28"),
    _own_words("daedba15-d8fe-4ef5-a521-334c001e66ae", "2007-01-17", "JP"),
    _own_words("d5e710af-6362-4c1f-a5b0-8f02fd3d789f", None),
    _release(
        "19285a91-e5f2-4483-ab00-3d20aa4269ca", "Now That\N{RIGHT SINGLE QUOTATION MARK}s What I "
        "Call Music! 44", "2006", group="1b51b27a-aa69-4680-97d0-37df625110ef", group_date="2006",
        artist="Various Artists", country="ZA", secondary=("Compilation",),
    ),
    _release(
        "9008357c-78e3-4f6d-9548-cb35aa034715", "Sexy Love", "2006",
        group="75b70dba-8830-381a-9e19-5bfd44668dd3", group_date="2006-06-26", country="GB",
        status="Promotion", primary="Single",
    ),
)  # fmt: skip


# ---- Task A: the rule ---------------------------------------------------------------------------


def test_a_group_dated_before_every_edition_of_the_recording_is_unverified() -> None:
    assert official_date_unverified_groups(_SEXY_LOVE.releases, recording_artist=_NE_YO) == (
        _IN_MY_OWN_WORDS,
    )


def test_a_group_the_recordings_own_edition_dates_is_proven() -> None:
    proven = (
        _own_words("a", "2005-11-01"),
        _own_words("b", "2006-02-27", "GB"),
    )
    assert official_date_unverified_groups(proven, recording_artist=_NE_YO) == ()
    # A year-only group date is not clearly earlier than a precise date of its year.
    same_year = (
        _release("c", "Album", "2006-02-27", group="g", group_date="2006"),
        _release("d", "Album", "2006-03-01", group="g", group_date="2006"),
    )
    assert official_date_unverified_groups(same_year, recording_artist=_NE_YO) == ()


def test_only_groups_research_can_propose_are_read_albums_first() -> None:
    releases = (
        # The act's single, dated by a promotional CD before its retail edition.
        _release("s1", "Sexy Love", "2006-06-26", group="single", group_date="2006-05",
                 primary="Single"),
        _own_words("a1", "2006-02-27", "GB"),
        # A compilation whose earliest edition lacks the song: not a proposal while the act has
        # an album or a single of the song.
        _release("v1", "Hits", "2007", group="va", group_date="2006", artist="Various Artists",
                 secondary=("Compilation",)),
        # Only promotional editions of the recording: nothing official to compare.
        _release("p1", "Promo Only", "2006-06", group="promo", group_date="2006-05",
                 artist="Various Artists", status="Promotion", secondary=("Compilation",)),
    )  # fmt: skip
    assert official_date_unverified_groups(releases, recording_artist=_NE_YO) == (
        _IN_MY_OWN_WORDS,
        "single",
    )
    # A recording without an album or single of its act reads its soundtrack or compilation.
    va_only = releases[2:]
    assert official_date_unverified_groups(va_only, recording_artist=_NE_YO) == ("va",)


def test_the_official_date_replaces_a_promotional_one() -> None:
    dated = with_official_first_release_dates(_SEXY_LOVE.releases, {_IN_MY_OWN_WORDS: "2006-02-27"})
    own_words = [item for item in dated if item.release_group_id == _IN_MY_OWN_WORDS]
    assert {item.release_group_first_release_date for item in own_words} == {"2006-02-27"}
    others = [item for item in dated if item.release_group_id != _IN_MY_OWN_WORDS]
    assert others == [item for item in _SEXY_LOVE.releases if item in others]
    # The recording's own official edition when it is earlier than the browse says.
    earlier_own = with_official_first_release_dates(
        (_own_words("x", "2006-01-15"),), {_IN_MY_OWN_WORDS: "2006-02-27"}
    )
    assert earlier_own[0].release_group_first_release_date == "2006-01-15"


@pytest.mark.parametrize("official", [None, "2005", "2005-12-01", "2004"])
def test_a_group_without_a_later_official_date_keeps_musicbrainzs(official: str | None) -> None:
    dated = with_official_first_release_dates(
        _SEXY_LOVE.releases, {} if official is None else {_IN_MY_OWN_WORDS: official}
    )
    assert dated is _SEXY_LOVE.releases


def test_the_earliest_album_comparison_uses_the_official_dates() -> None:
    """An album a promotional edition dates first no longer ranks before an earlier album."""

    promoted = _release("a", "Promoted Album", "2006-03-01", group="promoted", group_date="2004-10")
    earlier = _release("b", "Earlier Album", "2005-11-01", group="earlier", group_date="2005-11-01")
    releases = (promoted, earlier)

    def first(items: tuple[MusicBrainzRelease, ...]) -> str | None:
        ranked = rank_release_contexts(
            items, policy="earliest_album", current_album=None, recording_artist=_NE_YO
        )
        return ranked[0].release.release_group_title

    assert first(releases) == "Promoted Album"
    assert first(with_official_first_release_dates(releases, {"promoted": "2006-03-01"})) == (
        "Earlier Album"
    )
    # A promotional date years before the album made it a "later edition only" album.
    early_promo = _release("c", "Album", "2006-03-01", group="early", group_date="2003")
    assert recording_only_on_late_editions(early_promo, releases=(early_promo,))
    (dated,) = with_official_first_release_dates((early_promo,), {"early": "2006-03-01"})
    assert not recording_only_on_late_editions(dated, releases=(dated,))


# ---- Task A: the gateway ------------------------------------------------------------------------


class _Http:
    requests_per_second = 1.0

    def __init__(self, *responses: dict[str, object]) -> None:
        self.responses = list(responses)
        self.requests: list[HttpRequest] = []

    def request_json(self, request: HttpRequest) -> dict[str, object]:
        self.requests.append(request)
        return self.responses.pop(0)


class _Cache:
    def __init__(self) -> None:
        self.records: dict[tuple[str, str], ProviderCacheRecord] = {}

    def get(
        self, *, provider: str, key: str, now: datetime | None = None
    ) -> ProviderCacheRecord | None:
        del now
        return self.records.get((provider, key))

    def upsert(
        self,
        *,
        provider: str,
        key: str,
        payload: dict[str, object],
        retrieved_at: datetime | None = None,
        expires_at: datetime | None = None,
        **_unused: Any,
    ) -> ProviderCacheRecord:
        record = ProviderCacheRecord(
            provider=provider,
            key=key,
            payload=payload,
            retrieved_at=retrieved_at or _NOW,
            expires_at=expires_at,
        )
        self.records[(provider, key)] = record
        return record


def _edition(release_id: str, date: str | None, *, tracks: bool = True) -> dict[str, object]:
    return {
        "id": release_id,
        "date": date,
        "country": "US",
        "media": [
            {
                "position": 1,
                "track-count": 1,
                "tracks": [
                    {
                        "position": 10,
                        "title": "Sexy Love",
                        "recording": {"id": "58108281-e67f-4549-b878-696b5f673876"},
                    }
                ]
                if tracks
                else [],
            }
        ],
    }


def test_the_gateway_reads_the_groups_earliest_official_release_once() -> None:
    # MusicBrainz browses the official releases in no date order; one has no tracklist.
    page = {
        "release-count": 4,
        "releases": [
            _edition("328191ce-ea50-443c-abd2-d1bb4d7d9109", "2006-02-28"),
            _edition("ceba4be5-240e-474b-9824-1ef3794a5768", "2021-02-26"),
            _edition("eefc3bc4-637c-4789-b6bd-6563c849284e", "2006-02-27", tracks=False),
            _edition("d5e710af-6362-4c1f-a5b0-8f02fd3d789f", None),
        ],
    }
    http = _Http(page)
    cache = _Cache()
    gateway = MusicBrainzGateway(http_client=http, cache=cache, now=lambda: _NOW)  # type: ignore[arg-type]

    assert gateway.release_group_official_first_release_date(_IN_MY_OWN_WORDS) == "2006-02-27"
    assert gateway.release_group_official_first_release_date(_IN_MY_OWN_WORDS) == "2006-02-27"
    # The same page serves the editions reader: one request in all.
    assert len(gateway.release_group_editions(_IN_MY_OWN_WORDS)) == 3
    assert len(http.requests) == 1
    assert "status=official" in http.requests[0].url
    assert ("musicbrainz", f"release-group-official-first-date:v1:{_IN_MY_OWN_WORDS}") in (
        cache.records
    )


def test_a_year_only_official_date_comes_after_the_dated_ones_of_its_year() -> None:
    page = {"release-count": 2, "releases": [_edition("a" * 8 + "-0000-4000-8000-" + "0" * 12,
                                                      "2006"),
                                             _edition("b" * 8 + "-0000-4000-8000-" + "0" * 12,
                                                      "2006-02-27")]}  # fmt: skip
    gateway = MusicBrainzGateway(http_client=_Http(page), cache=_Cache(), now=lambda: _NOW)  # type: ignore[arg-type]
    assert gateway.release_group_official_first_release_date(_IN_MY_OWN_WORDS) == "2006-02-27"


def test_an_incomplete_or_undated_browse_tells_nothing() -> None:
    big = {
        "release-count": 130,
        "releases": [_edition("eefc3bc4-637c-4789-b6bd-6563c849284e", "2006-02-27")],
    }
    gateway = MusicBrainzGateway(
        http_client=_Http(big, big, big, big),  # type: ignore[arg-type]
        cache=_Cache(),
        now=lambda: _NOW,
    )
    assert gateway.release_group_official_first_release_date(_IN_MY_OWN_WORDS) is None
    undated = {"release-count": 1, "releases": [_edition("d5e710af-6362-4c1f-a5b0-8f02fd3d789f",
                                                         None)]}  # fmt: skip
    gateway = MusicBrainzGateway(http_client=_Http(undated), cache=_Cache(), now=lambda: _NOW)  # type: ignore[arg-type]
    assert gateway.release_group_official_first_release_date(_IN_MY_OWN_WORDS) is None


# ---- Task A: research ---------------------------------------------------------------------------


class _Catalog:
    """MusicBrainz stand-in. Search returns ``hits``; any recording is opened."""

    def __init__(
        self,
        hits: tuple[MusicBrainzSearchHit, ...],
        *recordings: MusicBrainzRecording,
        official: dict[str, str | None] | None = None,
        failing: frozenset[str] = frozenset(),
    ) -> None:
        self._hits = hits
        self._recordings = {item.recording_id: item for item in recordings}
        self._official = official
        self._failing = failing
        self.lookups: list[str] = []
        self.official_reads: list[str] = []

    def search_recordings(self, **_kwargs: object) -> tuple[MusicBrainzSearchHit, ...]:
        return self._hits

    def recording(self, recording_id: str, **_kwargs: object) -> MusicBrainzRecording:
        self.lookups.append(recording_id)
        return self._recordings[recording_id]

    def __getattr__(self, name: str) -> Any:
        if name == "release_group_official_first_release_date" and self._official is not None:
            return self._official_date
        raise AttributeError(name)

    def _official_date(self, group_id: str, **_kwargs: object) -> str | None:
        self.official_reads.append(group_id)
        if group_id in self._failing:
            raise ProviderHttpError("MusicBrainz is unavailable.", status=503, retryable=False)
        assert self._official is not None
        return self._official.get(group_id)


def replace_dates(candidate: Any, original: str, edition: str) -> Any:
    return replace(candidate, original_release_date=original, release_date=edition)


def _hit(
    recording: MusicBrainzRecording, *, hint: bool = True, score: float = 1.0
) -> MusicBrainzSearchHit:
    return MusicBrainzSearchHit(
        recording.recording_id,
        recording.title,
        recording.artist_credit,
        recording.duration_ms,
        score,
        _NOW,
        False,
        original_album_hint=hint,
    )


def _database(tmp_path: Path) -> SessionFactory:
    return create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


def _inventory(
    factory: SessionFactory,
    path: Path,
    *,
    title: str,
    artist: str,
    album: str,
    date: str,
    seconds: float,
) -> None:
    with factory() as session:
        repository = InventoryRepository(session)
        inventory = repository.upsert_discovered_file(
            path=path, size_bytes=4096, modified_time_ns=1, status="ok"
        )
        repository.mark_inspected(
            path=path, status="ok", error_message=None, title=title, artist=artist, album=album,
            album_artist="Various Artists", track_number=None, track_total=None, disc_number=None,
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


def _research(
    tmp_path: Path,
    catalog: _Catalog,
    *,
    title: str,
    artist: str,
    album: str = "Now That's What I Call Music! 22",
    date: str = "2006",
    seconds: float,
) -> list[CandidateRecord]:
    path = tmp_path / f"{artist} - {title}.mp3"
    factory = _database(tmp_path)
    _inventory(factory, path, title=title, artist=artist, album=album, date=date, seconds=seconds)
    DeepResearchService(session_factory=factory, musicbrainz=catalog, now=lambda: _NOW).identify(
        path
    )
    with factory() as session:
        return IdentificationReviewRepository(session).list_current_candidates(path, limit=10)


def _research_sexy_love(tmp_path: Path, catalog: _Catalog) -> list[CandidateRecord]:
    return _research(tmp_path, catalog, title="Sexy Love", artist="Ne-Yo", seconds=220.4)


def test_research_dates_in_my_own_words_by_its_official_release(tmp_path: Path) -> None:
    catalog = _Catalog((_hit(_SEXY_LOVE),), _SEXY_LOVE, official={_IN_MY_OWN_WORDS: "2006-02-27"})

    candidates = _research_sexy_love(tmp_path, catalog)

    top = candidates[0]
    assert top.album == "In My Own Words"
    # The official year; no catalog was asked to corroborate the month and day.
    assert top.original_release_date == "2006"
    assert top.release_date == "2006-02-27"
    assert OFFICIAL_FIRST_RELEASE_MARKER in top.query_summary
    assert top.query_summary.endswith(
        f" {OFFICIAL_FIRST_RELEASE_POLICY_MARKER}. {TAGGED_LIVE_ALBUM_POLICY_MARKER}."
        f" {ALBUM_CHOICE_POLICY_MARKER}."
        f" {RELEASE_RULES_POLICY_MARKER}. {ACCURACY_ENGINE_POLICY_MARKER}."
    )
    assert not any(item.original_release_date == "2005" for item in candidates)
    # One read, of the one group MusicBrainz dates before the recording's editions.
    assert catalog.official_reads == [_IN_MY_OWN_WORDS]
    with _database(tmp_path)() as session:
        dossier = IdentificationReviewRepository(session).get_dossier(top.id)
    assert dossier is not None
    chronology = next(item for item in dossier.evidence if item.kind == "release_chronology")
    assert "release-group first release 2006-02-27" in chronology.summary
    assert "MusicBrainz dates the group 2005 by a release that is not official" in (
        chronology.summary
    )
    assert not official_first_release_may_change(top)


@pytest.mark.parametrize(
    ("official", "failing"),
    [({}, frozenset()), ({}, frozenset({_IN_MY_OWN_WORDS})), (None, frozenset())],
)
def test_without_an_official_date_musicbrainzs_date_stands(
    tmp_path: Path, official: dict[str, str | None] | None, failing: frozenset[str]
) -> None:
    """No dated official release, a failed read, or a gateway without the reader."""

    catalog = _Catalog((_hit(_SEXY_LOVE),), _SEXY_LOVE, official=official, failing=failing)

    candidates = _research_sexy_love(tmp_path, catalog)

    assert candidates[0].album == "In My Own Words"
    assert candidates[0].original_release_date == "2005"
    assert OFFICIAL_FIRST_RELEASE_MARKER not in candidates[0].query_summary


def test_an_album_whose_editions_prove_its_date_costs_no_read(tmp_path: Path) -> None:
    proven = _recording(
        "58108281-e67f-4549-b878-696b5f673876",
        "Sexy Love",
        _release("a", "In My Own Words", "2006-02-27", group=_IN_MY_OWN_WORDS,
                 group_date="2006-02-27", country="GB"),
    )  # fmt: skip
    catalog = _Catalog((_hit(proven),), proven, official={})

    candidates = _research_sexy_love(tmp_path, catalog)

    assert candidates[0].original_release_date == "2006"
    assert catalog.official_reads == []


# ---- Task A: AcoustID identification ------------------------------------------------------------


class _AcoustId:
    def lookup(self, **_kwargs: object) -> AcoustIdLookup:
        return AcoustIdLookup(
            matches=(
                AcoustIdMatch(
                    acoustid_id="aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee",
                    score=0.95,
                    recording_ids=(_SEXY_LOVE.recording_id,),
                ),
            ),
            retrieved_at=_NOW,
            from_cache=False,
        )


def test_acoustid_identification_dates_the_album_the_same_way(tmp_path: Path) -> None:
    path = tmp_path / "Ne-Yo - Sexy Love.mp3"
    factory = _database(tmp_path)
    _inventory(
        factory, path, title="Sexy Love", artist="Ne-Yo", album="Hits 2006", date="2006",
        seconds=220.4,
    )  # fmt: skip
    catalog = _Catalog((), _SEXY_LOVE, official={_IN_MY_OWN_WORDS: "2006-02-27"})

    IdentificationService(
        session_factory=factory, acoustid=_AcoustId(), musicbrainz=catalog, now=lambda: _NOW
    ).identify(path)

    with factory() as session:
        candidates = IdentificationReviewRepository(session).list_current_candidates(path, limit=10)
        stored = session.execute(
            text(
                "select mp3_cleaner_document(payload) from provider_results "
                "where result_kind = 'recording'"
            )
        ).scalar_one()
    assert candidates[0].album == "In My Own Words"
    assert candidates[0].original_release_date == "2006-02-27"
    assert OFFICIAL_FIRST_RELEASE_MARKER in candidates[0].query_summary
    assert catalog.official_reads == [_IN_MY_OWN_WORDS]
    # The stored dossier is what MusicBrainz returned.
    assert '"2005"' in stored


def test_the_shared_helper_reads_each_group_once_per_run() -> None:
    reads: dict[str, str | None] = {}
    corrections: dict[str, tuple[str, str]] = {}
    asked: list[str] = []

    def read(group_id: str) -> str | None:
        asked.append(group_id)
        return "2006-02-27"

    first = official_first_release_recording(_SEXY_LOVE, read, reads=reads, corrections=corrections)
    again = official_first_release_recording(_SEXY_LOVE, read, reads=reads, corrections=corrections)
    assert asked == [_IN_MY_OWN_WORDS]
    assert corrections == {_IN_MY_OWN_WORDS: ("2005", "2006-02-27")}
    assert first.releases == again.releases
    assert first.releases[0].release_group_first_release_date == "2006-02-27"
    assert _SEXY_LOVE.releases[0].release_group_first_release_date == "2005"


# ---- Task B: same-length sibling recordings -----------------------------------------------------

_TWILLEY = "Dwight Twilley Band"


def _twilley(recording_id: str, length_ms: int | None, *releases: MusicBrainzRelease) -> Any:
    return _recording(recording_id, "I'm on Fire", *releases, artist=_TWILLEY, length_ms=length_ms)


_LOST_ALBUM = _release(
    "b0c5106c-e8ce-4cd5-b429-92b5596d5664", "The Great Lost Twilley Album", "1993",
    group="768a5585-0f23-384d-8241-bc3c83685f6e", group_date="1993", artist=_TWILLEY,
)  # fmt: skip
_OUTTAKE = _twilley("aff79ca0-b594-4548-8fe3-28d4b1d68f15", 198_000, _LOST_ALBUM)
_SINCERELY = _twilley(
    "e669499e-ee5d-4f07-96ae-9b590a6dc545",
    197_960,
    _release("51ce4e1c-0000-4000-8000-000000000001", "Sincerely", "1976", group="sincerely",
             group_date="1976", artist=_TWILLEY),
    _release("51ce4e1c-0000-4000-8000-000000000002", "Sincerely", "1989", group="sincerely",
             group_date="1976", artist=_TWILLEY, country="DE"),
    _release("51ce4e1c-0000-4000-8000-000000000003", "Poptopia! Power Pop Classics of the '70s",
             "1997", group="poptopia", group_date="1997", artist="Various Artists",
             secondary=("Compilation",)),
)  # fmt: skip
# Another recording of the song, one second shorter, only on compilations: no album hint.
_COMPILATION_COPY = _twilley(
    "4baa634e-5540-48c3-85d3-68ce1dfc2496",
    197_000,
    _release("f430057e-0000-4000-8000-000000000001", "70's Greatest Rock Hits, Volume 4", "1991",
             group="greatest", group_date="1991", artist="Various Artists",
             secondary=("Compilation",)),
)  # fmt: skip


def _research_twilley(tmp_path: Path, catalog: _Catalog) -> list[CandidateRecord]:
    return _research(
        tmp_path,
        catalog,
        title="I'm On Fire",
        artist=_TWILLEY,
        album="Poptopia! Power Pop Classics Of The '70s",
        date="1997",
        seconds=197.9,
    )


def test_research_opens_the_same_length_recording_on_the_earlier_album(tmp_path: Path) -> None:
    catalog = _Catalog(
        (_hit(_OUTTAKE), _hit(_SINCERELY, score=0.99), _hit(_COMPILATION_COPY, hint=False)),
        _OUTTAKE,
        _SINCERELY,
        _COMPILATION_COPY,
    )

    candidates = _research_twilley(tmp_path, catalog)

    assert candidates[0].album == "Sincerely"
    assert candidates[0].original_release_date == "1976"
    assert SIBLING_RECORDING_LEAD_SOURCE in candidates[0].query_summary
    outtakes = next(item for item in candidates if item.album == "The Great Lost Twilley Album")
    assert EARLIER_ALBUM_SAME_SONG_MARKER in outtakes.query_summary
    assert outtakes.confidence_score < candidates[0].confidence_score
    # The research stopped at the outtake; only the same-length album recording is added.
    assert catalog.lookups == [_OUTTAKE.recording_id, _SINCERELY.recording_id]


@pytest.mark.parametrize(
    "sibling",
    [
        # More than two seconds longer.
        _twilley(_SINCERELY.recording_id, 200_100, *_SINCERELY.releases),
        # Unknown length.
        _twilley(_SINCERELY.recording_id, None, *_SINCERELY.releases),
        # Another title, or another act.
        _recording(_SINCERELY.recording_id, "I'm on Fire (live)", *_SINCERELY.releases,
                   artist=_TWILLEY, length_ms=197_960),
        _recording(_SINCERELY.recording_id, "I'm on Fire", *_SINCERELY.releases,
                   artist="Bruce Springsteen", length_ms=197_960),
    ],
)  # fmt: skip
def test_other_recordings_are_not_opened(tmp_path: Path, sibling: MusicBrainzRecording) -> None:
    catalog = _Catalog((_hit(_OUTTAKE), _hit(sibling, score=0.99)), _OUTTAKE, sibling)

    candidates = _research_twilley(tmp_path, catalog)

    assert candidates[0].album == "The Great Lost Twilley Album"
    assert catalog.lookups == [_OUTTAKE.recording_id]


_COMO = "Perry Como"
_AROUND_THE_TREE = _release(
    "2109254c-f19d-4d5c-a564-f87719ebf7c6", "Around the Christmas Tree", "1953",
    group="9a2ec72b-2dbc-4d83-acf2-53160f0b6b22", group_date="1953", artist=_COMO,
)  # fmt: skip
_MERRY_CHRISTMAS_MUSIC = _release(
    "b4762635-0000-4000-8000-000000000001", "Perry Como Sings Merry Christmas Music", "1956",
    group="4756f292", group_date="1956", artist=_COMO, secondary=("Compilation",),
)  # fmt: skip
_CHRISTMAS_SONG = _recording(
    "412e5c33-1569-436c-a91c-dc7a748650ea", "The Christmas Song", _AROUND_THE_TREE,
    _MERRY_CHRISTMAS_MUSIC, artist=_COMO, length_ms=214_773,
)  # fmt: skip


def _christmas_song(recording_id: str, length_ms: int | None, *releases: Any) -> Any:
    return _recording(recording_id, "The Christmas Song", *releases, artist=_COMO,
                      length_ms=length_ms)  # fmt: skip


def _research_christmas_song(tmp_path: Path, catalog: _Catalog) -> list[CandidateRecord]:
    return _research(
        tmp_path,
        catalog,
        title="The Christmas Song",
        artist=_COMO,
        album="Perry Como Sings Merry Christmas Music",
        date="1956",
        seconds=215.6,
    )


def test_the_christmas_song_keeps_around_the_christmas_tree(tmp_path: Path) -> None:
    # His other recordings of the song are 2.3 s shorter or of unknown length.
    later = _release("later", "I Wish It Could Be Christmas Forever", "1982", group="1982",
                     group_date="1982", artist=_COMO)  # fmt: skip
    catalog = _Catalog(
        (
            _hit(_CHRISTMAS_SONG),
            _hit(_christmas_song("007b2705-4d0b-41ad-af9f-49fd65a04138", 212_467, later)),
            _hit(_christmas_song("fa0f4b13-87b4-4281-86dc-6b12150e5aa9", None, later)),
        ),
        _CHRISTMAS_SONG,
    )

    candidates = _research_christmas_song(tmp_path, catalog)

    assert candidates[0].album == "Around the Christmas Tree"
    assert candidates[0].original_release_date == "1953"
    assert catalog.lookups == [_CHRISTMAS_SONG.recording_id]


def test_a_same_length_recording_on_later_albums_changes_nothing(tmp_path: Path) -> None:
    later = _release("later", "I Wish It Could Be Christmas Forever", "1982", group="1982",
                     group_date="1982", artist=_COMO)  # fmt: skip
    sibling = _christmas_song("7e57c0de-0000-4000-8000-000000000001", 214_100, later)
    catalog = _Catalog((_hit(_CHRISTMAS_SONG), _hit(sibling, score=0.99)), _CHRISTMAS_SONG, sibling)

    candidates = _research_christmas_song(tmp_path, catalog)

    assert catalog.lookups == [_CHRISTMAS_SONG.recording_id, sibling.recording_id]
    assert candidates[0].album == "Around the Christmas Tree"
    assert EARLIER_ALBUM_SAME_SONG_MARKER not in candidates[0].query_summary
    christmas_forever = next(
        item for item in candidates if item.album == "I Wish It Could Be Christmas Forever"
    )
    assert EARLIER_ALBUM_SAME_SONG_MARKER in christmas_forever.query_summary


def test_at_most_two_siblings_are_opened_nearest_length_first(tmp_path: Path) -> None:
    # Their IDs sort after the outtake's, so research opens the outtake first, as in production.
    siblings = [
        _twilley(f"fb1b11e{index}-0000-4000-8000-000000000000", length, *_SINCERELY.releases)
        for index, length in enumerate((199_900, 197_950, 197_000))
    ]
    catalog = _Catalog(
        (_hit(_OUTTAKE), *(_hit(item, score=0.99) for item in siblings)), _OUTTAKE, *siblings
    )

    _research_twilley(tmp_path, catalog)

    assert catalog.lookups == [
        _OUTTAKE.recording_id,
        siblings[1].recording_id,
        siblings[2].recording_id,
    ]


# ---- resolver 27 --------------------------------------------------------------------------------

_SAVED = (
    f"Deep Research ({ORIGINAL_ALBUM_VERIFICATION_MARKER}), canonical primary Album release "
    f"context. Human review remains required. {PRECISION_GUARDS_POLICY_MARKER}. "
    f"{LATER_ALBUM_GUARDS_POLICY_MARKER}. {EARLIER_ALBUM_GUARDS_POLICY_MARKER}. "
    f"{STANDARD_EDITION_BONUS_POLICY_MARKER}. {ALBUM_BEFORE_SINGLE_POLICY_MARKER}. "
    f"{HITS_COLLECTION_POLICY_MARKER}. {SAME_YEAR_ALBUM_POLICY_MARKER}."
)


def _saved(
    original: str | None,
    edition: str | None,
    summary: str = _SAVED,
    **changes: object,
) -> SimpleNamespace:
    values: dict[str, object] = {
        "provider": "musicbrainz-deep-research",
        "album": "In My Own Words",
        "title": "Sexy Love",
        "artist": _NE_YO,
        "release_group_id": _IN_MY_OWN_WORDS,
        "original_release_date": original,
        "release_date": edition,
        "query_summary": summary,
        "rank": 1,
        "status": "proposed",
        "confidence_score": 0.99,
        "recording_confidence_score": 0.99,
        "release_confidence_score": 0.49,
    }
    values.update(changes)
    return SimpleNamespace(**values)


_ALL_SETTLED = (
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


def test_resolver_27_repeats_only_runs_whose_leading_date_may_be_promotional() -> None:
    # 0.7.33 bumped it to 28 (test_v0733_tagged_live_album.py).
    # 0.7.73 bumped it to 29 (test_v0773_album_choice_rules.py).
    assert DEEP_RESEARCH_RESOLVER_VERSION == "42-identification-fixes"
    changed = [
        _saved("2005", "2006-02-28"),
        _saved("2000-05-07", "2000-10-24"),
        _saved("2006-01", "2006-03-06"),
    ]
    # An original single: resolver 27's rule applies, and the 0.7.77 release rules (rulings j, n,
    # o) research it again first.
    single = _saved(
        "2005", "2006-02-28", f"{_SAVED}".replace(".", f"; {ORIGINAL_SINGLE_MARKER}.", 1)
    )
    assert official_first_release_may_change(single)
    assert settled_deep_research_resolver_versions(240.0, 239.2, [single]) == (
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
    for candidate in changed:
        assert official_first_release_may_change(candidate)
        assert settled_deep_research_resolver_versions(240.0, 239.2, [candidate]) == (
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
        )
    unchanged = [
        _saved("2006-02-27", "2006-02-27"),
        # Shared precision: "2006" is not earlier than "2006-02-27".
        _saved("2006", "2006-02-27"),
        _saved("1995-12", "1995-12-18"),
        # A later original than the edition (an undated or mis-dated edition) changes nothing.
        _saved("2006-02-27", "2005"),
        _saved(None, "2006-02-27"),
        _saved("2005", None),
        # Stamped, another provider, no album.
        _saved("2005", "2006-02-28", f"{_SAVED} {OFFICIAL_FIRST_RELEASE_POLICY_MARKER}."),
        _saved("2005", "2006-02-28", provider="acoustid+musicbrainz"),
        _saved("2005", "2006-02-28", album=None),
    ]
    for candidate in unchanged:
        assert not official_first_release_may_change(candidate), candidate
        assert settled_deep_research_resolver_versions(240.0, 239.2, [candidate]) == _ALL_SETTLED
    # Only the leading proposal is judged: a lower-ranked album's date ranked it lower anyway.
    run = [_saved("2006-02-27", "2006-02-27"), _saved("2005", "2006-02-28", rank=2)]
    assert settled_deep_research_resolver_versions(240.0, 239.2, run) == _ALL_SETTLED


def test_research_stamps_the_rule() -> None:
    proposal = research.CandidateProposal(
        provider="musicbrainz-deep-research",
        provider_recording_id=_SEXY_LOVE.recording_id,
        provider_release_id="eefc3bc4-637c-4789-b6bd-6563c849284e",
        title="Sexy Love",
        artist=_NE_YO,
        album="In My Own Words",
        release_group_id=_IN_MY_OWN_WORDS,
        release_date="2006-02-27",
        original_release_date="2006-02-27",
        edition="GB · Official",
        source_url=None,
        confidence_score=0.99,
        rank=1,
        query_summary=_SAVED.split(" Human review")[0] + " Human review remains required.",
        retrieved_at=_NOW,
    )
    ranked = _ranked_proposal(proposal, 1, 0.0)
    assert ranked.query_summary.endswith(
        f" {SAME_YEAR_ALBUM_POLICY_MARKER}. {OFFICIAL_FIRST_RELEASE_POLICY_MARKER}."
        f" {TAGGED_LIVE_ALBUM_POLICY_MARKER}."
        f" {ALBUM_CHOICE_POLICY_MARKER}."
        f" {RELEASE_RULES_POLICY_MARKER}. {ACCURACY_ENGINE_POLICY_MARKER}."
    )
    assert not official_first_release_may_change(replace_dates(ranked, "2005", "2006-02-28"))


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
            return resolver_version == "26-same-year-albums"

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
        path=tmp_path / "Ne-Yo - Sexy Love.mp3",
        candidate_count=3,
        identification_state=state,
        review_state=ReviewState.REQUIRED,
        confidence_score=0.99,
        album="Now That's What I Call Music! 22",
        album_artist="Various Artists",
        artist="Ne-Yo",
        title="Sexy Love",
        duration_seconds=220.4,
        fingerprint_duration_seconds=220.4,
    )


@pytest.mark.parametrize("state", [IdentificationState.AMBIGUOUS, IdentificationState.IDENTIFIED])
def test_library_processing_researches_a_changed_run_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, state: IdentificationState
) -> None:
    record = _record(tmp_path, state)

    service = _library(monkeypatch, [_saved("2005", "2006-02-28")])
    assert service._research_is_settled(record) is False
    assert service._needs_deep_research(record) is True

    stamped = [
        _saved("2006-02-27", "2006-02-27", f"{_SAVED} {OFFICIAL_FIRST_RELEASE_POLICY_MARKER}.")
    ]
    settled = _library(monkeypatch, stamped)
    assert settled._research_is_settled(record) is True
    assert settled._needs_deep_research(record) is False

    proven = _library(monkeypatch, [_saved("2006-02-27", "2006-02-27")])
    assert proven._research_is_settled(record) is True  # resolver 26 still settles it
    assert proven._needs_deep_research(record) is False

    if state is IdentificationState.IDENTIFIED:
        # A reviewer's decision stays authoritative.
        manual = _library(
            monkeypatch,
            [_saved("2005", "2006-02-28")],
            decision=SimpleNamespace(origin="manual", decision="approved"),
        )
        assert manual._needs_deep_research(record) is False


def _copy(original: str, edition: str, summary: str) -> Any:
    return SimpleNamespace(
        provider="musicbrainz-deep-research",
        provider_recording_id=_SEXY_LOVE.recording_id,
        provider_release_id="6b4de8a2-42f3-4c9f-9f14-464150666169",
        release_group_id=_IN_MY_OWN_WORDS,
        title="Sexy Love",
        artist=_NE_YO,
        album="In My Own Words",
        confidence_score=0.99,
        recording_confidence_score=0.99,
        release_confidence_score=0.49,
        query_summary=summary,
        edition="US · Official",
        release_date=edition,
        original_release_date=original,
        source_url=None,
        rank=1,
        retrieved_at=_NOW,
        genre=None,
        composer=None,
        producer=None,
        publisher=None,
    )


def test_a_copys_promotional_date_is_researched_again() -> None:
    """Example: the "Sexy Love" proposal with "2005" was a copy's (fingerprint cohort)."""

    inventory = SimpleNamespace(
        path=Path("Ne-Yo - Sexy Love.mp3"),
        title="Sexy Love",
        artist="Ne-Yo",
        album="Now That's What I Call Music! 22",
        album_artist="Various Artists",
    )
    old = [_copy("2005", "2006-02-28", _SAVED)]
    assert not research._retained_fingerprint_proposals(inventory, old, scope="audio_cohort")

    stamped = [
        _copy("2006-02-27", "2006-02-28", f"{_SAVED} {OFFICIAL_FIRST_RELEASE_POLICY_MARKER}.")
    ]
    ((_score, _rank, kept),) = research._retained_fingerprint_proposals(
        inventory, stamped, scope="audio_cohort"
    )
    assert kept.original_release_date == "2006-02-27"
    assert kept.query_summary.endswith(
        f" {SAME_YEAR_ALBUM_POLICY_MARKER}. {OFFICIAL_FIRST_RELEASE_POLICY_MARKER}."
        f" {TAGGED_LIVE_ALBUM_POLICY_MARKER}."
    )


def test_a_reused_proposal_takes_the_official_date_research_read() -> None:
    reused = research.CandidateProposal(
        provider="musicbrainz-deep-research",
        provider_recording_id=_SEXY_LOVE.recording_id,
        provider_release_id="6b4de8a2-42f3-4c9f-9f14-464150666169",
        title="Sexy Love",
        artist=_NE_YO,
        album="In My Own Words",
        release_group_id=_IN_MY_OWN_WORDS,
        release_date="2006-02-28",
        original_release_date="2005",
        edition="US · Official",
        source_url=None,
        confidence_score=1.0,
        rank=1,
        query_summary="Deep Research retained canonical primary Album release context. Human "
        "review remains required.",
        retrieved_at=_NOW,
    )
    official = {_IN_MY_OWN_WORDS: ("2005", "2006-02-27")}

    dated = research._with_official_first_release(reused, official)

    assert dated.original_release_date == "2006-02-27"
    assert dated.query_summary.endswith(
        f"; {OFFICIAL_FIRST_RELEASE_MARKER}. Human review remains required."
    )
    # A saved date as late as the official one, or another group, stays.
    later = research._with_official_first_release(
        replace_dates(reused, "2006-02-27", "2006-02-28"), official
    )
    assert later.original_release_date == "2006-02-27"
    assert OFFICIAL_FIRST_RELEASE_MARKER not in later.query_summary
    assert research._with_official_first_release(reused, {}) is reused


def test_cache_entries_expire_like_the_other_readers() -> None:
    page = {"release-count": 1, "releases": [_edition("eefc3bc4-637c-4789-b6bd-6563c849284e",
                                                      "2006-02-27")]}  # fmt: skip
    cache = _Cache()
    gateway = MusicBrainzGateway(http_client=_Http(page), cache=cache, now=lambda: _NOW)  # type: ignore[arg-type]
    gateway.release_group_official_first_release_date(_IN_MY_OWN_WORDS)
    record = cache.records[
        ("musicbrainz", f"release-group-official-first-date:v1:{_IN_MY_OWN_WORDS}")
    ]
    assert record.payload == {"date": "2006-02-27"}
    assert record.expires_at == _NOW + timedelta(days=30)
