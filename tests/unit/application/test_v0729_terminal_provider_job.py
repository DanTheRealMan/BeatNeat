"""v0.7.29: a terminal provider lookup job never crashes research or aborts a batch.

Example: ``library.process`` of 40 paths returned HTTP 400 ``Provider lookup job is already
terminal.`` twice. One track did it: ``Prince of Egypt\\04 Humanity.mp3``, whose
artist tag lists 29 performers (465 characters) while MusicBrainz credits the recording with
483 characters. Both album-catalog cues ("current tags" and "resolved MusicBrainz recording
identity") were cut to the same 128-character lookup identity, which is only the start of the
performer list, so both opened the same ``original_album_search`` job. The first cue closed the
job ``failed_terminal`` (Apple refuses a search term over 300 characters before any request,
which was reported as "an invalid original-album response"), and closing it again for the second
cue raised. The run, its other open catalog job and the inventory row stayed
``running``/``querying``, and the exception aborted the other 39 tracks.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select
from tests.unit.application.test_library_processing import AuditService, Cancellation

import beatneat.application.library_processing as processing_module
from beatneat.application.deep_research_service import DeepResearchService
from beatneat.application.identification_service import (
    IdentificationService,
    failed_research_outcome,
)
from beatneat.application.library_processing import (
    LibraryProcessingService,
    LibraryTrackFailure,
)
from beatneat.application.scan_service import ScanService
from beatneat.application.transaction_recovery import recover_interrupted_jobs
from beatneat.application.uat_seed import (
    _SyntheticMusicBrainz,
    _write_synthetic_mp3,
    seed_synthetic_uat,
)
from beatneat.audio.id3_reader import inspect_mp3
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.identification_repository import (
    IdentificationWorkRepository,
    provider_lookup_identity,
)
from beatneat.db.models import (
    IdentificationRunModel,
    InventoryRecordModel,
    ProviderLookupAttemptModel,
    ProviderLookupJobModel,
)
from beatneat.db.repositories import InventoryRepository, ProviderCacheRecord
from beatneat.domain.scope import OperationScope, ScanRoot
from beatneat.providers.acoustid import AcoustIdLookup, AcoustIdMatch
from beatneat.providers.http import HttpRequest
from beatneat.providers.itunes import ItunesOriginalAlbumGateway
from beatneat.providers.musicbrainz import (
    MusicBrainzRecording,
    MusicBrainzRelease,
    MusicBrainzSearchHit,
)
from beatneat.providers.original_album import CombinedOriginalAlbumGateway
from beatneat.providers.wikidata import WikidataOriginalAlbumMatch

_NOW = datetime(2026, 10, 1, 0, 7, 46, tzinfo=UTC)
_RECORDING_ID = "2f13bb59-64b5-420c-9d57-36d57dcc5bdb"
# The production tag (465 characters) and MusicBrainz credit (483 characters): their first 128
# characters are identical and contain neither the end of the performer list nor the title.
TAG_ARTIST = (
    "Jessica Andrews, Clint Black, Boyz II Men, Shirley Caesar, Jesse Campbell, Carman, "
    "Beth Nielsen Chapman, Christian, Charlie Daniels, Linda Davis, Danny Glover, "
    "Jeff Goldblum, Amy Grant, The Rickey Grundy Chorale, Fred Hammond & Radical For Christ, "
    "Jars Of Clay, Toby Keith, Val Kilmer, Alison Krauss, Mac McAnally, Donnie McClurkin, "
    "Helen Mirren, Brian Stokes Mitchell, Patrick Stewart, Take 6, Dc Talk, Tyrone Tribbett, "
    "Greater Anointing, BeBe Winans & CeCe Winans"
)
MUSICBRAINZ_CREDIT = (
    "Jessica Andrews, Clint Black, Boyz II Men, Shirley Caesar, Jesse Campbell, Carman, "
    "Beth Nielsen Chapman, Christian, Charlie Daniels, Linda Davis, dc Talk, Danny Glover, "
    "Jeff Goldblum, Amy Grant, The Rickey Grundy Chorale, Fred Hammond & Radical for Christ, "
    "Jars of Clay, Toby Keith, Val Kilmer, Alison Krauss, Mac McAnally, Donnie McClurkin, "
    "Brian McKnight, Helen Mirren, Brian Stokes Mitchell, Patrick Stewart, Take 6, "
    "Tyrone Tribbett and Greater Anointing, BeBe Winans, CeCe Winans"
)
_TERMINAL = "Provider lookup job is already terminal."
# The production album tag spells its colon with U+2236 RATIO.
RATIO = chr(0x2236)


# --- The lookup identity ------------------------------------------------------------------


def test_the_production_credits_share_their_first_128_characters() -> None:
    assert (len(TAG_ARTIST), len(MUSICBRAINZ_CREDIT)) == (465, 483)
    assert f"{TAG_ARTIST}\0Humanity"[:128] == f"{MUSICBRAINZ_CREDIT}\0Humanity"[:128]


def test_a_long_identity_is_named_by_all_of_it() -> None:
    tags = provider_lookup_identity(TAG_ARTIST, "Humanity")
    musicbrainz = provider_lookup_identity(MUSICBRAINZ_CREDIT, "Humanity")

    assert tags != musicbrainz
    assert tags.startswith("sha256:") and len(tags) == 71
    assert provider_lookup_identity(TAG_ARTIST, "Humanity") == tags
    assert provider_lookup_identity(TAG_ARTIST, "Another Song") != tags
    # Short identities keep the key existing jobs were created with.
    assert provider_lookup_identity("Jessica Andrews", "Humanity") == "Jessica Andrews\0Humanity"
    exactly_128 = "a" * 119 + "\0" + "b" * 8
    assert provider_lookup_identity("a" * 119, "b" * 8) == exactly_128


# --- Deep Research of the production track ------------------------------------------------


class _MusicBrainz:
    """Finds the recording only through the lead credited artist, as in production."""

    def __init__(self, *, fail_with: Exception | None = None) -> None:
        self.searches: list[tuple[str, str | None]] = []
        self.fail_with = fail_with

    def search_recordings(
        self, *, title: str, artist: str | None = None, **_kwargs: object
    ) -> tuple[MusicBrainzSearchHit, ...]:
        self.searches.append((title, artist))
        if artist != "Jessica Andrews":
            return ()
        return (
            MusicBrainzSearchHit(
                recording_id=_RECORDING_ID,
                title="Humanity",
                artist_credit=MUSICBRAINZ_CREDIT,
                duration_ms=226000,
                score=0.92,
                retrieved_at=_NOW,
                from_cache=False,
            ),
        )

    def recording(self, recording_id: str, **_kwargs: object) -> MusicBrainzRecording:
        if self.fail_with is not None:
            raise self.fail_with
        return MusicBrainzRecording(
            recording_id=recording_id,
            title="Humanity",
            artist_credit=MUSICBRAINZ_CREDIT,
            duration_ms=226000,
            releases=(
                MusicBrainzRelease(
                    release_id="0c8a3b1e-2f43-4d0a-9d7c-1d2b3c4d5e6f",
                    title="The Prince of Egypt: Inspirational",
                    date="1998-11-17",
                    country="US",
                    status="Official",
                    release_group_id="5b1e0f3a-6c2d-4e8f-9a7b-0c1d2e3f4a5b",
                    release_group_title="The Prince of Egypt: Inspirational",
                    release_group_first_release_date="1998-11-17",
                    secondary_types=("Soundtrack",),
                    primary_type="Album",
                    artist_credit="Various Artists",
                ),
            ),
            retrieved_at=_NOW,
            from_cache=False,
        )


class _AppleHttp:
    """Apple's search endpoint: knows no "Humanity" track; records each request."""

    requests_per_second = 2.0

    def __init__(self) -> None:
        self.requests: list[HttpRequest] = []

    def request_json(self, request: HttpRequest) -> dict[str, object]:
        self.requests.append(request)
        return {"resultCount": 0, "results": []}


class _MemoryCache:
    def get(self, **_kwargs: object) -> ProviderCacheRecord | None:
        return None

    def upsert(
        self,
        *,
        provider: str,
        key: str,
        payload: dict[str, object],
        retrieved_at: datetime | None = None,
        expires_at: datetime | None = None,
        **_kwargs: object,
    ) -> ProviderCacheRecord:
        return ProviderCacheRecord(provider, key, payload, retrieved_at or _NOW, expires_at)


class _NoMatchCatalog:
    """Wikidata and Deezer, which answered the production queries with no match."""

    def __init__(self) -> None:
        self.artists: list[str] = []

    def search_original_albums(
        self, *, title: str, artist: str, **_kwargs: object
    ) -> tuple[WikidataOriginalAlbumMatch, ...]:
        self.artists.append(artist)
        return ()


def _humanity_inventory(
    session_factory: SessionFactory, path: Path, *, fingerprint: str = "fingerprint-32509"
) -> int:
    with session_factory.begin() as session:
        repository = InventoryRepository(session)
        inventory = repository.upsert_discovered_file(
            path=path, size_bytes=5_432_100, modified_time_ns=1_234_567, status="ok"
        )
        repository.mark_inspected(
            path=path,
            status="ok",
            error_message=None,
            title="Humanity",
            artist=TAG_ARTIST,
            album=f"The Prince Of Egypt{RATIO} Collector's Edition",
            album_artist="Various Artists",
            track_number=4,
            track_total=None,
            disc_number=None,
            disc_total=None,
            year=None,
            date=None,
            genre=None,
            artwork_count=1,
            duration_seconds=226.0,
            bitrate=192000,
            sample_rate=44100,
            channels=2,
        )
        IdentificationWorkRepository(session).attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload=fingerprint,
            duration_seconds=226.0,
            generated_at=_NOW,
        )
        return inventory.id


def _seed_humanity(tmp_path: Path) -> tuple[SessionFactory, Path, int]:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    path = tmp_path / "Prince of Egypt" / "04 Humanity.mp3"
    return session_factory, path, _humanity_inventory(session_factory, path)


def _deep_research(
    session_factory: SessionFactory, apple: _AppleHttp, *, musicbrainz: _MusicBrainz | None = None
) -> DeepResearchService:
    catalogs = CombinedOriginalAlbumGateway(
        _NoMatchCatalog(),
        ItunesOriginalAlbumGateway(http_client=apple, cache=_MemoryCache(), now=lambda: _NOW),  # type: ignore[arg-type]
    )
    return DeepResearchService(
        session_factory=session_factory,
        musicbrainz=musicbrainz or _MusicBrainz(),
        original_album_web=catalogs,
        now=lambda: _NOW,
    )


def _state(session_factory: SessionFactory, inventory_id: int) -> SimpleNamespace:
    with session_factory() as session:
        inventory = session.get(InventoryRecordModel, inventory_id)
        assert inventory is not None
        runs = session.scalars(
            select(IdentificationRunModel)
            .where(IdentificationRunModel.inventory_record_id == inventory_id)
            .order_by(IdentificationRunModel.created_at)
        ).all()
        return SimpleNamespace(
            identification_state=inventory.identification_state,
            provider_lookup_state=inventory.provider_lookup_state,
            unresolved_reason=inventory.unresolved_reason,
            current_run_id=inventory.current_identification_run_id,
            runs={run.id: (run.status, run.final_disposition, run.summary) for run in runs},
            jobs={
                job.id: (job.lookup_kind, job.status, job.attempt_count, job.last_error)
                for job in session.scalars(select(ProviderLookupJobModel))
            },
            open_attempts=session.scalars(
                select(ProviderLookupAttemptModel).where(
                    ProviderLookupAttemptModel.completed_at.is_(None)
                )
            ).all(),
        )


def test_deep_research_of_the_29_performer_credit_completes(tmp_path: Path) -> None:
    session_factory, path, inventory_id = _seed_humanity(tmp_path)
    apple = _AppleHttp()

    outcome = _deep_research(session_factory, apple).identify(path)

    # The soundtrack album MusicBrainz knows is proposed for Review.
    assert (outcome.disposition, outcome.candidate_count) == ("review_required", 1)
    state = _state(session_factory, inventory_id)
    assert state.identification_state == "identified"
    assert state.provider_lookup_state not in {"queued", "running"}
    assert state.open_attempts == []
    assert [status for status, _disposition, _summary in state.runs.values()] == ["completed"]
    catalog_jobs = [job for job in state.jobs.values() if job[0] == "original_album_search"]
    # Each catalog cue (tags, resolved MusicBrainz credit, lead artist) has its own job, closed
    # exactly once, with an honest no-match: Apple was not asked about a 465/483-character
    # credit, which is not an invalid response.
    assert len(catalog_jobs) == 3
    assert {(status, attempts) for _kind, status, attempts, _error in catalog_jobs} == {
        ("no_match", 1)
    }
    asked = [request.url for request in apple.requests]
    assert len(asked) == 1 and "Jessica+Andrews" in asked[0]


def test_apple_has_no_answer_for_a_term_it_cannot_take() -> None:
    apple = _AppleHttp()
    gateway = ItunesOriginalAlbumGateway(http_client=apple, cache=_MemoryCache(), now=lambda: _NOW)  # type: ignore[arg-type]

    for title, artist in (
        ("Humanity", TAG_ARTIST),
        ("Humanity", MUSICBRAINZ_CREDIT),
        ("x" * 301, "Jessica Andrews"),
        ("Humanity", " "),
        ("Human\x01ity", "Jessica Andrews"),
    ):
        assert gateway.search_original_albums(title=title, artist=artist) == ()
    assert apple.requests == []
    with pytest.raises(ValueError, match="result limit"):
        gateway.search_original_albums(title="Humanity", artist=TAG_ARTIST, limit=11)


def test_wikidata_has_no_answer_for_a_credit_over_500_characters() -> None:
    from beatneat.providers.wikidata import WikidataGateway

    class _Unused:
        requests_per_second = 1.0

        def request_json(self, request: HttpRequest) -> dict[str, object]:
            raise AssertionError(request.url)

    gateway = WikidataGateway(http_client=_Unused(), cache=_MemoryCache(), now=lambda: _NOW)  # type: ignore[arg-type]

    assert (
        gateway.search_original_albums(title="Humanity", artist=TAG_ARTIST + " " * 2 + "x" * 40)
        == ()
    )
    assert gateway.search_original_albums(title=" ", artist="Jessica Andrews") == ()


# --- A job another attempt already closed -------------------------------------------------


def _two_attempts_on_one_job(session_factory: SessionFactory, inventory_id: int) -> Any:
    """The production sequence: two open attempts of one run on one job."""

    with session_factory.begin() as session:
        work = IdentificationWorkRepository(session)
        fingerprint_id = session.get(InventoryRecordModel, inventory_id).current_fingerprint_id
        run = work.begin_identification_run(
            inventory_record_id=inventory_id,
            resolver_version="25-hits-collection",
            scoring_policy_version="deep-v12-earliest_album-primary_only-feat",
            now=_NOW,
        )
        work.mark_identification_running(run.id, now=_NOW)
        jobs = []
        for _cue in ("current tags", "resolved MusicBrainz recording identity"):
            job = work.enqueue_provider_lookup(
                fingerprint_id=fingerprint_id,
                identification_run_id=run.id,
                provider="original-album-catalog",
                lookup_kind="original_album_search",
                lookup_identity=f"{TAG_ARTIST}\0Humanity"[:128],
                request_summary="Structured original-album catalog search from current tags",
                now=_NOW,
            )
            work.mark_provider_lookup_running(
                job.id, attempt_id=job.attempt_id, identification_run_id=run.id, now=_NOW
            )
            jobs.append(job)
        alias = work.enqueue_provider_lookup(
            fingerprint_id=fingerprint_id,
            identification_run_id=run.id,
            provider="original-album-catalog",
            lookup_kind="original_album_search",
            lookup_identity="Jessica Andrews\0Humanity",
            request_summary=(
                "Structured original-album catalog search from local artist-credit alias for "
                "resolved recording"
            ),
            now=_NOW,
        )
        work.mark_provider_lookup_running(
            alias.id, attempt_id=alias.attempt_id, identification_run_id=run.id, now=_NOW
        )
        first, second = jobs
        assert first.id == second.id and first.attempt_id != second.attempt_id
        work.finish_provider_lookup(
            first.id,
            attempt_id=first.attempt_id,
            status="failed_terminal",
            error="A structured catalog returned an invalid original-album response.",
            now=_NOW,
        )
    return SimpleNamespace(run=run, first=first, second=second, alias=alias)


def test_an_attempt_whose_job_another_attempt_closed_keeps_the_job_outcome(
    tmp_path: Path,
) -> None:
    session_factory, _path, inventory_id = _seed_humanity(tmp_path)
    seeded = _two_attempts_on_one_job(session_factory, inventory_id)

    later = _NOW + timedelta(seconds=55)
    with session_factory.begin() as session:
        work = IdentificationWorkRepository(session)
        # Neither marking the second attempt running nor closing it raises any more.
        work.mark_provider_lookup_running(
            seeded.second.id,
            attempt_id=seeded.second.attempt_id,
            identification_run_id=seeded.run.id,
            now=later,
        )
        work.finish_provider_lookup(
            seeded.second.id, attempt_id=seeded.second.attempt_id, status="no_match", now=later
        )
    with session_factory() as session:
        job = session.get(ProviderLookupJobModel, seeded.first.id)
        second = session.get(ProviderLookupAttemptModel, seeded.second.attempt_id)
        assert job is not None and second is not None
        # The job keeps the outcome it had: no second count, no new back-off.
        assert (job.status, job.attempt_count, job.next_attempt_at) == ("failed_terminal", 1, None)
        assert job.last_error == "A structured catalog returned an invalid original-album response."
        # The attempt records its own outcome.
        assert (second.status, second.error) == ("no_match", None)
        assert second.completed_at is not None


def test_a_terminal_job_without_an_open_attempt_is_still_refused(tmp_path: Path) -> None:
    session_factory, _path, inventory_id = _seed_humanity(tmp_path)
    seeded = _two_attempts_on_one_job(session_factory, inventory_id)

    with session_factory() as session:
        work = IdentificationWorkRepository(session)
        with pytest.raises(ValueError, match=_TERMINAL):
            work.finish_provider_lookup(seeded.first.id, status="no_match", now=_NOW)
        with pytest.raises(ValueError, match=_TERMINAL):
            work.mark_provider_lookup_running(
                seeded.first.id, attempt_id=None, identification_run_id=seeded.run.id, now=_NOW
            )
        with pytest.raises(ValueError, match="attempt is already terminal"):
            work.finish_provider_lookup(
                seeded.first.id, attempt_id=seeded.first.attempt_id, status="no_match", now=_NOW
            )
        with pytest.raises(ValueError, match="attempt is already terminal"):
            work.mark_provider_lookup_running(
                seeded.first.id,
                attempt_id=seeded.first.attempt_id,
                identification_run_id=seeded.run.id,
                now=_NOW,
            )


def test_a_later_research_asks_a_terminal_job_afresh(tmp_path: Path) -> None:
    """The retry semantics the rule keeps: each research re-queues the job with a new attempt."""

    session_factory, _path, inventory_id = _seed_humanity(tmp_path)
    seeded = _two_attempts_on_one_job(session_factory, inventory_id)
    with session_factory.begin() as session:
        work = IdentificationWorkRepository(session)
        work.release_failed_identification_run(seeded.run.id, reason="synthetic", now=_NOW)
        run = work.begin_identification_run(
            inventory_record_id=inventory_id,
            resolver_version="25-hits-collection",
            scoring_policy_version="deep-v12-earliest_album-primary_only-feat",
            now=_NOW,
        )
        again = work.enqueue_provider_lookup(
            fingerprint_id=seeded.run.fingerprint_id,
            identification_run_id=run.id,
            provider="original-album-catalog",
            lookup_kind="original_album_search",
            lookup_identity=f"{TAG_ARTIST}\0Humanity"[:128],
            request_summary="Structured original-album catalog search from current tags",
            now=_NOW,
        )
        assert again.id == seeded.first.id and again.status == "queued"
        work.mark_provider_lookup_running(
            again.id, attempt_id=again.attempt_id, identification_run_id=run.id, now=_NOW
        )
        work.finish_provider_lookup(
            again.id, attempt_id=again.attempt_id, status="no_match", now=_NOW
        )
        job = session.get(ProviderLookupJobModel, again.id)
        assert job is not None and (job.status, job.attempt_count) == ("no_match", 2)


# --- Releasing a run that raised ----------------------------------------------------------


def test_releasing_a_failed_run_closes_its_work_and_frees_the_source(tmp_path: Path) -> None:
    session_factory, _path, inventory_id = _seed_humanity(tmp_path)
    seeded = _two_attempts_on_one_job(session_factory, inventory_id)
    reason = failed_research_outcome("Deep Research", ValueError(_TERMINAL)).summary

    with session_factory.begin() as session:
        work = IdentificationWorkRepository(session)
        assert work.release_failed_identification_run(seeded.run.id, reason=reason, now=_NOW)
        # A second release changes nothing.
        assert not work.release_failed_identification_run(seeded.run.id, reason="x", now=_NOW)

    state = _state(session_factory, inventory_id)
    assert state.open_attempts == []
    assert state.runs[seeded.run.id] == ("failed", "failed_terminal", reason)
    assert state.jobs[seeded.alias.id][1:3] == ("failed_terminal", 1)
    # The job the first attempt closed keeps its outcome.
    assert state.jobs[seeded.first.id][1:3] == ("failed_terminal", 1)
    assert state.identification_state == "failed"
    assert state.provider_lookup_state == "failed_terminal"
    assert state.unresolved_reason == reason
    assert reason.startswith(
        "Deep Research stopped on an unexpected error (ValueError: Provider lookup job is "
        "already terminal.)"
    )


def test_releasing_a_superseded_run_leaves_the_source_alone(tmp_path: Path) -> None:
    session_factory, _path, inventory_id = _seed_humanity(tmp_path)
    seeded = _two_attempts_on_one_job(session_factory, inventory_id)
    with session_factory.begin() as session:
        work = IdentificationWorkRepository(session)
        current = work.begin_identification_run(
            inventory_record_id=inventory_id,
            resolver_version="25-hits-collection",
            scoring_policy_version="deep-v12-earliest_album-primary_only-feat",
            now=_NOW,
        )
        assert work.release_failed_identification_run(seeded.run.id, reason="old", now=_NOW)

    state = _state(session_factory, inventory_id)
    assert state.current_run_id == current.id
    assert state.identification_state == "queued"
    assert state.runs[seeded.run.id][0] == "failed"


def test_deep_research_releases_its_run_when_it_raises(tmp_path: Path) -> None:
    session_factory, path, inventory_id = _seed_humanity(tmp_path)
    service = _deep_research(
        session_factory,
        _AppleHttp(),
        musicbrainz=_MusicBrainz(fail_with=RuntimeError("synthetic defect")),
    )

    with pytest.raises(RuntimeError, match="synthetic defect"):
        service.identify(path)

    state = _state(session_factory, inventory_id)
    assert state.open_attempts == []
    ((status, disposition, summary),) = state.runs.values()
    assert (status, disposition) == ("failed", "failed_terminal")
    assert summary.startswith("Deep Research stopped on an unexpected error (RuntimeError: ")
    assert (state.identification_state, state.provider_lookup_state) == (
        "failed",
        "failed_terminal",
    )
    assert state.unresolved_reason == summary
    assert all(job[1] not in {"queued", "running"} for job in state.jobs.values())
    # The same service researches the next track normally.
    assert getattr(service._track_state, "run_id", None) is None


def test_identification_releases_its_run_when_it_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_factory, path, inventory_id = _seed_humanity(tmp_path)

    class _AcoustId:
        def lookup(self, **_kwargs: object) -> AcoustIdLookup:
            return AcoustIdLookup(
                matches=(
                    AcoustIdMatch("a1b2c3d4-e5f6-4a7b-8c9d-0e1f2a3b4c5d", 0.98, (_RECORDING_ID,)),
                ),
                retrieved_at=_NOW,
                from_cache=False,
            )

    def broken_store(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("disk I/O error")

    monkeypatch.setattr(IdentificationWorkRepository, "store_provider_result", broken_store)
    service = IdentificationService(
        session_factory=session_factory,
        acoustid=_AcoustId(),
        musicbrainz=_MusicBrainz(),
        now=lambda: _NOW,
    )

    with pytest.raises(RuntimeError, match="disk I/O error"):
        service.identify(path)

    state = _state(session_factory, inventory_id)
    assert state.open_attempts == []
    ((status, disposition, summary),) = state.runs.values()
    assert (status, disposition) == ("failed", "failed_terminal")
    assert summary.startswith("Identification stopped on an unexpected error (RuntimeError")
    assert state.identification_state == "failed"


# --- A batch goes on when one track raises ------------------------------------------------


def _uat_two_track_library(tmp_path: Path) -> tuple[SessionFactory, Path, Path]:
    """The synthetic UAT sandbox plus a second synthetic MP3 (no production media)."""

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0729")
    second = seeded.media_directory / "Second Synthetic Source.mp3"
    _write_synthetic_mp3(second)
    session_factory = create_session_factory(create_database(seeded.app_paths.database_path))
    ScanService(session_factory, inspector=inspect_mp3, batch_size=1, progress_every=1).scan(
        OperationScope(roots=(ScanRoot(seeded.media_directory, recursive=True),))
    )
    with session_factory.begin() as session:
        inventory = InventoryRepository(session).get_by_path(second)
        assert inventory is not None
        IdentificationWorkRepository(session).attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="second-synthetic-fingerprint",
            duration_seconds=1.0,
            generated_at=_NOW,
        )
    return session_factory, seeded.source_path, second


class _OneTrackDefect:
    """MusicBrainz that raises unexpectedly while researching one named track."""

    def __init__(self, broken_title: str) -> None:
        self.broken_title = broken_title
        self.titles: list[str] = []

    def search_recordings(
        self, *, title: str, **_kwargs: object
    ) -> tuple[MusicBrainzSearchHit, ...]:
        self.titles.append(title)
        if title == self.broken_title:
            raise RuntimeError(_TERMINAL)
        return ()

    def recording(self, recording_id: str, **_kwargs: object) -> MusicBrainzRecording:
        return _SyntheticMusicBrainz().recording(recording_id)


def _processing(session_factory: SessionFactory, deep: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    service = LibraryProcessingService(
        session_factory=session_factory,
        fingerprint=object(),  # type: ignore[arg-type]
        identification_factory=lambda: pytest.fail("no identification is needed"),
        deep_research_factory=deep,
    )
    monkeypatch.setattr(processing_module, "AudioIntegrityAuditService", AuditService)
    monkeypatch.setattr(service, "_needs_identification", lambda _record: False)
    monkeypatch.setattr(service, "_needs_deep_research", lambda _record: True)
    monkeypatch.setattr(service, "_artwork_context", lambda _record: (None, ()))
    return service


def test_one_track_that_raises_does_not_abort_the_batch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_factory, first, second = _uat_two_track_library(tmp_path)
    musicbrainz = _OneTrackDefect("Second Synthetic Source")
    service = _processing(
        session_factory,
        lambda: DeepResearchService(
            session_factory=session_factory, musicbrainz=musicbrainz, now=lambda: _NOW
        ),
        monkeypatch,
    )
    messages: list[str] = []

    result = service.process(
        (first, second), Cancellation(), progress=lambda update: messages.append(update.message)
    )

    assert result.deep_researched == 2
    assert result.failed_tracks == 1
    (failure,) = result.track_failures
    assert isinstance(failure, LibraryTrackFailure)
    assert (failure.path, failure.stage) == (second.absolute(), "Deep Research")
    assert failure.reason.startswith(
        "Deep Research stopped on an unexpected error (RuntimeError: Provider lookup job is "
        "already terminal.)"
    )
    assert any("continued with the other tracks" in message for message in messages)
    assert result.blocked_or_failed == 1
    with session_factory() as session:
        records = {
            Path(model.path): model for model in session.scalars(select(InventoryRecordModel))
        }
        open_attempts = session.scalars(
            select(ProviderLookupAttemptModel).where(
                ProviderLookupAttemptModel.completed_at.is_(None)
            )
        ).all()
    # The other track was researched to its end; the failing one is released with the reason.
    assert records[first].identification_state in {"identified", "ambiguous", "unresolved"}
    assert records[second].identification_state == "failed"
    assert records[second].provider_lookup_state == "failed_terminal"
    assert "RuntimeError" in (records[second].unresolved_reason or "")
    assert open_attempts == []


def test_the_identify_stage_isolates_a_track_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first, second = (tmp_path / "a.mp3").absolute(), (tmp_path / "b.mp3").absolute()
    records = {
        path: SimpleNamespace(
            path=path,
            current_fingerprint_id=index,
            fingerprint_state=processing_module.FingerprintState.READY,
            identification_state=processing_module.IdentificationState.NOT_STARTED,
            review_state=processing_module.ReviewState.NOT_READY,
            candidate_count=0,
            artwork_count=0,
            album=None,
        )
        for index, path in enumerate((first, second), start=1)
    }
    identified: list[Path] = []

    class _Identify:
        def identify(self, path: Path, *, is_cancelled: object = None) -> SimpleNamespace:
            if path == first:
                raise ValueError(_TERMINAL)
            identified.append(path)
            return SimpleNamespace()

    service = LibraryProcessingService(
        session_factory=object(),  # type: ignore[arg-type]
        fingerprint=object(),  # type: ignore[arg-type]
        identification_factory=_Identify,
        deep_research_factory=lambda: pytest.fail("no Deep Research is needed"),
    )
    monkeypatch.setattr(processing_module, "AudioIntegrityAuditService", AuditService)
    monkeypatch.setattr(service, "_record", lambda p: records[p])
    monkeypatch.setattr(service, "_records", lambda paths: tuple(records[p] for p in paths))
    monkeypatch.setattr(service, "_needs_identification", lambda _record: True)
    monkeypatch.setattr(service, "_needs_deep_research", lambda _record: False)
    monkeypatch.setattr(service, "_artwork_context", lambda _record: (None, ()))
    monkeypatch.setattr(service, "_reconcile_stale_review_states", lambda _paths: 0)

    result = service.process((first, second), Cancellation())

    assert identified == [second]
    assert result.identified == 2
    assert [(item.path, item.stage) for item in result.track_failures] == [
        (first, "Identify & research")
    ]


# --- Records already stuck ----------------------------------------------------------------


def _stuck_like_54984(session_factory: SessionFactory, path: Path) -> SimpleNamespace:
    """The production state: run "running", one job closed, two attempts and a job open."""

    with session_factory() as session:
        inventory = InventoryRepository(session).get_by_path(path)
        assert inventory is not None
    seeded = _two_attempts_on_one_job(session_factory, inventory.id)
    with session_factory() as session:
        model = session.get(InventoryRecordModel, inventory.id)
        assert model is not None
        assert (model.identification_state, model.provider_lookup_state) == ("querying", "running")
    return SimpleNamespace(inventory_id=inventory.id, **vars(seeded))


def test_the_next_research_of_a_stuck_track_completes(tmp_path: Path) -> None:
    session_factory, path, inventory_id = _seed_humanity(tmp_path)
    stuck = _stuck_like_54984(session_factory, path)

    outcome = _deep_research(session_factory, _AppleHttp()).identify(path)

    assert outcome.disposition == "review_required"
    state = _state(session_factory, inventory_id)
    assert state.current_run_id == outcome.run_id
    assert state.identification_state == "identified"
    assert state.provider_lookup_state not in {"queued", "running"}
    # The stale "running" job is asked afresh and closed; the old run is left to startup
    # recovery, which releases it.
    assert state.jobs[stuck.alias.id][1] == "no_match"
    assert state.runs[stuck.run.id][0] == "running"
    assert recover_interrupted_jobs(session_factory) == 1
    state = _state(session_factory, inventory_id)
    assert state.open_attempts == []
    assert state.runs[stuck.run.id][0] == "failed"
    assert state.identification_state == "identified"  # the current run's answer stands


def test_startup_recovery_releases_a_stuck_track(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0729-stuck")
    session_factory = create_session_factory(create_database(seeded.app_paths.database_path))
    stuck = _stuck_like_54984(session_factory, seeded.source_path)

    assert recover_interrupted_jobs(session_factory) == 1

    state = _state(session_factory, stuck.inventory_id)
    assert state.open_attempts == []
    assert state.runs[stuck.run.id][:2] == ("failed", "failed_retryable")
    assert (state.identification_state, state.provider_lookup_state) == (
        "failed",
        "failed_retryable",
    )
    # The open alias job becomes a retry; the job the first attempt closed keeps its outcome.
    assert state.jobs[stuck.alias.id][1] == "failed_retryable"
    assert state.jobs[stuck.first.id][1:3] == ("failed_terminal", 1)
    assert recover_interrupted_jobs(session_factory) == 0


def test_the_automation_servers_recover_interrupted_research_at_startup(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from beatneat import cli
    from beatneat.automation.service import AutomationService

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0729-server")
    session_factory = create_session_factory(create_database(seeded.app_paths.database_path))
    stuck = _stuck_like_54984(session_factory, seeded.source_path)

    service = AutomationService.open(seeded.app_paths)
    try:
        cli._start_writer_lease(service, "automation API server", "automation api").stop()
    finally:
        service.close()

    assert "automation api: released 1 interrupted scan job(s) and research run(s)" in (
        capsys.readouterr().err
    )
    state = _state(session_factory, stuck.inventory_id)
    assert state.open_attempts == []
    assert state.identification_state == "failed"


# --- The other batch surfaces -------------------------------------------------------------


def test_library_identify_reports_a_failed_track_and_finishes_the_others(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import beatneat.automation.service as automation_module
    from beatneat.automation.service import AutomationService

    records = [SimpleNamespace(path=Path("a.mp3")), SimpleNamespace(path=Path("b.mp3"))]

    class _Identify:
        def identify(self, path: Path) -> dict[str, str]:
            if path.name == "a.mp3":
                raise ValueError(_TERMINAL)
            return {"disposition": "review_required"}

    monkeypatch.setattr(
        automation_module, "create_identification_service", lambda *_args: _Identify()
    )
    service: Any = SimpleNamespace(
        _inventory_records=lambda *_args, **_kwargs: records,
        _settings=lambda: object(),
        session_factory=object(),
    )

    result = AutomationService.identify(service, [record.path for record in records])

    failed, finished = result["items"]
    assert failed["disposition"] == "failed"
    assert failed["summary"].startswith(
        "Identification stopped on an unexpected error (ValueError: Provider lookup job is "
        "already terminal.)"
    )
    assert finished == {"disposition": "review_required"}
    assert result["failed_tracks"] == 1


def test_the_original_album_recheck_reports_a_failed_track(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import beatneat.automation.service as automation_module
    from beatneat.automation.service import AutomationService

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0729-recheck")

    class _Broken:
        def identify(self, path: Path) -> object:
            raise RuntimeError(f"synthetic defect for {path.name}")

    monkeypatch.setattr(automation_module, "create_deep_research_service", lambda *_a: _Broken())
    service = AutomationService.open(seeded.app_paths)
    try:
        result = service.recheck_original_albums()
    finally:
        service.close()

    assert result["requested"] == 1
    (item,) = result["items"]
    assert item["disposition"] == "failed"
    assert "RuntimeError: synthetic defect for Synthetic Source.mp3" in item["summary"]
