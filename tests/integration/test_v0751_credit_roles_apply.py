"""0.7.51: an Apply that carries a producer keeps every other involved-people role.

The whole transaction (intent, verified backup, staged copy, verification, promotion, Undo) on
synthetic files: an Apply that keeps the file's own producer (what the approval routes write when
research proposes none) leaves the involved-people list byte-for-byte in order, an Apply with a new
producer replaces only the producer entries, a FLAC with two PRODUCER fields keeps both, and Undo
restores the original bytes. Synthetic fixtures only.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path, PureWindowsPath
from typing import Any, cast
from uuid import NAMESPACE_URL, uuid5

import pytest
from mutagen.flac import FLAC
from mutagen.id3 import ID3, IPLS, TALB, TIPL, TIT2, TMCL, TPE1

from beatneat.application import file_recovery as recovery_module
from beatneat.application import metadata_mutation as mutation_module
from beatneat.application.metadata_mutation import MetadataMutationExecutor
from beatneat.application.mutation_plan import (
    ManagedID3Values,
    MutationAuthorization,
    MutationManifest,
    build_mutation_manifest,
)
from beatneat.audio.media import inspect_media
from beatneat.audio.synthetic_media import write_flac, write_mp2
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.models import ReviewDecisionModel
from beatneat.db.review_execution_repository import ReviewExecutionSnapshotRepository

ROLES = [
    ["engineer", "Ronnie S. Champagne"],
    ["engineer", "Andy Harper"],
    ["mix", "Perry Farrell"],
    ["producer", "Perry Farrell"],
    ["producer", "Dave Jerden"],
    ["DJ-mix", "Rawle James"],
]
MUSICIANS = [["guitar", "Dave Navarro"], ["vocals", "Perry Farrell"]]


@pytest.fixture(autouse=True)
def _portable_verified_delete(monkeypatch: pytest.MonkeyPatch) -> None:
    """Use native recovery where supported. Only simulate removal on other platforms."""
    from beatneat.application.filesystem_safety import removes_verified_files

    if removes_verified_files():
        return

    def remove_after_descriptor_verification(path: Path, verifier: Callable[[int], bool]) -> bool:
        descriptor = os.open(path, os.O_RDONLY)
        try:
            if not verifier(descriptor):
                return False
            path.unlink()
            return True
        finally:
            os.close(descriptor)

    monkeypatch.setattr(
        recovery_module, "remove_verified_file_by_handle", remove_after_descriptor_verification
    )


def test_an_apply_that_keeps_the_producer_keeps_the_whole_list_and_undo_restores(
    tmp_path: Path,
) -> None:
    source = _mp3(tmp_path / "library" / "song.mp3", version=3, ipls=True)
    original = source.read_bytes()
    store = _store(tmp_path)
    metadata = inspect_media(source).metadata
    assert metadata.producer == "Perry Farrell; Dave Jerden"
    manifest = _manifest(tmp_path, source, title="Thank You Boys", producer=metadata.producer)

    receipt = _apply(store, manifest)

    assert _people(source) == {"IPLS": ROLES, "TMCL": MUSICIANS}
    assert inspect_media(source).metadata.title == "Thank You Boys"
    _complete_projection(store, receipt.operation_id)
    MetadataMutationExecutor(event_store=store).undo(receipt)
    assert source.read_bytes() == original


def test_an_apply_with_a_new_producer_replaces_only_the_producer_entries(
    tmp_path: Path,
) -> None:
    source = _mp3(tmp_path / "library" / "song.mp3", version=4, ipls=False)
    store = _store(tmp_path)
    manifest = _manifest(tmp_path, source, title="Thank You Boys", producer="Rick Rubin")

    _apply(store, manifest)

    assert _people(source) == {
        "TIPL": [
            ["engineer", "Ronnie S. Champagne"],
            ["engineer", "Andy Harper"],
            ["mix", "Perry Farrell"],
            ["producer", "Rick Rubin"],
            ["DJ-mix", "Rawle James"],
        ],
        "TMCL": MUSICIANS,
    }
    assert inspect_media(source).metadata.producer == "Rick Rubin"


def test_a_flac_apply_keeps_both_producer_fields(tmp_path: Path) -> None:
    source = write_flac(
        tmp_path / "library" / "song.flac",
        comments={
            "title": ["Song"],
            "artist": ["Jane's Addiction"],
            "producer": ["Perry Farrell", "Dave Jerden"],
        },
    ).resolve()
    store = _store(tmp_path)
    metadata = inspect_media(source).metadata
    manifest = _manifest(tmp_path, source, title="Thank You Boys", producer=metadata.producer)

    _apply(store, manifest)

    tags = FLAC(source).tags
    assert tags is not None
    assert list(tags["PRODUCER"]) == ["Perry Farrell", "Dave Jerden"]
    assert inspect_media(source).metadata.title == "Thank You Boys"


# --- helpers ---------------------------------------------------------------------------------


def _mp3(path: Path, *, version: int, ipls: bool) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    write_mp2(path, layer=3, tags={"title": "Song"})
    tags = ID3(path)
    tags.add(cast(Any, TIT2)(encoding=1, text=["Song"]))
    tags.add(cast(Any, TPE1)(encoding=1, text=["Jane's Addiction"]))
    tags.add(cast(Any, TALB)(encoding=1, text=["Nothing's Shocking"]))
    frame_type = IPLS if ipls else TIPL
    tags.add(cast(Any, frame_type)(encoding=1, people=ROLES))
    tags.add(cast(Any, TMCL)(encoding=1, people=MUSICIANS))
    tags.save(path, v2_version=version)
    return path.resolve()


def _people(path: Path) -> dict[str, list[list[str]]]:
    tags = ID3(path, translate=False)
    return {
        frame_id: [
            [str(role), str(person)]
            for frame in tags.getall(frame_id)
            for role, person in frame.people
        ]
        for frame_id in ("TIPL", "IPLS", "TMCL")
        if tags.getall(frame_id)
    }


def _store(tmp_path: Path) -> FileTransactionEventStore:
    return FileTransactionEventStore(
        create_session_factory(create_database(tmp_path / "transactions.sqlite3"))
    )


def _manifest(
    tmp_path: Path, source: Path, *, title: str, producer: str | None
) -> MutationManifest:
    metadata = inspect_media(source).metadata
    return build_mutation_manifest(
        decision_id=str(uuid5(NAMESPACE_URL, f"mp3-cleaner-v0751:{source}:{title}:{producer}")),
        source=mutation_module.capture_source_identity(source),
        managed_values=ManagedID3Values(
            title=title,
            artist="; ".join(metadata.artists) or None,
            album_artist=metadata.album_artist,
            album=metadata.album,
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            date=None,
            genre=None,
            composer=metadata.composer,
            producer=producer,
            publisher=metadata.publisher,
        ),
        library_root=(tmp_path / "library").resolve(),
        target_relative_path=PureWindowsPath(source.name),
        backup_root=(tmp_path / "backups").resolve(),
    )


def _apply(store: FileTransactionEventStore, manifest: MutationManifest) -> Any:
    authorization = MutationAuthorization(manifest.manifest_id, True, False, "candidate-1")
    values = manifest.managed_values
    with store._session_factory.begin() as session:
        session.add(
            ReviewDecisionModel(
                id=manifest.decision_id,
                batch_id=str(uuid5(NAMESPACE_URL, f"batch:{manifest.decision_id}")),
                inventory_record_id=1,
                candidate_id="candidate-1",
                path=str(manifest.source.path),
                decision="approved",
                reason=None,
                provider="synthetic",
                provider_recording_id=None,
                provider_release_id=None,
                proposed_title=values.title,
                proposed_artist=values.artist,
                proposed_album=values.album,
                proposed_date=values.date,
                proposed_genre=values.genre,
                proposed_composer=values.composer,
                proposed_producer=values.producer,
                proposed_publisher=values.publisher,
                confidence_score=0.99,
                decided_at=datetime(2026, 10, 4, tzinfo=UTC),
            )
        )
        session.flush()
        ReviewExecutionSnapshotRepository(session).bind(manifest, authorization)
    return MetadataMutationExecutor(event_store=store).apply(
        manifest=manifest, authorization=authorization
    )


def _complete_projection(store: FileTransactionEventStore, operation_id: str) -> None:
    latest = store.load_transaction(operation_id)[-1]
    for event_type in ("PROJECTION_INTENT", "PROJECTION_UPDATED", "COMMITTED"):
        latest = store.append(
            operation_id=operation_id,
            parent_operation_id=latest.parent_operation_id,
            transaction_kind=latest.transaction_kind,
            event_type=event_type,  # type: ignore[arg-type]
            payload=latest.payload,
        )
