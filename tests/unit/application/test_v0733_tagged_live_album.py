"""v0.7.33: a file tagged with a live album needs its fingerprint for a studio proposal.

From a review of research proposals (research on v0.7.32, resolver 27): The Band "It Makes
No Difference" tagged "The Last Waltz" (1978, the 1976 concert; 410.0 s) went strong on the
full route for "Northern Lights - Southern Cross" (1975): no fingerprint ran, and the studio take's
392.8 s is +17.2 s away, inside the 31.4 s tolerance. The live-source check (0.7.9) read the
album's type only from the opened recordings' releases; the studio recording is not on the
concert album. The other Last Waltz files (#789-#792) were marked only because their fingerprint
opened the live recording. Another case: Jimi Hendrix "Straight Ahead" tagged "Stages" (a live box
set) -> "The Cry of Love" (1971), strong, alike.

Research now asks one cached album search when no opened recording carries the file's own album,
and marks a proposal of another album LIVE_SOURCE_MARKER unless the fingerprint names its
recording; Full Auto keeps the release (the live-source behaviour since 0.7.9). Resolver 28
researches saved proposals of that shape once. Every case is synthetic catalog data shaped like the
production cache; no provider is contacted.
"""

from __future__ import annotations

from contextlib import nullcontext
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
    release_rules_may_change,
    settled_deep_research_resolver_versions,
    tagged_live_album_may_change,
)
from beatneat.application.library_processing import LibraryProcessingService
from beatneat.application.release_policy import (
    ACCURACY_ENGINE_POLICY_MARKER,
    ALBUM_CHOICE_POLICY_MARKER,
    FINGERPRINT_DISAGREES_MARKER,
    FINGERPRINT_LEAD_SOURCE,
    LIVE_SOURCE_MARKER,
    OFFICIAL_FIRST_RELEASE_POLICY_MARKER,
    RELEASE_RULES_POLICY_MARKER,
    TAGGED_LIVE_ALBUM_POLICY_MARKER,
)
from beatneat.automation.service import _full_auto_candidate_has_canonical_original_release
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import CandidateProposal, CandidateRecord
from beatneat.domain.pipeline import IdentificationState, ReviewState
from beatneat.providers.http import ProviderHttpError
from beatneat.providers.musicbrainz import (
    MusicBrainzAlbumSearchHit,
    MusicBrainzRecording,
    MusicBrainzRelease,
    MusicBrainzSearchHit,
)

_NOW = datetime(2026, 10, 1, tzinfo=UTC)
_BAND = "The Band"
_EN_DASH = "\N{EN DASH}"
_NORTHERN_LIGHTS = f"Northern Lights {_EN_DASH} Southern Cross"
_NORTHERN_LIGHTS_GROUP = "ca1fec34-23ea-37d6-ab70-5aa238224e09"
_LAST_WALTZ_GROUP = "3b4c0e6c-7a8f-3a4a-9d1d-2b0a0f0b1a01"


# ---- synthetic catalog --------------------------------------------------------------------------


def _release(
    release_id: str,
    title: str,
    date: str | None,
    *,
    group: str,
    group_date: str | None,
    artist: str = _BAND,
    secondary: tuple[str, ...] = (),
) -> MusicBrainzRelease:
    return MusicBrainzRelease(
        release_id, title, date, "US", "Official", group, title, group_date, secondary, "Album",
        artist,
    )  # fmt: skip


def _recording(
    recording_id: str,
    title: str,
    *releases: MusicBrainzRelease,
    artist: str = _BAND,
    length_ms: int | None = 392_826,
) -> MusicBrainzRecording:
    return MusicBrainzRecording(recording_id, title, artist, length_ms, releases, _NOW, False)


# The studio recording research opened (2eebbedd), shortened: the 1975 album and a compilation.
_STUDIO = _recording(
    "2eebbedd-c718-4f79-93a5-e76725c546a7",
    "It Makes No Difference",
    _release(
        "f4afa378-6489-46a0-a0a5-f153003a6f71", _NORTHERN_LIGHTS, "1975-11-01",
        group=_NORTHERN_LIGHTS_GROUP, group_date="1975-11-01",
    ),
    _release(
        "0f5c0e64-0000-4000-8000-000000000001", "The Best of The Band", "1976-07",
        group="best-of-the-band", group_date="1976-07", secondary=("Compilation",),
    ),
)  # fmt: skip
# The 1976 concert recording, on the live album (what the file is).
_CONCERT = _recording(
    "e7c2b674-46d8-4aa3-9a3c-6dbbe9dd2272",
    "It Makes No Difference",
    _release(
        "1d2b3c4d-0000-4000-8000-000000000001", "The Last Waltz", "1978-04-07",
        group=_LAST_WALTZ_GROUP, group_date="1978-04-07", secondary=("Soundtrack", "Live"),
    ),
    length_ms=410_026,
)  # fmt: skip


def _group(
    title: str, *secondary: str, artist: str = _BAND, group_id: str = _LAST_WALTZ_GROUP
) -> MusicBrainzAlbumSearchHit:
    return MusicBrainzAlbumSearchHit(group_id, title, artist, "1978-04-07", "Album", secondary)


_LAST_WALTZ = _group("The Last Waltz", "Soundtrack", "Live")


class _Catalog:
    """MusicBrainz stand-in. Search returns ``hits``; any recording is opened; the album search
    answers ``groups`` (or fails)."""

    def __init__(
        self,
        hits: tuple[MusicBrainzSearchHit, ...],
        *recordings: MusicBrainzRecording,
        groups: tuple[MusicBrainzAlbumSearchHit, ...] | None = (),
        failing: bool = False,
    ) -> None:
        self._hits = hits
        self._recordings = {item.recording_id: item for item in recordings}
        self._groups = groups
        self._failing = failing
        self.album_searches: list[tuple[str, str | None, int]] = []

    def search_recordings(self, **_kwargs: object) -> tuple[MusicBrainzSearchHit, ...]:
        return self._hits

    def recording(self, recording_id: str, **_kwargs: object) -> MusicBrainzRecording:
        return self._recordings[recording_id]

    def __getattr__(self, name: str) -> Any:
        if name == "search_album_release_groups" and self._groups is not None:
            return self._search_albums
        raise AttributeError(name)

    def _search_albums(
        self, *, album: str, artist: str | None = None, limit: int, **_kwargs: object
    ) -> tuple[MusicBrainzAlbumSearchHit, ...]:
        self.album_searches.append((album, artist, limit))
        if self._failing:
            raise ProviderHttpError("MusicBrainz is unavailable.", status=503, retryable=False)
        assert self._groups is not None
        return self._groups


def _hit(recording: MusicBrainzRecording, *, hint: bool = True) -> MusicBrainzSearchHit:
    return MusicBrainzSearchHit(
        recording.recording_id,
        recording.title,
        recording.artist_credit,
        recording.duration_ms,
        1.0,
        _NOW,
        False,
        original_album_hint=hint,
    )


def _database(tmp_path: Path) -> SessionFactory:
    return create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


def _research(
    tmp_path: Path,
    catalog: _Catalog,
    *,
    title: str = "It Makes No Difference",
    artist: str = _BAND,
    album: str = "The Last Waltz",
    album_artist: str | None = _BAND,
    date: str = "1978",
    seconds: float = 410.0,
) -> list[CandidateRecord]:
    path = tmp_path / f"08 {artist} - {title}.mp3"
    factory = _database(tmp_path)
    with factory() as session:
        repository = InventoryRepository(session)
        inventory = repository.upsert_discovered_file(
            path=path, size_bytes=4096, modified_time_ns=1, status="ok"
        )
        repository.mark_inspected(
            path=path, status="ok", error_message=None, title=title, artist=artist, album=album,
            album_artist=album_artist, track_number=8, track_total=None, disc_number=None,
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


# ---- research --------------------------------------------------------------------------------


def test_the_last_waltz_marks_the_studio_album(tmp_path: Path) -> None:
    catalog = _Catalog((_hit(_STUDIO),), _STUDIO, groups=(_LAST_WALTZ,))

    candidates = _research(tmp_path, catalog)

    top = candidates[0]
    assert top.album == _NORTHERN_LIGHTS
    assert LIVE_SOURCE_MARKER in top.query_summary
    assert top.query_summary.endswith(
        f" {TAGGED_LIVE_ALBUM_POLICY_MARKER}. {ALBUM_CHOICE_POLICY_MARKER}."
        f" {RELEASE_RULES_POLICY_MARKER}. {ACCURACY_ENGINE_POLICY_MARKER}."
    )
    # One search, for the file's own album by its act, as many groups as the classification reads.
    assert catalog.album_searches == [("The Last Waltz", _BAND, 5)]
    # Not strong: Full Auto keeps the release (the live-source rule since 0.7.9).
    assert not _full_auto_candidate_has_canonical_original_release(
        top, current_album="The Last Waltz", current_album_artist=_BAND, current_date="1978"
    )
    assert not tagged_live_album_may_change(
        top, SimpleNamespace(album="The Last Waltz", album_artist=_BAND, artist=_BAND)
    )


def test_stages_marks_the_cry_of_love(tmp_path: Path) -> None:
    """Jimi Hendrix "Straight Ahead" tagged "Stages" (1991, a live box set)."""

    hendrix = "Jimi Hendrix"
    studio = _recording(
        "3ccbb93f-2d92-4d5e-a447-6fc675626b55",
        "Straight Ahead",
        _release("6c1d0000-0000-4000-8000-000000000001", "The Cry of Love", "1971-03-05",
                 group="cry-of-love", group_date="1971-03-05", artist=hendrix),
        artist=hendrix,
        length_ms=283_160,
    )  # fmt: skip
    stages = _group("Stages", "Live", artist=hendrix, group_id="stages")
    catalog = _Catalog((_hit(studio),), studio, groups=(stages,))

    candidates = _research(
        tmp_path, catalog, title="Straight Ahead", artist=hendrix, album="Stages", date="1991",
        album_artist=hendrix, seconds=275.6,
    )  # fmt: skip

    assert candidates[0].album == "The Cry of Love"
    assert LIVE_SOURCE_MARKER in candidates[0].query_summary
    assert catalog.album_searches == [("Stages", hendrix, 5)]


@pytest.mark.parametrize(
    "groups",
    [
        # The group of the album's title is a studio album.
        (_group("The Last Waltz"),),
        # A live album of that title by another act, or a live album of another title.
        (_group("The Last Waltz", "Live", artist="Engelbert Humperdinck"),),
        (_group("Rock of Ages", "Live"),),
        # Nothing found.
        (),
    ],
)
def test_a_studio_or_unknown_album_marks_nothing(
    tmp_path: Path, groups: tuple[MusicBrainzAlbumSearchHit, ...]
) -> None:
    catalog = _Catalog((_hit(_STUDIO),), _STUDIO, groups=groups)

    candidates = _research(tmp_path, catalog)

    assert candidates[0].album == _NORTHERN_LIGHTS
    assert LIVE_SOURCE_MARKER not in candidates[0].query_summary
    assert len(catalog.album_searches) == 1


@pytest.mark.parametrize(("groups", "failing"), [(None, False), ((_LAST_WALTZ,), True)])
def test_without_the_search_research_goes_on(
    tmp_path: Path, groups: tuple[MusicBrainzAlbumSearchHit, ...] | None, failing: bool
) -> None:
    """A gateway without the album search, or a failed search: nothing is marked."""

    catalog = _Catalog((_hit(_STUDIO),), _STUDIO, groups=groups, failing=failing)

    candidates = _research(tmp_path, catalog)

    assert candidates[0].album == _NORTHERN_LIGHTS
    assert LIVE_SOURCE_MARKER not in candidates[0].query_summary


@pytest.mark.parametrize(
    ("album", "album_artist"),
    [
        # An opened recording carries the album: its type is known (the studio album itself).
        (_NORTHERN_LIGHTS, _BAND),
        # A compilation, a soundtrack or a various-artists album is not the act's own release.
        ("Greatest Hits", _BAND),
        ("The Last Waltz (Original Motion Picture Soundtrack)", _BAND),
        ("The Last Waltz", "Various Artists"),
        # The title already says it (0.7.9's rule marks it without a search).
        ("Live at the Academy of Music 1971", _BAND),
    ],
)
def test_no_search_is_spent_when_the_album_is_known(
    tmp_path: Path, album: str, album_artist: str
) -> None:
    catalog = _Catalog((_hit(_STUDIO),), _STUDIO, groups=(_LAST_WALTZ,))

    _research(tmp_path, catalog, album=album, album_artist=album_artist)

    assert catalog.album_searches == []


def test_the_concert_recordings_own_release_needs_no_search(tmp_path: Path) -> None:
    """#789-#792: an opened recording on the live album marks the studio proposals already."""

    catalog = _Catalog((_hit(_STUDIO, hint=False), _hit(_CONCERT)), _STUDIO, _CONCERT)

    candidates = _research(tmp_path, catalog)

    assert all(
        LIVE_SOURCE_MARKER in item.query_summary
        for item in candidates
        if item.album == _NORTHERN_LIGHTS
    )
    assert catalog.album_searches == []


def _proposal(album: str, recording_id: str, group: str) -> CandidateProposal:
    return CandidateProposal(
        provider="musicbrainz-deep-research",
        provider_recording_id=recording_id,
        provider_release_id="release",
        title="It Makes No Difference",
        artist=_BAND,
        album=album,
        release_group_id=group,
        release_date="1975-11-01",
        original_release_date="1975-11-01",
        edition="US \N{MIDDLE DOT} Official",
        source_url=None,
        confidence_score=0.89,
        rank=1,
        query_summary="Deep Research used current tags. Human review remains required.",
        retrieved_at=_NOW,
    )


def _inventory(album: str = "The Last Waltz") -> Any:
    return SimpleNamespace(
        path=Path("08 The Band - It Makes No Difference.mp3"),
        title="It Makes No Difference",
        artist=_BAND,
        album=album,
        album_artist=_BAND,
    )


def test_the_fingerprint_or_a_live_proposal_is_not_marked() -> None:
    recordings = [(_STUDIO, None, None, 1.0), (_CONCERT, None, None, 1.0)]
    studio = _proposal(_NORTHERN_LIGHTS, _STUDIO.recording_id, _NORTHERN_LIGHTS_GROUP)

    def marked(proposal: CandidateProposal, leads: frozenset[str] = frozenset()) -> bool:
        _score, _rank, result = research._with_live_source_marker(
            _inventory("Some Other Title"),
            recordings[:1],  # type: ignore[arg-type]
            (1.0, 1, proposal),
            tagged_live_album=True,
            fingerprint_leads=leads,
        )
        return LIVE_SOURCE_MARKER in result.query_summary

    assert marked(studio)
    # The file's fingerprint names the studio recording: the tags' album is wrong, not the audio.
    assert not marked(studio, frozenset({_STUDIO.recording_id}))
    # The file's own album, or another live album, is no studio proposal.
    assert not marked(_proposal("Some Other Title", _STUDIO.recording_id, "other"))
    _score, _rank, live = research._with_live_source_marker(
        _inventory("Some Other Title"),
        recordings,  # type: ignore[arg-type]
        (1.0, 1, _proposal("The Last Waltz", _CONCERT.recording_id, _LAST_WALTZ_GROUP)),
        tagged_live_album=True,
    )
    assert LIVE_SOURCE_MARKER not in live.query_summary


def test_recordings_the_fingerprint_names_need_no_search() -> None:
    catalog = _Catalog((), groups=(_LAST_WALTZ,))
    service = DeepResearchService(
        session_factory=lambda: nullcontext(object()),  # type: ignore[arg-type]
        musicbrainz=catalog,  # type: ignore[arg-type]
        now=lambda: _NOW,
    )

    def ask(leads: frozenset[str]) -> bool:
        return service._tagged_album_is_live(
            inventory=_inventory(),  # type: ignore[arg-type]
            recordings=[(_STUDIO, None, None, 1.0)],  # type: ignore[list-item]
            fingerprint_leads=leads,
            cancelled=lambda: False,
        )

    assert not ask(frozenset({_STUDIO.recording_id}))
    assert catalog.album_searches == []
    assert ask(frozenset())
    assert catalog.album_searches == [("The Last Waltz", _BAND, 5)]


# ---- resolver 28 -------------------------------------------------------------------------------


# #785's saved proposal: every stamp up to resolver 27.
_SAVED = (
    "Deep Research used current tags, MusicBrainz indexed search, canonical recording data, "
    "local-versus-reference duration, and original-release chronology (original-album "
    "verification v18), canonical primary Album release context, plus independent structured "
    "catalog evidence; exact original-era catalog album track verified v1; exact original-era "
    "catalog album version verified v1. Human review remains required. corroborating-catalog "
    "policy v1. performer-priority policy v1. precision-guards policy v1. later-album guards "
    "policy v1. earlier-album guards policy v1. standard-edition bonus policy v1. "
    "album-before-single policy v1. hits-collection policy v1. same-year album policy v1. "
    f"{OFFICIAL_FIRST_RELEASE_POLICY_MARKER}."
)
_FINGERPRINT_CONFIRMED = _SAVED.replace(
    "Deep Research used", f"Deep Research used {FINGERPRINT_LEAD_SOURCE},"
)


def _saved(summary: str = _SAVED, **changes: object) -> SimpleNamespace:
    values: dict[str, object] = {
        "provider": "musicbrainz-deep-research",
        "album": _NORTHERN_LIGHTS,
        "title": "It Makes No Difference",
        "artist": _BAND,
        "release_group_id": _NORTHERN_LIGHTS_GROUP,
        "original_release_date": "1975-11-01",
        "release_date": "1975-11-01",
        "query_summary": summary,
        "rank": 1,
        "status": "proposed",
    }
    values.update(changes)
    return SimpleNamespace(**values)


def _source(**changes: object) -> SimpleNamespace:
    values: dict[str, object] = {"album": "The Last Waltz", "album_artist": _BAND, "artist": _BAND}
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


def test_resolver_28_repeats_only_runs_whose_tags_name_another_album_of_the_act() -> None:
    # 0.7.73 bumped it to 29 (test_v0773_album_choice_rules.py).
    assert DEEP_RESEARCH_RESOLVER_VERSION == "42-identification-fixes"
    changed = [
        (_saved(), _source()),
        (_saved(album="The Cry of Love", artist="Jimi Hendrix"),
         _source(album="Stages", album_artist="Jimi Hendrix", artist="Jimi Hendrix")),
        # A disagreeing fingerprint is no confirmation.
        (_saved(_SAVED.replace(". Human", f"; {FINGERPRINT_DISAGREES_MARKER}. Human")), _source()),
    ]  # fmt: skip
    for candidate, record in changed:
        assert tagged_live_album_may_change(candidate, record)
        assert settled_deep_research_resolver_versions(240.0, 239.2, [candidate], record) == (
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
    unchanged = [
        # Stamped, marked, confirmed by the fingerprint, another provider, a live proposal.
        (_saved(f"{_SAVED} {TAGGED_LIVE_ALBUM_POLICY_MARKER}."), _source()),
        (_saved(_SAVED.replace(". Human", f"; {LIVE_SOURCE_MARKER}. Human")), _source()),
        (_saved(_FINGERPRINT_CONFIRMED), _source()),
        (_saved(provider="acoustid+musicbrainz"), _source()),
        (_saved(album="Live at the Academy of Music 1971"), _source()),
        # The file's own album, none, a compilation, soundtrack, various-artists or live title.
        (_saved(), _source(album=_NORTHERN_LIGHTS)),
        (_saved(), _source(album=None)),
        (_saved(), _source(album="Greatest Hits")),
        (_saved(), _source(album="The Last Waltz (Original Motion Picture Soundtrack)")),
        (_saved(), _source(album_artist="Various Artists")),
        (_saved(), _source(album="Rock of Ages: Live")),
    ]
    # Another act's proposal: the live-album check leaves it, the 0.7.77 release rules (fix e,
    # another act's recording) research it again.
    assert not tagged_live_album_may_change(_saved(), _source(artist="Bob Dylan"))
    assert release_rules_may_change([_saved()], _source(artist="Bob Dylan"))
    assert settled_deep_research_resolver_versions(
        240.0, 239.2, [_saved()], _source(artist="Bob Dylan")
    ) == (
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
    for candidate, record in unchanged:
        assert not tagged_live_album_may_change(candidate, record), (candidate, record)
        assert (
            settled_deep_research_resolver_versions(240.0, 239.2, [candidate], record)
            == _ALL_SETTLED
        )
    # Without the source record nothing is judged; only the leading proposal counts.
    assert settled_deep_research_resolver_versions(240.0, 239.2, [_saved()]) == _ALL_SETTLED
    run = [_saved(album="The Last Waltz"), _saved(rank=2)]
    assert settled_deep_research_resolver_versions(240.0, 239.2, run, _source()) == _ALL_SETTLED


def test_research_stamps_the_rule() -> None:
    ranked = _ranked_proposal(
        _proposal(_NORTHERN_LIGHTS, _STUDIO.recording_id, _NORTHERN_LIGHTS_GROUP), 1, 0.0
    )
    assert ranked.query_summary.endswith(
        f" {OFFICIAL_FIRST_RELEASE_POLICY_MARKER}. {TAGGED_LIVE_ALBUM_POLICY_MARKER}."
        f" {ALBUM_CHOICE_POLICY_MARKER}."
        f" {RELEASE_RULES_POLICY_MARKER}. {ACCURACY_ENGINE_POLICY_MARKER}."
    )
    assert not tagged_live_album_may_change(ranked, _source())


def _library(monkeypatch: pytest.MonkeyPatch, run: list[Any]) -> LibraryProcessingService:
    class Review:
        def __init__(self, _session: object) -> None:
            pass

        def list_current_candidates(self, _path: Path, *, limit: int) -> tuple[object, ...]:
            return tuple(run[:limit])

        def get_latest_decision(self, _path: Path) -> object | None:
            return None

    class Work:
        def __init__(self, _session: object) -> None:
            pass

        def current_run_discogs_answers(self, _record_id: int) -> tuple[object, ...]:
            # 0.7.79: the run's stored Discogs catalog answers (none here).
            return ()

        def current_run_is_settled_research(
            self, _record_id: int, *, resolver_version: str, scoring_policy_version: str
        ) -> bool:
            return resolver_version == "27-official-first-release"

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


@pytest.mark.parametrize("state", [IdentificationState.AMBIGUOUS, IdentificationState.IDENTIFIED])
def test_library_processing_researches_a_changed_run_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, state: IdentificationState
) -> None:
    record = SimpleNamespace(
        id=1,
        path=tmp_path / "08 The Band - It Makes No Difference.mp3",
        candidate_count=3,
        identification_state=state,
        review_state=ReviewState.REQUIRED,
        confidence_score=0.89,
        album="The Last Waltz",
        album_artist=_BAND,
        artist=_BAND,
        title="It Makes No Difference",
        duration_seconds=410.0,
        fingerprint_duration_seconds=410.0,
    )

    service = _library(monkeypatch, [_saved()])
    assert service._research_is_settled(record) is False
    assert service._needs_deep_research(record) is True

    stamped = _library(monkeypatch, [_saved(f"{_SAVED} {TAGGED_LIVE_ALBUM_POLICY_MARKER}.")])
    assert stamped._research_is_settled(record) is True  # resolver 27 still settles it
    assert stamped._needs_deep_research(record) is False
