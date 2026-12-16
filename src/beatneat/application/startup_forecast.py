"""Which start-up steps this start will not need, known before the program loads (0.8.64).

The start-up window marks them "Not needed" at once instead of leaving them at "Waiting", and
counts them out of its step count and time left. Each answer comes from a small file in the data
folder; the database is not opened (T1015c: nothing opens it before the restore and the
compaction):

* the wait for a pending update: no update has reserved the database;
* the restore and the compaction: neither has its plan file in the data folder (a plan that
  cannot be looked at is left to its step).

It is a forecast for the window only: the steps still run and decide for themselves, and a step
that runs after all shows as running.
"""

from __future__ import annotations

from pathlib import Path

from beatneat.application.startup_progress import StartupStep

# The plan files of a scheduled restore and compaction (application/database_maintenance and
# application/database_compaction write them in the data folder).
RESTORE_PLAN_NAME = "pending-database-restore.json"
COMPACTION_PLAN_NAME = "pending-database-compaction.json"


def _confirmed_absent(path: Path) -> bool:
    """No file, link or anything else is at ``path``. A path that cannot be looked at (a
    folder that denies it, say) is not known to be absent: its step decides for itself."""

    try:
        path.lstat()
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return False


def steps_not_needed(data_dir: Path, *, update_reserved: bool) -> frozenset[StartupStep]:
    """The steps this start will skip, as far as can be told now (see the module)."""

    steps: set[StartupStep] = set()
    if not update_reserved:
        steps.add(StartupStep.UPDATE)
    if _confirmed_absent(data_dir / RESTORE_PLAN_NAME):
        steps.add(StartupStep.RESTORE)
    if _confirmed_absent(data_dir / COMPACTION_PLAN_NAME):
        steps.add(StartupStep.COMPACTION)
    return frozenset(steps)


__all__ = ["COMPACTION_PLAN_NAME", "RESTORE_PLAN_NAME", "steps_not_needed"]
