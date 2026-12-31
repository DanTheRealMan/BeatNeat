"""Compare local audio estimates with existing musical tags and write policies."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from contextlib import suppress
from typing import TYPE_CHECKING, Any

from beatneat.domain.field_policies import Policy, allows_analyzed_field_write
from beatneat.domain.musical_tag_values import MusicalTagValues
from beatneat.domain.playlist_order import CamelotKey
from beatneat.domain.usual_tempo import usual_tempo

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
    bpm = bpm if _permits("bpm", bpm_policy, current.get("bpm", ()), bpm) else None
    key = key if _permits("initial_key", key_policy, current.get("initial_key", ()), key) else None
    if bpm is None and key is None:
        return {}
    return MusicalTagValues(bpm=bpm, initial_key=key).document()


def with_usual_tempo(document: dict[str, Any]) -> dict[str, Any]:
    """A saved measurement with its tempo, and the tag it suggests, at the speed people count
    (``domain/usual_tempo``): the ones saved before 0.9.1 could name half or twice of it."""

    found = dict(document)
    for name in ("bpm", "retained_bpm"):
        value = found.get(name)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            found[name] = usual_tempo(value)
    comparison = found.get("tag_comparison")
    if not isinstance(comparison, dict):
        return found
    proposed = comparison.get("proposed")
    if not isinstance(proposed, dict):
        return found
    suggested = dict(proposed)
    if "bpm" in proposed and found["bpm"] != document["bpm"]:
        suggested["bpm"] = math.floor(found["bpm"] + 0.5)
    current = comparison.get("current") or {}
    kept = {
        name: value
        for name, value in suggested.items()
        if not says_the_same(name, tuple(map(str, current.get(name, ()))), value)
    }
    if kept != proposed:
        found["tag_comparison"] = {**comparison, "proposed": kept}
    return found


def says_the_same(name: str, current: tuple[str, ...], proposed: object) -> bool:
    """Whether a tag already has the measured value in another spelling ("120.00" and 120, "Dbm"
    or "12A" and "C#m"): then there is nothing to write."""

    if len(current) != 1 or proposed is None:
        return False
    if name == "initial_key":
        key = CamelotKey.parse(current[0])
        return key is not None and key == CamelotKey.parse(str(proposed))
    if name == "bpm":
        with suppress(ValueError):
            return float(current[0]) == float(str(proposed))
    return False


def key_tag(display: str | None) -> str | None:
    """A measured key as a key tag writes it: "F# minor" -> "F#m", "C major" -> "C"; None for
    anything else."""

    match = _DISPLAY_KEY.fullmatch(display or "")
    return None if match is None else match[1] + ("m" if match[2] == "minor" else "")


def _permits(
    name: str, policy: Policy, current: tuple[str, ...], proposed: int | str | None
) -> bool:
    # Multiple or unreadable values need explicit review. The estimator can reject weak or
    # ambiguous results, but does not yet classify a result as strong evidence for replacing tags.
    return (
        len(current) <= 1
        and all(value.strip() for value in current)
        and not says_the_same(name, current, proposed)
        and allows_analyzed_field_write(
            policy,
            current=current[0] if current else None,
            proposed=None if proposed is None else str(proposed),
            strong=False,
        )
    )
