"""The stored values a whole-queue projection needs from its two joined rows."""

from typing import NamedTuple


class QueueInventoryValues(NamedTuple):
    id: int
    path: str
    title: str | None
    artist: str | None
    album_artist: str | None
    album: str | None
    track_number: int | None
    track_total: int | None
    disc_number: int | None
    disc_total: int | None
    date: str | None
    genre: str | None
    composer: str | None
    producer: str | None
    publisher: str | None
    artwork_count: int
    duration_seconds: float | None
    header_duration_seconds: float | None
    audio_integrity_state: str
    audio_integrity_findings: str | None
    audio_integrity_version: str | None
    metadata_inspection_version: int | None
    fingerprint_state: str
    fingerprint_duration_seconds: float | None
    fingerprint_failure_kind: str | None
    fingerprint_decoded_share: float | None
    review_state: str
    candidate_count: int
    unresolved_reason: str | None


class QueueCandidateValues(NamedTuple):
    id: str
    provider: str
    identification_run_id: str | None
    provider_recording_id: str | None
    provider_release_id: str | None
    release_group_id: str | None
    title: str
    artist: str
    album: str | None
    album_artist: str | None
    release_track_number: int | None
    release_track_total: int | None
    release_disc_number: int | None
    release_disc_total: int | None
    release_date: str | None
    original_release_date: str | None
    genre: str | None
    composer: str | None
    producer: str | None
    publisher: str | None
    confidence_score: float
    recording_confidence_score: float | None
    release_confidence_score: float | None
    status: str
    query_summary: str
    why_json: str | None
    evidence_confidence: float | None
    evidence_confidence_json: str | None


class QueueApprovalValues(NamedTuple):
    """The stored values a queue row needs from its candidate's newest approval (0.8.65)."""

    id: str
    candidate_id: str
    proposed_title: str
    proposed_artist: str
    proposed_album: str | None
    proposed_date: str | None
    proposed_genre: str | None
    proposed_composer: str | None
    proposed_producer: str | None
    proposed_publisher: str | None
    origin: str
    review_choices_json: str | None
    kept_release_values_json: str
