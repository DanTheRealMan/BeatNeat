"""The desktop's count of the recovery folder: started soon after start-up, and when it stops
(0.8.63).

The recovery folder's figures live in each process, so a freshly started desktop had none, and its
first Apply waited for a whole count of production's recovery folder on the NAS (176,482 folders:
about 4.5 minutes on one thread when the NAS has the folder in its cache, 9-20 minutes measured
before). Every deploy restarts the desktop, so the first Apply after each deploy waited.

* **Started soon after start-up.** :data:`START_DELAY_MS` after the window is built, Settings'
  backup usage measurement counts the recovery folder (``BackupControls.start_recovery_count``),
  off the GUI thread: the walk runs in a child process at below-normal priority on Windows, its
  folders listed on parallel lanes (``application/recovery_capacity.walk_here``). Its figures
  serve Settings, Home and every Apply's check in this process: one walk, not one each. Nothing
  waits for it: an Apply asked before it ends waits for the same count ("Checking the recovery
  folder… 12,400 files so far"), with Cancel, which ends the wait and leaves the count running.
* **Stopped cleanly** (``application/recovery_count.RecoveryCountStop``): when the window
  closes (its shutdown, before any job's), when a deploy begins (the automation server's restart
  reservation appears), and in Safe Mode it never starts. The walk ends at its next folder (a
  child process is ended at once), nothing is written, the figures shown before stay, and the
  next Settings visit, Review visit or Apply counts again.

The rule for a write is unchanged: the count is never a permission. Each Apply still asks its own
capacity check before its confirmation, which answers from this process's figures and what it
let through since, within the headroom, or waits for a count.
"""

from __future__ import annotations

from typing import Final

# 0.8.63: the stop is shared with the automation server's start-up count.
from beatneat.application.recovery_count import (
    DEPLOY_POLL_SECONDS,
    STOPPED_CLOSING,
    STOPPED_DEPLOY,
    STOPPED_DRAIN,
    STOPPED_SHUTDOWN,
    RecoveryCountStop,
)
from beatneat.ui import review_messages as msg

# How long after the window is built the start-up count begins (ms): after the first paint and
# the start-up reads, long before anyone can approve and apply.
START_DELAY_MS: Final = 2_000


def stopped_text(reason: str | None) -> str:
    """Render the reason only in the desktop. The automation status stays in English."""
    if reason == STOPPED_DEPLOY:
        return msg.RECOVERY_COUNT_DEPLOY()
    if reason in {STOPPED_DRAIN, STOPPED_SHUTDOWN}:
        return msg.RECOVERY_COUNT_SHUTDOWN()
    return msg.RECOVERY_COUNT_STOP()


__all__ = [
    "DEPLOY_POLL_SECONDS",
    "START_DELAY_MS",
    "STOPPED_CLOSING",
    "STOPPED_DEPLOY",
    "RecoveryCountStop",
    "stopped_text",
]
