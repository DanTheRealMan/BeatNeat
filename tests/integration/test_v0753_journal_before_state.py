"""0.7.54: the journal keeps each Apply's source tags; the invariant guards the transaction.

Production uses the "Database history only" backup strategy, so a committed write's backup is
released and lost tag data could not be recovered (v0.7.51: of 4,809 producer writes without a
retained backup, 4,668 could not be repaired). Every Apply now records its source's tags compactly
in the PREPARED event (setting ``journal_tag_before_state``, default on), and a write that would
change tag data it does not manage is refused inside the transaction with the source untouched.
Synthetic fixtures only.
"""

from __future__ import annotations

import json
import os
import shutil
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path, PureWindowsPath
from typing import Any, cast
from uuid import NAMESPACE_URL, uuid5

import pytest
from mutagen.id3 import COMM, ID3, TALB, TIPL, TIT2, TPE1, TXXX

import beatneat.audio.id3_writer as id3_writer_module
from beatneat.application import file_recovery as recovery_module
from beatneat.application import metadata_mutation as mutation_module
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    MetadataMutationExecutor,
)
from beatneat.application.mutation_plan import (
    ManagedID3Values,
    MutationAuthorization,
    MutationManifest,
    build_mutation_manifest,
)
from beatneat.audio import tag_preservation
from beatneat.audio.media import inspect_media
from beatneat.audio.synthetic_media import write_mp2
from beatneat.automation.api import media_write_error_detail
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.file_transaction_repository import (
    TAG_BEFORE_STATE_KEY,
    FileTransactionEventStore,
    validate_file_transaction_payload,
)
from beatneat.db.models import ReviewDecisionModel
from beatneat.db.review_execution_repository import ReviewExecutionSnapshotRepository
from beatneat.db.settings_repository import UserSettingsRepository

ROLES = [["engineer", "Ronnie S. Champagne"], ["mix", "Perry Farrell"], ["producer", "P"]]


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


def test_an_apply_records_the_source_tags_in_its_prepared_event(tmp_path: Path) -> None:
    source = _mp3(tmp_path / "library" / "song.mp3")
    original = tmp_path / "original.mp3"
    shutil.copy2(source, original)
    store = _store(tmp_path)

    receipt = _apply(store, _manifest(tmp_path, source, title="Thank You Boys"))

    events = store.load_transaction(receipt.operation_id)
    prepared = [event for event in events if event.event_type == "PREPARED"]
    assert len(prepared) == 1
    state = prepared[0].payload[TAG_BEFORE_STATE_KEY]
    tag_preservation.validate_before_state_document(state)
    assert isinstance(state, dict)
    assert state["snapshot_sha256"] == tag_preservation.capture(original).digest()
    items = cast(list[list[object]], state["items"])
    # Credits first, every role in order.
    assert [item[1] for item in items[:3]] == [
        json.dumps(pair, separators=(",", ":")) for pair in ROLES
    ]
    keys = {str(item[0]) for item in items}
    assert {"ID3:TXXX:ARTISTS", "ID3:COMM::eng", "ID3:TIT2"} <= keys
    # Only the PREPARED event carries it; the later events keep their size.
    assert all(
        TAG_BEFORE_STATE_KEY not in event.payload for event in events if event is not prepared[0]
    )


def test_the_setting_turns_the_before_state_off(tmp_path: Path) -> None:
    source = _mp3(tmp_path / "library" / "song.mp3")
    store = _store(tmp_path)
    with store._session_factory.begin() as session:
        UserSettingsRepository(session).save(UserSettings(journal_tag_before_state=False))

    receipt = _apply(store, _manifest(tmp_path, source, title="Thank You Boys"))

    events = store.load_transaction(receipt.operation_id)
    assert all(TAG_BEFORE_STATE_KEY not in event.payload for event in events)


def test_the_payload_validator_accepts_only_the_exact_before_state_shape(tmp_path: Path) -> None:
    source = _mp3(tmp_path / "library" / "song.mp3")
    store = _store(tmp_path)
    receipt = _apply(store, _manifest(tmp_path, source, title="New"))
    prepared = next(
        event
        for event in store.load_transaction(receipt.operation_id)
        if event.event_type == "PREPARED"
    )
    payload = dict(prepared.payload)
    validate_file_transaction_payload(json.dumps(payload), "file_apply")
    broken = {**payload, TAG_BEFORE_STATE_KEY: {"items": "not a list"}}

    with pytest.raises(ValueError):
        validate_file_transaction_payload(json.dumps(broken), "file_apply")


def test_a_write_that_would_drop_unmanaged_data_is_refused_in_the_transaction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _mp3(tmp_path / "library" / "song.mp3")
    original = source.read_bytes()
    store = _store(tmp_path)
    replace = id3_writer_module._replace_managed_frames

    def lossy(tags: Any, values: ManagedID3Values) -> None:
        replace(tags, values)
        tags.delall("COMM")

    monkeypatch.setattr(id3_writer_module, "_replace_managed_frames", lossy)

    with pytest.raises(MetadataMutationError) as raised:
        _apply(store, _manifest(tmp_path, source, title="New"))

    assert source.read_bytes() == original
    detail = media_write_error_detail(raised.value)
    assert detail is not None and detail["error"] == "metadata_mutation_failed"
    preservation = cast(dict[str, Any], detail["preservation"])
    assert preservation["reason"] == "unmanaged_tag_changed"
    assert [item["key"] for item in preservation["differences"]] == ["ID3:COMM::eng"]
    assert "COMM::eng (ID3)" in str(detail["cause"])
    staged = list((tmp_path / "library").glob("*.stage*"))
    assert staged == []


# --- helpers ---------------------------------------------------------------------------------


def _mp3(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    write_mp2(path, layer=3, tags={"title": "Song"})
    tags = ID3(path)
    tags.add(cast(Any, TIT2)(encoding=1, text=["Song"]))
    tags.add(cast(Any, TPE1)(encoding=1, text=["Jane's Addiction"]))
    tags.add(cast(Any, TALB)(encoding=1, text=["Nothing's Shocking"]))
    tags.add(cast(Any, TIPL)(encoding=1, people=ROLES))
    tags.add(cast(Any, TXXX)(encoding=1, desc="ARTISTS", text=["A", "B"]))
    tags.add(cast(Any, COMM)(encoding=1, lang="eng", desc="", text=["a note"]))
    tags.save(path, v2_version=4)
    return path.resolve()


def _store(tmp_path: Path) -> FileTransactionEventStore:
    return FileTransactionEventStore(
        create_session_factory(create_database(tmp_path / "transactions.sqlite3"))
    )


def _manifest(tmp_path: Path, source: Path, *, title: str) -> MutationManifest:
    metadata = inspect_media(source).metadata
    return build_mutation_manifest(
        decision_id=str(uuid5(NAMESPACE_URL, f"mp3-cleaner-v0753:{source}:{title}")),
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
            producer=metadata.producer,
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
