"""Presentation of desktop jobs shared by Activity, the strip and job controls."""

from __future__ import annotations

from datetime import datetime

from beatneat.application.activity_names import PLEX_ARTIST_RUN
from beatneat.application.job_progress import ProgressSnapshot, ScopeProgress
from beatneat.ui import review_messages as msg

# The shell supplies fixed job captions alongside caller-specific descriptions.
# Resolve only known captions for display. Keep the original labels to track completion.
_JOB_NAMES = {
    name.text: name
    for name in (
        msg.ACTIVITY_JOB_SCAN,
        msg.ACTIVITY_WORKFLOW_RUN,
        msg.ACTIVITY_JOB_FINGERPRINT,
        msg.ACTIVITY_JOB_IDENTIFICATION,
        msg.ACTIVITY_JOB_DEEP,
        msg.ACTIVITY_JOB_AUDIO_INTEGRITY,
        msg.AUDIO_AUDIT_FRAMES,
        msg.AUDIO_AUDIT_REPAIRING,
        msg.GENRE_JOB,
        msg.ACTIVITY_STATUS_ALBUM,
        msg.JOB_CHOICE_CLEAR,
        msg.JOB_CHOICE_ORIGIN,
        msg.JOB_CHOICE_LYRICS,
        msg.JOB_CHOICE_EDIT,
        msg.JOB_CHOICE_SMALLER,
        msg.JOB_CHOICE_MATCHED,
        msg.JOB_CHOICE_EXPORT,
        msg.JOB_CHOICE_REPLACE,
        msg.JOB_CHOICE_SAVE_COVER,
        msg.JOB_CHOICE_PRUNE,
        msg.JOB_CHOICE_DB_SIZE,
        msg.JOB_CHOICE_RECOVERY,
        msg.JOB_CHOICE_END_AUTO,
        msg.JOB_CHOICE_UNDO_AUTO,
        msg.JOB_CHOICE_SQLITE,
        msg.JOB_CHOICE_MAIN_COVER,
        msg.JOB_CHOICE_MOVE,
        msg.JOB_CHOICE_PLAYLISTS,
        msg.JOB_CHOICE_REPAIR,
        msg.JOB_CHOICE_COVERAGE,
        msg.JOB_CHOICE_SERVER,
        msg.TOOLS_CATALOG_PLEX_ARTISTS_NAME,
        msg.ACTIVITY_JOB_LIBRARY_PROCESSING,
        msg.ACTIVITY_JOB_EXACT_DUPLICATE,
        msg.ACTIVITY_JOB_DUPLICATE_RECYCLE,
        msg.ACTIVITY_JOB_LIBRARY_DELETE,
        msg.ACTIVITY_JOB_AUTO_DEDUPLICATE,
        msg.ACTIVITY_JOB_COVER_ART,
        msg.COVERS_FACTS_JOB,
        msg.ACTIVITY_JOB_ARTWORK_PREFLIGHT,
        msg.ACTIVITY_JOB_ARTWORK_MUTATION,
        msg.ACTIVITY_JOB_REVIEW_APPROVAL,
        msg.ACTIVITY_JOB_FILE_PREFLIGHT,
        msg.ACTIVITY_JOB_FILE_MUTATION,
        msg.ACTIVITY_JOB_FILENAME_PREFLIGHT,
        msg.ACTIVITY_JOB_FILENAME_MUTATION,
        msg.ACTIVITY_JOB_MAINTENANCE,
        msg.ACTIVITY_JOB_PLEX_SYNC,
        msg.ACTIVITY_JOB_PLEX_REMOVAL_RESCAN,
        msg.ACTIVITY_JOB_ALBUMS,
        msg.ACTIVITY_JOB_CHANGES,
        msg.ACTIVITY_JOB_UNDO,
        msg.ACTIVITY_JOB_UNDO_PICTURES,
        msg.ACTIVITY_JOB_UNDO_REVIEW,
        msg.ACTIVITY_JOB_PLEX_FOLLOWUP_WAITING,
        msg.ACTIVITY_JOB_REVIEW_APPLY_WAITING,
    )
} | {
    # 0.9.10: the journal's words for a run of this tool.
    PLEX_ARTIST_RUN: msg.TOOLS_CATALOG_PLEX_ARTISTS_NAME,
}


_CLOSING_NOTICES = {
    message.text: message
    for message in (
        msg.ACTIVITY_CLOSING_ART_CHECK,
        msg.ACTIVITY_CLOSING_ART_WRITE,
        msg.ACTIVITY_CLOSING_NAME_CHECK,
        msg.ACTIVITY_CLOSING_NAME_WRITE,
        msg.ACTIVITY_CLOSING_BIN,
        msg.ACTIVITY_CLOSING_DEDUP,
        msg.ACTIVITY_CLOSING_MAINTENANCE,
        msg.ACTIVITY_CLOSING_MOVING,
        msg.ACTIVITY_CLOSING_PLEX,
        msg.ACTIVITY_CLOSING_FILE_CHECK,
        msg.ACTIVITY_CLOSING_TAGS,
        msg.ACTIVITY_CLOSING_ARTWORK,
        msg.ACTIVITY_CLOSING_INTEGRITY,
        msg.ACTIVITY_CLOSING_FINGERPRINT,
        msg.ACTIVITY_CLOSING_FULL_AUTO,
        msg.ACTIVITY_CLOSING_IDENTIFICATION,
        msg.ACTIVITY_CLOSING_PROCESSING,
        msg.ACTIVITY_CLOSING_BYTES,
        msg.ACTIVITY_CLOSING_PAUSE_BACKUPS,
        msg.ACTIVITY_CLOSING_PAUSE_REVIEW,
        msg.ACTIVITY_CLOSING_PAUSE_FULL_AUTO,
        msg.ACTIVITY_CLOSING_REMOVAL,
        msg.ACTIVITY_CLOSING_PLAYLISTS,
        msg.ACTIVITY_CLOSING_RESCAN,
        msg.ACTIVITY_CLOSING_APPROVAL,
        msg.ACTIVITY_CLOSING_CANCEL,
    )
}


def blocked_words(reason: str, *, covers: bool = False) -> str:
    """Translate known reasons only after the existing Undo or write checks refused."""

    known = {
        msg.ACTIVITY_BLOCK_UNDO_SAFE.text: msg.ACTIVITY_BLOCK_COVERS_SAFE
        if covers
        else msg.ACTIVITY_BLOCK_UNDO_SAFE,
        msg.ACTIVITY_BLOCK_UNDO_JOB.text: msg.ACTIVITY_BLOCK_COVERS_JOB
        if covers
        else msg.ACTIVITY_BLOCK_UNDO_JOB,
        msg.ACTIVITY_BLOCK_UNDO_TOOL.text: msg.ACTIVITY_BLOCK_COVERS_TOOL
        if covers
        else msg.ACTIVITY_BLOCK_UNDO_TOOL,
        msg.ACTIVITY_BLOCK_UNDO_UNDO.text: msg.ACTIVITY_BLOCK_UNDO_UNDO,
    }
    label = known.get(reason)
    return label() if label else reason


def closing_notice(text: str) -> str:
    """Display each controller's fixed shutdown message, passing newer notices through."""
    message = _CLOSING_NOTICES.get(text)
    return message() if message is not None else text


def job_name(name: str) -> str:
    caption = _JOB_NAMES.get(name)
    return caption() if caption is not None else name


def job_state(state: str) -> str:
    caption = {
        "paused": msg.HOME_PAUSED,
        "stopped": msg.HOME_PAUSED,
        "stopping": msg.ACTIVITY_JOB_PAUSING,
        "pausing": msg.ACTIVITY_JOB_PAUSING,
        "cancelling": msg.ACTIVITY_JOB_CANCELLING,
    }.get(state)
    return caption() if caption else ""


def live_detail(live: ProgressSnapshot) -> str:
    """The page, Activity and Home use the same reason and duration."""
    if live.waiting:
        reasons = (msg.WORK_DRIVE, msg.WORK_LIMIT, msg.WORK_MUSICBRAINZ, msg.WORK_PLEX)
        reason = next((word() for word in reasons if word.text == live.waiting), live.waiting)
        detail = msg.WORK_WAIT(reason=reason, n=live.waited)
        if live.retry_in is not None:
            detail += " · " + msg.WORK_RETRY(n=live.retry_in)
        return detail
    return msg.WORK_QUIET(n=live.quiet) if live.silent else msg.WORK_ELAPSED(n=live.elapsed)


def job_progress(progress: ScopeProgress, unit: str, state: str, now: datetime | None) -> str:
    """Use the Home card's localized counts and estimates for the desktop job line."""

    from beatneat.ui.home_running import ACTIVE_STATES, _progress, _unit, eta_words

    if not progress.started:
        return ""
    if unit == "pictures":
        unit = msg.ACTIVITY_JOB_PICTURES()
    live = progress.snapshot()
    parts = [
        job_state(state),
        _progress(
            progress.done,
            progress.total,
            unit,
            live=state in ACTIVE_STATES,
            waiting=bool(live.waiting),
        ),
    ]
    if not live.waiting and progress.total is not None and progress.done < progress.total:
        if state in {"paused", "stopped"}:
            parts.append(
                msg.ACTIVITY_JOB_LEFT(left=progress.total - progress.done, unit=_unit(unit))
            )
        elif state in ACTIVE_STATES:
            eta = eta_words(progress.eta_seconds(), now)
            if eta or live.estimating:
                parts.append(eta or msg.HOME_ESTIMATING())
    if state in ACTIVE_STATES:
        parts.append(live.current)
        parts.append(live_detail(live))
    return " · ".join(part for part in parts if part)
