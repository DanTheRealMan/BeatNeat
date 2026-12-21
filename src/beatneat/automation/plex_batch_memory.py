"""0.7.96 part C: what one Full Auto batch's Plex tail remembers so it does not do
the same work twice, and the delayed re-checks a tranche job takes over.

Measured on a small tranche (0.7.94's batch timing): about 35 s per written track, 20.4 s of it
on Plex after the batch's last write. In one 21-track batch:

- four files kept a Plex difference no edit could change (Plex's agent names the artist "Harry
  Nilsson" while the files and the release bill "Nilsson", ruling cg). The renamed lane's sync
  edited, polled, retried and waited for the artist refresh; then the immediate regroup pass
  synchronized the same four files again, and the delayed metadata round once more, each a whole
  ``plex.sync`` with its poll ladders and its Artist-enrichment wait. ``KeptDifferences``
  remembers a difference a sync of the batch tried to repair and Plex kept exactly as it was, so
  the regroup and delayed passes of the same batch report it instead of repairing it again
  (``plex_retry_kept_differences``). The tranche job's plex step still checks and re-syncs it.
- every track of an album whose poster changed uploaded the same picture to the same Plex album
  (the service now uploads the album's canonical cover once, ``plex_poster_upload``).
- the delayed re-checks (a 45 s settle, the metadata rounds, the poster checks) ran after every
  batch although the tranche's plex step compares every written file afterwards
  (``DeferredRechecks``: a tranche's batches hand them to the job's plex step or to the end of
  their planned run, ``tranche_plex_rechecks``).

Nothing here talks to Plex; the service owns every request. Thread-safe: the lanes of a batch run
on worker threads.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Mapping
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from threading import Lock
from typing import Any

from beatneat.db.inventory_scope import normalize_path

# The fields the regroup passes repair (service._PLEX_REGROUP_METADATA_FIELDS).
REGROUP_FIELDS = frozenset({"title", "artist", "album_artist", "album", "date"})


def _signature(value: object) -> str:
    """A difference as one comparable text: the file's value and Plex's."""

    return json.dumps(value, sort_keys=True, default=str, ensure_ascii=False)


class KeptDifferences:
    """The Plex differences a sync of this batch tried to repair and Plex kept unchanged.

    ``note`` reads a sync's final verification: every ``different`` item's differences in the
    fields that sync was allowed to publish (it sent them) are remembered with Plex's value.
    ``kept`` answers for a later comparison item: True when every difference the pass would
    repair is one remembered, with the same file and Plex values. A difference whose value
    changed (Plex re-filed the track, the file was written again) is not kept, and neither is
    a track Plex no longer resolves.
    """

    def __init__(self) -> None:
        self._lock = Lock()
        self._kept: dict[str, dict[str, str]] = {}
        self.skipped: set[str] = set()

    def note(
        self,
        verification: Mapping[str, Any] | None,
        *,
        attempted_fields: Callable[[str], Iterable[str]],
    ) -> int:
        """Remember the differences a finished sync left; returns how many tracks kept one."""

        if not isinstance(verification, Mapping):
            return 0
        noted = 0
        with self._lock:
            for item in verification.get("items") or []:
                if not isinstance(item, Mapping):
                    continue
                source = item.get("source_path")
                if not isinstance(source, str) or not source:
                    continue
                key = normalize_path(source)
                differences = item.get("differences")
                if item.get("status") != "different" or not isinstance(differences, Mapping):
                    # Converged (or no longer resolved): nothing of it is kept any more.
                    self._kept.pop(key, None)
                    continue
                fields = set(attempted_fields(source)) & REGROUP_FIELDS
                kept = {
                    name: _signature(value) for name, value in differences.items() if name in fields
                }
                if kept:
                    self._kept[key] = kept
                    noted += 1
                else:
                    self._kept.pop(key, None)
        return noted

    def kept(self, item: Mapping[str, Any], fields: Iterable[str]) -> bool:
        """Whether every difference of ``item`` in ``fields`` is one this batch already tried."""

        source = item.get("source_path")
        differences = item.get("differences")
        if (
            item.get("status") != "different"
            or not isinstance(source, str)
            or not isinstance(differences, Mapping)
        ):
            return False
        relevant = set(differences) & set(fields) & REGROUP_FIELDS
        if not relevant:
            return False
        with self._lock:
            remembered = self._kept.get(normalize_path(source))
            if remembered is None:
                return False
            return all(remembered.get(name) == _signature(differences[name]) for name in relevant)

    def mark_skipped(self, paths: Iterable[Path]) -> None:
        with self._lock:
            self.skipped.update(normalize_path(path) for path in paths)

    def document(self) -> dict[str, Any]:
        with self._lock:
            return {"kept_count": len(self._kept), "repeat_skipped_count": len(self.skipped)}


@dataclass(slots=True)
class DeferredBatch:
    """One batch's delayed re-checks, handed to its planned run."""

    artwork_paths: list[str]
    metadata_paths: list[str]
    renamed_paths: list[str]
    # Normalized local path -> the fields its re-sync may publish (a preserved release's scope).
    fields_by_path: dict[str, list[str]]
    # When the batch's Plex lanes gave their verdict (UTC, ISO 8601) and time.monotonic() then.
    finished_at: str
    verdict_at: float | None = None


@dataclass(slots=True)
class DeferredRechecks:
    """The batches of one tranche write that left their delayed Plex re-checks to the job.

    Set (``DEFERRED_PLEX_RECHECKS``) by ``library.tranche.execute`` around its planned Full Auto
    run: ``mode`` ``plex_step`` (the job's plex step checks every written file after one settle
    delay) or ``planned_run_end`` (the run re-checks the batches' files once after its last
    batch). Full Auto outside a tranche never sees one and re-checks after each batch. ``kept``
    is shared by the batches' Plex syncs and the run's re-check, so a difference one batch
    already tried is not synchronized again by another pass.
    """

    mode: str = "plex_step"
    batches: list[DeferredBatch] = field(default_factory=list)
    kept: KeptDifferences = field(default_factory=KeptDifferences)
    _lock: Lock = field(default_factory=Lock)

    def add(self, batch: DeferredBatch) -> None:
        with self._lock:
            self.batches.append(batch)

    def take(self) -> list[DeferredBatch]:
        """Every batch handed in so far (each taken once)."""

        with self._lock:
            taken, self.batches = self.batches, []
            return taken


DEFERRED_PLEX_RECHECKS: ContextVar[DeferredRechecks | None] = ContextVar(
    "mp3_cleaner_deferred_plex_rechecks", default=None
)
