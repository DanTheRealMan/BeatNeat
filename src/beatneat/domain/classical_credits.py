"""The orchestra or the soloists of one approved recording, with the evidence behind them.

A plan mirrors the conductor's: only a ready plan can add values, and only to an empty native
field. Soloists are written as "Name (instrument or voice)", the way MusicBrainz Picard writes
performer credits.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, fields
from typing import Final

from beatneat.domain.release_identity import VARIOUS_ARTISTS_ID, canonical_uuid
from beatneat.domain.song_artists import valid_artist_text
from beatneat.domain.various_artists import is_various_artists_name

ROLES: Final = ("orchestra", "soloists")
MAX_SOLOISTS: Final = 32
_NATIVE = ("unsupported", "id3v23", "id3v24", "vorbis", "mp4")
_REASONS: Final = {
    "orchestra": {
        "retired": "MusicBrainz no longer has this recording. "
        "Check the song's identification in Review.",
        "needs_research": "Needs research first. No current performance credits for this "
        "recording.",
        "unknown": "MusicBrainz lists no orchestra for this recording.",
        "present": "The file already has an orchestra.",
        "conflict": "Check the recording and orchestra credits in Review.",
        "unsupported": "This file does not support an orchestra tag.",
        "excluded": "Left out by Only songs I approved myself.",
        "ready": "One orchestra on the approved MusicBrainz recording.",
    },
    "soloists": {
        "retired": "MusicBrainz no longer has this recording. "
        "Check the song's identification in Review.",
        "needs_research": "Needs research first. No current performance credits for this "
        "recording.",
        "unknown": "MusicBrainz lists no soloists for this recording.",
        "present": "The file already has musician credits.",
        "conflict": "Check the recording and soloist credits in Review.",
        "unsupported": "This file does not support musician credits.",
        "id3v23": "This file's tag version (ID3v2.3) has no field for musician credits. "
        "Nothing was added.",
        "excluded": "Left out by Only songs I approved myself.",
        "not_classical": "Soloists are added only to classical recordings. This one names no "
        "conductor, orchestra or classical composer.",
        "ready": "The soloists on the approved MusicBrainz recording.",
    },
}
_CONFLICTS: Final = {
    "orchestras": "At least two orchestras are credited on this recording. Check it in Review.",
    "duplicate": "MusicBrainz credits the same orchestra more than once. "
    "Check the recording in Review.",
    "exact_values": "This approval specifies exact tag values. It cannot supply credits.",
    "spellings": "At least two spellings in your library match one of these names. "
    "Choose one in Artist name spellings.",
    "partial": "The credit may cover only part of the recording. Check it in Review.",
    "medley": "This recording is a medley. Check the credits in Review.",
    "works": "This recording has at least two linked works. Check the credits in Review.",
    "qualified": "The orchestra has a special role, such as guest. Check it in Review.",
    "roles": "One instrument or voice can't be written after a name. Check it in Review.",
    "many": f"MusicBrainz credits more than {MAX_SOLOISTS} soloists. "
    "Check the recording in Review.",
}
# Only known field labels can reach the preview. Never display a raw custom tag key.
_OTHER_FIELDS: Final = {
    "custom": "TXXX",
    "ensemble": "ENSEMBLE",
    "performer": "PERFORMER",
    "txxx_performer": "TXXX:PERFORMER",
    "mp4_lowercase": "MP4 freeform",
    "apev2": "APEv2",
    "tipl": "TIPL",
    "ipls": "IPLS",
    "tmcl": "TMCL",
}
# A known alias field, named as its tag format writes it. Never a raw custom key.
_ALIASES: Final = {
    "performer": "PERFORMER",
    "performers": "PERFORMERS",
    "soloist": "SOLOIST",
    "soloists": "SOLOISTS",
    "musiciancredits": "MUSICIAN CREDITS",
    "orchestra": "ORCHESTRA",
    "orchestras": "ORCHESTRAS",
    "orchestraname": "ORCHESTRA NAME",
    "performingorchestra": "PERFORMING ORCHESTRA",
}


def alias_conflict(label: str) -> str:
    """The conflict code of a known alias label ("soloists" -> "alias_soloists")."""
    if label not in _ALIASES:
        raise ValueError("Unknown credit field.")
    return f"alias_{label}"


def soloist_value(name: str, role: str) -> str:
    return f"{name} ({role})"


def split_soloist(value: str) -> tuple[str, str] | None:
    """The name and role of one written soloist. The role holds no parentheses."""
    match = re.fullmatch(r"(.+) \(([^()]+)\)", value)
    if not match or not valid_artist_text(match[1]) or not valid_artist_text(match[2]):
        return None
    return match[1], match[2]


def valid_credit_values(role: str, values: tuple[str, ...]) -> bool:
    if role == "orchestra":
        return (
            len(values) == 1
            and valid_artist_text(values[0])
            and "\ufffd" not in values[0]
            and not is_various_artists_name(values[0])
        )
    return (
        role == "soloists"
        and 1 <= len(values) <= MAX_SOLOISTS
        and len(set(values)) == len(values)
        and all("\ufffd" not in value and split_soloist(value) for value in values)
        and not any(is_various_artists_name(value) for value in values)
    )


@dataclass(frozen=True, slots=True)
class CreditPlan:
    role: str
    status: str
    native: str = "unsupported"
    existing: tuple[str, ...] = ()
    recording_id: str | None = None
    decision_id: str | None = None
    evidence_digest: str | None = None
    has_work: bool = False
    artist_ids: tuple[str, ...] = ()
    values: tuple[str, ...] = ()
    approval: str | None = None
    proof: str | None = None
    conflict: str | None = None

    def __post_init__(self) -> None:
        if (
            self.role not in ROLES
            or not isinstance(self.status, str)
            or self.status not in _REASONS[self.role]
            or self.native not in _NATIVE
            or (self.status == "id3v23" and self.native != "id3v23")
            or not isinstance(self.has_work, bool)
            or not isinstance(self.existing, tuple)
            or not isinstance(self.artist_ids, tuple)
            or not isinstance(self.values, tuple)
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
                    or (
                        self.conflict not in _CONFLICTS
                        and self.conflict not in _OTHER_FIELDS
                        and not (
                            self.conflict.startswith("alias_")
                            and self.conflict.removeprefix("alias_") in _ALIASES
                        )
                    )
                )
            )
            or any(
                not valid_artist_text(item, limit=1000) or "\ufffd" in item
                for item in self.existing
            )
            or any(canonical_uuid(item) != item for item in self.artist_ids)
            or (
                self.recording_id is not None
                and canonical_uuid(self.recording_id) != self.recording_id
            )
            or (self.decision_id is not None and not valid_artist_text(self.decision_id))
            or (
                self.evidence_digest is not None
                and (
                    not isinstance(self.evidence_digest, str)
                    or not re.fullmatch("[0-9a-f]{64}", self.evidence_digest)
                )
            )
            or bool(self.existing) != (self.status == "present")
        ):
            raise ValueError("Invalid credit evidence.")
        if self.status != "ready":
            if self.values or self.artist_ids:
                raise ValueError("A skipped field cannot add credits.")
            return
        if (
            self.native == "unsupported"
            or (self.role == "soloists" and self.native == "id3v23")
            or not self.recording_id
            or not self.decision_id
            or not self.evidence_digest
            or not valid_credit_values(self.role, self.values)
            or len(self.artist_ids) != len(self.values)
            or VARIOUS_ARTISTS_ID in self.artist_ids
        ):
            raise ValueError("Credits need verified recording evidence.")

    @property
    def other_field(self) -> str | None:
        if self.conflict and self.conflict.startswith("alias_"):
            name = _ALIASES[self.conflict.removeprefix("alias_")]
            if self.native == "vorbis":
                return name
            return "MP4 freeform" if self.native == "mp4" else f"TXXX:{name}"
        return _OTHER_FIELDS.get(self.conflict) if self.conflict else None

    @property
    def label(self) -> str:
        return "Orchestra" if self.role == "orchestra" else "Soloists"

    @property
    def reason(self) -> str:
        if self.approval == "unproven":
            return "Full Auto found the work, but not exactly this recording."
        if self.other_field:
            return f"The file already has this credit in another field ({self.other_field})."
        if self.conflict:
            return _CONFLICTS[self.conflict]
        reason = _REASONS[self.role][self.status]
        if self.status == "ready" and not self.has_work:
            reason += " No linked work."
        return reason

    @property
    def description(self) -> str:
        shown = self.values or self.existing
        label = f"{self.label} — {'; '.join(shown)}" if shown else self.label
        recording = f" Recording {self.recording_id}." if self.recording_id else ""
        return f"{label}. {self.reason}{recording}"

    def document(self) -> dict[str, object]:
        document = asdict(self)
        for name in ("existing", "artist_ids", "values"):
            document[name] = list(document[name])
        if self.conflict is None:
            del document["conflict"]
        return document

    @classmethod
    def from_document(cls, raw: object) -> CreditPlan:
        if not isinstance(raw, dict):
            raise ValueError("Invalid credit evidence.")
        document = {"conflict": None, **raw}
        if document.keys() != {field.name for field in fields(cls)}:
            raise ValueError("Invalid credit evidence.")
        for name in ("existing", "artist_ids", "values"):
            items = document[name]
            if not isinstance(items, list) or any(not isinstance(item, str) for item in items):
                raise ValueError("Invalid credit evidence.")
            document[name] = tuple(items)
        return cls(**document)
