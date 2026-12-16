"""Plain display text for a saved paid recognition outcome."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from beatneat.db.recognition_repository import RecognitionEvidence

AUDD_EVIDENCE_LABEL = "From AudD paid recognition. Not confirmed"


def recognition_evidence_text(evidence: RecognitionEvidence) -> str:
    if evidence["state"] == "matched":
        return f"{evidence['title']} — {evidence['artist']}"
    if evidence["state"] == "no_match":
        return "AudD found no match."
    if evidence["state"] == "insufficient_credit":
        return "AudD declined the lookup because prepaid credit was unavailable."
    return "No usable AudD result was saved."
