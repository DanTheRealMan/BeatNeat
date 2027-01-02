"""Explainable identification candidates and review dossiers."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

from beatneat.domain.duration import DurationKind
from beatneat.domain.metadata import Positions
from beatneat.domain.pipeline import ReviewState

# A provider outage and a request to check the fingerprint can occur on the same track.
type ResearchSummaryKind = Literal[
    "answer",
    "provider_unavailable",
    "provider_unavailable_refresh",
    "fingerprint_refresh",
    "network_failure",
    "budget_timeout",
    "stale_fingerprint",
]

# Reviewer-supplied values approved in Review (0.7.17, ``review.approve_values``) are stored as a
# durable candidate of this provider, bound to the track's current identification run, with the
# reviewer's evidence note as a candidate evidence item of this kind.
MANUAL_VALUES_PROVIDER = "manual-values"
MANUAL_VALUES_NOTE_KIND = "manual_values_note"

# 0.7.36: a file byte-identical (whole-file SHA-256) to the original of another file whose
# reviewed metadata BeatNeat wrote is proposed exactly the values written to that "twin", as a
# candidate of this provider with evidence of these kinds (``application/written_twin.py``).
WRITTEN_TWIN_PROVIDER = "written-twin"
WRITTEN_TWIN_EVIDENCE_KIND = "byte_identical_twin_write"
WRITTEN_TWIN_COVER_EVIDENCE_KIND = "byte_identical_twin_cover"

# 0.8.x (unreleased; part C): an automatic approval that keeps the file's
# own album (and its release fields) where its research candidate names another album is
# recorded as what it is, a decision of this provider: it names the research candidate whose
# identity (title, artist, composer) it wrote, and its values are the file's kept release.
# Apply never marks that candidate ``applied`` (its album was not written); it stays a proposal
# on record, which review.approval_divergence.audit lists and kept_release_follow_up = review
# sends back to Review. Before 0.8.x such approvals carried the candidate's own provider.
KEPT_RELEASE_PROVIDER = "kept-release"

# 0.7.46: the approved decision that authorizes one artist-name unification write (only the artist
# and album-artist tags change). It names no research candidate and is not a Review decision of the
# file: ``get_latest_decision`` and the human-decision protections do not read it.
ARTIST_NAMES_PROVIDER = "artist-names"
# 0.7.50: the approved decision that authorizes one MusicBrainz release-identity repair write
# (only the MusicBrainz identifiers change). Like ``artist-names`` it names no research candidate
# and is no Review decision of the file.
RELEASE_IDS_PROVIDER = "release-ids"
# 0.7.54: the approved decision that authorizes one credits repair write (only credits that an
# earlier write dropped or collapsed change).
CREDITS_PROVIDER = "credits"
# 0.7.57: the approved decision that authorizes one removal of an ID3v2 comment frame an earlier
# write copied from the ID3v1 trailer (only that frame, and an emptied trailer comment, change).
COMMENT_FRAMES_PROVIDER = "comment-frames"
# 0.7.61: the approved decision that authorizes one duplicate-copies metadata carry: the kept
# copy of a proven duplicate group is written the reviewed values of the copy being removed
# (``library.duplicates.remove.execute``). Not a Review decision of the kept copy.
DUPLICATE_COPIES_PROVIDER = "duplicate-copies"
# 0.8.21, ruling (dm): the approved decision that authorizes one genre repair write
# (``library.genres.repair.execute``: only the genre changes, to the real genre restored from
# MusicBrainz, the earliest backup or a mirror copy, or to its most common spelling).
GENRE_REPAIR_PROVIDER = "genre-repair"
LOUDNESS_TAGS_PROVIDER = "loudness-tags"
# A human confirmed the exact lyrics in a separate Review preview.
LYRICS_WRITE_PROVIDER = "lrclib-lyrics"
MUSICAL_TAGS_PROVIDER = "musical-tags"
TAG_EDITOR_WRITE_PROVIDER = "tag-editor"
INBOX_WRITE_PROVIDER = "inbox"
# Decisions that only authorize a transaction-owned write, never a Review decision of the file.
TRANSACTION_ONLY_PROVIDERS = frozenset(
    {
        ARTIST_NAMES_PROVIDER,
        RELEASE_IDS_PROVIDER,
        CREDITS_PROVIDER,
        COMMENT_FRAMES_PROVIDER,
        DUPLICATE_COPIES_PROVIDER,
        GENRE_REPAIR_PROVIDER,
        LOUDNESS_TAGS_PROVIDER,
        LYRICS_WRITE_PROVIDER,
        MUSICAL_TAGS_PROVIDER,
        TAG_EDITOR_WRITE_PROVIDER,
        INBOX_WRITE_PROVIDER,
    }
)


def carries_exact_values(provider: str | None) -> bool:
    """A candidate whose values are recorded and written exactly, never re-projected.

    Reviewer-supplied values (0.7.17) and the values written to a byte-identical twin (0.7.36)
    are an answer, not provider evidence: the featured-artist display policy that projects a
    provider's credit does not rewrite them.
    """

    return provider in {MANUAL_VALUES_PROVIDER, WRITTEN_TWIN_PROVIDER}


def transaction_label(value: str | None, fallback: str) -> str:
    """Return a source label suitable for a transaction-only Review decision."""
    text = (value or "").strip()
    return text if 1 <= len(text) <= 4096 and "\x00" not in text else fallback


@dataclass(frozen=True, slots=True)
class EvidenceItem:
    """One sourced fact supporting or contradicting a candidate."""

    source: str
    kind: str
    supports: bool
    weight: float
    summary: str
    source_url: str | None
    retrieved_at: datetime

    def __post_init__(self) -> None:
        if not self.source.strip() or not self.kind.strip() or not self.summary.strip():
            raise ValueError("Evidence source, kind, and summary are required")
        if not 0.0 <= self.weight <= 1.0:
            raise ValueError("Evidence weight must be between 0 and 1")
        if self.retrieved_at.tzinfo is None:
            raise ValueError("Evidence retrieval time must be timezone-aware")


@dataclass(frozen=True, slots=True)
class CandidateProposal:
    """An evidence-backed tag proposal; never an instruction to mutate a file."""

    provider: str
    provider_recording_id: str | None
    provider_release_id: str | None
    title: str
    artist: str
    album: str | None
    release_group_id: str | None
    release_date: str | None
    original_release_date: str | None
    edition: str | None
    source_url: str | None
    confidence_score: float
    rank: int
    query_summary: str
    retrieved_at: datetime
    recording_confidence_score: float | None = None
    release_confidence_score: float | None = None
    evidence: tuple[EvidenceItem, ...] = ()
    genre: str | None = None
    composer: str | None = None
    producer: str | None = None
    publisher: str | None = None
    release_track_number: int | None = None
    release_track_total: int | None = None
    release_disc_number: int | None = None
    release_disc_total: int | None = None
    album_artist: str | None = None

    def __post_init__(self) -> None:
        if not self.provider.strip() or not self.title.strip() or not self.artist.strip():
            raise ValueError("Candidate provider, title, and artist are required")
        if not 0.0 <= self.confidence_score <= 1.0:
            raise ValueError("Candidate confidence must be between 0 and 1")
        if self.recording_confidence_score is not None and not (
            0.0 <= self.recording_confidence_score <= 1.0
        ):
            raise ValueError("Recording confidence must be between 0 and 1")
        if self.release_confidence_score is not None and not (
            0.0 <= self.release_confidence_score <= 1.0
        ):
            raise ValueError("Release confidence must be between 0 and 1")
        if self.rank < 1:
            raise ValueError("Candidate rank must be positive")
        if not self.query_summary.strip():
            raise ValueError("Candidate query summary is required")
        if self.retrieved_at.tzinfo is None:
            raise ValueError("Candidate retrieval time must be timezone-aware")


@dataclass(frozen=True, slots=True)
class CandidateRecord:
    """Persisted candidate summary."""

    id: str
    inventory_record_id: int
    provider: str
    provider_recording_id: str | None
    provider_release_id: str | None
    title: str
    artist: str
    album: str | None
    release_group_id: str | None
    release_date: str | None
    original_release_date: str | None
    edition: str | None
    source_url: str | None
    confidence_score: float
    recording_confidence_score: float | None
    release_confidence_score: float | None
    rank: int
    status: str
    query_summary: str
    retrieved_at: datetime
    genre: str | None = None
    composer: str | None = None
    producer: str | None = None
    publisher: str | None = None
    release_track_number: int | None = None
    release_track_total: int | None = None
    release_disc_number: int | None = None
    release_disc_total: int | None = None
    album_artist: str | None = None
    # 0.8.37 part AC2: the evidence confidence (application/evidence_confidence): the whole
    # proposal's value and its per-field document; None before it was computed.
    evidence_confidence: float | None = None
    evidence_confidence_json: str | None = None
    # Original release dates supplied by sources, before a candidate's precision was reduced.
    date_evidence: tuple[str, ...] = field(default=(), metadata={"serialize": False})


@dataclass(frozen=True, slots=True)
class ReviewQueueItem:
    """Existing-versus-proposed summary for the review queue."""

    inventory_record_id: int
    path: str
    current_title: str | None
    current_artist: str | None
    current_album: str | None
    current_album_artist: str | None
    current_track_number: int | None
    current_track_total: int | None
    current_disc_number: int | None
    current_disc_total: int | None
    top_candidate_id: str
    proposed_title: str
    proposed_artist: str
    proposed_album: str | None
    confidence_score: float
    candidate_count: int
    review_state: str
    provider: str
    reason: str
    candidate_status: str = "proposed"
    duration_integrity: str | None = None
    current_date: str | None = None
    proposed_date: str | None = None
    proposed_genre: str | None = None
    proposed_composer: str | None = None
    proposed_producer: str | None = None
    proposed_publisher: str | None = None
    current_genre: str | None = None
    current_composer: str | None = None
    current_producer: str | None = None
    current_publisher: str | None = None
    metadata_inspection_version: int | None = None
    current_artwork_count: int = 0
    effective_change_state: Literal["metadata_changes", "no_changes"] = "metadata_changes"
    # 0.7.20: the local (decoded) length against the proposal's expected length, from its
    # duration_integrity evidence; ``duration_kind`` names a material anomaly (edit, extended,
    # medley, truncated) or an unreliable file header (``duration_header_seconds``).
    duration_local_seconds: float | None = None
    duration_expected_seconds: float | None = None
    duration_delta_percent: float | None = None
    duration_kind: DurationKind | None = None
    duration_header_seconds: float | None = None
    # 0.7.40: the file's stored audio-integrity audit classifies it as a damaged source
    # (domain/source_damage.py): shown with a badge, never approved by Approve All or a
    # multi-row approval, never written by Full Auto. ``damage_summary`` is plain language.
    damaged_source: bool = False
    damage_summary: str | None = None
    damage_findings: tuple[str, ...] = ()
    # 0.8.63: the saved verdict is from an older audit version that today's audit does not stand
    # behind (domain/audit_currency): Review's badge says "Checked by an older version: check
    # again", never Damaged source.
    integrity_outdated: bool = False
    # 0.8.25 (part W): the two phrases ``reason`` adds to the candidate's sentence for the file
    # itself (a duration anomaly; the file's spelling kept), apart, for the Why area.
    duration_phrase: str | None = None
    spelling_phrase: str | None = None
    display_spelling_kept: tuple[str, ...] = ()
    # 0.8.x (unreleased; part Y): why the file's audio cannot be read (a fingerprint failure's
    # kind, domain/unreadable_audio) in plain words, for the Why area; None when it can be read.
    unreadable_phrase: str | None = None
    # 0.8.37 part AC2: the top candidate's evidence confidence (the whole proposal's value; None
    # before it was computed). Review shows it under research_confidence_routing = calibrated.
    evidence_confidence: float | None = None
    # 0.8.37 (part RP): the fields the field write policies keep at the file's values (the
    # proposal shows the current value; Review says "kept by your field policy") and, when the
    # proposal cannot be written without breaking an album, why the track waits (plain words).
    field_policy_kept: tuple[str, ...] = ()
    own_edits: tuple[tuple[str, str], ...] = ()
    trusted_tag_folder: str | None = None
    field_policy_hold: str | None = None
    proposed_album_artist: str | None = field(default=None, metadata={"serialize": False})
    proposed_positions: Positions | None = field(default=None, metadata={"serialize": False})
    filename_artist_alias: str | None = field(default=None, metadata={"serialize": False})
    filename_identity: tuple[str, float, float] | None = field(
        default=None, metadata={"serialize": False}
    )
    cleared_fields: tuple[str, ...] = field(default=(), metadata={"serialize": False})
    # 0.8.65: the approval of this row's proposal saved a cover that no write has embedded yet
    # (``db/reviewer_decision_repository``): Apply embeds it, and the State says "Cover".
    saved_cover: bool = False
    # A pending proposal hidden from To decide only because the tags already match.
    matching_proposal: bool = field(default=False, metadata={"serialize": False})
    # 0.8.65: an applied row whose Apply was undone: its Undo is used, and a cover its approval
    # saved stays saved and nothing writes it.
    apply_undone: bool = field(default=False, metadata={"serialize": False})
    undone_at: datetime | None = field(default=None, metadata={"serialize": False})
    undone_cover_kept: bool = field(default=False, metadata={"serialize": False})
    date_choices: tuple[str, ...] = field(default=(), metadata={"serialize": False})
    automatic_date_conflict: bool = field(default=False, metadata={"serialize": False})
    approval_origin: str | None = field(default=None, metadata={"serialize": False})
    needs_date_reapproval: bool = field(default=False, metadata={"serialize": False})
    # 0.9.10: the artist as research names it, when ``proposed_artist`` is the spelling an
    # approval writes instead (your own pick, a preferred spelling, the Library's ...).
    researched_artist: str | None = field(default=None, metadata={"serialize": False})
    # Review can redraw calibrated cells from the candidate data already read with this row.
    evidence_confidence_json: str | None = field(
        default=None, repr=False, metadata={"serialize": False}
    )
    # Read-time warning only. Album Review hashes serialized proposals for Apply, and
    # a successful recording check may clear this warning between preview and execution.
    recording_check_pending: bool = field(default=False, metadata={"serialize": False})
    # Read once with the proposal. None also supports older rows without a Why record.
    why_warnings: tuple[str, ...] | None = field(default=None, metadata={"serialize": False})

    @property
    def decision_state(self) -> str:
        """The state for an explicit decision, even when the queue shows Already so.

        The proposed branch of the queue reads only required inventory rows. When the
        tags match, the projection hides them from To decide. They still have a current
        proposal that can be confirmed as is. Applied and selected rows never qualify.
        """
        if (
            self.review_state == ReviewState.NOT_READY.value
            and self.candidate_status == "proposed"
            and self.effective_change_state == "no_changes"
        ):
            return ReviewState.REQUIRED.value
        return self.review_state


@dataclass(frozen=True, slots=True)
class ReviewDossier:
    """Candidate plus the evidence trail used to rank it."""

    candidate: CandidateRecord
    evidence: tuple[EvidenceItem, ...]
