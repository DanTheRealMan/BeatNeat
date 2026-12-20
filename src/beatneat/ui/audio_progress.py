"""Audio Tools progress. Reuse Home's display units, dates and estimated finish times."""

from beatneat.application import job_progress
from beatneat.messages import display_number, viewing_draft
from beatneat.ui import review_messages as words
from beatneat.ui.home_running import _progress, eta_words


def number_text(value: object) -> str:
    """Keep ungrouped English labels and nonnumeric service values as supplied."""

    if viewing_draft() and isinstance(value, int | float) and not isinstance(value, bool):
        return display_number(value)
    return str(value)


def time_left_text(seconds: float | None) -> str:
    if not viewing_draft():
        return job_progress.time_left_text(seconds)
    return eta_words(seconds) or words.HOME_ESTIMATING()


def run_line(
    done: object, total: object, *, unit: str, eta_seconds: object = None, running: bool = True
) -> str:
    """Use the same scope and running rules as the English operation summary."""
    if not viewing_draft():
        return job_progress.run_line(
            done, total, unit=unit, eta_seconds=eta_seconds, running=running
        )
    count = job_progress._count(done)
    scope = job_progress._count(total) or None
    if scope is None and (count is None or not running):
        return ""
    line = _progress(count or 0, scope, "tracks" if unit == "songs" else unit)
    if scope and running and (count or 0) < scope:
        seconds = (
            float(eta_seconds)
            if isinstance(eta_seconds, int | float) and not isinstance(eta_seconds, bool)
            else None
        )
        return f"{line} · {time_left_text(seconds)}"
    return line
