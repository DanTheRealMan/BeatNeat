"""What closing the window does to a server job it started (plugins that propose, phase 5 part 2).

One small decision, behind one function, read from the setting "When you close the window
during a server job" (``UserSettings.server_job_on_window_close``: ``keep_running`` or
``pause``, default ``keep_running``; 0.8.62's job controls):

* a job that runs **in this window's own process** (its automation service holds the database
  writer) always **pauses durably** when the window closes: it holds at its next safe point,
  keeps its place in its run's record and Continue goes on after a restart
  (``ui/operation_run_job.OperationRunJob.pause_for_close``). The setting never changes that;
* a job that runs **on the automation server** (this window only follows it) does what
  :func:`server_job_on_window_close` says: ``keep_running`` (the default) leaves it running
  there, ``pause`` asks the server to pause it.

0.8.62 integration: the seam reads the setting (before, it always gave the default).
"""

from __future__ import annotations

from beatneat.config import (
    DEFAULT_SERVER_JOB_ON_WINDOW_CLOSE,
    ServerJobOnWindowClose,
    UserSettings,
)


def server_job_on_window_close(settings: UserSettings | None) -> ServerJobOnWindowClose:
    """What happens to a server job this window follows when the window closes: keep it
    running on the server (``keep_running``, the default) or pause it there (``pause``), as
    "When you close the window during a server job" says. Without settings, the default."""

    if settings is None:
        return DEFAULT_SERVER_JOB_ON_WINDOW_CLOSE
    return settings.server_job_on_window_close


__all__ = [
    "DEFAULT_SERVER_JOB_ON_WINDOW_CLOSE",
    "ServerJobOnWindowClose",
    "server_job_on_window_close",
]
