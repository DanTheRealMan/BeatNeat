"""What Library health says about fingerprint failures (0.8.x, unreleased; part Y).

Home's Library health shows two lines when there is something to say, read off the GUI thread
with its other facts:

* the files whose fingerprint failed under an older version of the fingerprint chain
  (``fingerprint_engine_version`` older than ``FINGERPRINT_ENGINE_VERSION``, or none recorded:
  every failure before migration 0090): "210 files failed to fingerprint on an older version ·
  Retry". Retry fingerprints exactly those files again (the window's fingerprint job, with Pause,
  Stop and Continue). Hidden under ``fingerprint_retry_outdated_failures`` = ``off``.
* the files whose audio BeatNeat cannot read (a failure on the current version with a recorded
  kind, ``domain/unreadable_audio``): "61 files BeatNeat can't read (24 copy-protected) ·
  Show files", which opens the Unreadable files list (``library.unreadable.list``) with Remove
  (recoverable) and Replace from backup. Corroborated decoder failures from measurements also
  count when the current file has no successful fingerprint.

0.9.9: with them, how many files say nothing of their audio yet, because "No unreadable files found"
is only true when every file was read: ``unread`` (the last scan could not read or reach the file,
or its fingerprint failed without a kind) and ``never`` (no fingerprint was tried).

Read-only: small counting queries.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from sqlalchemy import and_, case, false, func, select

from beatneat.application.fingerprint_service import FINGERPRINT_ENGINE_VERSION
from beatneat.db.engine import SessionFactory
from beatneat.db.left_out_files import left_out_files, left_out_scope
from beatneat.db.models import InventoryRecordModel
from beatneat.db.tempo_key_batch_repository import unreadable_measurement_ids
from beatneat.domain.unreadable_audio import UNREADABLE_KINDS

_UNAVAILABLE: Final = ("unavailable", "missing", "error")
# No fingerprint was tried, so nobody has read the audio.
_NOT_TRIED: Final = ("not_started", "queued", "running")
_IN_CHUNK: Final = 500


def _plural(count: int, one: str, many: str) -> str:
    return f"{count:,} {one if count == 1 else many}"


@dataclass(frozen=True, slots=True)
class HealthFingerprints:
    """The two lines' facts."""

    outdated: int = 0
    outdated_paths: tuple[str, ...] = ()
    unreadable: int = 0
    by_kind: dict[str, int] = field(default_factory=dict)
    retry_offered: bool = True
    measurement_unreadable: int = 0
    # The Library's files whose audio nobody could read yet, and those nobody has tried to.
    unread: int = 0
    never: int = 0

    @property
    def outdated_line(self) -> str | None:
        """ "210 files failed to fingerprint on an older version"; None when there are none or
        retries are off."""

        if not self.outdated or not self.retry_offered:
            return None
        return (
            f"{_plural(self.outdated, 'file', 'files')} failed to fingerprint on an older "
            "version of BeatNeat"
        )

    @property
    def unreadable_line(self) -> str | None:
        """ "61 files BeatNeat can't read (24 copy-protected)"; None when there are none."""

        total = self.unreadable + self.measurement_unreadable
        if not total:
            return None
        protected = self.by_kind.get("drm_protected", 0)
        detail = f" ({protected:,} copy-protected)" if protected else ""
        return f"{_plural(total, 'file', 'files')} BeatNeat can't read{detail}"

    @property
    def unreadable_detail(self) -> str:
        """ "24 copy-protected (DRM) · 21 all zeros · 16 not audio": each kind's count, largest
        first (Home's row detail, 0.8.59); "" when none."""

        from beatneat.domain.unreadable_audio import KIND_LABELS

        details = [
            f"{count:,} {KIND_LABELS[kind][0].lower() + KIND_LABELS[kind][1:]}"
            for kind, count in sorted(self.by_kind.items(), key=lambda item: (-item[1], item[0]))
            if count and kind in KIND_LABELS
        ]
        if self.measurement_unreadable:
            details.append(
                _plural(self.measurement_unreadable, "measurement finding", "measurement findings")
            )
        return " · ".join(details)


def health_fingerprint_failures(
    session_factory: SessionFactory, settings: Any | None = None
) -> HealthFingerprints:
    """The facts Library health's fingerprint lines show (see the module)."""

    table = InventoryRecordModel
    retry = getattr(settings, "fingerprint_retry_outdated_failures", "automatic") != "off"
    failed_before = (
        table.fingerprint_state == "failed",
        (table.fingerprint_engine_version.is_(None))
        | (table.fingerprint_engine_version < FINGERPRINT_ENGINE_VERSION),
        table.status.not_in(_UNAVAILABLE),
    )
    state, kind = table.fingerprint_state, func.coalesce(table.fingerprint_failure_kind, "")
    failed = state == "failed"
    kinds = sorted(UNREADABLE_KINDS)
    with session_factory() as session:
        # 0.9.10: every number is about the Library alone, not only the last two.
        # The folders are looked at last: few files have no fingerprint, and the index on the path
        # would read the whole Library one row at a time.
        missed = state != "ready"
        in_library = case((missed, and_(*left_out_scope(session))), else_=false())
        outdated_filter = (*failed_before, in_library)
        unread = (state == "blocked") | (failed & kind.not_in(kinds))
        never = state.in_(_NOT_TRIED)
        # One pass: nothing indexes the state, and a library is mostly "ready".
        outdated, unread_count, never_count, *by_kind = map(
            int,
            session.execute(
                select(
                    func.count().filter(*failed_before),
                    func.count().filter(unread),
                    func.count().filter(never),
                    *(func.count().filter(failed, kind == name) for name in kinds),
                ).where(missed, table.status.not_in(_UNAVAILABLE), in_library)
            ).one(),
        )
        paths: tuple[str, ...] = ()
        if outdated and retry:
            paths = tuple(
                str(path)
                for path in session.scalars(
                    select(table.path)
                    .where(*outdated_filter)
                    .order_by(table.normalized_path)
                    .execution_options(yield_per=_IN_CHUNK)
                )
            )
        found = {name: count for name, count in zip(kinds, by_kind, strict=True) if count}
        measured = unreadable_measurement_ids(session)
        unread_count += left_out_files(session).unread
        # A file that a measurement found unreadable is told as such, not as unread too.
        for start in range(0, len(measured), _IN_CHUNK):
            told = table.id.in_(measured[start : start + _IN_CHUNK])
            for_scan = left_out_files(session, where=(told,)).unread
            again, new = session.execute(
                select(func.count().filter(unread), func.count().filter(never)).where(
                    told, table.status.not_in(_UNAVAILABLE), in_library
                )
            ).one()
            unread_count -= for_scan + int(again)
            never_count -= int(new)
    return HealthFingerprints(
        outdated=outdated,
        outdated_paths=paths,
        unreadable=sum(found.values()),
        by_kind=found,
        retry_offered=retry,
        measurement_unreadable=len(measured),
        unread=unread_count,
        never=never_count,
    )


def scan_error_note(count: int) -> str:
    if not count:
        return ""
    files = _plural(count, "file", "files")
    return f"Skipped {files} the scan could not inspect."


def unreadable_summary(session_factory: SessionFactory, paths: Sequence[Path]) -> str:
    """Why the files of ``paths`` whose fingerprint failed can't be read, in plain words, for a
    job's status line, completion message and activity log ("2 can't be read: 1 copy-protected,
    1 not audio"); "" when none recorded a kind."""

    from beatneat.db.repositories import normalize_path
    from beatneat.domain.unreadable_audio import KIND_LABELS

    wanted = [normalize_path(Path(path)) for path in paths]
    counts: dict[str, int] = {}
    table = InventoryRecordModel
    with session_factory() as session:
        for start in range(0, len(wanted), 500):
            for kind in session.scalars(
                select(table.fingerprint_failure_kind).where(
                    table.normalized_path.in_(wanted[start : start + 500]),
                    table.fingerprint_state == "failed",
                    table.fingerprint_failure_kind.in_(UNREADABLE_KINDS),
                )
            ):
                counts[str(kind)] = counts.get(str(kind), 0) + 1
    if not counts:
        return ""
    parts = [
        f"{count:,} {KIND_LABELS[kind][0].lower() + KIND_LABELS[kind][1:]}"
        for kind, count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    ]
    return f"{sum(counts.values()):,} can't be read: {', '.join(parts)}"


__all__ = [
    "HealthFingerprints",
    "health_fingerprint_failures",
    "unreadable_summary",
]
