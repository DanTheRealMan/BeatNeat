"""Read one file for a scan or cover check without loading the database and run services."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, is_dataclass, replace
from pathlib import Path
from typing import Any

from beatneat.application.cover_fact_reader import (
    changed_between,
    facts_from_inspection,
    file_identity,
    read_cover_facts,
)
from beatneat.domain.cover_facts import CoverFacts

COVER_FACTS_HERE = object()
COVER_FACTS_FAILED = "cover_facts_failed"


def inspection_mapping(value: object) -> Mapping[str, Any]:
    if isinstance(value, Mapping):
        return value
    to_dict = getattr(value, "to_record", None)
    if callable(to_dict):
        mapped = to_dict()
        if isinstance(mapped, Mapping):
            return mapped
    raise TypeError("Inspector must return a mapping or an object with to_record().")


def inspection_outcome(
    inspector: Callable[[Path], object], cover_facts: bool, path: Path
) -> tuple[bool, object, object]:
    """(True, the inspection, its cover facts) or (False, the exception it raised, None):
    worked in a worker process, raised in the scan's loop exactly where the inspection ran
    before. With ``cover_facts`` the facts are worked out here from the picture the inspection
    kept (one decode), and the picture's bytes stay in the worker."""

    try:
        raw = inspector(path)
    except Exception as error:
        return False, error, None
    if not cover_facts:
        return True, raw, COVER_FACTS_HERE
    try:
        facts = facts_from_inspection(raw, inspection_mapping(raw))
    except Exception:  # the same outcome as in the loop: no facts stored, the scan goes on
        return True, raw, COVER_FACTS_FAILED
    if getattr(raw, "front_cover", None) is not None and is_dataclass(raw):
        raw = replace(raw, front_cover=None)  # type: ignore[type-var]
    return True, raw, facts


@dataclass(frozen=True, slots=True)
class ReadTarget:
    """One Library file to read: its record and the identity the inventory holds."""

    record_id: int
    path: str
    size_bytes: int
    modified_time_ns: int


type CoverOutcome = tuple[ReadTarget, CoverFacts | None, tuple[int, int] | None, str | None]


def read_one(
    target: ReadTarget,
    reader: Callable[[str], CoverFacts],
    cancelled: Callable[[], bool],
    hold: Callable[[], bool] | None = None,
) -> CoverOutcome:
    # A paused read holds here, before the next file (the files being read finish first).
    if cancelled() or (hold is not None and not hold()):
        return target, None, None, "not_processed"
    before = file_identity(target.path)
    if before is None:
        return target, None, None, "unavailable"
    if before[:2] != (target.size_bytes, target.modified_time_ns):
        # The file changed since the scan recorded it: its facts would not be current for the
        # inventory's row (nothing is stored until a scan records the change).
        return target, None, None, "changed_since_scan"
    try:
        facts = reader(target.path)
    except OSError:
        return target, None, None, "unavailable"
    except Exception as error:  # one file's surprise is its outcome, never the job's end
        return target, None, None, f"{type(error).__name__}: {error}"[:300]
    if changed_between(before, file_identity(target.path)):
        return target, None, None, "changed_during_read"
    return target, facts, (before[0], before[1]), None


def read_in_worker(target: ReadTarget) -> CoverOutcome:
    """Cancellation and pauses are handled between files by the parent."""
    return read_one(target, read_cover_facts, lambda: False)
