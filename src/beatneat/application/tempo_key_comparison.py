"""Compare local audio estimates with existing musical tags and write policies."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from typing import TYPE_CHECKING

from beatneat.domain.field_policies import Policy, allows_analyzed_field_write
from beatneat.domain.musical_tag_values import MusicalTagValues

if TYPE_CHECKING:
    from beatneat.audio.tempo_signal import TempoKeyMeasurement

_DISPLAY_KEY = re.compile(r"([A-G][#b]?) (major|minor)")


def proposed_musical_tags(
    current: Mapping[str, tuple[str, ...]],
    measurement: TempoKeyMeasurement,
    *,
    bpm_policy: Policy,
    key_policy: Policy,
) -> dict[str, int | str]:
    if measurement.status != "measured":
        return {}
    value = measurement.bpm
    bpm = (
        math.floor(value + 0.5)
        if value is not None and math.isfinite(value) and 1 <= value <= 999
        else None
    )
    key = key_tag(measurement.initial_key)
    bpm = bpm if _permits(bpm_policy, current.get("bpm", ()), bpm) else None
    key = key if _permits(key_policy, current.get("initial_key", ()), key) else None
    if bpm is None and key is None:
        return {}
    return MusicalTagValues(bpm=bpm, initial_key=key).document()


def key_tag(display: str | None) -> str | None:
    """A measured key as a key tag writes it: "F# minor" -> "F#m", "C major" -> "C"; None for
    anything else."""

    match = _DISPLAY_KEY.fullmatch(display or "")
    return None if match is None else match[1] + ("m" if match[2] == "minor" else "")


def _permits(policy: Policy, current: tuple[str, ...], proposed: int | str | None) -> bool:
    # Multiple or unreadable values need explicit review. The estimator can reject weak or
    # ambiguous results, but does not yet classify a result as strong evidence for replacing tags.
    return (
        len(current) <= 1
        and all(value.strip() for value in current)
        and allows_analyzed_field_write(
            policy,
            current=current[0] if current else None,
            proposed=None if proposed is None else str(proposed),
            strong=False,
        )
    )
