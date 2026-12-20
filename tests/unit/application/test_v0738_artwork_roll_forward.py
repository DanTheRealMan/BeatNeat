"""0.7.38: a promoted cover whose flush a scanner blocks is committed, not rolled back.

Example (Garth Brooks "The Night Will Only Know", artwork Apply on a NAS): the cover was
promoted, a post-promotion step failed, the rollback that followed could not replace the file
either, and the transaction stayed ROLLBACK_INTENT until startup recovery closed it
RECOVERY_REQUIRED. Four more artwork Applies (Ambrosia, STYX, Eric Clapton, Al Stewart) ended
RECOVERY_REQUIRED within half a second of PROMOTION_INTENT while their files held exactly the
staged bytes and their backups exactly the original. Synthetic fixtures only.
"""

from __future__ import annotations

import hashlib
import os
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from uuid import NAMESPACE_URL, uuid5

import pytest
from mutagen.id3 import APIC, ID3, TIT2
from sqlalchemy import select

from beatneat.application import artwork_mutation as module
from beatneat.application.artwork_mutation import (
    ArtworkMutationAuthorization,
    ArtworkMutationError,
    ArtworkMutationExecutor,
    ArtworkProvenance,
)
from beatneat.audio.id3_writer import EmbeddedArtwork
from beatneat.db.artwork_execution_repository import ArtworkExecutionSnapshotRepository
from beatneat.db.artwork_transaction_repository import ArtworkTransactionEventStore
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import ReviewDecisionModel

_PNG = b"\x89PNG\r\n\x1a\n" + b"verified-artwork"


@pytest.fixture(autouse=True)
def _no_retry_sleep(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    delays: list[float] = []
    monkeypatch.setattr(module, "time", SimpleNamespace(sleep=delays.append))
    return delays


def test_a_brief_flush_denial_is_retried_and_the_cover_commits_normally(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, _no_retry_sleep: list[float]
) -> None:
    source = _source_mp3(tmp_path / "music" / "song.mp3").resolve()
    executor, provenance, authorization, store = _authorized_executor(tmp_path, source)
    _deny_flush_after_promotion(monkeypatch, source, times=2)

    receipt = _apply(executor, source, provenance, authorization, tmp_path)

    assert _events(store, receipt.operation_id) == [
        "INTENT_RECORDED",
        "PREPARED",
        "PROMOTION_INTENT",
        "FILESYSTEM_COMMITTED",
    ]
    assert _no_retry_sleep == [0.05, 0.10]


def test_a_persistent_flush_denial_commits_the_exact_cover_instead_of_rolling_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, _no_retry_sleep: list[float]
) -> None:
    source = _source_mp3(tmp_path / "music" / "song.mp3").resolve()
    original = source.read_bytes()
    executor, provenance, authorization, store = _authorized_executor(tmp_path, source)
    _deny_flush_after_promotion(monkeypatch, source)
    restores: list[Path] = []
    real_replace = module.exact_files.replace

    def replace(src: str | Path, dst: str | Path, **proof) -> None:
        if Path(src).name.endswith(".rollback"):
            restores.append(Path(src))
            raise PermissionError(13, "The process cannot access the file", str(dst))
        real_replace(src, dst, **proof)

    monkeypatch.setattr(module.exact_files, "replace", replace)

    receipt = _apply(executor, source, provenance, authorization, tmp_path)

    assert _events(store, receipt.operation_id) == [
        "INTENT_RECORDED",
        "PREPARED",
        "PROMOTION_INTENT",
        "FILESYSTEM_COMMITTED",
    ]
    assert _no_retry_sleep == [0.05, 0.10, 0.20, 0.40, 0.80]
    assert restores == []
    assert source.read_bytes() != original
    assert receipt.backup_path.read_bytes() == original
    assert hashlib.sha256(source.read_bytes()).hexdigest() == receipt.after.sha256
    assert not tuple(source.parent.glob(".*"))


def test_an_access_failure_after_other_bytes_appeared_is_never_rolled_forward(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _source_mp3(tmp_path / "music" / "song.mp3").resolve()
    executor, provenance, authorization, store = _authorized_executor(tmp_path, source)
    concurrent = b"concurrent external replacement"
    real_fsync = module._fsync_file

    def replaced_then_denied(path: Path) -> None:
        if path == source:
            source.write_bytes(concurrent)
            raise ArtworkMutationError("A transaction file could not be flushed durably.") from (
                PermissionError(13, "The process cannot access the file")
            )
        real_fsync(path)

    monkeypatch.setattr(module, "_fsync_file", replaced_then_denied)

    with pytest.raises(ArtworkMutationError, match=r"preserve|recovery"):
        _apply(executor, source, provenance, authorization, tmp_path)

    assert source.read_bytes() == concurrent
    assert store.list_recent(limit=1)[0].event_type == "RECOVERY_REQUIRED"


def test_a_failed_exact_verification_still_rolls_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _source_mp3(tmp_path / "music" / "song.mp3").resolve()
    original = source.read_bytes()
    executor, provenance, authorization, store = _authorized_executor(tmp_path, source)
    real_fsync = module._fsync_file
    failures: list[int] = []

    def verification_failure(path: Path) -> None:
        if path == source and not failures:
            failures.append(1)
            raise ArtworkMutationError("simulated verification failure")
        real_fsync(path)

    monkeypatch.setattr(module, "_fsync_file", verification_failure)

    with pytest.raises(ArtworkMutationError, match="simulated verification failure"):
        _apply(executor, source, provenance, authorization, tmp_path)

    assert source.read_bytes() == original
    assert store.list_recent(limit=1)[0].event_type == "ROLLED_BACK"


# --- helpers ---------------------------------------------------------------------------------


def _deny_flush_after_promotion(
    monkeypatch: pytest.MonkeyPatch, source: Path, *, times: int | None = None
) -> None:
    real_fsync = module._fsync_file
    original = source.read_bytes()
    denied: list[int] = []

    def flush(path: Path) -> None:
        if (
            path == source
            and source.read_bytes() != original
            and (times is None or len(denied) < times)
        ):
            denied.append(1)
            raise ArtworkMutationError("A transaction file could not be flushed durably.") from (
                PermissionError(13, "The process cannot access the file", str(path))
            )
        real_fsync(path)

    monkeypatch.setattr(module, "_fsync_file", flush)


def _apply(
    executor: ArtworkMutationExecutor,
    source: Path,
    provenance: ArtworkProvenance,
    authorization: ArtworkMutationAuthorization,
    tmp_path: Path,
) -> module.ArtworkMutationReceipt:
    return executor.apply(
        source=source,
        artwork=EmbeddedArtwork(_PNG, "image/png"),
        backup_directory=tmp_path / "backups",
        provenance=provenance,
        authorization=authorization,
    )


def _events(store: ArtworkTransactionEventStore, operation_id: str) -> list[str]:
    return [event.event_type for event in store.list_events(operation_id)]


def _source_mp3(path: Path) -> Path:
    path.parent.mkdir(parents=True)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Preserved title"]))
    tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="old", data=b"old-art"))
    tags.save(path, v2_version=3)
    path.write_bytes(path.read_bytes() + b"\xff\xfb\x90\x64" + b"audio" * 128)
    return path


def _authorized_executor(
    tmp_path: Path, source: Path
) -> tuple[
    ArtworkMutationExecutor,
    ArtworkProvenance,
    ArtworkMutationAuthorization,
    ArtworkTransactionEventStore,
]:
    resolved = Path(os.path.abspath(source))
    context_id = "review-candidate-1"
    provenance = ArtworkProvenance(
        provider_key="itunes",
        provider_name="Apple iTunes",
        candidate_id="artwork-1",
        context_id=context_id,
        expected_url="https://is1-ssl.mzstatic.com/image/a.jpg",
        final_url="https://is1-ssl.mzstatic.com/image/a.jpg",
        payload_sha256=hashlib.sha256(_PNG).hexdigest(),
    )
    event_store = ArtworkTransactionEventStore(
        create_session_factory(create_database(tmp_path / "events.sqlite3"))
    )
    decision_id = str(uuid5(NAMESPACE_URL, f"review:{resolved}:{context_id}"))
    with event_store._session_factory.begin() as session:
        if session.scalar(select(ReviewDecisionModel).where(ReviewDecisionModel.id == decision_id)):
            raise AssertionError("fresh database expected")
        session.add(
            ReviewDecisionModel(
                id=decision_id,
                batch_id=str(uuid5(NAMESPACE_URL, f"batch:{resolved}:{context_id}")),
                inventory_record_id=1,
                candidate_id=context_id,
                path=str(resolved),
                decision="approved",
                reason=None,
                provider="test",
                provider_recording_id="recording-1",
                provider_release_id="release-1",
                proposed_title="Preserved title",
                proposed_artist="Test Artist",
                proposed_album="Test Album",
                confidence_score=1.0,
                decided_at=datetime.now(UTC),
            )
        )
    authorization = ArtworkMutationAuthorization(decision_id, context_id, True)
    with event_store._session_factory.begin() as session:
        ArtworkExecutionSnapshotRepository(session).bind(
            source=resolved, provenance=provenance, authorization=authorization
        )
    return ArtworkMutationExecutor(event_store=event_store), provenance, authorization, event_store
