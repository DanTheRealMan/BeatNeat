"""The identification score calibrated on reviewers' decisions (0.8.37 part AC).

Research's ``confidence_score`` measures how well a recording matches the cues (title, artist,
duration); the album and year choices never enter it, and reviewers find proposals scored 0.95
right about 85 % of the time. :data:`DECISIONS_MAP` is an isotonic (pool adjacent violators) map
from the score to the share of proposals reviewers kept as proposed, fitted on 22,630 decided
proposals of a production-size library (2026-11-21, ``scripts/accuracy_eval.py calibrate``):
the cross-validated calibration error fell from 0.101 to 0.002.

``research_confidence_routing`` = ``calibrated`` compares the calibrated value, not the score,
with ``research_hard_track_threshold``. The map holds only aggregate numbers.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from beatneat.application.evidence_confidence import EvidenceConfidence

# (lowest score, highest score, observed accuracy), in score order.
DECISIONS_MAP: Final[tuple[tuple[float, float, float], ...]] = (
    (0.000, 0.273, 0.000),
    (0.274, 0.447, 0.041),
    (0.450, 0.475, 0.048),
    (0.480, 0.557, 0.172),
    (0.560, 0.598, 0.276),
    (0.600, 0.604, 0.333),
    (0.605, 0.620, 0.651),
    (0.620, 0.787, 0.682),
    (0.788, 0.807, 0.715),
    (0.808, 0.938, 0.778),
    (0.938, 0.941, 0.784),
    (0.941, 0.968, 0.852),
    (0.969, 0.978, 0.877),
    (0.978, 0.986, 0.887),
    (0.987, 0.990, 0.905),
    (0.990, 1.000, 0.925),
)


def calibrated(score: float, blocks: Sequence[tuple[float, float, float]] = DECISIONS_MAP) -> float:
    """The observed accuracy of proposals scored ``score`` (a non-decreasing step map)."""

    if not blocks:
        return score
    value = blocks[0][2]
    for low, _high, accuracy in blocks:
        if score >= low:
            value = accuracy
        else:
            break
    return value


def routing_value(score: float, routing: str) -> float:
    """What ``research_hard_track_threshold`` compares: the score or its calibrated value."""

    return calibrated(score) if routing == "calibrated" else score


def displayed_confidence(
    score: float,
    evidence: float | None,
    routing: str,
    *,
    threshold: int = 95,
    evidence_json: str | None = None,
) -> float:
    """The confidence Review shows (0.8.37 part AC2): under calibrated routing the proposal's
    evidence confidence (``application/evidence_confidence``), or, for a candidate stored before
    it, the calibrated score; otherwise research's score."""

    if routing != "calibrated":
        return score
    if threshold == 95 and evidence is not None:
        return evidence  # this stored value already uses the default threshold
    ceiling = (threshold - 1) / 100
    if evidence is not None and evidence <= ceiling and evidence < 0.94:
        return evidence  # a value below both caps cannot change
    stored = EvidenceConfidence.from_json(evidence_json)
    if stored is not None:
        return stored.with_threshold(threshold).overall
    return min(evidence if evidence is not None else calibrated(score), ceiling)
