"""The exact recording, spelling and evidence behind one missing conductor."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, fields

from beatneat.domain.release_identity import VARIOUS_ARTISTS_ID, canonical_uuid
from beatneat.domain.song_artists import valid_artist_text
from beatneat.domain.various_artists import is_various_artists_name

_REASONS = {
    "retired": "MusicBrainz no longer has this recording. "
    "Check the song's identification in Review.",
    "needs_research": "Needs research first. No current performance credits for this recording.",
    "unknown": "MusicBrainz lists no conductor for this recording.",
    "present": "The file already has a conductor.",
    "conflict": "Check the recording and conductor credits in Review.",
    "unsupported": "This file does not support a conductor tag.",
    "excluded": "Left out by Only songs I approved myself.",
    "ready": "One conductor on the approved MusicBrainz recording.",
}
_CONFLICTS = {
    "conductors": "At least two conductors are credited on this recording. Check it in Review.",
    "duplicate_conductor": "MusicBrainz credits the same conductor more than once. "
    "Check the recording in Review.",
    "exact_values": "This approval specifies exact tag values. It cannot supply a conductor.",
    "spellings": "At least two spellings in your library match this conductor. "
    "Choose one in Artist name spellings.",
    "partial": "The credit may cover only part of the recording. Check it in Review.",
    "medley": "This recording is a medley. Check the conductor in Review.",
    "works": "This recording has at least two linked works. Check the conductor in Review.",
    "qualified": "The conductor has a special role, such as guest or assistant. "
    "Check it in Review.",
}
# Only known field labels can reach the preview. Never display a raw custom tag key.
_OTHER_FIELDS = {
    "txxx": "TXXX:CONDUCTOR",
    "custom": "TXXX",
    "performer": "PERFORMER",
    "conductedby": "CONDUCTEDBY",
    "mp4_lowercase": "----:com.apple.iTunes:conductor",
    "apev2": "APEv2",
    "tipl": "TIPL",
    "ipls": "IPLS",
    "tmcl": "TMCL",
}


@dataclass(frozen=True, slots=True)
class ConductorPlan:
    status: str
    native: str = "unsupported"
    existing: str | None = None
    recording_id: str | None = None
    decision_id: str | None = None
    evidence_digest: str | None = None
    has_work: bool = False
    artist_id: str | None = None
    canonical_name: str | None = None
    credited_name: str | None = None
    value: str | None = None
    source: str | None = None
    approval: str | None = None
    proof: str | None = None
    conflict: str | None = None

    def __post_init__(self) -> None:
        if (
            not isinstance(self.status, str)
            or self.status not in _REASONS
            or self.native not in ("unsupported", "id3v23", "id3v24", "vorbis", "mp4")
            or not isinstance(self.has_work, bool)
            or self.approval not in (None, "manual", "full_auto", "unproven")
            or self.proof not in (None, "fingerprint", "position")
            or (self.proof is not None) != (self.approval == "full_auto")
            or (self.approval == "unproven" and self.status != "conflict")
            or (self.status == "excluded" and self.approval != "full_auto")
            or (
                self.conflict is not None
                and (
                    self.status != "conflict"
                    or self.approval == "unproven"
                    or not isinstance(self.conflict, str)
                    or (self.conflict not in _CONFLICTS and self.conflict not in _OTHER_FIELDS)
                )
            )
            or any(
                item is not None and (not valid_artist_text(item) or "\ufffd" in item)
                for item in (self.existing, self.canonical_name, self.credited_name, self.value)
            )
            or any(
                item is not None and canonical_uuid(item) != item
                for item in (self.artist_id, self.recording_id)
            )
            or (self.decision_id is not None and not valid_artist_text(self.decision_id))
            or (
                self.evidence_digest is not None
                and (
                    not isinstance(self.evidence_digest, str)
                    or not re.fullmatch("[0-9a-f]{64}", self.evidence_digest)
                )
            )
            or (self.existing is not None) != (self.status == "present")
        ):
            raise ValueError("Invalid conductor evidence.")
        if self.status != "ready":
            if any(
                v is not None
                for v in (
                    self.value,
                    self.artist_id,
                    self.canonical_name,
                    self.credited_name,
                    self.source,
                )
            ):
                raise ValueError("A skipped field cannot add a conductor.")
            return
        if (
            self.native == "unsupported"
            or not self.recording_id
            or not self.decision_id
            or not self.artist_id
            or self.artist_id == VARIOUS_ARTISTS_ID
            or not self.evidence_digest
            or not self.canonical_name
            or not self.value
            or is_various_artists_name(self.value)
            or self.source not in ("override", "library", "canonical", "latin_credit")
            or (self.source == "canonical" and self.value != self.canonical_name)
            or (self.source == "latin_credit" and self.value != self.credited_name)
        ):
            raise ValueError("A conductor needs one verified recording credit.")

    @property
    def without_work(self) -> bool:
        return self.status == "ready" and not self.has_work

    @property
    def other_field(self) -> str | None:
        return _OTHER_FIELDS.get(self.conflict) if self.conflict else None

    @property
    def reason(self) -> str:
        if self.approval == "unproven":
            return "Full Auto found the work, but not exactly this recording."
        if self.other_field:
            return f"The file already has a conductor in another field ({self.other_field})."
        if self.conflict:
            return _CONFLICTS[self.conflict]
        reason = _REASONS[self.status]
        if self.credited_name and self.credited_name != self.value:
            reason += f" {self.value} is credited as {self.credited_name}."
        if self.without_work:
            reason += " No linked work."
        return reason

    @property
    def description(self) -> str:
        value = self.value or self.existing
        label = f"Conductor — {value}" if value else "Conductor"
        recording = f" Recording {self.recording_id}." if self.recording_id else ""
        return f"{label}. {self.reason}{recording}"

    def document(self) -> dict[str, object]:
        document = asdict(self)
        if self.conflict is None:
            del document["conflict"]
        return document

    @classmethod
    def from_document(cls, raw: object) -> ConductorPlan:
        if not isinstance(raw, dict):
            raise ValueError("Invalid conductor evidence.")
        document = {"conflict": None, **raw}
        if document.keys() != {field.name for field in fields(cls)}:
            raise ValueError("Invalid conductor evidence.")
        return cls(**document)
