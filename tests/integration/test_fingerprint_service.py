"""Durable fingerprint-service stage transitions."""

from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import text

from beatneat.application.fingerprint_service import FingerprintService
from beatneat.audio.fingerprint import (
    FingerprintAvailability,
    FingerprintGenerationError,
    FingerprintResult,
)
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.pipeline import FingerprintState, IdentificationState


def _inventory_with_song(tmp_path: Path):  # type: ignore[no-untyped-def]
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / "song.mp3"
    song.write_bytes(b"0123456789")
    source = song.stat()
    with session_factory() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=song,
            size_bytes=source.st_size,
            modified_time_ns=source.st_mtime_ns,
            status="ok",
        )
        session.commit()
    return session_factory, song


def test_unavailable_fpcalc_persists_blocked_fingerprint_and_identification(tmp_path: Path) -> None:
    session_factory, song = _inventory_with_song(tmp_path)

    class UnavailableAdapter:
        @staticmethod
        def availability() -> FingerprintAvailability:
            return FingerprintAvailability(False, None, "fpcalc is not configured")

        @staticmethod
        def fingerprint(_path: Path) -> FingerprintResult:
            raise AssertionError("unavailable adapter must not run")

    result = FingerprintService(session_factory, UnavailableAdapter()).fingerprint_file(song)

    assert result.fingerprint_state is FingerprintState.BLOCKED
    assert result.identification_state is IdentificationState.BLOCKED
    assert result.unresolved_reason == "fpcalc is not configured"


def test_failed_media_inspection_blocks_fpcalc_without_launching_adapter(tmp_path: Path) -> None:
    session_factory, song = _inventory_with_song(tmp_path)
    with session_factory() as session:
        InventoryRepository(session).mark_inspected(
            path=song,
            status="error",
            error_message="The file is zero-filled and contains no recoverable audio data.",
            title=None,
            artist=None,
            album=None,
            album_artist=None,
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            year=None,
            date=None,
            genre=None,
            artwork_count=0,
            duration_seconds=None,
            bitrate=None,
            sample_rate=None,
            channels=None,
        )
        session.commit()

    class Adapter:
        @staticmethod
        def availability() -> FingerprintAvailability:
            raise AssertionError("fpcalc availability must not be checked for invalid media")

        @staticmethod
        def fingerprint(_path: Path) -> FingerprintResult:
            raise AssertionError("fpcalc must not run for invalid media")

    result = FingerprintService(session_factory, Adapter()).fingerprint_file(song)

    assert result.fingerprint_state is FingerprintState.BLOCKED
    assert "media inspection failed" in (result.unresolved_reason or "").casefold()
    assert "zero-filled" in (result.unresolved_reason or "").casefold()


def test_successful_fingerprint_is_persisted_without_claiming_identification(
    tmp_path: Path,
) -> None:
    session_factory, song = _inventory_with_song(tmp_path)

    class SuccessfulAdapter:
        @staticmethod
        def availability() -> FingerprintAvailability:
            return FingerprintAvailability(True, "fpcalc", "available")

        @staticmethod
        def fingerprint(path: Path) -> FingerprintResult:
            assert path == song
            return FingerprintResult("AQAD-fingerprint", 123.5)

    result = FingerprintService(session_factory, SuccessfulAdapter()).fingerprint_file(song)

    assert result.fingerprint_state is FingerprintState.READY
    assert result.fingerprint == "AQAD-fingerprint"
    assert result.fingerprint_duration_seconds == 123.5
    assert result.fingerprinted_at is not None
    assert result.identification_state is IdentificationState.NOT_STARTED
    assert result.confidence_score is None
    with session_factory() as session:
        persisted = InventoryRepository(session).get_by_path(song)
        fingerprint_count = session.execute(text("select count(*) from fingerprints")).scalar_one()
        algorithm_version = session.execute(
            text("select algorithm_version from fingerprints")
        ).scalar_one()
    assert persisted is not None
    assert persisted.current_fingerprint_id is not None
    assert fingerprint_count == 1
    assert algorithm_version == "2"


def test_fpcalc_failure_is_persisted_with_explainable_reason(tmp_path: Path) -> None:
    session_factory, song = _inventory_with_song(tmp_path)

    class FailingAdapter:
        @staticmethod
        def availability() -> FingerprintAvailability:
            return FingerprintAvailability(True, "fpcalc", "available")

        @staticmethod
        def fingerprint(_path: Path) -> FingerprintResult:
            raise FingerprintGenerationError("audio decoder failed")

    result = FingerprintService(session_factory, FailingAdapter()).fingerprint_file(song)

    assert result.fingerprint_state is FingerprintState.FAILED
    assert result.identification_state is IdentificationState.BLOCKED
    assert result.unresolved_reason == "audio decoder failed"


def test_unexpected_fingerprint_failure_reaches_terminal_state(tmp_path: Path) -> None:
    session_factory, song = _inventory_with_song(tmp_path)

    class CrashingAdapter:
        @staticmethod
        def availability() -> FingerprintAvailability:
            return FingerprintAvailability(True, "fpcalc", "available")

        @staticmethod
        def fingerprint(_path: Path) -> FingerprintResult:
            raise RuntimeError("synthetic unexpected adapter failure")

    result = FingerprintService(session_factory, CrashingAdapter()).fingerprint_file(song)

    assert result.fingerprint_state is FingerprintState.FAILED
    assert result.identification_state is IdentificationState.BLOCKED
    assert result.unresolved_reason == "Unexpected fingerprint generation failure."


def test_fingerprint_result_is_rejected_when_source_snapshot_changes(tmp_path: Path) -> None:
    session_factory, song = _inventory_with_song(tmp_path)

    class RescanningAdapter:
        @staticmethod
        def availability() -> FingerprintAvailability:
            return FingerprintAvailability(True, "fpcalc", "available")

        @staticmethod
        def fingerprint(_path: Path) -> FingerprintResult:
            with session_factory() as session:
                InventoryRepository(session).upsert_discovered_file(
                    path=song,
                    size_bytes=11,
                    modified_time_ns=2,
                    status="ok",
                )
                session.commit()
            return FingerprintResult("fingerprint-of-old-snapshot", 10)

    result = FingerprintService(session_factory, RescanningAdapter()).fingerprint_file(song)

    assert result.size_bytes == 11
    assert result.modified_time_ns == 2
    assert result.fingerprint_state is FingerprintState.NOT_STARTED
    assert result.fingerprint is None
    with session_factory() as session:
        fingerprint_count = session.execute(text("select count(*) from fingerprints")).scalar_one()
    assert fingerprint_count == 0


def test_fingerprint_result_is_rejected_when_live_source_changes_during_generation(
    tmp_path: Path,
) -> None:
    session_factory, song = _inventory_with_song(tmp_path)

    class MutatingAdapter:
        @staticmethod
        def availability() -> FingerprintAvailability:
            return FingerprintAvailability(True, "fpcalc", "available")

        @staticmethod
        def fingerprint(_path: Path) -> FingerprintResult:
            song.write_bytes(b"changed while fpcalc was running")
            return FingerprintResult("fingerprint-of-old-snapshot", 10)

    result = FingerprintService(session_factory, MutatingAdapter()).fingerprint_file(song)

    assert result.size_bytes == song.stat().st_size
    assert result.modified_time_ns == song.stat().st_mtime_ns
    assert result.fingerprint_state is FingerprintState.NOT_STARTED
    assert result.fingerprint is None
    with session_factory() as session:
        fingerprint_count = session.execute(text("select count(*) from fingerprints")).scalar_one()
    assert fingerprint_count == 0


def test_fingerprint_result_is_rolled_back_when_source_changes_before_commit(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    session_factory, song = _inventory_with_song(tmp_path)
    original_attach = IdentificationWorkRepository.attach_fingerprint

    def attach_then_mutate(repository: IdentificationWorkRepository, **kwargs: object) -> object:
        result = original_attach(repository, **kwargs)  # type: ignore[arg-type]
        song.write_bytes(b"changed after database attachment")
        return result

    class SuccessfulAdapter:
        @staticmethod
        def availability() -> FingerprintAvailability:
            return FingerprintAvailability(True, "fpcalc", "available")

        @staticmethod
        def fingerprint(_path: Path) -> FingerprintResult:
            return FingerprintResult("fingerprint-before-commit", 10)

    monkeypatch.setattr(IdentificationWorkRepository, "attach_fingerprint", attach_then_mutate)

    result = FingerprintService(session_factory, SuccessfulAdapter()).fingerprint_file(song)

    assert result.size_bytes == song.stat().st_size
    assert result.modified_time_ns == song.stat().st_mtime_ns
    assert result.fingerprint_state is FingerprintState.NOT_STARTED
    assert result.fingerprint is None


def test_fingerprint_failure_does_not_overwrite_changed_source_snapshot(tmp_path: Path) -> None:
    session_factory, song = _inventory_with_song(tmp_path)

    class RescanningFailureAdapter:
        @staticmethod
        def availability() -> FingerprintAvailability:
            return FingerprintAvailability(True, "fpcalc", "available")

        @staticmethod
        def fingerprint(_path: Path) -> FingerprintResult:
            with session_factory() as session:
                InventoryRepository(session).upsert_discovered_file(
                    path=song,
                    size_bytes=11,
                    modified_time_ns=2,
                    status="ok",
                )
                session.commit()
            raise RuntimeError("unexpected adapter failure")

    result = FingerprintService(session_factory, RescanningFailureAdapter()).fingerprint_file(song)

    assert result.size_bytes == 11
    assert result.modified_time_ns == 2
    assert result.fingerprint_state is FingerprintState.NOT_STARTED
    assert result.unresolved_reason is None


def test_unavailable_fpcalc_clears_stale_current_identification_but_preserves_history(
    tmp_path: Path,
) -> None:
    session_factory, song = _inventory_with_song(tmp_path)
    with session_factory() as session:
        inventory = InventoryRepository(session).get_by_path(song)
        assert inventory is not None
        work = IdentificationWorkRepository(session)
        work.attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="historical-fingerprint",
            duration_seconds=181,
            generated_at=datetime(2026, 7, 25, tzinfo=UTC),
        )
        work.begin_identification_run(
            inventory_record_id=inventory.id,
            resolver_version="1",
            scoring_policy_version="conservative-v1",
            now=datetime(2026, 7, 25, tzinfo=UTC),
        )
        session.execute(
            text(
                "update inventory_records set provider_lookup_state='completed', "
                "identification_state='identified', confidence_score=0.91, "
                "recording_confidence_band='certain', release_confidence_score=0.88, "
                "release_confidence_band='likely', review_state='required', candidate_count=1"
            )
        )
        session.commit()

    class UnavailableAdapter:
        @staticmethod
        def availability() -> FingerprintAvailability:
            return FingerprintAvailability(False, None, "fpcalc is not configured")

        @staticmethod
        def fingerprint(_path: Path) -> FingerprintResult:
            raise AssertionError("unavailable adapter must not run")

    result = FingerprintService(session_factory, UnavailableAdapter()).fingerprint_file(song)

    assert result.fingerprint_state is FingerprintState.BLOCKED
    assert result.current_fingerprint_id is None
    assert result.provider_lookup_state.value == "not_started"
    assert result.identification_state is IdentificationState.BLOCKED
    assert result.confidence_score is None
    assert result.review_state.value == "not_ready"
    assert result.candidate_count == 0
    with session_factory() as session:
        projection = session.execute(
            text(
                "select current_fingerprint_id, current_identification_run_id, "
                "recording_confidence_band, release_confidence_score, "
                "release_confidence_band from inventory_records"
            )
        ).one()
        history = session.execute(
            text(
                "select (select count(*) from fingerprints), "
                "(select count(*) from identification_runs)"
            )
        ).one()
    assert tuple(projection) == (None, None, "unmatched", None, "unmatched")
    assert tuple(history) == (1, 1)
