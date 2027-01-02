"""One reviewed Inbox song has one recoverable change, including its cover."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import stat
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import select
from tests.integration.test_single_rewrite_recovery import _inject_crash
from tests.unit.audio.test_native_audio_formats import _aiff, _dsf, _wavpack

from beatneat.application import inbox_rules
from beatneat.application.artwork_mutation import ArtworkProvenance
from beatneat.application.backup_policy import requires_review_backup
from beatneat.application.file_projection import FileProjectionService
from beatneat.application.file_recovery import recover_file_transactions
from beatneat.application.media_fields_set import fields_set_by
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    MetadataMutationExecutor,
    capture_source_identity,
)
from beatneat.application.mutation_plan import (
    MutationAuthorization,
    MutationManifest,
    deserialize_mutation_manifest,
    serialize_mutation_manifest,
)
from beatneat.audio import synthetic_media as fake
from beatneat.audio.id3_writer import EmbeddedArtwork, ID3WriteError, stage_id3_copy
from beatneat.audio.media import media_audio_payload_digest, read_media_embedded_front_cover
from beatneat.audio.tag_editor import read_editable_tags
from beatneat.audio.tag_preservation import capture, item_texts
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.media_server_receipts import (
    media_changes_for_operation,
    media_receipt_writes_covers,
)
from beatneat.db.models import InventoryRecordModel, ReviewDecisionModel
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_execution_repository import ReviewExecutionSnapshotRepository
from beatneat.domain.inbox import InboxChoices, InboxGrant
from beatneat.domain.loudness import R128_TRACK_GAIN, TRACK_GAIN, TRACK_PEAK, LoudnessTags
from beatneat.domain.musical_tag_values import MusicalTagValues
from beatneat.domain.tag_editor import TagPatch


@pytest.fixture(autouse=True)
def allowed(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """These tests are about the write. test_inbox_run_real.py is about the permission for it."""

    grant = InboxGrant(1, Path(), InboxChoices(), {})
    monkeypatch.setattr(inbox_rules, "may_work_on", lambda songs, session: True)
    with inbox_rules.running(grant):
        yield


_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)
_PATCH = TagPatch.from_mapping(
    {"title": ("Dawn",), "bpm": ("128",), "initial_key": ("F#m",), "mood": ("Upbeat",)}
)
_GAIN = LoudnessTags.measured(-15, 0.84, reference_lufs=-18)
_FORMATS = (
    "dsf",
    "dff",
    "wv",
    "mpc",
    "mp3",
    "mp2",
    "flac",
    "m4a",
    "mp4",
    "ogg",
    "opus",
    "wma",
    "wav",
    "aiff",
    "mka",
    "mkv",
    "webm",
    "ape",
)


def _song(root: Path, suffix: str = "mp3", picture: bytes = _PNG):
    from beatneat.application.inbox_write import InboxSong

    library = root / "songs"
    library.mkdir(exist_ok=True)
    path = library / f"clip.{suffix}"
    if suffix in ("mp3", "mp2"):
        fake.write_mp2(path, layer=3 if suffix == "mp3" else 2, tags={"album": "Keep"})
    elif suffix == "flac":
        fake.write_flac(path, comments={"PRIVATE": "Keep"})
    elif suffix == "mpc":
        path.write_bytes(
            (Path(__file__).parents[1] / "audio" / "fixtures" / "tone-sv8.mpc").read_bytes()
        )
    elif suffix == "opus":
        fake.write_ogg_opus(
            path, comments={"PRIVATE": "Keep", TRACK_GAIN: "+3.00 dB"}, output_gain=75
        )
    elif suffix in ("mka", "mkv", "webm"):
        fake.write_matroska(path, doc_type="webm" if suffix == "webm" else "matroska")
    else:
        {
            "m4a": fake.write_m4a,
            "mp4": fake.write_m4a,
            "wma": fake.write_wma,
            "ogg": fake.write_ogg_vorbis,
            "aiff": _aiff,
            "wav": fake.write_wav,
            "ape": fake.write_ape,
            "wv": _wavpack,
            "dsf": _dsf,
            "dff": fake.write_dff,
        }[suffix](path)
    url = (library / "cover.png").as_uri()
    return InboxSong(
        decision_id=str(uuid4()),
        source=capture_source_identity(path),
        title="Dawn",
        artist="Echo",
        tags=_PATCH,
        loudness=LoudnessTags.from_document({R128_TRACK_GAIN: "-640"})
        if suffix == "opus"
        else _GAIN,
        clear=frozenset({TRACK_GAIN, TRACK_PEAK}) if suffix == "opus" else frozenset(),
        artwork=EmbeddedArtwork(picture, "image/png"),
        provenance=ArtworkProvenance(
            "local", "Local", "front", "candidate", url, url, hashlib.sha256(picture).hexdigest()
        ),
    )


def _plan(root: Path, *songs):
    from beatneat.application.inbox_write import plan_inbox_writes

    return plan_inbox_writes(songs, library_root=root / "songs", backup_root=root / "copies")


def _store(root: Path) -> FileTransactionEventStore:
    return FileTransactionEventStore(create_session_factory(create_database(root / "test.sqlite3")))


def _approve(
    store: FileTransactionEventStore, manifest: MutationManifest, *, provider: str = "inbox"
):
    authority = MutationAuthorization(manifest.manifest_id, True, False, "candidate")
    with store.session_factory.begin() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=manifest.source.path,
            size_bytes=manifest.source.size_bytes,
            modified_time_ns=manifest.source.modified_time_ns,
            status="ok",
        )
        session.add(
            ReviewDecisionModel(
                id=manifest.decision_id,
                batch_id=manifest.decision_id,
                inventory_record_id=1,
                candidate_id="candidate",
                path=str(manifest.source.path),
                decision="approved",
                provider=provider,
                origin="full_auto" if provider == "inbox" else "manual",
                provider_recording_id=manifest.manifest_id,
                keep_current_filename=True,
                proposed_title="Dawn",
                proposed_artist="Echo",
                confidence_score=1.0,
                decided_at=datetime.now(UTC),
            )
        )
        session.flush()
        ReviewExecutionSnapshotRepository(session).bind(manifest, authority)
    return authority


def test_ordinary_decision_cannot_authorize_inbox_fields(tmp_path: Path) -> None:
    from beatneat.db.file_transaction_repository import review_authority_problem

    song = _song(tmp_path)
    (row,) = _plan(tmp_path, song)
    store = _store(tmp_path)
    with store.session_factory.begin() as session:
        session.add(
            ReviewDecisionModel(
                id=song.decision_id,
                batch_id=song.decision_id,
                inventory_record_id=1,
                candidate_id="candidate",
                path=str(song.source.path),
                decision="approved",
                provider="synthetic",
                proposed_title=song.title,
                proposed_artist=song.artist,
                confidence_score=1.0,
                decided_at=datetime.now(UTC),
            )
        )
        session.flush()
        assert review_authority_problem(
            session,
            row.manifest,
            review_candidate_id="candidate",
            source_removal_authorized=False,
            require_snapshot=False,
            manifest_document=serialize_mutation_manifest(row.manifest),
        )


def test_preservation_starts_at_the_verified_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import shutil

    song = _song(tmp_path, "flac")
    (row,) = _plan(tmp_path, song)
    original = shutil.copyfileobj

    def damaged_copy(reader, writer, *args, **kwargs):
        if Path(getattr(writer, "name", "")) == row.manifest.staging_path:
            writer.write(reader.read().replace(b"Keep", b"Lost"))
        else:
            original(reader, writer, *args, **kwargs)

    monkeypatch.setattr(shutil, "copyfileobj", damaged_copy)
    with pytest.raises(ID3WriteError):
        stage_id3_copy(
            song.source.path,
            row.manifest.staging_path,
            row.manifest.managed_values,
            artwork=row.artwork,
        )
    assert not row.manifest.staging_path.exists()


@pytest.mark.parametrize("suffix", _FORMATS)
def test_one_apply_projection_and_restart_undo(tmp_path: Path, suffix: str) -> None:
    song = _song(tmp_path, suffix)
    path = song.source.path
    original = path.read_bytes()
    sound = media_audio_payload_digest(path)
    (row,) = _plan(tmp_path, song)
    assert row.omitted == (("cover",) if suffix == "webm" else ())
    manifest = row.manifest
    assert manifest is not None
    assert deserialize_mutation_manifest(serialize_mutation_manifest(manifest)) == manifest
    assert fields_set_by(manifest.managed_values) == {"title", "other"}
    assert requires_review_backup(manifest) == (suffix != "webm")
    assert not manifest.backup_path.exists() and path.read_bytes() == original
    store = _store(tmp_path)
    approval = _approve(store, manifest)
    executor = MetadataMutationExecutor(event_store=store)
    steps = []
    receipt = executor.apply(
        manifest=manifest, authorization=approval, artwork=row.artwork, on_step=steps.append
    )
    for step in ("create_verified_backup", "write_staged_copy", "promote_staged_copy"):
        assert steps.count(step) == 1
    projection = FileProjectionService(session_factory=store.session_factory)
    projection.project(receipt.operation_id)
    projection.project(receipt.operation_id)
    events = store.load_transaction(receipt.operation_id)
    assert [e.event_type for e in events].count("COMMITTED") == 1
    assert [e.event_type for e in events].count("PROJECTION_UPDATED") == 1
    with store.session_factory() as session:
        assert len(session.scalars(select(InventoryRecordModel)).all()) == 1
    assert media_changes_for_operation(store.session_factory, receipt.operation_id) == (
        (str(path), "modified"),
    )
    assert media_receipt_writes_covers(store.session_factory, receipt.operation_id) == (
        suffix != "webm"
    )
    assert receipt.backup_path.read_bytes() == original
    assert media_audio_payload_digest(path) == sound
    assert read_editable_tags(path)["title"] == ("Dawn",)
    items = capture(path).items
    texts = [text for item in items for text in item_texts(item.value)]
    for value in ("128", "F#m", "Upbeat", *song.loudness.document().values()):
        assert value in texts or (
            value == "128" and any(i.key == "MP4:tmpo" and i.value == "128" for i in items)
        )
    if suffix == "opus":
        assert "Keep" in texts and "+3.00 dB" not in texts
    if suffix != "webm":
        assert read_media_embedded_front_cover(path).data == _PNG
    restarted = MetadataMutationExecutor(event_store=store)
    assert restarted.latest_undoable_receipt() == receipt
    undo = restarted.undo(receipt)
    projection.project(undo.operation_id)
    assert media_changes_for_operation(store.session_factory, undo.operation_id) == (
        (str(path), "modified"),
    )
    assert media_receipt_writes_covers(store.session_factory, undo.operation_id) == (
        suffix != "webm"
    )
    assert path.read_bytes() == original


def test_database_history_reconstructs_eligible_combined_tags(tmp_path: Path) -> None:
    from beatneat.application.review_tag_history import finish_tag_writes, recovered_members
    from beatneat.config import UserSettings
    from beatneat.db.settings_repository import UserSettingsRepository

    song = replace(_song(tmp_path), artwork=None, provenance=None)
    original = song.source.path.read_bytes()
    (row,) = _plan(tmp_path, song)
    store = _store(tmp_path)
    with store.session_factory.begin() as session:
        UserSettingsRepository(session).save(UserSettings(backup_strategy="database_history"))
    authority = _approve(store, row.manifest)
    executor = MetadataMutationExecutor(event_store=store)
    receipt = executor.apply(manifest=row.manifest, authorization=authority)
    projection = FileProjectionService(session_factory=store.session_factory)
    projection.project(receipt.operation_id)
    finish_tag_writes(store.session_factory, [receipt], history=True)
    assert not receipt.backup_path.exists()
    with recovered_members(store.session_factory, [receipt.operation_id]):
        assert receipt.backup_path.read_bytes() == original
        undo = executor.undo(receipt)
        projection.project(undo.operation_id)
    assert song.source.path.read_bytes() == original


def test_preview_binds_only_supported_parts_and_caps_the_batch(tmp_path: Path) -> None:
    song = _song(tmp_path, "flac", _PNG + bytes(1 << 24))
    (row,) = _plan(tmp_path, song)
    assert row.omitted == ("cover",) and row.artwork is None and row.manifest.artwork is None
    assert row.manifest.managed_values.inbox.tags == _PATCH
    songs = [
        replace(
            song,
            decision_id=str(uuid4()),
            source=replace(song.source, path=song.source.path.with_name(f"{i}.flac")),
        )
        for i in range(251)
    ]
    assert len(_plan(tmp_path, *songs[:250])) == 250
    for batch in (songs, [song, song]):
        with pytest.raises(ValueError):
            _plan(tmp_path, *batch)
    only_cover = replace(song, tags=None, loudness=None)
    assert _plan(tmp_path, only_cover)[0].manifest is None


@pytest.mark.parametrize("suffix", ["mp3", "opus"])
def test_wrong_gain_family_is_never_substituted(tmp_path: Path, suffix: str) -> None:
    song = _song(tmp_path, suffix)
    wrong = _GAIN if suffix == "opus" else LoudnessTags.from_document({R128_TRACK_GAIN: "9"})
    (row,) = _plan(tmp_path, replace(song, loudness=wrong))
    assert row.omitted == ("loudness",)
    assert row.manifest.managed_values.inbox.loudness is None
    assert not row.manifest.managed_values.inbox.clear


def test_no_implicit_combination_or_wider_authority(tmp_path: Path) -> None:
    song = _song(tmp_path)
    (row,) = _plan(tmp_path, song)
    manifest = row.manifest
    values = manifest.managed_values
    for extra in (
        {"tag_patch": _PATCH},
        {"musical_tags": MusicalTagValues(bpm=120)},
        {"loudness_tags": _GAIN},
        {"genre": "Jazz"},
    ):
        with pytest.raises(ValueError):
            replace(values, **extra)
    payload = json.loads(serialize_mutation_manifest(manifest))
    del payload["managed_values"]["inbox"]["cover"]
    with pytest.raises(ValueError):
        deserialize_mutation_manifest(json.dumps(payload))
    store = _store(tmp_path)
    with pytest.raises(ValueError):
        _approve(store, manifest, provider="synthetic")
    approval = _approve(store, manifest)
    with pytest.raises(MetadataMutationError):
        MetadataMutationExecutor(event_store=store).apply(
            manifest=manifest,
            authorization=approval,
            artwork=EmbeddedArtwork(_PNG + b"x", "image/png"),
        )
    assert not manifest.backup_path.exists()


@pytest.mark.parametrize(
    "change",
    [
        # Elsewhere the folder's permission decides whether a song in it may be exchanged.
        pytest.param(
            "read-only", marks=pytest.mark.skipif(os.name != "nt", reason="a Windows file mark")
        ),
        "external",
    ],
)
def test_changed_source_or_read_only_stays_intact(tmp_path: Path, change: str) -> None:
    song = _song(tmp_path)
    (row,) = _plan(tmp_path, song)
    store = _store(tmp_path)
    authority = _approve(store, row.manifest)
    path = song.source.path
    if change == "external":
        path.write_bytes(path.read_bytes() + b"other")
    else:
        path.chmod(stat.S_IREAD)
    current = path.read_bytes()
    try:
        with pytest.raises(MetadataMutationError):
            MetadataMutationExecutor(event_store=store).apply(
                manifest=row.manifest, authorization=authority, artwork=row.artwork
            )
        assert path.read_bytes() == current
        assert not row.manifest.staging_path.exists()
    finally:
        path.chmod(stat.S_IWRITE | stat.S_IREAD)


@pytest.mark.parametrize(
    "crash,outcome",
    [
        ("record_intent", "no event"),
        ("before_backup", "RECOVERED_NOT_PROMOTED"),
        ("create_target_folder", "RECOVERED_NOT_PROMOTED"),
        ("write_staged_copy", "RECOVERED_NOT_PROMOTED"),
        ("record_prepared", "RECOVERY_REQUIRED"),
        ("after_staging", "RECOVERY_REQUIRED"),
        ("before_promotion", "RECOVERED_NOT_PROMOTED"),
        ("after_promotion", "FILESYSTEM_COMMITTED"),
        ("before_commit_record", "FILESYSTEM_COMMITTED"),
    ],
)
def test_stops_keep_original_or_one_verified_result(
    tmp_path: Path, crash: str, outcome: str
) -> None:
    song = _song(tmp_path, "flac")
    (row,) = _plan(tmp_path, song)
    original = song.source.path.read_bytes()
    store = _store(tmp_path)
    approval = _approve(store, row.manifest)

    def stop(step: str) -> None:
        if step == crash:
            raise SystemExit

    with pytest.MonkeyPatch.context() as patch:
        if crash.startswith(("before_", "after_")):
            _inject_crash(patch, store, row.manifest, crash, original)
        with pytest.raises(SystemExit):
            MetadataMutationExecutor(event_store=store).apply(
                manifest=row.manifest, authorization=approval, artwork=row.artwork, on_step=stop
            )
    if outcome == "no event":
        assert not store.list_incomplete()
        assert song.source.path.read_bytes() == original
        assert not row.manifest.backup_path.exists()
        return
    (event,) = store.list_incomplete()
    recover_file_transactions(store)
    assert store.load_transaction(event.operation_id)[-1].event_type == outcome
    if crash in {"after_staging", "record_prepared"}:
        assert row.manifest.staging_path.is_file()
        assert row.manifest.backup_path.read_bytes() == original
    if outcome == "FILESYSTEM_COMMITTED":
        assert row.manifest.backup_path.read_bytes() == original
        assert read_editable_tags(song.source.path)["title"] == ("Dawn",)
    else:
        assert song.source.path.read_bytes() == original


@pytest.mark.parametrize("damage", ["title", "tempo", "gain", "cover", "other", "audio"])
def test_one_bad_part_refuses_the_whole_stage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, damage: str
) -> None:
    from mutagen.flac import FLAC

    song = _song(tmp_path, "flac")
    (row,) = _plan(tmp_path, song)
    stage = row.manifest.staging_path
    save = FLAC.save

    def corrupt(audio, *args, **kwargs):
        if damage == "cover":
            audio.clear_pictures()
        elif damage != "audio":
            audio[{"tempo": "BPM", "gain": TRACK_GAIN}.get(damage, damage)] = ["wrong"]
        save(audio, *args, **kwargs)
        if damage == "audio":
            with stage.open("ab") as stream:
                stream.write(b"changed")

    monkeypatch.setattr(FLAC, "save", corrupt)
    with pytest.raises(ID3WriteError):
        stage_id3_copy(song.source.path, stage, row.manifest.managed_values, artwork=row.artwork)
    assert not stage.exists()
