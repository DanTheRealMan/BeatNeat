"""Exact staged classical tag plans use synthetic media only."""

import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path, PureWindowsPath

import pytest
from mutagen.apev2 import APEv2
from mutagen.flac import FLAC
from mutagen.id3 import ID3, MVIN, MVNM, TIT1, TXXX
from mutagen.mp4 import MP4
from mutagen.oggopus import OggOpus
from mutagen.oggvorbis import OggVorbis
from tests.unit.application.test_metadata_mutation import (
    _complete_projection,
    _managed_values,
    _write_source,
)

from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    MetadataMutationExecutor,
    capture_source_identity,
)
from beatneat.application.mutation_plan import (
    MutationAuthorization,
    build_mutation_manifest,
    deserialize_mutation_manifest,
    serialize_mutation_manifest,
)
from beatneat.audio.ape_media import stage_ape_metadata_copy
from beatneat.audio.asf_media import stage_asf_metadata_copy
from beatneat.audio.flac_media import stage_flac_metadata_copy
from beatneat.audio.id3_writer import (
    ID3WriteError,
    ManagedID3Values,
    rehearse_id3_write,
    stage_id3_copy,
)
from beatneat.audio.media import inspect_media, media_audio_payload_digest
from beatneat.audio.mp4_writer import stage_mp4_metadata_copy
from beatneat.audio.ogg_media import stage_ogg_metadata_copy
from beatneat.audio.synthetic_media import (
    write_ape,
    write_flac,
    write_m4a,
    write_ogg_opus,
    write_ogg_vorbis,
)
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_execution_repository import ReviewExecutionSnapshotRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.classical_tags import ClassicalTags
from beatneat.domain.identification import CandidateProposal
from beatneat.domain.loudness import LoudnessTags
from beatneat.ui.review_items import managed_field_pairs

_CLASSICAL = ClassicalTags("Invented Piano Suite", "Andante", 2)


def test_classical_values_bind_a_distinct_manifest_without_changing_legacy_documents(tmp_path):
    library = tmp_path / "library"
    library.mkdir()
    source = library / "movement.mp3"
    _write_source(source)
    identity = capture_source_identity(source)
    base = {
        "decision_id": "test-decision",
        "source": identity,
        "library_root": library,
        "target_relative_path": PureWindowsPath(source.name),
        "backup_root": tmp_path / "backup",
    }
    legacy = build_mutation_manifest(managed_values=_managed_values(), **base)
    assert "classical_tags" not in json.loads(serialize_mutation_manifest(legacy))["managed_values"]
    with_movement = build_mutation_manifest(
        managed_values=replace(_managed_values(), classical_tags=_CLASSICAL), **base
    )
    document = serialize_mutation_manifest(with_movement)
    pairs = managed_field_pairs(inspect_media(source).metadata, with_movement)
    assert ("Work", None, "Invented Piano Suite") in pairs
    assert ("Movement name", None, "Andante") in pairs
    assert ("Movement number", None, "2") in pairs
    assert with_movement.manifest_id != legacy.manifest_id
    assert deserialize_mutation_manifest(document) == with_movement
    with pytest.raises(ValueError, match="tampered"):
        deserialize_mutation_manifest(
            document.replace('"movement_number":2', '"movement_number":3')
        )


def test_stage_mp3_preserves_grouping_movement_total_and_original_bytes(tmp_path):
    source = tmp_path / "movement.mp3"
    target = tmp_path / ".stage.mp3"
    _write_source(source)
    source_tags = ID3(source)
    source_tags.add(TXXX(encoding=1, desc="work", text=["An earlier work"]))
    source_tags.add(TIT1(encoding=1, text=["A different content grouping"]))
    source_tags.add(MVNM(encoding=1, text=["An earlier movement"]))
    source_tags.add(MVIN(encoding=1, text=["1/8"]))
    source_tags.save(source, v2_version=3)
    before = source.read_bytes()

    normal = tmp_path / ".ordinary.mp3"
    stage_id3_copy(source, normal, _managed_values())
    assert ID3(normal)["TXXX:work"].text == ["An earlier work"]
    assert ID3(normal)["MVIN"].text == ["1/8"]

    values = replace(_managed_values(), classical_tags=_CLASSICAL)
    assert rehearse_id3_write(source, values)
    stage_id3_copy(source, target, values)
    saved = ID3(target)
    assert saved["TXXX:WORK"].text == ["Invented Piano Suite"]
    assert "TXXX:work" not in saved
    assert saved["TIT1"].text == ["A different content grouping"]
    assert saved["MVNM"].text == ["Andante"]
    assert saved["MVIN"].text == ["2/8"]
    observed = inspect_media(target).metadata
    assert observed.work == "Invented Piano Suite"
    assert observed.movement_name == "Andante"
    assert observed.movement_number == "2"
    assert source.read_bytes() == before


@pytest.mark.parametrize(
    ("extension", "write", "stage", "read"),
    [
        (".flac", write_flac, stage_flac_metadata_copy, FLAC),
        (".ogg", write_ogg_vorbis, stage_ogg_metadata_copy, OggVorbis),
        (".opus", write_ogg_opus, stage_id3_copy, OggOpus),
        (".ape", write_ape, stage_ape_metadata_copy, APEv2),
        (".m4a", write_m4a, stage_mp4_metadata_copy, MP4),
    ],
)
def test_classical_tags_stage_in_the_container_format(tmp_path, extension, write, stage, read):
    source = tmp_path / f"recording{extension}"
    target = tmp_path / f".stage{extension}"
    if extension == ".m4a":
        write(source, title="An existing title")
    elif extension == ".opus":
        write(source, comments={"R128_TRACK_GAIN": "128"}, output_gain=64)
    else:
        write(source)
    before = source.read_bytes()
    audio_digest = media_audio_payload_digest(source)
    stage(source, target, replace(_managed_values(), classical_tags=_CLASSICAL))
    audio = read(target)
    tags = audio if extension == ".ape" else audio.tags
    assert tags is not None
    if extension == ".m4a":
        assert tags["\N{COPYRIGHT SIGN}wrk"] == ["Invented Piano Suite"]
        assert tags["\N{COPYRIGHT SIGN}mvn"] == ["Andante"]
        assert tags["\N{COPYRIGHT SIGN}mvi"] == [2]
    else:
        assert list(tags["WORK"]) == ["Invented Piano Suite"]
        assert list(tags["MOVEMENTNAME"]) == ["Andante"]
        assert list(tags["MOVEMENT"]) == ["2"]
    if extension == ".opus":
        assert tags["R128_TRACK_GAIN"] == ["128"]
    observed = inspect_media(target).metadata
    assert observed.work == "Invented Piano Suite"
    assert observed.movement_name == "Andante"
    assert observed.movement_number == "2"
    assert media_audio_payload_digest(target) == audio_digest
    assert source.read_bytes() == before


@pytest.mark.parametrize(
    "isolated_values",
    [
        {"lyrics": "A line"},
        {"loudness_tags": LoudnessTags.measured(-14.0, 0.5, reference_lufs=-18)},
    ],
)
def test_isolated_writes_refuse_a_classical_tag_plan(isolated_values):
    with pytest.raises(ValueError, match="cannot include classical tags"):
        ManagedID3Values(
            title=None,
            artist=None,
            album_artist=None,
            album=None,
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            date=None,
            genre=None,
            classical_tags=_CLASSICAL,
            **isolated_values,
        )


def test_classical_plan_uses_the_exact_review_snapshot_and_restart_safe_undo(tmp_path: Path):
    library = tmp_path / "library"
    source = library / "movement.mp3"
    _write_source(source)
    before = source.read_bytes()
    identity = capture_source_identity(source)
    factory = create_session_factory(create_database(tmp_path / "library.sqlite"))
    store = FileTransactionEventStore(factory)
    with factory.begin() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=source,
            size_bytes=identity.size_bytes,
            modified_time_ns=identity.modified_time_ns,
            status="ok",
        )
        reviews = IdentificationReviewRepository(session)
        (candidate,) = reviews.replace_candidates(
            source,
            (
                CandidateProposal(
                    provider="synthetic",
                    provider_recording_id=None,
                    provider_release_id=None,
                    title="New Title",
                    artist="New Artist",
                    album="New Album",
                    release_group_id=None,
                    release_date=None,
                    original_release_date=None,
                    edition=None,
                    source_url=None,
                    confidence_score=0.98,
                    rank=1,
                    query_summary="Synthetic recording evidence.",
                    retrieved_at=datetime(2026, 11, 23, tzinfo=UTC),
                ),
            ),
        )
        reviews.approve_candidate(source, candidate.id)
        approval = reviews.get_approved_decision(source, candidate.id)
        assert approval is not None
        manifest = build_mutation_manifest(
            decision_id=approval.id,
            source=identity,
            managed_values=replace(
                _managed_values(),
                title=approval.proposed_title,
                artist=approval.proposed_artist,
                album=approval.proposed_album,
                date=approval.proposed_date,
                genre=approval.proposed_genre,
                composer=approval.proposed_composer,
                producer=approval.proposed_producer,
                publisher=approval.proposed_publisher,
                classical_tags=_CLASSICAL,
            ),
            library_root=library,
            target_relative_path=PureWindowsPath(source.name),
            backup_root=tmp_path / "backup",
        )
        authorization = MutationAuthorization(manifest.manifest_id, True, False, candidate.id)

    executor = MetadataMutationExecutor(event_store=store)
    with pytest.raises((MetadataMutationError, ValueError), match=r"(?i)snapshot|authority"):
        executor.apply(manifest=manifest, authorization=authorization)
    assert source.read_bytes() == before
    with factory.begin() as session:
        ReviewExecutionSnapshotRepository(session).bind(manifest, authorization)

    receipt = executor.apply(manifest=manifest, authorization=authorization)
    _complete_projection(store, receipt.operation_id)
    assert receipt.backup_path.read_bytes() == before
    assert inspect_media(source).metadata.movement_name == "Andante"

    restarted = MetadataMutationExecutor(event_store=store)
    recovered = restarted.latest_undoable_receipt()
    assert recovered is not None and recovered.manifest.managed_values.classical_tags == _CLASSICAL
    undo = restarted.undo(recovered)
    _complete_projection(store, undo.operation_id)
    assert source.read_bytes() == before


def test_malformed_id3_movement_total_refuses_the_exact_plan(tmp_path: Path) -> None:
    source = tmp_path / "movement.mp3"
    target = tmp_path / ".stage.mp3"
    _write_source(source)
    tags = ID3(source)
    tags.add(MVIN(encoding=1, text=["1/unknown"]))
    tags.save(source, v2_version=3)
    before = source.read_bytes()
    with pytest.raises(ID3WriteError):
        stage_id3_copy(source, target, replace(_managed_values(), classical_tags=_CLASSICAL))
    assert not target.exists()
    assert source.read_bytes() == before


def test_asf_refuses_an_unsupported_classical_plan_before_staging(tmp_path: Path) -> None:
    target = tmp_path / ".stage.wma"
    with pytest.raises(ID3WriteError, match="movement"):
        stage_asf_metadata_copy(
            tmp_path / "source.wma", target, replace(_managed_values(), classical_tags=_CLASSICAL)
        )
    assert not target.exists()
