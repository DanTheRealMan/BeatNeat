"""SQLAlchemy models for scan roots and read-only inventory records."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    and_,
    case,
    column,
    func,
    null,
    select,
    table,
    text,
)
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import DeclarativeBase, Mapped, column_property, mapped_column, object_session
from sqlalchemy.sql.elements import ColumnElement

from beatneat.db.compressed_text import CompressedText, decode, encode, stored_document
from beatneat.domain.mood_measurements import EnergyBand, ValenceBand
from beatneat.domain.musical_tag_values import Mood

# 0.8.x (unreleased; part Z): the lookup fields a journal payload's indexed columns copy, as
# ``json_extract`` returns them. ``None`` for a field the payload does not hold; a field of an
# unexpected JSON type makes the payload "unrepresentable" (it is then stored as text).
_UNREPRESENTABLE: Any = object()


def _json_object(value: str) -> dict[str, Any] | None:
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _text_field(value: object) -> object:
    if value is None or isinstance(value, str):
        return value
    return _UNREPRESENTABLE


def _integer_field(value: object) -> object:
    if value is None or (isinstance(value, int) and not isinstance(value, bool)):
        return value
    return _UNREPRESENTABLE


def file_event_lookup_fields(document: str) -> dict[str, object]:
    """A file event payload's indexed lookup fields (``manifest_decision_id``, ``before_*``)."""

    payload = _json_object(document) or {}
    manifest: object = payload.get("manifest_document")
    if isinstance(manifest, str):
        manifest = _json_object(manifest)
    before = payload.get("before")
    before = before if isinstance(before, dict) else {}
    return {
        "manifest_decision_id": _text_field(
            manifest.get("decision_id") if isinstance(manifest, dict) else None
        ),
        "before_size_bytes": _integer_field(before.get("size_bytes")),
        "before_sha256": _text_field(before.get("sha256_hex")),
    }


def artwork_event_lookup_fields(document: str) -> dict[str, object]:
    """An artwork event payload's indexed lookup fields (``review_decision_id``, ``before_*``)."""

    payload = _json_object(document) or {}
    before = payload.get("before")
    before = before if isinstance(before, dict) else {}
    return {
        "review_decision_id": _text_field(payload.get("review_decision_id")),
        "before_size_bytes": _integer_field(before.get("size_bytes")),
        "before_sha256": _text_field(before.get("sha256")),
    }


def _store_event_payload(model: Any, value: str, fields: dict[str, object]) -> None:
    """Store a journal payload (compressed when that applies) with its lookup fields."""

    representable = all(found is not _UNREPRESENTABLE for found in fields.values())
    stored = encode(value) if representable else value
    if isinstance(stored, bytes):
        model.payload_text, model.payload_compressed = None, stored
    else:
        model.payload_text, model.payload_compressed = stored, None
    for name, found in fields.items():
        setattr(model, name, None if found is _UNREPRESENTABLE else found)


# The fingerprints table as the inventory's shared-fingerprint read sees it.
_FINGERPRINTS = table(
    "fingerprints",
    column("id", Integer),
    column("fingerprint_payload", CompressedText()),
)


class Base(DeclarativeBase):
    """Base class for all persisted models."""


class ScanRootModel(Base):
    """A user-selected scan root and its per-root recursion setting."""

    __tablename__ = "scan_roots"
    __table_args__ = (UniqueConstraint("normalized_path", name="uq_scan_roots_normalized_path"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    path: Mapped[str] = mapped_column(Text, nullable=False)
    normalized_path: Mapped[str] = mapped_column(Text, nullable=False)
    recursive: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    available: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    last_scan_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_scan_finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)


class InventoryRecordModel(Base):
    """One known MP3 path and the read-only facts collected during inspection."""

    __tablename__ = "inventory_records"
    __table_args__ = (
        UniqueConstraint("normalized_path", name="uq_inventory_records_normalized_path"),
        Index("ix_inventory_records_filename", "filename"),
        Index("ix_inventory_records_status", "status"),
        Index(
            "ix_inventory_records_current_fingerprint",
            "current_fingerprint_id",
            "id",
        ),
        # 0.7.78 (migration 0069): which file a run is current for.
        Index("ix_inventory_records_current_run", "current_identification_run_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    path: Mapped[str] = mapped_column(Text, nullable=False)
    normalized_path: Mapped[str] = mapped_column(Text, nullable=False)
    filename: Mapped[str] = mapped_column(Text, nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    modified_time_ns: Mapped[int] = mapped_column(Integer, nullable=False)
    outside_change_observed_at_ns: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    error_message: Mapped[str | None] = mapped_column(Text)
    discovered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    inspected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    metadata_inspection_version: Mapped[int | None] = mapped_column(Integer, default=2)

    title: Mapped[str | None] = mapped_column(Text)
    artist: Mapped[str | None] = mapped_column(Text)
    album_artist: Mapped[str | None] = mapped_column(Text)
    album: Mapped[str | None] = mapped_column(Text)
    track_number: Mapped[int | None] = mapped_column(Integer)
    track_total: Mapped[int | None] = mapped_column(Integer)
    disc_number: Mapped[int | None] = mapped_column(Integer)
    disc_total: Mapped[int | None] = mapped_column(Integer)
    year: Mapped[int | None] = mapped_column(Integer)
    date: Mapped[str | None] = mapped_column(String(32))
    genre: Mapped[str | None] = mapped_column(Text)
    # 0.8.36 part LM (migration 0093): every genre the file holds, in order, as a JSON array
    # (``domain/genre_values``); NULL: read before 0.8.36 (``library.genres.read`` fills it).
    genres: Mapped[str | None] = mapped_column(Text)
    # Playlist rules distinguish missing facts from tags that were never read.
    playlist_audio_ready: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="0")
    playlist_bpm: Mapped[float | None] = mapped_column(Float)
    playlist_musical_key: Mapped[str | None] = mapped_column(Text)
    playlist_moods: Mapped[str | None] = mapped_column(Text)
    composer: Mapped[str | None] = mapped_column(Text)
    producer: Mapped[str | None] = mapped_column(Text)
    publisher: Mapped[str | None] = mapped_column(Text)
    artwork_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    duration_seconds: Mapped[float | None] = mapped_column(Float)
    # 0.7.85 (migration 0072): the header's estimated length when ``duration_seconds`` was
    # counted from the stream's frames instead (audio/mpeg_duration); NULL: the header's stands.
    header_duration_seconds: Mapped[float | None] = mapped_column(Float)
    bitrate: Mapped[int | None] = mapped_column(Integer)
    sample_rate: Mapped[int | None] = mapped_column(Integer)
    channels: Mapped[int | None] = mapped_column(Integer)

    # Read-only structural/technical audit evidence for the current size/mtime snapshot.
    audio_integrity_state: Mapped[str] = mapped_column(
        String(32), nullable=False, default="not_checked", server_default="not_checked"
    )
    audio_integrity_summary: Mapped[str | None] = mapped_column(Text)
    audio_integrity_findings: Mapped[str | None] = mapped_column(Text)
    audio_integrity_version: Mapped[str | None] = mapped_column(String(32))
    audio_integrity_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # Reading tags is never proof that fingerprinting or identification occurred.
    metadata_state: Mapped[str] = mapped_column(
        String(32), nullable=False, default="pending", server_default="pending"
    )
    fingerprint_state: Mapped[str] = mapped_column(
        String(32), nullable=False, default="not_started", server_default="not_started"
    )
    # 0.8.x (unreleased; part Z, migration 0091): the stored column ``fingerprint`` (compressed
    # when long) and ``fingerprint_shared``: when set, the column is NULL and the fingerprint is
    # the payload of the current fingerprint row (``fingerprints``), stored once. Read and write
    # ``fingerprint`` (the hybrid below); storing the row's own copy again or clearing
    # ``current_fingerprint_id`` clears the flag (``trg_inventory_fingerprint_shared_reset``).
    fingerprint_stored: Mapped[str | None] = mapped_column("fingerprint", CompressedText())
    fingerprint_shared: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("0")
    )
    fingerprint_duration_seconds: Mapped[float | None] = mapped_column(Float)
    fingerprinted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # 0.8.x (unreleased; part Y, migration 0090): the fingerprint chain's generation recorded
    # with each attempt (NULL: before 0090, older than any version), why a failed file's audio is
    # unreadable (domain/unreadable_audio: drm_protected, audio_all_zero, not_audio,
    # mostly_undecodable, damaged_frames) and the share of its length an error-tolerant decode
    # covered.
    fingerprint_engine_version: Mapped[int | None] = mapped_column(Integer)
    fingerprint_failure_kind: Mapped[str | None] = mapped_column(String(32))
    fingerprint_decoded_share: Mapped[float | None] = mapped_column(Float)
    provider_lookup_state: Mapped[str] = mapped_column(
        String(32), nullable=False, default="not_started", server_default="not_started"
    )
    current_fingerprint_id: Mapped[int | None] = mapped_column(
        ForeignKey("fingerprints.id", ondelete="SET NULL")
    )
    current_identification_run_id: Mapped[str | None] = mapped_column(
        ForeignKey("identification_runs.id", ondelete="SET NULL")
    )
    identification_state: Mapped[str] = mapped_column(
        String(32), nullable=False, default="not_started", server_default="not_started"
    )
    confidence_score: Mapped[float | None] = mapped_column(Float)
    recording_confidence_band: Mapped[str] = mapped_column(
        String(32), nullable=False, default="unmatched", server_default="unmatched"
    )
    release_confidence_score: Mapped[float | None] = mapped_column(Float)
    release_confidence_band: Mapped[str] = mapped_column(
        String(32), nullable=False, default="unmatched", server_default="unmatched"
    )
    review_state: Mapped[str] = mapped_column(
        String(32), nullable=False, default="not_ready", server_default="not_ready"
    )
    unresolved_reason: Mapped[str | None] = mapped_column(Text)
    candidate_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    identified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    pipeline_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # The current fingerprint row's payload when the fingerprint is stored once (see
    # ``fingerprint_stored``), loaded with the row; NULL otherwise.
    shared_fingerprint_payload: Mapped[str | None] = column_property(
        case(
            (
                and_(fingerprint_stored.is_(None), fingerprint_shared.is_(True)),
                select(_FINGERPRINTS.c.fingerprint_payload)
                .where(_FINGERPRINTS.c.id == current_fingerprint_id)
                .scalar_subquery(),
            ),
            else_=null(),
        )
    )

    @hybrid_property
    def fingerprint(self) -> str | None:
        """The file's fingerprint, stored on the row or once in its fingerprint row."""
        if self.fingerprint_stored is not None or not self.fingerprint_shared:
            return self.fingerprint_stored
        loaded = self.shared_fingerprint_payload
        if loaded is not None or self.current_fingerprint_id is None:
            return loaded
        # Shared since this row was loaded (the column above was read before): read it now.
        session = object_session(self)
        if session is None:
            return None
        return session.scalar(
            select(_FINGERPRINTS.c.fingerprint_payload).where(
                _FINGERPRINTS.c.id == self.current_fingerprint_id
            )
        )

    @fingerprint.inplace.setter
    def _fingerprint_setter(self, value: str | None) -> None:
        self.fingerprint_stored = value
        self.fingerprint_shared = False

    @fingerprint.inplace.update_expression
    @classmethod
    def _fingerprint_update(cls, value: Any) -> list[tuple[Any, Any]]:
        # ``update(InventoryRecordModel).values(fingerprint=...)`` writes the row's own copy.
        return [(cls.fingerprint_stored, value), (cls.fingerprint_shared, False)]

    @fingerprint.inplace.expression
    @classmethod
    def _fingerprint_expression(cls) -> ColumnElement[str | None]:
        shared = (
            select(stored_document(_FINGERPRINTS.c.fingerprint_payload))
            .where(_FINGERPRINTS.c.id == cls.current_fingerprint_id)
            .scalar_subquery()
        )
        return case(
            (and_(cls.fingerprint_stored.is_(None), cls.fingerprint_shared.is_(True)), shared),
            else_=stored_document(cls.fingerprint_stored),
        )


class ScanJobModel(Base):
    """Durable scan job state used for restart and recovery."""

    __tablename__ = "scan_jobs"
    __table_args__ = (
        Index("ix_scan_jobs_status", "status"),
        Index("ix_scan_jobs_updated_at", "updated_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    scope_snapshot: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="queued")
    files_seen: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    files_completed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)


class ProviderCacheEntryModel(Base):
    """Cached non-secret provider responses keyed by provider-local identifiers."""

    __tablename__ = "provider_cache_entries"
    __table_args__ = (
        UniqueConstraint("provider", "cache_key", name="uq_provider_cache_provider_key"),
        Index("ix_provider_cache_entries_expires_at", "expires_at"),
        Index("ix_provider_cache_entries_provider", "provider"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    cache_key: Mapped[str] = mapped_column(String(512), nullable=False)
    payload: Mapped[str] = mapped_column(CompressedText(), nullable=False)
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class FingerprintModel(Base):
    """One deduplicated Chromaprint payload and its generation facts."""

    __tablename__ = "fingerprints"
    __table_args__ = (
        UniqueConstraint(
            "algorithm",
            "algorithm_version",
            "duration_ms",
            "fingerprint_digest",
            name="uq_fingerprints_content",
        ),
        Index("ix_fingerprints_digest", "fingerprint_digest"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    algorithm: Mapped[str] = mapped_column(String(32), nullable=False)
    algorithm_version: Mapped[str] = mapped_column(String(32), nullable=False)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    fingerprint_payload: Mapped[str] = mapped_column(CompressedText(), nullable=False)
    fingerprint_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class IdentificationRunModel(Base):
    """Auditable evidence evaluation for one immutable file snapshot."""

    __tablename__ = "identification_runs"
    __table_args__ = (
        Index("ix_identification_runs_inventory", "inventory_record_id", "id"),
        Index("ix_identification_runs_status", "status", "id"),
        Index(
            "ix_identification_runs_fingerprint_status",
            "fingerprint_id",
            "status",
            "id",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    inventory_record_id: Mapped[int] = mapped_column(
        ForeignKey("inventory_records.id", ondelete="CASCADE"), nullable=False
    )
    fingerprint_id: Mapped[int] = mapped_column(
        ForeignKey("fingerprints.id", ondelete="RESTRICT"), nullable=False
    )
    source_size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    source_modified_time_ns: Mapped[int] = mapped_column(Integer, nullable=False)
    resolver_version: Mapped[str] = mapped_column(String(32), nullable=False)
    scoring_policy_version: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    final_disposition: Mapped[str | None] = mapped_column(String(32))
    summary: Mapped[str | None] = mapped_column(Text)
    summary_kind: Mapped[str | None] = mapped_column(Text)
    settled_values_json: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ProviderLookupJobModel(Base):
    """Deduplicated, restartable provider work for one fingerprint lookup key."""

    __tablename__ = "provider_lookup_jobs"
    __table_args__ = (
        UniqueConstraint("provider", "lookup_kind", "lookup_key", name="uq_provider_lookup_work"),
        Index("ix_provider_lookup_jobs_queue", "status", "next_attempt_at", "id"),
        Index("ix_provider_lookup_jobs_outcome", "provider", "status"),
        Index(
            "ix_provider_lookup_jobs_fingerprint_queue",
            "fingerprint_id",
            "status",
            "next_attempt_at",
            "id",
        ),
        # 0.7.81 (migration 0070): deleting a cache entry finds the jobs naming it.
        Index("ix_provider_lookup_jobs_cache_entry", "cache_entry_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    fingerprint_id: Mapped[int] = mapped_column(
        ForeignKey("fingerprints.id", ondelete="CASCADE"), nullable=False
    )
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    lookup_kind: Mapped[str] = mapped_column(String(64), nullable=False)
    lookup_key: Mapped[str] = mapped_column(String(64), nullable=False)
    request_summary: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_owner: Mapped[str | None] = mapped_column(String(128))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_http_status: Mapped[int | None] = mapped_column(Integer)
    last_error: Mapped[str | None] = mapped_column(Text)
    cache_entry_id: Mapped[int | None] = mapped_column(
        ForeignKey("provider_cache_entries.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ProviderLookupAttemptModel(Base):
    """Immutable terminal outcome for one provider request within one resolver run."""

    __tablename__ = "provider_lookup_attempts"
    __table_args__ = (
        Index("ix_provider_lookup_attempts_run", "identification_run_id", "id"),
        Index("ix_provider_lookup_attempts_job", "provider_lookup_job_id", "id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    identification_run_id: Mapped[str] = mapped_column(
        ForeignKey("identification_runs.id", ondelete="CASCADE"), nullable=False
    )
    provider_lookup_job_id: Mapped[str] = mapped_column(
        ForeignKey("provider_lookup_jobs.id", ondelete="RESTRICT"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    http_status: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ProviderResultModel(Base):
    """Immutable normalized provider facts captured for one identification run."""

    __tablename__ = "provider_results"
    __table_args__ = (
        UniqueConstraint(
            "identification_run_id",
            "provider",
            "result_kind",
            "external_id",
            name="uq_provider_result_run_identity",
        ),
        Index("ix_provider_results_run_provider", "identification_run_id", "provider"),
        Index("ix_provider_results_external", "provider", "external_id"),
        # 0.7.81 (migration 0070): deleting a lookup job finds the results naming it.
        Index("ix_provider_results_lookup_job", "provider_lookup_job_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    identification_run_id: Mapped[str] = mapped_column(
        ForeignKey("identification_runs.id", ondelete="CASCADE"), nullable=False
    )
    provider_lookup_job_id: Mapped[str | None] = mapped_column(
        ForeignKey("provider_lookup_jobs.id", ondelete="SET NULL")
    )
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    result_kind: Mapped[str] = mapped_column(String(64), nullable=False)
    external_id: Mapped[str] = mapped_column(String(128), nullable=False)
    payload: Mapped[str] = mapped_column(CompressedText(), nullable=False)
    from_cache: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ProviderArtistAliasModel(Base):
    """A provider-backed display alias bound to one stable artist identity."""

    __tablename__ = "provider_artist_aliases"
    # 0.7.94 (part A, migration 0075): the reverse lookup by name, covering.
    __table_args__ = (
        Index("ix_provider_aliases_alias", "provider", "normalized_alias", "provider_artist_id"),
    )

    provider: Mapped[str] = mapped_column(String(64), primary_key=True)
    provider_artist_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    normalized_alias: Mapped[str] = mapped_column(String(500), primary_key=True)
    alias: Mapped[str] = mapped_column(Text, nullable=False)
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class IdentificationCandidateModel(Base):
    """One sourced recording/release candidate awaiting or recording review."""

    __tablename__ = "identification_candidates"
    __table_args__ = (
        Index("ix_identification_candidates_inventory_rank", "inventory_record_id", "rank"),
        Index("ix_identification_candidates_run_rank", "identification_run_id", "rank"),
        Index("ix_identification_candidates_status", "status"),
        Index(
            "ix_review_candidate_scope",
            "inventory_record_id",
            "status",
            "identification_run_id",
            "release_confidence_score",
            "confidence_score",
            "rank",
            "id",
            "provider_release_id",
        ),
        # 0.7.94 (part A, migration 0075): the album spelling by release group.
        Index(
            "ix_candidates_applied_release_group",
            "release_group_id",
            sqlite_where=text("status = 'applied'"),
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    inventory_record_id: Mapped[int] = mapped_column(
        ForeignKey("inventory_records.id", ondelete="CASCADE"), nullable=False
    )
    identification_run_id: Mapped[str | None] = mapped_column(
        ForeignKey("identification_runs.id", ondelete="RESTRICT")
    )
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    provider_recording_id: Mapped[str | None] = mapped_column(String(128))
    provider_release_id: Mapped[str | None] = mapped_column(String(128))
    title: Mapped[str] = mapped_column(Text, nullable=False)
    artist: Mapped[str] = mapped_column(Text, nullable=False)
    album: Mapped[str | None] = mapped_column(Text)
    release_group_id: Mapped[str | None] = mapped_column(String(128))
    release_date: Mapped[str | None] = mapped_column(String(32))
    original_release_date: Mapped[str | None] = mapped_column(String(32))
    edition: Mapped[str | None] = mapped_column(Text)
    genre: Mapped[str | None] = mapped_column(Text)
    composer: Mapped[str | None] = mapped_column(Text)
    producer: Mapped[str | None] = mapped_column(Text)
    publisher: Mapped[str | None] = mapped_column(Text)
    release_track_number: Mapped[int | None] = mapped_column(Integer)
    release_track_total: Mapped[int | None] = mapped_column(Integer)
    release_disc_number: Mapped[int | None] = mapped_column(Integer)
    release_disc_total: Mapped[int | None] = mapped_column(Integer)
    album_artist: Mapped[str | None] = mapped_column(Text)
    source_url: Mapped[str | None] = mapped_column(Text)
    confidence_score: Mapped[float] = mapped_column(Float, nullable=False)
    recording_confidence_score: Mapped[float | None] = mapped_column(Float)
    recording_confidence_band: Mapped[str | None] = mapped_column(String(32))
    release_confidence_score: Mapped[float | None] = mapped_column(Float)
    release_confidence_band: Mapped[str | None] = mapped_column(String(32))
    rank: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="proposed")
    query_summary: Mapped[str] = mapped_column(Text, nullable=False)
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # 0.8.25 (part W, migration 0087): the structured "why" the engine recorded beside the
    # sentence (``why_builder.why_record``: ids and facts, rendered when read); NULL for
    # candidates proposed before it.
    why_json: Mapped[str | None] = mapped_column(Text)
    # 0.8.37 (part AC2, migration 0098): the evidence confidence (application/evidence_confidence):
    # the whole proposal's value and the per-field document; NULL for candidates stored before
    # it (``research.confidence.refresh`` fills them) or without evidence.
    evidence_confidence: Mapped[float | None] = mapped_column(Float)
    evidence_confidence_json: Mapped[str | None] = mapped_column(Text)


class CandidateEvidenceModel(Base):
    """One explainable supporting or conflicting observation for a candidate."""

    __tablename__ = "candidate_evidence"
    __table_args__ = (
        Index("ix_candidate_evidence_candidate", "candidate_id"),
        Index("ix_review_evidence_kind", "candidate_id", "kind"),
        # 0.8.37 (part SC, migration 0097): the research evidence that reopens an approved copy
        # (ruling bi), the one kind ``library.approved_contradictions.audit`` reads.
        Index(
            "ix_candidate_evidence_reopen",
            "candidate_id",
            sqlite_where=text("kind = 'va_library_copy_reopen'"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    candidate_id: Mapped[str] = mapped_column(
        ForeignKey("identification_candidates.id", ondelete="CASCADE"), nullable=False
    )
    source: Mapped[str] = mapped_column(String(64), nullable=False)
    kind: Mapped[str] = mapped_column(String(64), nullable=False)
    supports: Mapped[bool] = mapped_column(Boolean, nullable=False)
    weight: Mapped[float] = mapped_column(Float, nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    source_url: Mapped[str | None] = mapped_column(Text)
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class AppSettingModel(Base):
    """A versioned JSON settings document; secret values are not permitted."""

    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class BatchRefusalMemoryModel(Base):
    """One standing refusal of a planned run (0.7.94 part A, migration 0075; until then one
    app-settings document): the operation, the item, the refusal code and the item's state
    identity when it was refused, first and last seen, and how often."""

    __tablename__ = "batch_refusal_memory"
    __table_args__ = (Index("ix_batch_refusal_memory_last_seen", "last_seen"),)

    operation: Mapped[str] = mapped_column(String(128), primary_key=True)
    item: Mapped[str] = mapped_column(Text, primary_key=True)
    code: Mapped[str] = mapped_column(String(128), nullable=False)
    identity: Mapped[str] = mapped_column(Text, nullable=False)
    message: Mapped[str | None] = mapped_column(Text)
    detail_document: Mapped[str | None] = mapped_column(Text)
    first_seen: Mapped[str] = mapped_column(String(40), nullable=False)
    last_seen: Mapped[str] = mapped_column(String(40), nullable=False)
    count: Mapped[int] = mapped_column(Integer, nullable=False)


class ReviewDecisionModel(Base):
    """Immutable snapshot of one explicit Review decision."""

    __tablename__ = "review_decisions"
    __table_args__ = (
        CheckConstraint(
            "(decision = 'approved' AND reason IS NULL) OR "
            "(decision = 'kept_unresolved' AND "
            "length(trim(reason)) BETWEEN 1 AND 500)",
            name="ck_review_decisions_shape",
        ),
        CheckConstraint(
            "length(id) = 36 AND "
            "substr(id, 9, 1) = '-' AND substr(id, 14, 1) = '-' AND "
            "substr(id, 19, 1) = '-' AND substr(id, 24, 1) = '-' AND "
            "length(replace(id, '-', '')) = 32 AND id = lower(id) AND "
            "lower(replace(id, '-', '')) NOT GLOB '*[^0-9a-f]*' AND "
            "length(batch_id) = 36 AND "
            "substr(batch_id, 9, 1) = '-' AND substr(batch_id, 14, 1) = '-' AND "
            "substr(batch_id, 19, 1) = '-' AND substr(batch_id, 24, 1) = '-' AND "
            "length(replace(batch_id, '-', '')) = 32 AND batch_id = lower(batch_id) AND "
            "lower(replace(batch_id, '-', '')) NOT GLOB '*[^0-9a-f]*' AND "
            "typeof(decided_at) = 'text' AND ((length(decided_at) = 19 AND "
            "decided_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9] "
            "[0-9][0-9]:[0-9][0-9]:[0-9][0-9]') OR "
            "(length(decided_at) = 26 AND decided_at GLOB "
            "'[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9] "
            "[0-9][0-9]:[0-9][0-9]:[0-9][0-9]."
            "[0-9][0-9][0-9][0-9][0-9][0-9]')) AND "
            "CAST(substr(decided_at, 1, 4) AS INTEGER) BETWEEN 1 AND 9999 AND "
            "CAST(substr(decided_at, 6, 2) AS INTEGER) BETWEEN 1 AND 12 AND "
            "CAST(substr(decided_at, 9, 2) AS INTEGER) BETWEEN 1 AND "
            "CASE CAST(substr(decided_at, 6, 2) AS INTEGER) "
            "WHEN 2 THEN CASE WHEN "
            "(CAST(substr(decided_at, 1, 4) AS INTEGER) % 4 = 0 AND "
            "(CAST(substr(decided_at, 1, 4) AS INTEGER) % 100 != 0 OR "
            "CAST(substr(decided_at, 1, 4) AS INTEGER) % 400 = 0)) "
            "THEN 29 ELSE 28 END WHEN 4 THEN 30 WHEN 6 THEN 30 "
            "WHEN 9 THEN 30 WHEN 11 THEN 30 ELSE 31 END AND "
            "CAST(substr(decided_at, 12, 2) AS INTEGER) BETWEEN 0 AND 23 AND "
            "CAST(substr(decided_at, 15, 2) AS INTEGER) BETWEEN 0 AND 59 AND "
            "CAST(substr(decided_at, 18, 2) AS INTEGER) BETWEEN 0 AND 59",
            name="ck_review_decisions_identity_time",
        ),
        CheckConstraint(
            "origin IN ('manual', 'full_auto')",
            name="ck_review_decisions_origin",
        ),
        CheckConstraint(
            "inventory_record_id > 0 AND "
            "length(trim(batch_id)) BETWEEN 1 AND 36 AND "
            "length(trim(candidate_id)) BETWEEN 1 AND 200 AND "
            "length(trim(path)) BETWEEN 1 AND 32767 AND "
            "length(trim(provider)) BETWEEN 1 AND 64 AND "
            "(provider_recording_id IS NULL OR "
            "length(trim(provider_recording_id)) BETWEEN 1 AND 200) AND "
            "(provider_release_id IS NULL OR "
            "length(trim(provider_release_id)) BETWEEN 1 AND 200) AND "
            "length(trim(proposed_title)) BETWEEN 1 AND 4096 AND "
            "length(trim(proposed_artist)) BETWEEN 1 AND 4096 AND "
            "(proposed_album IS NULL OR length(trim(proposed_album)) BETWEEN 1 AND 4096) AND "
            "(proposed_date IS NULL OR length(trim(proposed_date)) BETWEEN 4 AND 10) AND "
            "confidence_score BETWEEN 0.0 AND 1.0",
            name="ck_review_decisions_valid_snapshot",
        ),
        Index("ix_review_decisions_decided_at", "decided_at"),
        Index("ix_review_decisions_batch_id", "batch_id"),
        # 0.7.78 (migration 0069): the research-retention guard looks decisions up by candidate.
        Index("ix_review_decisions_candidate", "candidate_id"),
        # 0.7.94 (part A, migration 0075): the latest decision of a track.
        Index("ix_review_decisions_record_sequence", "inventory_record_id", "sequence"),
    )

    sequence: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    id: Mapped[str] = mapped_column(String(36), nullable=False, unique=True)
    batch_id: Mapped[str] = mapped_column(String(36), nullable=False)
    inventory_record_id: Mapped[int] = mapped_column(Integer, nullable=False)
    candidate_id: Mapped[str] = mapped_column(String(200), nullable=False)
    path: Mapped[str] = mapped_column(Text, nullable=False)
    decision: Mapped[str] = mapped_column(String(32), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text)
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    provider_recording_id: Mapped[str | None] = mapped_column(String(200))
    provider_release_id: Mapped[str | None] = mapped_column(String(200))
    proposed_title: Mapped[str] = mapped_column(Text, nullable=False)
    proposed_lyrics: Mapped[str | None] = mapped_column(Text)
    proposed_artist: Mapped[str] = mapped_column(Text, nullable=False)
    proposed_album: Mapped[str | None] = mapped_column(Text)
    proposed_date: Mapped[str | None] = mapped_column(String(32))
    proposed_genre: Mapped[str | None] = mapped_column(Text)
    proposed_composer: Mapped[str | None] = mapped_column(Text)
    proposed_producer: Mapped[str | None] = mapped_column(Text)
    proposed_publisher: Mapped[str | None] = mapped_column(Text)
    keep_current_filename: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    kept_release_values_json: Mapped[str] = mapped_column(
        Text, nullable=False, default="{}", server_default="{}"
    )
    review_choices_json: Mapped[str | None] = mapped_column(Text)
    confidence_score: Mapped[float] = mapped_column(Float, nullable=False)
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    origin: Mapped[str] = mapped_column(
        String(32), nullable=False, default="manual", server_default="manual"
    )


class ReviewExecutionSnapshotModel(Base):
    """An immutable exact execution authorization for a Review decision."""

    __tablename__ = "review_execution_snapshots"
    __table_args__ = (
        CheckConstraint(
            "length(decision_id) BETWEEN 1 AND 200 AND decision_id = trim(decision_id) AND "
            "length(manifest_id) = 64 AND manifest_id NOT GLOB '*[^0-9a-f]*' AND "
            "length(candidate_id) BETWEEN 1 AND 200 AND candidate_id = trim(candidate_id) AND "
            "length(source_path) BETWEEN 1 AND 32767 AND "
            "length(manifest_document) BETWEEN 2 AND 65536 AND apply_authorized = 1",
            name="ck_review_execution_snapshot_shape",
        ),
        Index("ix_review_execution_snapshot_candidate", "candidate_id", "source_path"),
        Index("ix_review_execution_snapshot_decision", "decision_id"),
    )

    manifest_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    decision_id: Mapped[str] = mapped_column(
        String(200), ForeignKey("review_decisions.id"), nullable=False
    )
    candidate_id: Mapped[str] = mapped_column(String(200), nullable=False)
    source_path: Mapped[str] = mapped_column(Text, nullable=False)
    manifest_document: Mapped[str] = mapped_column(CompressedText(), nullable=False)
    apply_authorized: Mapped[bool] = mapped_column(Boolean, nullable=False)
    source_removal_authorized: Mapped[bool] = mapped_column(Boolean, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ArtworkAuthorizationModel(Base):
    """One explicit artwork-only approval, independent of metadata Review state."""

    __tablename__ = "artwork_authorizations"
    __table_args__ = (
        CheckConstraint(
            "length(id) = 36 AND id = trim(id) AND "
            "length(candidate_id) BETWEEN 1 AND 200 AND candidate_id = trim(candidate_id) AND "
            "length(source_path) BETWEEN 1 AND 32767",
            name="ck_artwork_authorization_shape",
        ),
        Index("ix_artwork_authorization_candidate", "candidate_id", "source_path"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    candidate_id: Mapped[str] = mapped_column(String(200), nullable=False)
    source_path: Mapped[str] = mapped_column(Text, nullable=False)
    authorized_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ArtworkExecutionSnapshotModel(Base):
    """One immutable exact artwork execution authorization bound to artwork consent."""

    __tablename__ = "artwork_execution_snapshots"
    __table_args__ = (
        CheckConstraint(
            "length(decision_id) BETWEEN 1 AND 200 AND decision_id = trim(decision_id) AND "
            "length(candidate_id) BETWEEN 1 AND 200 AND candidate_id = trim(candidate_id) AND "
            "length(source_path) BETWEEN 1 AND 32767 AND "
            "length(snapshot_document) BETWEEN 2 AND 65536 AND apply_authorized = 1",
            name="ck_artwork_execution_snapshot_shape",
        ),
        Index("ix_artwork_execution_snapshot_candidate", "candidate_id", "source_path"),
        # 0.7.94 (part A, migration 0075): the snapshots of one file.
        Index("ix_artwork_snapshots_source_path", "source_path"),
    )

    decision_id: Mapped[str] = mapped_column(
        String(200), ForeignKey("artwork_authorizations.id"), primary_key=True
    )
    candidate_id: Mapped[str] = mapped_column(String(200), nullable=False)
    source_path: Mapped[str] = mapped_column(Text, nullable=False)
    snapshot_document: Mapped[str] = mapped_column(CompressedText(), nullable=False)
    apply_authorized: Mapped[bool] = mapped_column(Boolean, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class MutationJournalModel(Base):
    """Immutable non-executable mutation plan with a cancellable lifecycle."""

    __tablename__ = "mutation_journal"
    __table_args__ = (
        CheckConstraint(
            "(status = 'planned' AND cancelled_at IS NULL AND cancellation_reason IS NULL) OR "
            "(status = 'cancelled' AND cancelled_at IS NOT NULL "
            "AND cancellation_reason = trim(cancellation_reason) "
            "AND instr(cancellation_reason, char(0)) = 0 "
            "AND length(cancellation_reason) BETWEEN 1 AND 1000)",
            name="ck_mutation_journal_status_shape",
        ),
        CheckConstraint(
            "length(manifest_id) = 64 AND manifest_id NOT GLOB '*[^0-9a-f]*' AND "
            "length(decision_id) BETWEEN 1 AND 200 AND decision_id = trim(decision_id) AND "
            "instr(decision_id, char(0)) = 0 AND "
            "length(manifest_document) BETWEEN 1 AND 65536",
            name="ck_mutation_journal_identity_document",
        ),
        CheckConstraint(
            "typeof(created_at) = 'text' AND length(created_at) = 26 AND "
            "created_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9] "
            "[0-9][0-9]:[0-9][0-9]:[0-9][0-9]."
            "[0-9][0-9][0-9][0-9][0-9][0-9]' AND "
            "CAST(substr(created_at, 1, 4) AS INTEGER) BETWEEN 1 AND 9999 AND "
            "typeof(updated_at) = 'text' AND length(updated_at) = 26 AND "
            "updated_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9] "
            "[0-9][0-9]:[0-9][0-9]:[0-9][0-9]."
            "[0-9][0-9][0-9][0-9][0-9][0-9]' AND "
            "CAST(substr(updated_at, 1, 4) AS INTEGER) BETWEEN 1 AND 9999 AND "
            "updated_at >= created_at AND "
            "(cancelled_at IS NULL OR (typeof(cancelled_at) = 'text' AND "
            "length(cancelled_at) = 26 AND cancelled_at GLOB "
            "'[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9] "
            "[0-9][0-9]:[0-9][0-9]:[0-9][0-9]."
            "[0-9][0-9][0-9][0-9][0-9][0-9]' AND "
            "CAST(substr(cancelled_at, 1, 4) AS INTEGER) BETWEEN 1 AND 9999 "
            "AND cancelled_at = updated_at)) AND "
            "((status = 'planned' AND updated_at = created_at) OR status = 'cancelled')",
            name="ck_mutation_journal_timestamps",
        ),
        Index("ix_mutation_journal_status_created", "status", "created_at"),
    )

    manifest_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    decision_id: Mapped[str] = mapped_column(String(200), nullable=False)
    manifest_document: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancellation_reason: Mapped[str | None] = mapped_column(Text)


class ArtworkTransactionEventModel(Base):
    """One immutable ordered event in an artwork Apply, Undo, or recovery transaction."""

    __tablename__ = "artwork_transaction_events"
    __table_args__ = (
        UniqueConstraint("operation_id", "event_index", name="uq_artwork_event_operation_index"),
        CheckConstraint(
            "length(operation_id) = 32 AND operation_id NOT GLOB '*[^0-9a-f]*' AND "
            "(parent_operation_id IS NULL OR (length(parent_operation_id) = 32 AND "
            "parent_operation_id NOT GLOB '*[^0-9a-f]*')) AND "
            "transaction_kind IN ('artwork_apply','artwork_undo') AND "
            "event_type IN ('PREPARED','PROMOTION_INTENT','COMMITTED','ABORTED',"
            "'ROLLED_BACK','RECOVERED_COMMITTED','RECOVERED_NOT_PROMOTED',"
            "'RECOVERY_REQUIRED') AND event_index >= 1 AND "
            "length(payload_document) BETWEEN 2 AND 65536",
            name="ck_artwork_event_identity_shape",
        ),
        Index("ix_artwork_event_operation_sequence", "operation_id", "event_index"),
        Index("ix_artwork_event_type_sequence", "event_type", "sequence"),
        Index("ix_artwork_event_occurred_sequence", "occurred_at", "sequence"),
    )

    sequence: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    operation_id: Mapped[str] = mapped_column(String(32), nullable=False)
    event_index: Mapped[int] = mapped_column(Integer, nullable=False)
    parent_operation_id: Mapped[str | None] = mapped_column(String(32))
    transaction_kind: Mapped[str] = mapped_column(String(20), nullable=False)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    # 0.8.x (unreleased; part Z, migration 0091): the payload is stored either as text in
    # ``payload_document`` (``payload_text``) or compressed in ``payload_compressed``, never
    # both (``db/compressed_text``); read and write ``payload_document`` (the hybrid below). The
    # payload's lookup fields are copied into plain indexed columns at insert (and by the
    # conversion run), since a compressed row's text is NULL for the JSON expression indexes.
    payload_text: Mapped[str | None] = mapped_column("payload_document", Text)
    payload_compressed: Mapped[bytes | None] = mapped_column(LargeBinary)
    review_decision_id: Mapped[str | None] = mapped_column(String(200))
    before_size_bytes: Mapped[int | None] = mapped_column(Integer)
    before_sha256: Mapped[str | None] = mapped_column(String(64))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    @hybrid_property
    def payload_document(self) -> str:
        """The payload's text, whichever way it is stored."""
        if self.payload_text is not None:
            return self.payload_text
        if self.payload_compressed is None:
            raise ValueError("The event has no payload.")
        return decode(self.payload_compressed)

    @payload_document.inplace.setter
    def _payload_document_setter(self, value: str) -> None:
        _store_event_payload(self, value, artwork_event_lookup_fields(value))

    @payload_document.inplace.expression
    @classmethod
    def _payload_document_expression(cls) -> ColumnElement[str]:
        return func.coalesce(cls.payload_text, stored_document(cls.payload_compressed))


class FileTransactionEventModel(Base):
    """One immutable ordered event in a managed-tag/path Apply or Undo transaction."""

    __tablename__ = "file_transaction_events"
    __table_args__ = (
        UniqueConstraint("operation_id", "event_index", name="uq_file_event_operation_index"),
        CheckConstraint(
            "length(operation_id) = 32 AND operation_id NOT GLOB '*[^0-9a-f]*' AND "
            "(parent_operation_id IS NULL OR (length(parent_operation_id) = 32 AND "
            "parent_operation_id NOT GLOB '*[^0-9a-f]*')) AND "
            "transaction_kind IN ('file_apply','file_undo') AND "
            "event_type IN ('INTENT_RECORDED','PREPARED','PROMOTION_INTENT','TARGET_PROMOTED',"
            "'SOURCE_REMOVAL_INTENT','COMMITTED','ABORTED','ROLLED_BACK',"
            "'RECOVERED_COMMITTED','RECOVERED_NOT_PROMOTED','RECOVERY_REQUIRED') AND "
            "event_index >= 1 AND "
            "length(payload_document) BETWEEN 2 AND 65536",
            name="ck_file_event_identity_shape",
        ),
        Index("ix_file_event_operation_sequence", "operation_id", "event_index"),
        Index("ix_file_event_type_sequence", "event_type", "sequence"),
        Index("ix_file_event_occurred_sequence", "occurred_at", "sequence"),
    )

    sequence: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    operation_id: Mapped[str] = mapped_column(String(32), nullable=False)
    event_index: Mapped[int] = mapped_column(Integer, nullable=False)
    parent_operation_id: Mapped[str | None] = mapped_column(String(32))
    transaction_kind: Mapped[str] = mapped_column(String(20), nullable=False)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    # 0.8.x (unreleased; part Z, migration 0091): the payload is stored either as text in
    # ``payload_document`` (``payload_text``) or compressed in ``payload_compressed``, never
    # both (``db/compressed_text``); read and write ``payload_document`` (the hybrid below). The
    # payload's lookup fields are copied into plain indexed columns at insert (and by the
    # conversion run), since a compressed row's text is NULL for the JSON expression indexes.
    payload_text: Mapped[str | None] = mapped_column("payload_document", Text)
    payload_compressed: Mapped[bytes | None] = mapped_column(LargeBinary)
    manifest_decision_id: Mapped[str | None] = mapped_column(String(200))
    before_size_bytes: Mapped[int | None] = mapped_column(Integer)
    before_sha256: Mapped[str | None] = mapped_column(String(64))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    @hybrid_property
    def payload_document(self) -> str:
        """The payload's text, whichever way it is stored."""
        if self.payload_text is not None:
            return self.payload_text
        if self.payload_compressed is None:
            raise ValueError("The event has no payload.")
        return decode(self.payload_compressed)

    @payload_document.inplace.setter
    def _payload_document_setter(self, value: str) -> None:
        _store_event_payload(self, value, file_event_lookup_fields(value))

    @payload_document.inplace.expression
    @classmethod
    def _payload_document_expression(cls) -> ColumnElement[str]:
        return func.coalesce(cls.payload_text, stored_document(cls.payload_compressed))


class ResearchRetentionLogModel(Base):
    """One research run the database retention removed or thinned (0.7.78, migration 0069).

    Append-only. Its insert guard refuses an unfinished, current or newest run, one holding a
    selected or applied candidate or a candidate a decision or snapshot names, and (``removed``)
    one holding AcoustID fingerprint matches; the research history guards let only a logged
    run's rows be deleted, and of a thinned run only its attempts and non-AcoustID results.
    """

    __tablename__ = "research_retention_log"
    __table_args__ = (
        CheckConstraint(
            "length(run_id) BETWEEN 1 AND 36 AND action IN ('removed', 'thinned') AND "
            "inventory_record_id > 0 AND length(plan_id) = 64 AND "
            "plan_id NOT GLOB '*[^0-9a-f]*'",
            name="ck_research_retention_log_shape",
        ),
        UniqueConstraint("run_id", "action", name="uq_research_retention_log_run_action"),
        Index("ix_research_retention_log_inventory", "inventory_record_id", "sequence"),
    )

    sequence: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(String(36), nullable=False)
    action: Mapped[str] = mapped_column(String(16), nullable=False)
    inventory_record_id: Mapped[int] = mapped_column(Integer, nullable=False)
    run_created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    plan_id: Mapped[str] = mapped_column(String(64), nullable=False)
    pruned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class BulkFileTransactionEventModel(Base):
    """One immutable event coordinating a bounded multi-file Apply or Undo."""

    __tablename__ = "bulk_file_transaction_events"
    __table_args__ = (
        UniqueConstraint("operation_id", "event_index", name="uq_bulk_file_event_operation_index"),
        CheckConstraint(
            "length(operation_id) = 32 AND operation_id NOT GLOB '*[^0-9a-f]*' AND "
            "(parent_operation_id IS NULL OR (length(parent_operation_id) = 32 AND "
            "parent_operation_id NOT GLOB '*[^0-9a-f]*')) AND "
            "transaction_kind IN ('bulk_file_apply','bulk_file_undo') AND "
            "event_type IN ('INTENT_RECORDED','MEMBER_COMMITTED','COMPENSATION_INTENT',"
            "'MEMBER_ROLLED_BACK','MEMBER_UNDONE','COMMITTED','ROLLED_BACK',"
            "'RECOVERED_ROLLED_BACK','RECOVERED_COMMITTED','RECOVERY_REQUIRED') AND "
            "event_index >= 1 AND length(payload_document) BETWEEN 2 AND 131072 AND "
            "json_valid(payload_document) AND json_type(payload_document) = 'object' AND "
            "json_type(payload_document, '$.plan_id') = 'text' AND "
            "length(json_extract(payload_document, '$.plan_id')) = 64 AND "
            "json_extract(payload_document, '$.plan_id') NOT GLOB '*[^0-9a-f]*' AND "
            # 0.7.78 (migration 0068): a later event may name its intent's identity lists
            # (``same_as_intent``) instead of repeating them.
            "((json_type(payload_document, '$.manifest_ids') = 'array' AND "
            "json_array_length(payload_document, '$.manifest_ids') BETWEEN 2 AND 256 AND "
            "json_type(payload_document, '$.member_operation_ids') = 'array' AND "
            "json_array_length(payload_document, '$.member_operation_ids') = "
            "json_array_length(payload_document, '$.manifest_ids') AND "
            "json_extract(payload_document, '$.member_count') = "
            "json_array_length(payload_document, '$.manifest_ids') AND "
            "json_type(payload_document, '$.same_as_intent') IS NULL) OR ("
            "event_index > 1 AND json_type(payload_document, '$.same_as_intent') = 'array' AND "
            "json_type(payload_document, '$.manifest_ids') IS NULL AND "
            "json_type(payload_document, '$.member_operation_ids') IS NULL AND "
            "json_type(payload_document, '$.member_count') = 'integer' AND "
            "json_extract(payload_document, '$.member_count') BETWEEN 2 AND 256))",
            name="ck_bulk_file_event_identity_shape",
        ),
        Index("ix_bulk_file_event_operation_sequence", "operation_id", "event_index"),
        Index("ix_bulk_file_event_type_sequence", "event_type", "sequence"),
    )

    sequence: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    operation_id: Mapped[str] = mapped_column(String(32), nullable=False)
    event_index: Mapped[int] = mapped_column(Integer, nullable=False)
    parent_operation_id: Mapped[str | None] = mapped_column(String(32))
    transaction_kind: Mapped[str] = mapped_column(String(24), nullable=False)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    payload_document: Mapped[str] = mapped_column(Text, nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class DuplicateRecoveryEventModel(Base):
    """One immutable user-visible event for duplicate removal or managed restore."""

    __tablename__ = "duplicate_recovery_events"
    __table_args__ = (
        UniqueConstraint(
            "operation_id", "event_index", name="uq_duplicate_recovery_event_operation_index"
        ),
        CheckConstraint(
            "length(operation_id) = 32 AND operation_id NOT GLOB '*[^0-9a-f]*' AND "
            "transaction_kind IN ('duplicate_remove','duplicate_restore','library_delete') AND "
            "event_type IN ('STARTED','COMPLETED','FAILED','CANCELLED','BLOCKED') AND "
            "event_index >= 1 AND length(payload_document) BETWEEN 2 AND 65536 AND "
            "json_valid(payload_document) AND json_type(payload_document) = 'object' AND "
            "COALESCE(json_type(payload_document, '$.source_path'), '') = 'text' AND "
            "length(json_extract(payload_document, '$.source_path')) BETWEEN 1 AND 32767 AND "
            "COALESCE(json_type(payload_document, '$.message'), '') = 'text' AND "
            "length(json_extract(payload_document, '$.message')) BETWEEN 1 AND 4096",
            name="ck_duplicate_recovery_event_shape",
        ),
        Index("ix_duplicate_recovery_event_operation_sequence", "operation_id", "event_index"),
        Index("ix_duplicate_recovery_event_type_sequence", "event_type", "sequence"),
        # 0.7.43 (migration 0060): Undo and the recovery check find a removal by source path, a
        # folder-art Undo its batch, however many newer events exist.
        Index(
            "ix_duplicate_recovery_event_kind_source",
            "transaction_kind",
            "event_type",
            text("json_extract(payload_document, '$.source_path')"),
        ),
        Index(
            "ix_duplicate_recovery_event_batch",
            text("json_extract(payload_document, '$.details.batch_operation_id')"),
        ),
    )

    sequence: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    operation_id: Mapped[str] = mapped_column(String(32), nullable=False)
    event_index: Mapped[int] = mapped_column(Integer, nullable=False)
    transaction_kind: Mapped[str] = mapped_column(String(24), nullable=False)
    event_type: Mapped[str] = mapped_column(String(16), nullable=False)
    payload_document: Mapped[str] = mapped_column(Text, nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class FilenameRenameEventModel(Base):
    """One immutable event in a filename-only Apply or Undo transaction."""

    __tablename__ = "filename_rename_events"
    __table_args__ = (
        UniqueConstraint("operation_id", "event_index", name="uq_filename_rename_operation_event"),
        CheckConstraint(
            "length(operation_id) = 32 AND operation_id NOT GLOB '*[^0-9a-f]*' AND "
            "(parent_operation_id IS NULL OR (length(parent_operation_id) = 32 AND "
            "parent_operation_id NOT GLOB '*[^0-9a-f]*')) AND "
            "transaction_kind IN ('filename_apply','filename_undo') AND "
            "event_type IN ('INTENT_RECORDED','MEMBER_COMMITTED','MEMBER_RESTORED',"
            "'COMMITTED','ROLLED_BACK','RECOVERY_REQUIRED') AND "
            "event_index BETWEEN 1 AND 1024 AND length(payload_document) BETWEEN 2 AND 131072 "
            "AND json_valid(payload_document) AND json_type(payload_document) = 'object' AND "
            "json_type(payload_document, '$.plan_id') = 'text' AND "
            "length(json_extract(payload_document, '$.plan_id')) = 64 AND "
            "json_type(payload_document, '$.plan_document') = 'text' AND "
            "length(json_extract(payload_document, '$.plan_document')) BETWEEN 2 AND 131072",
            name="ck_filename_rename_event_shape",
        ),
        Index("ix_filename_rename_operation_sequence", "operation_id", "event_index"),
        Index("ix_filename_rename_type_sequence", "event_type", "sequence"),
    )

    sequence: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    operation_id: Mapped[str] = mapped_column(String(32), nullable=False)
    event_index: Mapped[int] = mapped_column(Integer, nullable=False)
    parent_operation_id: Mapped[str | None] = mapped_column(String(32))
    transaction_kind: Mapped[str] = mapped_column(String(24), nullable=False)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    payload_document: Mapped[str] = mapped_column(Text, nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class PendingFileRecoveryModel(Base):
    """Current open heads and volumes waiting on those exact journal events."""

    __tablename__ = "pending_file_recovery"
    __table_args__ = (
        CheckConstraint(
            "length(volume) <= 32768 AND instr(volume, char(0)) = 0",
            name="ck_pending_file_volume",
        ),
        Index(
            "ix_pending_file_volume",
            "volume",
            "family",
            "operation_id",
            sqlite_where=text("volume <> ''"),
        ),
    )
    family: Mapped[str] = mapped_column(String(32), primary_key=True)
    operation_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    event_sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    volume: Mapped[str] = mapped_column(Text, primary_key=True)


class FilenameRecoveryEventModel(Base):
    """Immutable proof attached to the active Rename event at each recovery step.

    Positions from -4 down hold what was decided about a Rename that stopped for good: RESOLVED
    and REOPENED in turn. The lowest position is the current answer.
    """

    __tablename__ = "filename_recovery_events"
    __table_args__ = (
        CheckConstraint(
            "((position = -3 AND phase = 'DEFERRED') OR "
            "(position = -2 AND phase = 'REPORT') OR (position = -1 AND phase = 'PREFLIGHT') "
            "OR (position = 0 AND phase = 'ROLLBACK') OR "
            "(position BETWEEN 1 AND 4096 AND phase = 'STEP') OR "
            "(position BETWEEN -1000 AND -4 AND "
            "phase = CASE position % 2 WHEN 0 THEN 'RESOLVED' ELSE 'REOPENED' END)) "
            "AND length(evidence_document) BETWEEN 2 AND 1048576 AND json_valid(evidence_document) "
            "AND json_type(evidence_document) = 'object' "
            "AND json_type(evidence_document, '$.items') IS 'array'",
            name="ck_filename_recovery_shape",
        ),
        Index("ix_filename_recovery_event", "filename_event_sequence"),
    )
    operation_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    position: Mapped[int] = mapped_column(Integer, primary_key=True)
    filename_event_sequence: Mapped[int] = mapped_column(
        ForeignKey("filename_rename_events.sequence"), nullable=False
    )
    phase: Mapped[str] = mapped_column(String(12), nullable=False)
    evidence_document: Mapped[str] = mapped_column(Text, nullable=False)


class WaitingChangeMarkModel(Base):
    """A person gave a waiting change up (MARKED), or took that back (REOPENED)."""

    __tablename__ = "waiting_change_marks"
    __table_args__ = (
        CheckConstraint(
            "position BETWEEN 1 AND 1000 "
            "AND ((position % 2 = 1 AND phase = 'MARKED') "
            "OR (position % 2 = 0 AND phase = 'REOPENED')) "
            "AND length(evidence_document) BETWEEN 2 AND 1048576 AND json_valid(evidence_document) "
            "AND json_type(evidence_document) = 'object' "
            "AND (phase = 'REOPENED' OR json_type(evidence_document, '$.volumes') IS 'array')",
            name="ck_waiting_change_mark_shape",
        ),
    )
    family: Mapped[str] = mapped_column(String(32), primary_key=True)
    operation_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    position: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    phase: Mapped[str] = mapped_column(String(8), nullable=False)
    evidence_document: Mapped[str] = mapped_column(Text, nullable=False)


class FilenamePlaylistCheckpointModel(Base):
    """Exact staged playlist and audio facts attached to the rename journal."""

    __tablename__ = "filename_playlist_checkpoints"
    __table_args__ = (
        CheckConstraint(
            "length(operation_id) = 32 AND operation_id NOT GLOB '*[^0-9a-f]*' "
            "AND phase IN ('PREPARED','READY') AND length(evidence_document) BETWEEN 2 AND 262144 "
            "AND json_valid(evidence_document) AND json_type(evidence_document) = 'object'",
            name="ck_filename_playlist_checkpoint_shape",
        ),
        Index("ix_filename_playlist_filename_event", "filename_event_sequence"),
    )

    operation_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    phase: Mapped[str] = mapped_column(String(16), primary_key=True)
    filename_event_sequence: Mapped[int] = mapped_column(
        ForeignKey("filename_rename_events.sequence"), nullable=False
    )
    evidence_document: Mapped[str] = mapped_column(Text, nullable=False)


class RemovalPlaylistCheckpointModel(Base):
    """Exact staged playlist facts attached to a recoverable removal or its Undo."""

    __tablename__ = "removal_playlist_checkpoints"
    __table_args__ = (
        CheckConstraint(
            "length(operation_id) = 32 AND operation_id NOT GLOB '*[^0-9a-f]*' "
            "AND length(evidence_document) BETWEEN 2 AND 262144 "
            "AND json_valid(evidence_document) AND json_type(evidence_document) = 'object'",
            name="ck_removal_playlist_checkpoint_shape",
        ),
    )

    operation_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    removal_event_sequence: Mapped[int] = mapped_column(
        ForeignKey("duplicate_recovery_events.sequence"), nullable=False, unique=True
    )
    evidence_document: Mapped[str] = mapped_column(Text, nullable=False)


class CompanionCreationEventModel(Base):
    """Append-only exact companion creation, recovery and Undo evidence."""

    __tablename__ = "companion_creation_events"
    __table_args__ = (
        UniqueConstraint("operation_id", "event_index", name="uq_companion_creation_event"),
        CheckConstraint(
            "length(operation_id) = 32 AND operation_id NOT GLOB '*[^0-9a-f]*' "
            "AND length(parent_operation_id) = 32 "
            "AND parent_operation_id NOT GLOB '*[^0-9a-f]*' "
            "AND event_index BETWEEN 1 AND 64 "
            "AND event_type IN ('INTENT_RECORDED','PREPARED','PUBLISHED','COMMITTED','ABORTED',"
            "'UNDO_INTENT','UNDO_ABORTED','UNDONE','RECOVERY_REQUIRED') "
            "AND json_valid(plan_document) AND json_type(plan_document) = 'object' "
            "AND length(plan_document) BETWEEN 2 AND 131072 "
            "AND json_valid(details_document) AND json_type(details_document) = 'object' "
            "AND length(details_document) BETWEEN 2 AND 131072 "
            "AND COALESCE(json_extract(plan_document, '$.kind') "
            "IN ('lyrics','cover_front','cover_back','cover_disc'), 0) "
            "AND coalesce(length(json_extract(plan_document, '$.plan_id')), 0) = 64",
            name="ck_companion_creation_event_shape",
        ),
        Index("ix_companion_creation_parent", "parent_operation_id"),
        Index("ix_companion_creation_type", "event_type", "sequence"),
    )

    sequence: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    operation_id: Mapped[str] = mapped_column(String(32), nullable=False)
    parent_operation_id: Mapped[str] = mapped_column(String(32), nullable=False)
    event_index: Mapped[int] = mapped_column(Integer, nullable=False)
    event_type: Mapped[str] = mapped_column(String(24), nullable=False)
    plan_document: Mapped[str] = mapped_column(Text, nullable=False)
    details_document: Mapped[str] = mapped_column(Text, nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class _ReviewedSidecarEventColumns:
    sequence: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    operation_id: Mapped[str] = mapped_column(String(32), nullable=False)
    target_key: Mapped[str] = mapped_column(Text, nullable=False)
    event_index: Mapped[int] = mapped_column(Integer, nullable=False)
    phase: Mapped[str] = mapped_column(String(24), nullable=False)
    plan_document: Mapped[str] = mapped_column(Text, nullable=False)
    details_document: Mapped[str] = mapped_column(Text, nullable=False)
    occurred_at: Mapped[int] = mapped_column(Integer, nullable=False)


class PlexNfoEventModel(_ReviewedSidecarEventColumns, Base):
    """Append-only Plex sidecar preview, publication, recovery and Undo evidence."""

    __tablename__ = "plex_nfo_events"
    __table_args__ = (
        UniqueConstraint("operation_id", "event_index", name="uq_plex_nfo_event"),
        Index("ix_plex_nfo_target_phase", "target_key", "phase", "sequence"),
    )


class ReviewedSidecarSettlementEventModel(_ReviewedSidecarEventColumns, Base):
    """One confirmed choice for a specific interrupted local publication or Undo."""

    __tablename__ = "reviewed_sidecar_settlement_events"
    __table_args__ = (
        UniqueConstraint("operation_id", "event_index", name="uq_sidecar_settlement_event"),
        Index("ix_sidecar_settlement_parent", "family", "parent_sequence", "sequence"),
    )

    family: Mapped[str] = mapped_column(String(16), nullable=False)
    parent_operation_id: Mapped[str] = mapped_column(String(32), nullable=False)
    parent_sequence: Mapped[int] = mapped_column(Integer, nullable=False)


class FolderRestEventModel(Base):
    """Append-only record of the files that moved along with a whole album, and their Undo."""

    __tablename__ = "folder_rest_events"
    __table_args__ = (
        UniqueConstraint("operation_id", "event_index", name="uq_folder_rest_event"),
        Index("ix_folder_rest_parent", "parent_operation_id", "sequence"),
        {"sqlite_autoincrement": True},
    )

    sequence: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    operation_id: Mapped[str] = mapped_column(String(32), nullable=False)
    event_index: Mapped[int] = mapped_column(Integer, nullable=False)
    parent_operation_id: Mapped[str] = mapped_column(String(32), nullable=False)
    phase: Mapped[str] = mapped_column(String(16), nullable=False)
    plan_document: Mapped[str] = mapped_column(Text, nullable=False)
    details_document: Mapped[str] = mapped_column(Text, nullable=False)
    occurred_at: Mapped[int] = mapped_column(Integer, nullable=False)


class AlbumCoverFileEventModel(_ReviewedSidecarEventColumns, Base):
    """Append-only album cover file preview, publication, recovery and Undo evidence."""

    __tablename__ = "album_cover_file_events"
    __table_args__ = (
        UniqueConstraint("operation_id", "event_index", name="uq_album_cover_file_event"),
        Index("ix_album_cover_file_target_phase", "target_key", "phase", "sequence"),
    )


class AlbumCoverGroupMemberModel(Base):
    """Position and exact immutable file event selected for a Save or Undo."""

    __tablename__ = "album_cover_group_members"
    __table_args__ = (
        UniqueConstraint("confirmation_id", "operation_id", name="uq_album_group_child"),
        UniqueConstraint("confirmation_id", "target_key", name="uq_album_group_folder"),
        Index("ix_album_group_child", "operation_id", "confirmation_id"),
        Index("ix_album_group_head", "head_sequence"),
        {"sqlite_with_rowid": False},
    )
    confirmation_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    position: Mapped[int] = mapped_column(Integer, primary_key=True)
    operation_id: Mapped[str] = mapped_column(String(32), nullable=False)
    target_key: Mapped[str] = mapped_column(Text, nullable=False)
    head_sequence: Mapped[int] = mapped_column(
        ForeignKey("album_cover_file_events.sequence"), nullable=False
    )


class AlbumCoverGroupEventModel(Base):
    """An expiring group preview, single claim and outcome."""

    __tablename__ = "album_cover_group_events"
    __table_args__ = (
        UniqueConstraint("confirmation_id", "phase", name="uq_album_group_event"),
        Index("ix_album_group_history", "group_id", "phase", "sequence"),
    )
    sequence: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    confirmation_id: Mapped[str] = mapped_column(String(32), nullable=False)
    group_id: Mapped[str] = mapped_column(String(32), nullable=False)
    phase: Mapped[str] = mapped_column(String(12), nullable=False)
    total: Mapped[int] = mapped_column(Integer, nullable=False)
    occurred_at: Mapped[int] = mapped_column(Integer, nullable=False)


class ArtistImageEventModel(_ReviewedSidecarEventColumns, Base):
    """Append-only artist image preview, publication, recovery and Undo evidence."""

    __tablename__ = "artist_image_events"
    __table_args__ = (
        UniqueConstraint("operation_id", "event_index", name="uq_artist_image_event"),
        Index("ix_artist_image_target_phase", "target_key", "phase", "sequence"),
    )


class PlaylistFileEventModel(_ReviewedSidecarEventColumns, Base):
    """Append-only evidence for a saved recipe's playlist file."""

    __tablename__ = "playlist_file_events"
    __table_args__ = (
        UniqueConstraint("operation_id", "event_index", name="uq_playlist_file_event"),
        Index("ix_playlist_file_target_phase", "target_key", "phase", "sequence"),
    )


class CoverCompanionCopyAuthorizationModel(Base):
    """Immutable image-only authority for one exact sibling album destination."""

    __tablename__ = "cover_companion_copy_authorizations"
    __table_args__ = (
        CheckConstraint(
            "length(id) = 36 AND id NOT GLOB '*[^0-9a-f-]*' "
            "AND length(parent_operation_id) = 32 "
            "AND parent_operation_id NOT GLOB '*[^0-9a-f]*' "
            "AND json_valid(plan_document) AND json_type(plan_document) = 'object' "
            "AND length(plan_document) BETWEEN 2 AND 131072",
            name="ck_cover_companion_copy_authorization_shape",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    parent_decision_id: Mapped[str] = mapped_column(String(200), nullable=False)
    parent_operation_id: Mapped[str] = mapped_column(String(32), nullable=False)
    parent_source: Mapped[str] = mapped_column(Text, nullable=False)
    plan_document: Mapped[str] = mapped_column(Text, nullable=False)


class WorkflowActivityEventModel(Base):
    """One immutable visible outcome that may occur before a media transaction starts."""

    __tablename__ = "workflow_activity_events"
    __table_args__ = (
        UniqueConstraint(
            "operation_id",
            "event_index",
            name="uq_workflow_activity_operation_event",
        ),
        CheckConstraint(
            "length(operation_id) = 32 AND operation_id NOT GLOB '*[^0-9a-f]*' AND "
            "event_index BETWEEN 0 AND 1024 AND "
            "operation_kind IN "
            "('metadata_apply','bulk_apply','artwork_embed','research','plex_sync',"
            "'full_auto','backup_clear','tool_run') AND "
            "event_type IN ('STARTED','COMPLETED','FAILED','CANCELLED','BLOCKED') AND "
            "length(source_path) BETWEEN 1 AND 32767 AND length(message) BETWEEN 1 AND 4096",
            name="ck_workflow_activity_event_shape",
        ),
        Index("ix_workflow_activity_kind_sequence", "operation_kind", "sequence"),
    )

    sequence: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    operation_id: Mapped[str] = mapped_column(String(32), nullable=False)
    event_index: Mapped[int] = mapped_column(Integer, nullable=False)
    operation_kind: Mapped[str] = mapped_column(String(24), nullable=False)
    event_type: Mapped[str] = mapped_column(String(16), nullable=False)
    source_path: Mapped[str] = mapped_column(Text, nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class TrackMeasurementModel(Base):
    """0.8.64 (migration 0170): a track's current tempo and key or mood measurement outcome,
    bound to the file's size and modification time (``db/track_measurements``)."""

    __tablename__ = "track_measurements"

    track_id: Mapped[int] = mapped_column(
        ForeignKey("inventory_records.id", ondelete="CASCADE"), primary_key=True
    )
    kind: Mapped[str] = mapped_column(String(16), primary_key=True)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    modified_time_ns: Mapped[int] = mapped_column(Integer, nullable=False)
    outcome: Mapped[str] = mapped_column(String(32), nullable=False)
    bpm: Mapped[float | None] = mapped_column(Float)
    initial_key: Mapped[str | None] = mapped_column(Text)
    has_suggestion: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    run_id: Mapped[str | None] = mapped_column(String(32))
    measured_at: Mapped[str] = mapped_column(Text, nullable=False)
    algorithm_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    windows_measured: Mapped[int | None] = mapped_column(Integer)
    bpm_windows_agreeing: Mapped[int | None] = mapped_column(Integer)
    key_windows_agreeing: Mapped[int | None] = mapped_column(Integer)
    retained_bpm: Mapped[float | None] = mapped_column(Float)
    retained_initial_key: Mapped[str | None] = mapped_column(Text)


class MeasurementDecoderEvidenceModel(Base):
    """The decoder's latest observations, independent of any retained tempo or mood value."""

    __tablename__ = "measurement_decoder_evidence"
    __table_args__ = (
        Index(
            "ix_decoder_unresolved",
            "track_id",
            "kind",
            "size_bytes",
            "modified_time_ns",
            "rule_version",
            "stable_failure",
            "failure_kind",
            sqlite_where=text("failure_kind IS NOT NULL"),
        ),
    )

    track_id: Mapped[int] = mapped_column(
        ForeignKey("inventory_records.id", ondelete="CASCADE"), primary_key=True
    )
    kind: Mapped[str] = mapped_column(String(16), primary_key=True)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    modified_time_ns: Mapped[int] = mapped_column(Integer, nullable=False)
    rule_version: Mapped[int] = mapped_column(Integer, nullable=False)
    windows_json: Mapped[str] = mapped_column(Text, nullable=False)
    stable_failure: Mapped[bool] = mapped_column(Boolean, nullable=False)
    failure_kind: Mapped[str | None] = mapped_column(String(24))


class TrackMoodObservationModel(Base):
    """An audio measurement and the user's independent, current playlist selections."""

    __tablename__ = "track_mood_observations"
    __table_args__ = (
        Index(
            "ix_track_mood_energy",
            "confirmed_energy",
            "track_id",
            sqlite_where=text("confirmed_energy IS NOT NULL"),
        ),
        Index(
            "ix_track_mood_valence",
            "confirmed_valence",
            "track_id",
            sqlite_where=text("confirmed_valence IS NOT NULL"),
        ),
        Index(
            "ix_track_mood_review",
            "track_id",
            sqlite_where=text(
                "(energy_confidence < 0.8 AND confirmed_energy IS NULL) "
                "OR (valence_confidence < 0.8 AND confirmed_valence IS NULL)"
            ),
        ),
    )

    track_id: Mapped[int] = mapped_column(
        ForeignKey("inventory_records.id", ondelete="CASCADE"), primary_key=True
    )
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    modified_time_ns: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(Text, nullable=False)
    review_id: Mapped[str] = mapped_column(Text, nullable=False)
    profile: Mapped[str] = mapped_column(Text, nullable=False)

    energy_raw: Mapped[float | None] = mapped_column(Float)
    energy_band: Mapped[EnergyBand | None] = mapped_column(Text)
    energy_confidence: Mapped[float | None] = mapped_column(Float)
    valence_raw: Mapped[float | None] = mapped_column(Float)
    valence_band: Mapped[ValenceBand | None] = mapped_column(Text)
    valence_confidence: Mapped[float | None] = mapped_column(Float)
    mood: Mapped[Mood | None] = mapped_column(Text)
    mood_confidence: Mapped[float | None] = mapped_column(Float)

    confirmed_energy: Mapped[EnergyBand | None] = mapped_column(Text)
    confirmed_valence: Mapped[ValenceBand | None] = mapped_column(Text)


class DuplicateExclusionModel(Base):
    """One pair in a decision to keep copies apart."""

    __tablename__ = "duplicate_exclusions"
    __table_args__ = (Index("ix_duplicate_entry", "entry_id"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    first_key: Mapped[str] = mapped_column(Text)
    second_key: Mapped[str] = mapped_column(Text)
    first_path: Mapped[str] = mapped_column(Text)
    second_path: Mapped[str] = mapped_column(Text)
    first_size: Mapped[int] = mapped_column(BigInteger)
    second_size: Mapped[int] = mapped_column(BigInteger)
    first_sha256: Mapped[str] = mapped_column(String(64))
    second_sha256: Mapped[str] = mapped_column(String(64))
    first_record_id: Mapped[int | None] = mapped_column(Integer)
    second_record_id: Mapped[int | None] = mapped_column(Integer)
    remembered_at: Mapped[str] = mapped_column(String(40))
    entry_id: Mapped[str | None] = mapped_column(String(64))
    kept_mask: Mapped[int] = mapped_column(Integer, server_default=text("3"))
