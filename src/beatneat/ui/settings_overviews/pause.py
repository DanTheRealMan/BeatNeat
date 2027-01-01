"""Describe saved pause policies without controlling any runs."""

from beatneat.config import UserSettings
from beatneat.ui import messages_settings_overviews as msg
from beatneat.ui.settings_overviews.row import Row


def rows(s: UserSettings) -> tuple[Row, ...]:
    retry = s.deep_research_complete_deferred == "retry_once"
    return (
        Row("", msg.DESKTOP_PAUSE()),
        Row(
            "server_job_on_window_close",
            msg.SERVER_KEEP()
            if s.server_job_on_window_close == "keep_running"
            else msg.SERVER_PAUSE(),
        ),
        Row(
            "operation_runs_resume_after_restart",
            msg.RESTART(
                action=msg.AUTO_RESUME()
                if s.operation_runs_resume_after_restart == "automatic"
                else msg.CONTINUE()
            ),
        ),
        Row("source_outage_wait_seconds", msg.OVERVIEW_WAIT(seconds=s.source_outage_wait_seconds)),
        Row(
            "operation_runs_resume_after_outage",
            msg.RETURNS(
                action=msg.AUTO_RESUME()
                if s.operation_runs_resume_after_outage == "automatic"
                else msg.CONTINUE()
            ),
        ),
        Row("", msg.OVERVIEW_PREVIEW()),
        Row(
            "tranche_plex_outage",
            msg.PLEX_PAUSE() if s.tranche_plex_outage == "pause_and_resume" else msg.PLEX_FAIL(),
        ),
        Row(
            "deep_research_outage_wait_seconds",
            msg.RESEARCH_WAIT(seconds=s.deep_research_outage_wait_seconds),
        ),
        Row("deep_research_complete_deferred", msg.OVERVIEW_RETRY() if retry else msg.LATER_PASS()),
        Row(
            "deep_research_completion_wait_seconds",
            msg.RETRY_WAIT(seconds=s.deep_research_completion_wait_seconds)
            if retry
            else msg.NO_RETRY(),
        ),
        Row(
            "breaker_max_cooldown_seconds",
            msg.COOLDOWN(seconds=s.breaker_max_cooldown_seconds),
            True,
        ),
        Row(
            "research_repeat_failure_backoff",
            msg.RETRY_RULE()
            if s.research_repeat_failure_backoff == "until_change"
            else msg.RETRY_EVERY(),
            True,
        ),
    )
