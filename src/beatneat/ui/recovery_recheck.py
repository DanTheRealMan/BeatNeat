"""The recovery check just before a confirmed write starts (0.8.63).

The desktop checked the recovery folder's limit and free space once per Apply, before its
confirmation, and the write after the confirmation checked nothing more: a confirmation left open
for an hour while the automation server wrote backups would have written on figures that no
longer held. Now the write's worker checks once more just before it changes anything
(:func:`recheck_before_write`), and stops with the reason when the check says the write would not
fit:

* **The same check, without counting this Apply twice.** The preflight's check reserved this
  Apply's backups; that reservation is given back first and the check runs again with this
  Apply's plan, so it counts the current figures, every other write this process let through
  since, and this one. An allowed re-check reserves again.
* **Never on a stale figure where the rule would count again.** The figures answer as they do for
  the preflight: fresh ones as they are, older ones only while the write stays the headroom
  below every limit, and otherwise (or without figures) the check waits for a count of the
  folder ("Checking the recovery folder… 12,400 files so far"). It is stricter in one way: once
  a write has been recorded since the figures' count began (the journals' mark moved, as it does
  for the Apply's own start) they answer as they are for at most ten minutes from that count's
  start, the rule for a current measurement.
* **Free space.** It stops when the backups would not fit in the disk's free space, and when
  the disk would now fall below Minimum free space although the confirmation did not say so.

Nothing here runs on the GUI thread: the write's worker calls it, and a wait for a count reports
its progress to the Apply's line.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING

from beatneat.application.recovery_capacity import (
    MEASUREMENT_CURRENT_SECONDS,
    RecoveryCapacityAssessment,
    RecoveryUsageCancelled,
    recovery_figures_walk,
)
from beatneat.application.recovery_limit import format_bytes

# 0.8.63 (T1006 finding 2): the owner moved beside the walk; the service shares it.
from beatneat.application.recovery_reservation import ApplyReservation

if TYPE_CHECKING:
    from beatneat.ui.backup_controls import BackupControls


# The plain words a stopped Apply's banner shows as they are (application/apply_failure_text).
_NOTHING_WRITTEN = (
    "Nothing was written: the recovery folder was checked again just before the write."
)


class RecoveryRecheckRefused(RuntimeError):
    """The re-check just before a confirmed write says the write must not start (nothing was
    changed); ``str()`` is the reason in plain words."""


class RecoveryRecheckCancelled(RecoveryRecheckRefused):
    """0.8.63 (T1005): Cancel during the re-check's wait for a count: nothing was written."""


def recheck_before_write(
    controls: BackupControls,
    root: Path,
    *,
    planned_file_count: int,
    planned_bytes: int,
    confirmed: RecoveryCapacityAssessment,
    reservation: ApplyReservation | None,
    progress: Callable[[int], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
    parts: Mapping[str, tuple[int, int]] | None = None,
) -> RecoveryCapacityAssessment:
    """Check the recovery folder once more for a confirmed write (see the module); the allowed
    assessment, or :class:`RecoveryRecheckRefused` with the reason. ``confirmed`` is what the
    confirmation showed; ``reservation`` the Apply's (its preflight's reservation is given back
    first, and an allowed re-check holds the new one there: T1005 finding 8). ``cancelled`` (the
    Apply's Cancel) ends a wait for a count with :class:`RecoveryRecheckCancelled`.

    0.8.63 (T1006 finding 2): ``parts`` splits the room of an Apply that converts first (its tag
    backups at the converted file's size, the conversion's original, the copy a put-back
    conversion parks), which ``planned_*`` then totals."""

    spelled = controls.configured_spelling(root)
    owner = reservation if reservation is not None else ApplyReservation()
    owner.release_held()
    try:
        assessment = controls.assess_recovery_capacity(
            root,
            planned_file_count=planned_file_count,
            planned_bytes=planned_bytes,
            progress=progress,
            cancelled=cancelled,
            on_reserved=(owner.holder(spelled) if not parts else owner.splitter(spelled, parts)),
            fresh_seconds=_fresh_seconds(controls, spelled),
        )
    except RecoveryUsageCancelled as stopped:
        owner.give_back()
        raise RecoveryRecheckCancelled(
            "Nothing was written: Apply was cancelled while the recovery folder was counted. "
            "The approval stays."
        ) from stopped
    except BaseException:
        owner.give_back()
        raise
    reason = _refusal(assessment, planned_bytes=planned_bytes, confirmed=confirmed)
    if reason is not None:
        owner.give_back()
        raise RecoveryRecheckRefused(reason)
    return assessment


def _fresh_seconds(controls: BackupControls, root: Path) -> float | None:
    """How long (s, from the walk's end) the figures may answer without the headroom here: as
    for the preflight (None) while no write was recorded since their count began; otherwise up
    to ten minutes from that count's start, then only with the headroom."""

    walk = recovery_figures_walk(root)
    if walk is None:
        return None  # no figures: the check waits for a count anyway
    started, finished, mark = walk
    if mark is not None and -1 not in mark:
        try:
            unchanged = tuple(controls.journal_mark()) == mark
        except Exception:  # an unreadable mark: the figures are not current
            unchanged = False
        if unchanged:
            return None
    return max(0.001, MEASUREMENT_CURRENT_SECONDS - max(0.0, finished - started))


def _refusal(
    assessment: RecoveryCapacityAssessment,
    *,
    planned_bytes: int,
    confirmed: RecoveryCapacityAssessment,
) -> str | None:
    if not assessment.allowed:
        return f"{_NOTHING_WRITTEN} {assessment.message}"
    if planned_bytes > assessment.disk_free_bytes:
        return (
            f"{_NOTHING_WRITTEN} The backups need "
            f"{format_bytes(planned_bytes)} and the recovery disk has "
            f"{format_bytes(assessment.disk_free_bytes)} free now."
        )
    if assessment.low_disk_warning and not confirmed.low_disk_warning:
        return (
            f"{_NOTHING_WRITTEN} The recovery disk would now fall below "
            f"{assessment.minimum_free_percent}% free space, which the confirmation did not say. "
            "Preview again to see it."
        )
    return None


__all__ = [
    "ApplyReservation",
    "RecoveryRecheckCancelled",
    "RecoveryRecheckRefused",
    "recheck_before_write",
]
