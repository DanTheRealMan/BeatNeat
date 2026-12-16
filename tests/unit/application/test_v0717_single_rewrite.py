"""One staged rewrite for managed tags and a reviewed front cover (0.7.17)."""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path, PureWindowsPath
from typing import Any
from uuid import NAMESPACE_URL, uuid5

import pytest
from mutagen.id3 import APIC, ID3, TALB, TIT2, TPE1, TXXX
from sqlalchemy import select

import beatneat.application.metadata_mutation as mutation_module
import beatneat.audio.id3_writer as writer_module
from beatneat.application.artwork_mutation import ArtworkProvenance
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    MetadataMutationExecutor,
    receipt_from_event,
)
from beatneat.application.mutation_plan import (
    ManagedID3Values,
    ManifestArtwork,
    MutationAuthorization,
    SourceIdentity,
    build_mutation_manifest,
    deserialize_mutation_manifest,
    serialize_mutation_manifest,
)
from beatneat.audio.id3_reader import read_id3_metadata
from beatneat.audio.id3_writer import EmbeddedArtwork, ID3WriteError, stage_id3_copy
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.models import ReviewDecisionModel
from beatneat.db.review_execution_repository import ReviewExecutionSnapshotRepository

_PNG = b"\x89PNG\r\n\x1a\n" + b"reviewed-front-cover" * 64
_OTHER_PNG = b"\x89PNG\r\n\x1a\n" + b"a-different-cover" * 64
_CANDIDATE = "candidate-1"


def test_stage_id3_copy_writes_tags_and_exact_cover_in_one_tag_save(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _write_source(tmp_path / "source.mp3")
    original = source.read_bytes()
    staged = tmp_path / "staged.mp3"
    saves: list[Path] = []
    real_save = ID3.save

    def counting_save(self: ID3, filething: Any = None, **kwargs: Any) -> None:
        saves.append(Path(str(filething)))
        real_save(self, filething, **kwargs)

    monkeypatch.setattr(ID3, "save", counting_save)

    stage_id3_copy(source, staged, _managed_values(), artwork=_artwork())

    assert saves == [staged]
    assert source.read_bytes() == original
    tags = ID3(staged)
    covers = tags.getall("APIC")
    assert len(covers) == 1
    assert (covers[0].type, covers[0].mime, covers[0].data) == (3, "image/png", _PNG)
    assert tags.getall("TXXX")[0].text == ["preserved"]
    assert read_id3_metadata(staged).title == "New Title"
    assert writer_module._audio_payload_digest(staged) == writer_module._audio_payload_digest(
        source
    )


def test_stage_id3_copy_refuses_a_cover_for_mp4_media(tmp_path: Path) -> None:
    mp4_named_mp3 = tmp_path / "container.mp3"
    mp4_named_mp3.write_bytes(
        b"\x00\x00\x00\x18ftypM4A \x00\x00\x02\x00" + b"\xff\xfb\x90\x64" * 64
    )
    m4a = tmp_path / "song.m4a"
    m4a.write_bytes(b"\x00\x00\x00\x18ftypM4A \x00\x00\x02\x00")

    for source in (mp4_named_mp3, m4a):
        staged = tmp_path / f"staged-{source.suffix[1:]}{source.suffix}"
        with pytest.raises(ID3WriteError):
            stage_id3_copy(source, staged, _managed_values(), artwork=_artwork())
        assert not staged.exists()


def test_single_rewrite_manifest_binds_the_cover_and_round_trips(tmp_path: Path) -> None:
    source = _write_source(tmp_path / "library" / "song.mp3")
    plain = _manifest(tmp_path, source)
    combined = _manifest(tmp_path, source, artwork=_binding())
    other = _manifest(tmp_path, source, artwork=_binding(_OTHER_PNG))

    assert (plain.schema_version, plain.artwork_action, plain.artwork) == (
        4,
        "preserve_existing",
        None,
    )
    assert (combined.schema_version, combined.artwork_action) == (5, "replace_front_cover")
    assert len({plain.manifest_id, combined.manifest_id, other.manifest_id}) == 3
    assert combined.backup_path.parent.name == combined.manifest_id
    document = serialize_mutation_manifest(combined)
    assert deserialize_mutation_manifest(document) == combined
    assert json.loads(document)["artwork"]["payload_sha256"] == hashlib.sha256(_PNG).hexdigest()
    assert _binding().matches(_artwork())
    assert not _binding().matches(_artwork(_OTHER_PNG))


@pytest.mark.parametrize(
    "tamper",
    [
        lambda payload: payload["artwork"].update(byte_count=1),
        lambda payload: payload["artwork"]["provenance"].update(provider_key="brave"),
        lambda payload: payload.update(artwork_action="preserve_existing"),
        lambda payload: payload.pop("artwork"),
        lambda payload: payload.update(schema_version=4),
    ],
)
def test_single_rewrite_manifest_rejects_tampered_cover_binding(
    tmp_path: Path, tamper: Any
) -> None:
    source = _write_source(tmp_path / "library" / "song.mp3")
    payload = json.loads(serialize_mutation_manifest(_manifest(tmp_path, source, _binding())))
    tamper(payload)

    with pytest.raises(ValueError):
        deserialize_mutation_manifest(
            json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        )


def test_single_rewrite_cover_requires_an_mp3_source_and_exact_provenance(
    tmp_path: Path,
) -> None:
    source = tmp_path / "library" / "song.m4a"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"\x00\x00\x00\x18ftypM4A ")
    with pytest.raises(ValueError, match="MP3"):
        _manifest(tmp_path, source, artwork=_binding())
    with pytest.raises(ValueError, match="front cover"):
        replace(_binding(), payload_sha256=hashlib.sha256(_OTHER_PNG).hexdigest())


@pytest.mark.parametrize("moved", [False, True])
def test_single_rewrite_commits_once_and_undo_restores_the_exact_original(
    tmp_path: Path, moved: bool
) -> None:
    source = _write_source(tmp_path / "library" / "incoming" / "song.mp3")
    original = source.read_bytes()
    store = _store(tmp_path)
    manifest = _manifest(
        tmp_path,
        source,
        artwork=_binding(),
        target=PureWindowsPath("New Artist/New Title.mp3" if moved else "incoming/song.mp3"),
    )
    executor = MetadataMutationExecutor(event_store=store)

    receipt = executor.apply(
        manifest=manifest, authorization=_authorize(store, manifest), artwork=_artwork()
    )

    assert [event.event_type for event in store.load_transaction(receipt.operation_id)] == (
        [
            "INTENT_RECORDED",
            "PREPARED",
            "PROMOTION_INTENT",
            "TARGET_PROMOTED",
            "SOURCE_REMOVAL_INTENT",
            "FILESYSTEM_COMMITTED",
        ]
        if moved
        else ["INTENT_RECORDED", "PREPARED", "PROMOTION_INTENT", "FILESYSTEM_COMMITTED"]
    )
    target = manifest.target_path
    assert source.exists() is not moved
    assert receipt.before == manifest.source
    assert receipt.after == mutation_module._identity(target)
    assert manifest.backup_path.read_bytes() == original
    assert not manifest.staging_path.exists()
    covers = ID3(target).getall("APIC")
    assert [cover.data for cover in covers] == [_PNG]
    assert read_id3_metadata(target).title == "New Title"
    committed_payload = store.load_transaction(receipt.operation_id)[-1].payload
    assert deserialize_mutation_manifest(str(committed_payload["manifest_document"])).artwork == (
        _binding()
    )

    _complete_projection(store, receipt.operation_id)
    durable = receipt_from_event(store.load_transaction(receipt.operation_id)[-1])
    assert durable.manifest.artwork == _binding()
    undo = executor.undo(durable)

    assert undo.parent_receipt.operation_id == receipt.operation_id
    assert source.read_bytes() == original
    assert target.exists() is not moved
    if not moved:
        assert target.read_bytes() == original
    assert [cover.data for cover in ID3(source).getall("APIC")] == [b"old-art"]


@pytest.mark.parametrize(
    ("which", "missing", "reason"),
    [
        ("target", False, "it changed since Apply"),
        ("target", True, "the file is gone"),
        ("backup", False, "its backup changed since Apply"),
        ("backup", True, "its backup is gone"),
    ],
)
def test_undo_receipt_refusal_names_the_file_and_what_changed(
    tmp_path: Path, which: str, missing: bool, reason: str
) -> None:
    source = _write_source(tmp_path / "library" / "song.mp3")
    store = _store(tmp_path)
    manifest = _manifest(tmp_path, source, artwork=_binding())
    executor = MetadataMutationExecutor(event_store=store)
    receipt = executor.apply(
        manifest=manifest, authorization=_authorize(store, manifest), artwork=_artwork()
    )
    _complete_projection(store, receipt.operation_id)
    events = store.load_transaction(receipt.operation_id)
    assert executor.latest_undoable_receipt() is not None

    path = receipt.target_path if which == "target" else receipt.backup_path
    if missing:
        path.unlink()
    else:
        path.write_bytes(b"changed by another program")
    with pytest.raises(MetadataMutationError) as caught:
        receipt_from_event(events[-1])

    message = str(caught.value)
    assert "Nothing was undone" in message
    assert str(receipt.target_path) in message
    assert reason in message
    assert executor.latest_undoable_receipt() is None
    assert store.load_transaction(receipt.operation_id) == events


@pytest.mark.parametrize(
    ("artwork", "context"),
    [
        (None, _CANDIDATE),
        (b"other", _CANDIDATE),
        (b"same", "another-candidate"),
    ],
)
def test_single_rewrite_refuses_any_other_cover_before_durable_intent(
    tmp_path: Path, artwork: bytes | None, context: str
) -> None:
    source = _write_source(tmp_path / "library" / "song.mp3")
    original = source.read_bytes()
    store = _store(tmp_path)
    manifest = _manifest(tmp_path, source, artwork=_binding(context=context))
    authorization = _authorize(store, manifest)
    supplied = None if artwork is None else _artwork(_OTHER_PNG if artwork == b"other" else _PNG)

    with pytest.raises(MetadataMutationError, match="before any file changed"):
        MetadataMutationExecutor(event_store=store).apply(
            manifest=manifest, authorization=authorization, artwork=supplied
        )

    assert source.read_bytes() == original
    assert store.list_recent(limit=10) == ()
    assert not manifest.backup_path.exists()


def test_tag_only_manifest_refuses_an_unbound_cover(tmp_path: Path) -> None:
    source = _write_source(tmp_path / "library" / "song.mp3")
    store = _store(tmp_path)
    manifest = _manifest(tmp_path, source)

    with pytest.raises(MetadataMutationError, match="before any file changed"):
        MetadataMutationExecutor(event_store=store).apply(
            manifest=manifest, authorization=_authorize(store, manifest), artwork=_artwork()
        )

    assert store.list_recent(limit=10) == ()


@pytest.mark.parametrize("moved", [False, True])
def test_single_rewrite_verification_failure_rolls_back_to_the_exact_original(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, moved: bool
) -> None:
    source = _write_source(tmp_path / "library" / "incoming" / "song.mp3")
    original = source.read_bytes()
    store = _store(tmp_path)
    manifest = _manifest(
        tmp_path,
        source,
        artwork=_binding(),
        target=PureWindowsPath("New Artist/New Title.mp3" if moved else "incoming/song.mp3"),
    )
    real_same_content = mutation_module._same_content
    checks: list[int] = []

    def fail_promoted_verification(left: SourceIdentity, right: SourceIdentity) -> bool:
        # The first exact comparison after promotion is the promoted-target verification.
        if left.path == manifest.target_path and manifest.target_path.exists() and not checks:
            checks.append(1)
            return False
        return real_same_content(left, right)

    monkeypatch.setattr(mutation_module, "_same_content", fail_promoted_verification)

    with pytest.raises(MetadataMutationError, match="failed exact verification"):
        MetadataMutationExecutor(event_store=store).apply(
            manifest=manifest, authorization=_authorize(store, manifest), artwork=_artwork()
        )

    assert checks == [1]
    assert source.read_bytes() == original
    if moved:
        assert not manifest.target_path.exists()
    assert not manifest.staging_path.exists()
    operation = store.list_recent(limit=1)[0]
    assert [event.event_type for event in store.load_transaction(operation.operation_id)][-2:] == [
        "RECOVERY_INTENT",
        "RECOVERED_NOT_PROMOTED",
    ]
    assert manifest.backup_path.read_bytes() == original


def test_single_rewrite_is_idempotent_only_for_the_same_bound_cover(tmp_path: Path) -> None:
    source = _write_source(tmp_path / "library" / "song.mp3")
    store = _store(tmp_path)
    manifest = _manifest(tmp_path, source, artwork=_binding())
    authorization = _authorize(store, manifest)
    executor = MetadataMutationExecutor(event_store=store)

    first = executor.apply(manifest=manifest, authorization=authorization, artwork=_artwork())
    resumed = executor.apply(manifest=manifest, authorization=authorization, artwork=_artwork())
    assert resumed.operation_id == first.operation_id

    tags_only = _manifest(tmp_path, source)
    with pytest.raises(MetadataMutationError, match="different committed Apply"):
        executor.apply(manifest=tags_only, authorization=_authorize(store, tags_only))


def _artwork(data: bytes = _PNG) -> EmbeddedArtwork:
    return EmbeddedArtwork(data=data, mime_type="image/png")


def _binding(data: bytes = _PNG, *, context: str = _CANDIDATE) -> ManifestArtwork:
    url = "https://is1-ssl.mzstatic.com/image/thumb/Music/front.png"
    return ManifestArtwork.bind(
        _artwork(data),
        ArtworkProvenance(
            provider_key="itunes",
            provider_name="Apple iTunes",
            candidate_id="1440783617",
            context_id=context,
            expected_url=url,
            final_url=url,
            payload_sha256=hashlib.sha256(data).hexdigest(),
        ),
    )


def _managed_values() -> ManagedID3Values:
    return ManagedID3Values(
        title="New Title",
        artist="New Artist",
        album_artist="New Artist",
        album="New Album",
        track_number=2,
        track_total=10,
        disc_number=1,
        disc_total=1,
        date="2026",
        genre="Rock",
    )


def _manifest(
    tmp_path: Path,
    source: Path,
    artwork: ManifestArtwork | None = None,
    *,
    target: PureWindowsPath | None = None,
):  # type: ignore[no-untyped-def]
    library_root = (tmp_path / "library").resolve()
    return build_mutation_manifest(
        decision_id=str(uuid5(NAMESPACE_URL, f"single-rewrite:{source}")),
        source=_identity(source),
        managed_values=_managed_values(),
        library_root=library_root,
        target_relative_path=target
        or PureWindowsPath(*source.resolve().relative_to(library_root).parts),
        backup_root=(tmp_path / "backups").resolve(),
        artwork=artwork,
    )


def _store(tmp_path: Path) -> FileTransactionEventStore:
    return FileTransactionEventStore(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    )


def _authorize(store: FileTransactionEventStore, manifest) -> MutationAuthorization:  # type: ignore[no-untyped-def]
    authorization = MutationAuthorization(
        manifest.manifest_id, True, manifest.requires_source_removal, _CANDIDATE
    )
    with store._session_factory.begin() as session:
        existing = session.scalar(
            select(ReviewDecisionModel).where(ReviewDecisionModel.id == manifest.decision_id)
        )
        if existing is None:
            session.add(
                ReviewDecisionModel(
                    id=manifest.decision_id,
                    batch_id=str(uuid5(NAMESPACE_URL, f"batch:{manifest.decision_id}")),
                    inventory_record_id=1,
                    candidate_id=_CANDIDATE,
                    path=str(manifest.source.path),
                    decision="approved",
                    reason=None,
                    provider="synthetic",
                    provider_recording_id=None,
                    provider_release_id=None,
                    proposed_title=manifest.managed_values.title,
                    proposed_artist=manifest.managed_values.artist,
                    proposed_album=manifest.managed_values.album,
                    proposed_date=manifest.managed_values.date,
                    proposed_genre=manifest.managed_values.genre,
                    confidence_score=0.99,
                    decided_at=datetime(2026, 9, 27, tzinfo=UTC),
                )
            )
            session.flush()
        ReviewExecutionSnapshotRepository(session).bind(manifest, authorization)
    return authorization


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


def _identity(path: Path) -> SourceIdentity:
    stat = path.stat()
    return SourceIdentity(
        path=path.resolve(),
        size_bytes=stat.st_size,
        modified_time_ns=stat.st_mtime_ns,
        sha256_hex=hashlib.sha256(path.read_bytes()).hexdigest(),
    )


def _write_source(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\xff\xfb\x90\x64" + b"audio-payload" * 256)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Old Title"]))
    tags.add(TPE1(encoding=3, text=["Old Artist"]))
    tags.add(TALB(encoding=3, text=["Old Album"]))
    tags.add(TXXX(encoding=3, desc="KEEP-ME", text=["preserved"]))
    tags.add(APIC(encoding=3, mime="image/png", type=3, desc="cover", data=b"old-art"))
    tags.save(path)
    return path
