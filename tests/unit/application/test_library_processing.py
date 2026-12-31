from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from threading import Barrier, Event, Lock
from types import SimpleNamespace

import pytest
from tests.retry_clock import clock_with_sleep

import beatneat.application.library_processing as processing_module
from beatneat.application.library_processing import (
    LibraryProcessingService,
    ProviderRecoveryBudget,
)
from beatneat.domain.pipeline import (
    FingerprintState,
    IdentificationState,
    ReviewState,
)


class Cancellation:
    def __init__(self, *, allowed: bool = True) -> None:
        self.allowed = allowed

    def is_cancelled(self) -> bool:
        return not self.allowed

    def wait_for_permission(self) -> bool:
        return self.allowed


class FingerprintProcessor:
    def __init__(self, records: dict[Path, SimpleNamespace]) -> None:
        self.records = records

    def fingerprint_file(self, path: Path) -> SimpleNamespace:
        self.records[path].fingerprint_state = FingerprintState.READY
        return SimpleNamespace(fingerprint_state=FingerprintState.READY)


class ConcurrentFingerprintProcessor(FingerprintProcessor):
    def __init__(
        self,
        records: dict[Path, SimpleNamespace],
        rendezvous: Barrier,
        completed_paths: list[Path],
    ) -> None:
        super().__init__(records)
        self.rendezvous = rendezvous
        self.completed_paths = completed_paths

    def fingerprint_file(self, path: Path) -> SimpleNamespace:
        self.rendezvous.wait(timeout=2.0)
        self.completed_paths.append(path)
        return super().fingerprint_file(path)


class IdentificationProcessor:
    def __init__(self, records: dict[Path, SimpleNamespace]) -> None:
        self.records = records
        self.paths: list[Path] = []

    def identify(self, path: Path, *, is_cancelled: object = None) -> SimpleNamespace:
        assert is_cancelled is not None
        self.paths.append(path)
        self.records[path].identification_state = IdentificationState.IDENTIFIED
        self.records[path].review_state = ReviewState.REQUIRED
        self.records[path].confidence_score = 0.92
        return SimpleNamespace()


class ConcurrentIdentificationProcessor(IdentificationProcessor):
    def __init__(
        self,
        records: dict[Path, SimpleNamespace],
        rendezvous: Barrier,
        completed_paths: list[Path],
    ) -> None:
        super().__init__(records)
        self.rendezvous = rendezvous
        self.completed_paths = completed_paths
        self.progress_callback = None

    def set_progress_callback(self, callback: object) -> None:
        self.progress_callback = callback

    def identify(self, path: Path, *, is_cancelled: object = None) -> SimpleNamespace:
        if callable(self.progress_callback):
            self.progress_callback("Searching independent provider catalogs")
        self.rendezvous.wait(timeout=2.0)
        self.completed_paths.append(path)
        return super().identify(path, is_cancelled=is_cancelled)


class ArtworkProcessor:
    def __init__(self, rendezvous: Barrier | None = None) -> None:
        self.calls: list[dict[str, object]] = []
        self.rendezvous = rendezvous

    def discover(self, release_id: str | None, **kwargs: object) -> SimpleNamespace:
        self.calls.append({"release_id": release_id, **kwargs})
        if self.rendezvous is not None:
            self.rendezvous.wait(timeout=2.0)
        return SimpleNamespace(candidates=(object(), object()))


class AuditService:
    def __init__(self, _session_factory: object) -> None:
        pass

    def audit(
        self,
        records: object,
        cancellation: object,
        *,
        started: object = None,
        progress: object = None,
    ) -> SimpleNamespace:
        assert not cancellation.is_cancelled()
        selected = tuple(records)
        for index, record in enumerate(selected, start=1):
            if callable(started):
                started(index, len(selected), record.path)
            if callable(progress):
                progress(index, len(selected), record.path)
        return SimpleNamespace(results=selected, cancelled=False)


def test_provider_wait_emits_heartbeat_without_abandoning_worker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    release = Event()
    progress: list[object] = []
    monkeypatch.setattr(processing_module, "_PROVIDER_HEARTBEAT_SECONDS", 0.01)

    def capture(item: object) -> None:
        progress.append(item)
        release.set()

    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(release.wait, 1.0)
        processing_module._wait_for_provider_futures(
            [future],
            progress=capture,
            stage="Deep Research",
            completed=4,
            total=10,
            path=tmp_path / "slow.mp3",
        )
        assert future.result()

    assert any(item.active and "Provider wait active" in item.message for item in progress)


def test_bounded_rolling_queue_starts_next_job_before_slow_lane_finishes() -> None:
    release_slow_lane = Event()
    fourth_started = Event()
    progress: list[tuple[int, int]] = []

    def worker(index: int) -> int:
        if index == 0:
            assert release_slow_lane.wait(timeout=1.0)
        elif index == 3:
            fourth_started.set()
            release_slow_lane.set()
        return index

    completed = processing_module._run_bounded_rolling_futures(
        (0, 1, 2, 3),
        maximum_workers=3,
        thread_name_prefix="rolling-regression",
        worker=worker,
        completion_progress=lambda completed, total: progress.append((completed, total)),
    )

    assert fourth_started.is_set()
    assert [future.result() for _job, future in completed] == [0, 1, 2, 3]
    assert progress[-1] == (4, 4)
    assert [completed for completed, _total in progress] == sorted(
        completed for completed, _total in progress
    )


def _record(path: Path, *, ready: bool, identified: bool) -> SimpleNamespace:
    return SimpleNamespace(
        path=path,
        current_fingerprint_id=abs(hash(path)),
        fingerprint_state=FingerprintState.READY if ready else FingerprintState.NOT_STARTED,
        identification_state=(
            IdentificationState.IDENTIFIED if identified else IdentificationState.NOT_STARTED
        ),
        review_state=ReviewState.REQUIRED if identified else ReviewState.NOT_READY,
        confidence_score=0.90 if identified else None,
        candidate_count=1 if identified else 0,
        artwork_count=0,
        album=None,
    )


def test_complete_library_processing_runs_each_needed_stage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = (tmp_path / "first.mp3").absolute()
    second = (tmp_path / "second.mp3").absolute()
    records = {
        first: _record(first, ready=False, identified=False),
        second: _record(second, ready=True, identified=True),
    }
    regular = IdentificationProcessor(records)
    deep = IdentificationProcessor(records)
    artwork = ArtworkProcessor(Barrier(2))
    service = LibraryProcessingService(
        session_factory=object(),  # type: ignore[arg-type]
        fingerprint=FingerprintProcessor(records),  # type: ignore[arg-type]
        identification_factory=lambda: regular,
        deep_research_factory=lambda: deep,
        artwork_factory=lambda: artwork,  # type: ignore[arg-type]
    )
    monkeypatch.setattr(processing_module, "AudioIntegrityAuditService", AuditService)
    monkeypatch.setattr(service, "_record", lambda path: records[path])
    monkeypatch.setattr(service, "_records", lambda paths: tuple(records[path] for path in paths))
    monkeypatch.setattr(service, "_needs_deep_research", lambda record: record.path == first)
    candidate = SimpleNamespace(
        id="candidate",
        provider_release_id="release",
        artist="Artist",
        album="Album",
        title="Title",
        release_group_id="group",
    )
    monkeypatch.setattr(service, "_artwork_context", lambda _record: (candidate, ()))
    progress: list[object] = []

    result = service.process((first, second), Cancellation(), progress=progress.append)

    assert result.requested == 2
    assert result.audited == 2
    assert result.fingerprinted == 1
    assert result.identified == 1
    assert result.deep_researched == 1
    assert result.artwork_researched == 2
    assert result.artwork_candidates == 4
    assert result.review_candidates == 2
    assert not result.cancelled
    assert regular.paths == [first]
    assert deep.paths == [first]
    assert {item.stage for item in progress} == {
        "Audit",
        "Fingerprint",
        "Identify & research",
        "Deep Research",
        "Artwork",
    }
    completed_audits = [item for item in progress if item.stage == "Audit" and not item.active]
    assert [item.path for item in completed_audits] == [first, second]
    assert [(item.stage_completed, item.stage_total) for item in completed_audits] == [
        (1, 2),
        (2, 2),
    ]
    assert [
        (item.stage_completed, item.stage_total)
        for item in progress
        if item.stage == "Fingerprint" and item.stage_completed is not None
    ] == [(1, 1)]
    assert any(item.active and item.path == first for item in progress)
    assert progress[-1].completed == progress[-1].total
    assert all(call["load_previews"] is False for call in artwork.calls)


def test_full_auto_provider_lane_waits_and_retries_after_mid_window_cooldown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = (tmp_path / "Artist - Track.mp3").absolute()
    record = _record(path, ready=True, identified=False)
    processor = IdentificationProcessor({path: record})
    circuit_snapshots = iter(
        [
            [
                {
                    "provider": "MusicBrainz",
                    "state": "open",
                    "cooldown_remaining_seconds": 2.0,
                }
            ],
            [
                {
                    "provider": "MusicBrainz",
                    "state": "open",
                    "cooldown_remaining_seconds": 2.0,
                }
            ],
            [
                {
                    "provider": "MusicBrainz",
                    "state": "open",
                    "cooldown_remaining_seconds": 1.0,
                }
            ],
            [],
        ]
    )
    service = LibraryProcessingService(
        session_factory=object(),  # type: ignore[arg-type]
        fingerprint=FingerprintProcessor({path: record}),  # type: ignore[arg-type]
        identification_factory=lambda: processor,
        deep_research_factory=lambda: IdentificationProcessor({path: record}),
        provider_circuit_status=lambda: next(circuit_snapshots, []),
    )
    monkeypatch.setattr(processing_module, "AudioIntegrityAuditService", AuditService)
    monkeypatch.setattr(service, "_record", lambda _path: record)
    monkeypatch.setattr(service, "_records", lambda _paths: (record,))
    monkeypatch.setattr(service, "_needs_deep_research", lambda _record: False)
    monkeypatch.setattr(service, "_artwork_context", lambda _record: (None, ()))
    sleep_calls: list[float] = []
    monkeypatch.setattr(processing_module, "time", clock_with_sleep(sleep_calls.append))
    progress: list[object] = []

    result = service.process(
        (path,),
        Cancellation(),
        progress=progress.append,
        research_artwork=False,
        wait_for_provider_recovery=True,
    )

    assert result.identified == 1
    assert not result.cancelled
    assert processor.paths == [path]
    assert sleep_calls == [1.0]
    assert any("recovery wait active" in item.message for item in progress)
    # 0.9.7: readers go by the kind, never by these words.
    assert {item.kind for item in progress if "recovery wait active" in item.message} == {
        "provider_recovery_wait"
    }


def test_full_auto_provider_lane_uses_independent_sources_after_bounded_recovery_wait(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = (tmp_path / "Artist - Track.mp3").absolute()
    record = _record(path, ready=True, identified=False)
    processor = IdentificationProcessor({path: record})
    service = LibraryProcessingService(
        session_factory=object(),  # type: ignore[arg-type]
        fingerprint=FingerprintProcessor({path: record}),  # type: ignore[arg-type]
        identification_factory=lambda: processor,
        deep_research_factory=lambda: IdentificationProcessor({path: record}),
        provider_circuit_status=lambda: [
            {
                "provider": "MusicBrainz",
                "state": "open",
                "cooldown_remaining_seconds": 30.0,
            }
        ],
    )
    monkeypatch.setattr(processing_module, "AudioIntegrityAuditService", AuditService)
    monkeypatch.setattr(service, "_record", lambda _path: record)
    monkeypatch.setattr(service, "_records", lambda _paths: (record,))
    monkeypatch.setattr(service, "_needs_deep_research", lambda _record: False)
    monkeypatch.setattr(service, "_artwork_context", lambda _record: (None, ()))
    monkeypatch.setattr(processing_module, "_PROVIDER_RECOVERY_WAIT_BUDGET_SECONDS", 2.0)
    sleep_calls: list[float] = []
    monkeypatch.setattr(processing_module, "time", clock_with_sleep(sleep_calls.append))
    progress: list[object] = []

    result = service.process(
        (path,),
        Cancellation(),
        progress=progress.append,
        research_artwork=False,
        wait_for_provider_recovery=True,
    )

    assert result.identified == 1
    assert not result.cancelled
    assert processor.paths == [path]
    assert sleep_calls == [1.0, 1.0]
    assert any("recovery budget exhausted" in item.message for item in progress)
    assert {item.kind for item in progress if "recovery budget exhausted" in item.message} == {
        "provider_recovery_exhausted"
    }
    wait_messages = [item.message for item in progress if "recovery wait active" in item.message]
    assert wait_messages
    assert all("at most 2s" in message or "at most 1s" in message for message in wait_messages)
    assert all("30s" not in message for message in wait_messages)


def test_full_auto_provider_recovery_budget_is_shared_across_processing_windows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = tuple((tmp_path / f"Artist - Track {index}.mp3").absolute() for index in range(2))
    records = {path: _record(path, ready=True, identified=False) for path in paths}
    service = LibraryProcessingService(
        session_factory=object(),  # type: ignore[arg-type]
        fingerprint=FingerprintProcessor(records),  # type: ignore[arg-type]
        identification_factory=lambda: IdentificationProcessor(records),
        deep_research_factory=lambda: IdentificationProcessor(records),
        provider_circuit_status=lambda: [
            {
                "provider": "MusicBrainz",
                "state": "open",
                "cooldown_remaining_seconds": 30.0,
            }
        ],
    )
    monkeypatch.setattr(processing_module, "AudioIntegrityAuditService", AuditService)
    monkeypatch.setattr(service, "_record", lambda path: records[path])
    monkeypatch.setattr(
        service, "_records", lambda selected: tuple(records[path] for path in selected)
    )
    monkeypatch.setattr(service, "_needs_deep_research", lambda _record: False)
    monkeypatch.setattr(service, "_artwork_context", lambda _record: (None, ()))
    sleep_calls: list[float] = []
    monkeypatch.setattr(processing_module, "time", clock_with_sleep(sleep_calls.append))
    progress: list[object] = []
    recovery_budget = ProviderRecoveryBudget(total_seconds=2.0)

    for path in paths:
        service.process(
            (path,),
            Cancellation(),
            progress=progress.append,
            research_artwork=False,
            wait_for_provider_recovery=True,
            provider_recovery_budget=recovery_budget,
        )

    assert sleep_calls == [1.0, 1.0]
    assert recovery_budget.remaining_seconds == 0
    assert sum("recovery budget exhausted" in item.message for item in progress) == 1


def test_provider_recovery_budget_records_closed_recovery_without_replenishing_wait() -> None:
    budget = ProviderRecoveryBudget(total_seconds=2.0)
    budget.observe_provider_status(
        [{"provider": "MusicBrainz", "state": "open", "success_count": 3}]
    )
    budget.consume(2.0)
    assert budget.remaining_seconds == 0

    assert not budget.observe_provider_status(
        [{"provider": "MusicBrainz", "state": "closed", "success_count": 3}]
    )
    assert budget.remaining_seconds == 0
    assert not budget.observe_provider_status(
        [{"provider": "MusicBrainz", "state": "open", "success_count": 4}]
    )
    assert budget.remaining_seconds == 0
    assert budget.observe_provider_status(
        [{"provider": "MusicBrainz", "state": "closed", "success_count": 5}]
    )
    assert budget.remaining_seconds == 0
    assert budget.snapshot()["provider_recovery_count"] == 1


def test_identical_fingerprints_do_not_race_one_global_provider_job(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = tuple((tmp_path / f"duplicate-{index}.mp3").absolute() for index in range(2))
    records = {path: _record(path, ready=True, identified=False) for path in paths}
    for record in records.values():
        record.current_fingerprint_id = 77

    class CollisionDetectingProcessor(IdentificationProcessor):
        def __init__(self) -> None:
            super().__init__(records)
            self.guard = Lock()
            self.active = 0
            self.maximum_active = 0

        def identify(self, path: Path, *, is_cancelled: object = None) -> SimpleNamespace:
            with self.guard:
                self.active += 1
                self.maximum_active = max(self.maximum_active, self.active)
            Event().wait(0.03)
            try:
                return super().identify(path, is_cancelled=is_cancelled)
            finally:
                with self.guard:
                    self.active -= 1

    processor = CollisionDetectingProcessor()
    service = LibraryProcessingService(
        session_factory=object(),  # type: ignore[arg-type]
        fingerprint=FingerprintProcessor(records),  # type: ignore[arg-type]
        identification_factory=lambda: processor,
        deep_research_factory=lambda: IdentificationProcessor(records),
    )
    monkeypatch.setattr(processing_module, "AudioIntegrityAuditService", AuditService)
    monkeypatch.setattr(service, "_record", lambda path: records[path])
    monkeypatch.setattr(
        service, "_records", lambda selected: tuple(records[path] for path in selected)
    )
    monkeypatch.setattr(service, "_needs_deep_research", lambda _record: False)
    monkeypatch.setattr(service, "_artwork_context", lambda _record: (None, ()))

    result = service.process(
        paths,
        Cancellation(),
        research_artwork=False,
    )

    assert result.identified == 2
    assert set(processor.paths) == set(paths)
    assert processor.maximum_active == 1


def test_complete_processing_reuses_only_current_source_bound_integrity_audit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = (tmp_path / "already-audited.mp3").absolute()
    path.write_bytes(b"unchanged synthetic audio")
    identity = path.stat()
    record = _record(path, ready=True, identified=True)
    record.audio_integrity_state = "pass"
    record.audio_integrity_version = processing_module.AUDIT_VERSION
    record.audio_integrity_checked_at = datetime.now(UTC)
    record.size_bytes = identity.st_size
    record.modified_time_ns = identity.st_mtime_ns
    service = LibraryProcessingService(
        session_factory=object(),  # type: ignore[arg-type]
        fingerprint=FingerprintProcessor({path: record}),  # type: ignore[arg-type]
        identification_factory=lambda: IdentificationProcessor({path: record}),
        deep_research_factory=lambda: IdentificationProcessor({path: record}),
    )
    monkeypatch.setattr(service, "_record", lambda _path: record)
    monkeypatch.setattr(service, "_records", lambda _paths: (record,))
    monkeypatch.setattr(service, "_needs_deep_research", lambda _record: False)
    monkeypatch.setattr(service, "_artwork_context", lambda _record: (None, ()))

    class UnexpectedAudit:
        def __init__(self, _session_factory: object) -> None:
            raise AssertionError("A current source-bound audit must be reused")

    monkeypatch.setattr(processing_module, "AudioIntegrityAuditService", UnexpectedAudit)
    progress: list[object] = []

    result = service.process((path,), Cancellation(), progress=progress.append)

    assert result.audited == 0
    assert result.audit_reused == 1
    assert any("Reused source-bound integrity audit" in item.message for item in progress)


def test_complete_processing_rechecks_legacy_unverified_album_proposals(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = (tmp_path / "Mike and the Mechanics - The Living Years.mp3").absolute()
    record = _record(path, ready=True, identified=True)
    candidate = SimpleNamespace(
        album="The Singles 1985-2014",
        artist="Mike and the Mechanics",
        title="The Living Years",
        query_summary="Legacy fast-path MusicBrainz proposal.",
    )

    class CandidateRepository:
        def __init__(self, _session: object) -> None:
            pass

        def list_current_candidates(self, _path: Path, *, limit: int) -> tuple[object, ...]:
            assert limit == 1
            return (candidate,)

    monkeypatch.setattr(
        processing_module,
        "IdentificationReviewRepository",
        CandidateRepository,
    )
    service = LibraryProcessingService(
        session_factory=lambda: nullcontext(object()),  # type: ignore[arg-type]
        fingerprint=FingerprintProcessor({path: record}),  # type: ignore[arg-type]
        identification_factory=lambda: IdentificationProcessor({path: record}),
        deep_research_factory=lambda: IdentificationProcessor({path: record}),
    )

    assert service._needs_deep_research(record)
    candidate.query_summary = "Deep Research completed original-album verification v2."
    candidate.album = "Living Years"
    assert service._needs_deep_research(record)
    candidate.query_summary = "Deep Research completed original-album verification v3."
    assert service._needs_deep_research(record)
    candidate.query_summary = "Deep Research completed original-album verification v6."
    assert service._needs_deep_research(record)
    candidate.query_summary = "Deep Research completed original-album verification v7."
    assert service._needs_deep_research(record)
    candidate.query_summary = "Deep Research completed original-album verification v8."
    assert service._needs_deep_research(record)
    candidate.query_summary = "Deep Research completed original-album verification v12."
    assert service._needs_deep_research(record)
    candidate.query_summary = "Deep Research completed original-album verification v18."
    assert not service._needs_deep_research(record)
    assert not service._needs_deep_research(
        SimpleNamespace(
            **(vars(record) | {"path": (tmp_path / "unstructured filename.mp3").absolute()})
        )
    )


def test_complete_processing_rechecks_current_marker_when_explicit_filename_identity_conflicts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = (tmp_path / "Peter Frampton - Shine On.mp3").absolute()
    record = _record(path, ready=True, identified=True)
    candidate = SimpleNamespace(
        album="Jeff Carson",
        artist="Jeff Carson",
        title="Shine On",
        query_summary="Deep Research completed original-album verification v18.",
    )

    class CandidateRepository:
        def __init__(self, _session: object) -> None:
            pass

        def list_current_candidates(self, _path: Path, *, limit: int) -> tuple[object, ...]:
            assert limit == 1
            return (candidate,)

    monkeypatch.setattr(processing_module, "IdentificationReviewRepository", CandidateRepository)
    service = LibraryProcessingService(
        session_factory=lambda: nullcontext(object()),  # type: ignore[arg-type]
        fingerprint=FingerprintProcessor({path: record}),  # type: ignore[arg-type]
        identification_factory=lambda: IdentificationProcessor({path: record}),
        deep_research_factory=lambda: IdentificationProcessor({path: record}),
    )

    assert service._needs_deep_research(record)


def test_complete_processing_repairs_identified_ready_state_with_zero_candidates(
    tmp_path: Path,
) -> None:
    path = (tmp_path / "Lou Rawls - You'll Never Find Another Love Like Mine.mp3").absolute()
    record = _record(path, ready=True, identified=True)
    record.review_state = ReviewState.NOT_READY
    record.candidate_count = 0
    service = LibraryProcessingService(
        session_factory=lambda: nullcontext(object()),  # type: ignore[arg-type]
        fingerprint=FingerprintProcessor({path: record}),  # type: ignore[arg-type]
        identification_factory=lambda: IdentificationProcessor({path: record}),
        deep_research_factory=lambda: IdentificationProcessor({path: record}),
    )

    assert service._needs_deep_research(record)


def test_complete_processing_rechecks_stale_no_change_candidate_with_new_date(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = (tmp_path / "Golden Earring - Vanilla Queen.mp3").absolute()
    record = _record(path, ready=True, identified=True)
    record.review_state = ReviewState.NOT_READY
    record.title = "Vanilla Queen"
    record.artist = "Golden Earring"
    record.album = "Moontan"
    record.date = "2021"
    record.genre = "Classic Rock"
    record.composer = None
    record.producer = None
    record.publisher = "Red Bullet"
    candidate = SimpleNamespace(
        status="proposed",
        title="Vanilla Queen",
        artist="Golden Earring",
        album="Moontan",
        release_date="1973-07-01",
        original_release_date="1973-07-01",
        genre=None,
        composer=None,
        producer=None,
        publisher="Red Bullet",
        provider="musicbrainz-deep-research",
        query_summary="Deep Research completed original-album verification v18.",
    )

    class CandidateRepository:
        def __init__(self, _session: object) -> None:
            pass

        def list_current_candidates(self, _path: Path, *, limit: int) -> tuple[object, ...]:
            assert limit == 1
            return (candidate,)

    monkeypatch.setattr(processing_module, "IdentificationReviewRepository", CandidateRepository)
    service = LibraryProcessingService(
        session_factory=lambda: nullcontext(object()),  # type: ignore[arg-type]
        fingerprint=FingerprintProcessor({path: record}),  # type: ignore[arg-type]
        identification_factory=lambda: IdentificationProcessor({path: record}),
        deep_research_factory=lambda: IdentificationProcessor({path: record}),
    )

    assert service._needs_deep_research(record)
    candidate.status = "applied"
    assert not service._needs_deep_research(record)


def test_complete_processing_rechecks_legacy_applied_compilation_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = (tmp_path / "Johnny Cash - I Walk the Line.mp3").absolute()
    record = _record(path, ready=True, identified=True)
    record.review_state = ReviewState.NOT_READY
    candidate = SimpleNamespace(
        album="Super Hits",
        artist="Johnny Cash",
        title="I Walk the Line",
        provider="musicbrainz-deep-research",
        query_summary="Deep Research completed original-album verification v5.",
    )

    class CandidateRepository:
        def __init__(self, _session: object) -> None:
            pass

        def list_current_candidates(self, _path: Path, *, limit: int) -> tuple[object, ...]:
            assert limit == 1
            return (candidate,)

    monkeypatch.setattr(processing_module, "IdentificationReviewRepository", CandidateRepository)
    service = LibraryProcessingService(
        session_factory=lambda: nullcontext(object()),  # type: ignore[arg-type]
        fingerprint=FingerprintProcessor({path: record}),  # type: ignore[arg-type]
        identification_factory=lambda: IdentificationProcessor({path: record}),
        deep_research_factory=lambda: IdentificationProcessor({path: record}),
    )

    assert service._needs_deep_research(record)


def test_library_processing_resumes_at_exact_completed_stage_boundary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = (tmp_path / "first.mp3").absolute()
    second = (tmp_path / "second.mp3").absolute()
    records = {
        first: _record(first, ready=True, identified=True),
        second: _record(second, ready=True, identified=False),
    }
    records[second].current_fingerprint_id = None
    regular = IdentificationProcessor(records)
    deep = IdentificationProcessor(records)
    artwork = ArtworkProcessor()
    service = LibraryProcessingService(
        session_factory=object(),  # type: ignore[arg-type]
        fingerprint=FingerprintProcessor(records),  # type: ignore[arg-type]
        identification_factory=lambda: regular,
        deep_research_factory=lambda: deep,
        artwork_factory=lambda: artwork,  # type: ignore[arg-type]
    )
    monkeypatch.setattr(
        processing_module,
        "AudioIntegrityAuditService",
        lambda _factory: pytest.fail("completed Audit stage must not run again"),
    )
    monkeypatch.setattr(service, "_record", lambda path: records[path])
    monkeypatch.setattr(service, "_records", lambda paths: tuple(records[path] for path in paths))
    monkeypatch.setattr(service, "_needs_deep_research", lambda _record: True)
    candidate = SimpleNamespace(
        id="candidate",
        provider_release_id="release",
        artist="Artist",
        album="Album",
        title="Title",
        release_group_id="group",
    )
    monkeypatch.setattr(service, "_artwork_context", lambda _record: (candidate, ()))
    progress: list[object] = []

    # Two files: Audit and Fingerprint are complete, as is Identify for the first file.
    result = service.process(
        (first, second),
        Cancellation(),
        progress=progress.append,
        resume_completed_units=5,
    )

    assert not result.cancelled
    assert regular.paths == [second]
    # Both files are deep-researched in parallel lanes (their fingerprints differ), so the fake
    # records them in completion order; each is researched once, in whichever order.
    assert sorted(deep.paths) == [first, second]
    assert progress[0].stage == "Identify & research"
    assert progress[0].path == second
    assert progress[0].completed == 5
    assert progress[-1].completed == progress[-1].total == 10


def test_library_processing_rejects_invalid_resume_progress(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = (tmp_path / "one.mp3").absolute()
    records = {path: _record(path, ready=True, identified=True)}
    service = LibraryProcessingService(
        session_factory=object(),  # type: ignore[arg-type]
        fingerprint=FingerprintProcessor(records),  # type: ignore[arg-type]
        identification_factory=lambda: IdentificationProcessor(records),
        deep_research_factory=lambda: IdentificationProcessor(records),
    )
    monkeypatch.setattr(service, "_record", lambda selected: records[selected])
    monkeypatch.setattr(service, "_records", lambda paths: tuple(records[item] for item in paths))

    with pytest.raises(ValueError, match="resume progress"):
        service.process((path,), Cancellation(), resume_completed_units=6)
    with pytest.raises(ValueError, match="resume progress"):
        service.process((path,), Cancellation(), resume_completed_units=True)


def test_library_processing_deep_researches_six_tracks_concurrently(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = tuple((tmp_path / f"track-{index}.mp3").absolute() for index in range(6))
    records = {path: _record(path, ready=True, identified=True) for path in paths}
    rendezvous = Barrier(6)
    completed_paths: list[Path] = []
    service = LibraryProcessingService(
        session_factory=object(),  # type: ignore[arg-type]
        fingerprint=FingerprintProcessor(records),  # type: ignore[arg-type]
        identification_factory=lambda: IdentificationProcessor(records),
        deep_research_factory=lambda: ConcurrentIdentificationProcessor(
            records, rendezvous, completed_paths
        ),
    )
    monkeypatch.setattr(service, "_record", lambda path: records[path])
    monkeypatch.setattr(
        service, "_records", lambda selected: tuple(records[path] for path in selected)
    )
    monkeypatch.setattr(service, "_needs_deep_research", lambda _record: True)
    monkeypatch.setattr(service, "_artwork_context", lambda _record: (None, ()))
    progress: list[object] = []

    result = service.process(
        paths,
        Cancellation(),
        progress=progress.append,
        resume_completed_units=len(paths) * 3,
    )

    assert result.deep_researched == 6
    assert set(completed_paths) == set(paths)
    deep_progress = [item for item in progress if item.stage == "Deep Research"]
    assert any(item.active and item.stage_total == 6 for item in deep_progress)
    assert deep_progress[-1].stage_completed == 6


def test_library_processing_searches_artwork_for_six_tracks_concurrently(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = tuple((tmp_path / f"Artist - Track {index}.mp3").absolute() for index in range(6))
    records = {path: _record(path, ready=True, identified=True) for path in paths}
    artwork = ArtworkProcessor(Barrier(6))
    candidate = SimpleNamespace(
        id="candidate",
        provider_release_id="release",
        artist="Artist",
        album="Album",
        title="Title",
        release_group_id="group",
    )
    service = LibraryProcessingService(
        session_factory=object(),  # type: ignore[arg-type]
        fingerprint=FingerprintProcessor(records),  # type: ignore[arg-type]
        identification_factory=lambda: IdentificationProcessor(records),
        deep_research_factory=lambda: IdentificationProcessor(records),
        artwork_factory=lambda: artwork,  # type: ignore[arg-type]
    )
    monkeypatch.setattr(service, "_record", lambda path: records[path])
    monkeypatch.setattr(
        service, "_records", lambda selected: tuple(records[path] for path in selected)
    )
    monkeypatch.setattr(service, "_needs_deep_research", lambda _record: False)
    monkeypatch.setattr(service, "_artwork_context", lambda _record: (candidate, ()))

    result = service.process(
        paths,
        Cancellation(),
        resume_completed_units=len(paths) * 4,
    )

    assert result.artwork_researched == 6
    assert len(artwork.calls) == 6


def test_library_processing_fingerprints_three_tracks_concurrently(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = tuple((tmp_path / f"track-{index}.mp3").absolute() for index in range(3))
    records = {path: _record(path, ready=False, identified=False) for path in paths}
    completed_paths: list[Path] = []
    service = LibraryProcessingService(
        session_factory=object(),  # type: ignore[arg-type]
        fingerprint=ConcurrentFingerprintProcessor(records, Barrier(3), completed_paths),  # type: ignore[arg-type]
        identification_factory=lambda: IdentificationProcessor(records),
        deep_research_factory=lambda: IdentificationProcessor(records),
    )
    monkeypatch.setattr(service, "_record", lambda path: records[path])
    monkeypatch.setattr(
        service, "_records", lambda selected: tuple(records[path] for path in selected)
    )
    monkeypatch.setattr(service, "_needs_deep_research", lambda _record: False)
    monkeypatch.setattr(service, "_artwork_context", lambda _record: (None, ()))

    result = service.process(
        paths,
        Cancellation(),
        resume_completed_units=len(paths),
    )

    assert result.fingerprinted == 3
    assert set(completed_paths) == set(paths)


def test_library_processing_identifies_three_tracks_concurrently(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = tuple((tmp_path / f"track-{index}.mp3").absolute() for index in range(3))
    records = {path: _record(path, ready=True, identified=False) for path in paths}
    completed_paths: list[Path] = []
    rendezvous = Barrier(3)
    service = LibraryProcessingService(
        session_factory=object(),  # type: ignore[arg-type]
        fingerprint=FingerprintProcessor(records),  # type: ignore[arg-type]
        identification_factory=lambda: ConcurrentIdentificationProcessor(
            records, rendezvous, completed_paths
        ),
        deep_research_factory=lambda: IdentificationProcessor(records),
    )
    monkeypatch.setattr(service, "_record", lambda path: records[path])
    monkeypatch.setattr(
        service, "_records", lambda selected: tuple(records[path] for path in selected)
    )
    monkeypatch.setattr(service, "_needs_deep_research", lambda _record: False)
    monkeypatch.setattr(service, "_artwork_context", lambda _record: (None, ()))

    result = service.process(
        paths,
        Cancellation(),
        resume_completed_units=len(paths) * 2,
    )

    assert result.identified == 3
    assert set(completed_paths) == set(paths)


def test_library_processing_shares_one_open_provider_budget_across_network_stages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = (tmp_path / "provider-outage.mp3").absolute()
    record = _record(path, ready=True, identified=False)
    service = LibraryProcessingService(
        session_factory=object(),  # type: ignore[arg-type]
        fingerprint=FingerprintProcessor({path: record}),  # type: ignore[arg-type]
        identification_factory=lambda: pytest.fail("Identify must not enter an open circuit"),
        deep_research_factory=lambda: pytest.fail("Deep Research must share the same circuit"),
        provider_circuit_status=lambda: (
            {
                "provider": "MusicBrainz",
                "state": "open",
                "cooldown_remaining_seconds": 30.0,
            },
        ),
    )
    monkeypatch.setattr(service, "_record", lambda _path: record)
    monkeypatch.setattr(service, "_records", lambda _paths: (record,))
    monkeypatch.setattr(service, "_needs_deep_research", lambda _record: True)
    monkeypatch.setattr(service, "_artwork_context", lambda _record: (None, ()))
    progress: list[object] = []

    result = service.process(
        (path,),
        Cancellation(),
        progress=progress.append,
        resume_completed_units=2,
    )

    assert result.provider_deferred == 1
    assert result.identified == 0
    assert result.deep_researched == 0
    assert sum("shared" in item.message.casefold() for item in progress) == 2


def test_library_processing_cancellation_and_bounds_are_fail_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = (tmp_path / "one.mp3").absolute()
    records = {path: _record(path, ready=False, identified=False)}
    service = LibraryProcessingService(
        session_factory=object(),  # type: ignore[arg-type]
        fingerprint=FingerprintProcessor(records),  # type: ignore[arg-type]
        identification_factory=lambda: IdentificationProcessor(records),
        deep_research_factory=lambda: IdentificationProcessor(records),
    )
    monkeypatch.setattr(service, "_record", lambda selected: records[selected])
    monkeypatch.setattr(service, "_records", lambda paths: tuple(records[item] for item in paths))

    result = service.process((path,), Cancellation(allowed=False))

    assert result.cancelled
    assert result.audited == 0
    with pytest.raises(ValueError, match="requires"):
        service.process((), Cancellation())
    # A large cancelled selection must stop without loading the entire inventory.
    result = service.process(
        tuple(tmp_path / f"{index}.mp3" for index in range(100_001)), Cancellation(allowed=False)
    )
    assert result.cancelled and result.audited == 0


def test_processing_pages_keep_one_progress_and_checkpoint_order(tmp_path, monkeypatch):
    paths = tuple(tmp_path / f"{i}.mp3" for i in range(1003))
    records = {path: _record(path, ready=True, identified=True) for path in paths}
    service = LibraryProcessingService(
        session_factory=object(),
        fingerprint=FingerprintProcessor(records),
        identification_factory=lambda: IdentificationProcessor(records),
        deep_research_factory=lambda: IdentificationProcessor(records),
    )

    def part(chunk):
        assert len(chunk) <= 500
        return tuple(records[path] for path in chunk)

    monkeypatch.setattr(service, "_records", part)
    monkeypatch.setattr(service, "_record", records.__getitem__)
    monkeypatch.setattr(service, "_needs_deep_research", lambda _: False)
    progress = []
    result = service.process(
        paths,
        Cancellation(),
        progress=progress.append,
        resume_completed_units=len(paths),
        research_artwork=False,
    )
    assert result.requested == len(paths)
    assert result.audited == 0
    assert not result.cancelled
    completed = [p.completed for p in progress]
    assert completed == sorted(completed)
    assert completed[-1] == len(paths) * 5
    assert {p.total for p in progress} == {len(paths) * 5}


def test_library_result_totals_deep_research_limiter_waits_and_timeouts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.7.18: per-track limiter queueing and safety-limit timeouts reach the run result."""

    from beatneat.application.identification_service import IdentificationOutcome

    first = (tmp_path / "first.mp3").absolute()
    second = (tmp_path / "second.mp3").absolute()
    third = (tmp_path / "third.mp3").absolute()
    records = {path: _record(path, ready=True, identified=True) for path in (first, second, third)}
    outcomes = {
        first: IdentificationOutcome(
            "review_required", 1, "run-1", "Resolved.", limiter_wait_seconds=120.25
        ),
        second: IdentificationOutcome(
            "failed_retryable",
            0,
            "run-2",
            "Deep Research exceeded its per-track safety budget.",
            limiter_wait_seconds=30.5,
            timed_out=True,
        ),
        third: IdentificationOutcome("unresolved", 0, "run-3", "No candidate."),
    }

    class DeepProcessor:
        def identify(self, path: Path, *, is_cancelled: object = None) -> IdentificationOutcome:
            assert is_cancelled is not None
            return outcomes[path]

    service = LibraryProcessingService(
        session_factory=object(),  # type: ignore[arg-type]
        fingerprint=FingerprintProcessor(records),  # type: ignore[arg-type]
        identification_factory=lambda: IdentificationProcessor(records),
        deep_research_factory=lambda: DeepProcessor(),
    )
    monkeypatch.setattr(processing_module, "AudioIntegrityAuditService", AuditService)
    monkeypatch.setattr(service, "_record", lambda path: records[path])
    monkeypatch.setattr(service, "_records", lambda paths: tuple(records[path] for path in paths))
    monkeypatch.setattr(service, "_needs_deep_research", lambda _record: True)
    monkeypatch.setattr(service, "_artwork_context", lambda _record: (None, ()))

    result = service.process((first, second, third), Cancellation(), research_artwork=False)

    assert result.deep_researched == 3
    assert result.deep_research_limiter_wait_seconds == pytest.approx(150.75)
    assert result.deep_research_timeouts == 1
