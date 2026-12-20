"""Translate known journal IDs at display time. Keep the recorded data and sort keys intact."""

from __future__ import annotations

from beatneat.messages import Message, viewing_draft
from beatneat.ui import review_messages as msg

_EVENTS: dict[str, Message] = {
    "INTENT_RECORDED": msg.ACTIVITY_EVENT_INTENT_RECORDED,
    "PREPARED": msg.ACTIVITY_EVENT_PREPARED,
    "PROMOTION_INTENT": msg.ACTIVITY_EVENT_PROMOTION_INTENT,
    "TARGET_PROMOTED": msg.ACTIVITY_EVENT_TARGET_PROMOTED,
    "SOURCE_REMOVAL_INTENT": msg.ACTIVITY_EVENT_SOURCE_REMOVAL_INTENT,
    "FILESYSTEM_COMMITTED": msg.ACTIVITY_EVENT_FILESYSTEM_COMMITTED,
    "PROJECTION_INTENT": msg.ACTIVITY_EVENT_PROJECTION_INTENT,
    "PROJECTION_UPDATED": msg.ACTIVITY_EVENT_PROJECTION_UPDATED,
    "ROLLBACK_INTENT": msg.ACTIVITY_EVENT_ROLLBACK_INTENT,
    "CLEANUP_INTENT": msg.ACTIVITY_EVENT_CLEANUP_INTENT,
    "RECOVERY_CLEANUP_INTENT": msg.ACTIVITY_EVENT_RECOVERY_CLEANUP_INTENT,
    "RECOVERY_INTENT": msg.ACTIVITY_EVENT_RECOVERY_INTENT,
    "COMMITTED": msg.ACTIVITY_EVENT_COMMITTED,
    "ABORTED": msg.ACTIVITY_EVENT_ABORTED,
    "ROLLED_BACK": msg.ACTIVITY_EVENT_ROLLED_BACK,
    "RECOVERED_COMMITTED": msg.ACTIVITY_EVENT_RECOVERED_COMMITTED,
    "RECOVERED_NOT_PROMOTED": msg.ACTIVITY_EVENT_RECOVERED_NOT_PROMOTED,
    "RECOVERY_REQUIRED": msg.ACTIVITY_EVENT_RECOVERY_REQUIRED,
    "MEMBER_COMMITTED": msg.ACTIVITY_EVENT_MEMBER_COMMITTED,
    "COMPENSATION_INTENT": msg.ACTIVITY_EVENT_COMPENSATION_INTENT,
    "MEMBER_ROLLED_BACK": msg.ACTIVITY_EVENT_MEMBER_ROLLED_BACK,
    "MEMBER_UNDONE": msg.ACTIVITY_EVENT_MEMBER_UNDONE,
    "RECOVERED_ROLLED_BACK": msg.ACTIVITY_EVENT_RECOVERED_ROLLED_BACK,
    "MEMBER_RESTORED": msg.ACTIVITY_EVENT_MEMBER_RESTORED,
    "STARTED": msg.ACTIVITY_STEP_STARTED,
    "COMPLETED": msg.ACTIVITY_STEP_COMPLETED,
    "QUEUED": msg.ACTIVITY_JOBS_QUEUED,
    "RUNNING": msg.ACTIVITY_JOBS_RUNNING,
    "INTERRUPTED": msg.ACTIVITY_JOBS_INTERRUPTED,
    "FAILED": msg.ACTIVITY_JOBS_FAILED,
    "CANCELLED": msg.ACTIVITY_JOBS_CANCELLED,
    "BLOCKED": msg.ACTIVITY_JOBS_BLOCKED,
}

_KINDS: dict[str, Message] = {
    "file_apply": msg.ACTIVITY_KIND_FILE_APPLY,
    "file_undo": msg.ACTIVITY_KIND_FILE_UNDO,
    "artwork_apply": msg.ACTIVITY_KIND_ARTWORK_APPLY,
    "artwork_undo": msg.ACTIVITY_KIND_ARTWORK_UNDO,
    "bulk_file_apply": msg.ACTIVITY_KIND_BULK_FILE_APPLY,
    "bulk_file_undo": msg.ACTIVITY_KIND_BULK_FILE_UNDO,
    "filename_apply": msg.ACTIVITY_KIND_FILENAME_APPLY,
    "filename_undo": msg.ACTIVITY_KIND_FILENAME_UNDO,
    "duplicate_remove": msg.ACTIVITY_KIND_DUPLICATE_REMOVE,
    "duplicate_restore": msg.ACTIVITY_KIND_DUPLICATE_RESTORE,
    "library_delete": msg.ACTIVITY_KIND_LIBRARY_DELETE,
    "folder_artwork_restore": msg.ACTIVITY_KIND_FOLDER_ARTWORK_RESTORE,
    "folder_artwork_quarantine": msg.ACTIVITY_KIND_FOLDER_ARTWORK_QUARANTINE,
    "metadata_apply": msg.ACTIVITY_KIND_METADATA_APPLY,
    "bulk_apply": msg.ACTIVITY_KIND_BULK_APPLY,
    "artwork_embed": msg.ACTIVITY_KIND_ARTWORK_EMBED,
    "plex_sync": msg.ACTIVITY_KIND_PLEX_SYNC,
    "tool_run": msg.ACTIVITY_KIND_TOOL_RUN,
    "research": msg.ACTIVITY_JOBS_RESEARCH,
    "full_auto": msg.ACTIVITY_WORKFLOW_RUN,
    "backup_clear": msg.ACTIVITY_WORKFLOW_CLEAN,
}

_STAGES = {
    label.text: label
    for label in (
        msg.ACTIVITY_STAGE_RECOVERY,
        msg.ACTIVITY_STAGE_PENDING,
        msg.ACTIVITY_STAGE_BLOCKED,
        msg.ACTIVITY_STAGE_INTERRUPTED,
        msg.ACTIVITY_STAGE_COMMITTED,
        msg.ACTIVITY_STAGE_BEFORE,
        msg.ACTIVITY_STAGE_STOPPED,
        msg.ACTIVITY_STAGE_SUPERSEDED,
        msg.ACTIVITY_STAGE_RESOLVED,
        msg.ACTIVITY_STAGE_RESTORED,
        msg.ACTIVITY_STAGE_WAITING,
    )
}


def event_label(code: str, *, title: bool = False) -> str:
    """Journal event codes and scan states. Older tables title-case some English columns."""

    message = _EVENTS.get(code.upper())
    if viewing_draft() and message:
        return message()
    raw = code.replace("_", " ")
    return raw.title() if title else raw


def kind_label(code: str, *, title: bool = False) -> str:
    """Transaction kind or workflow operation, never a path, outcome or recorded reason."""

    message = _KINDS.get(code)
    if viewing_draft() and message:
        return message()
    raw = "identification / research" if code == "research" else code.replace("_", " ")
    return raw.title() if title else raw


def stage_label(stage: str) -> str:
    """The recovery service supplies its controlled stage names alongside the raw details."""

    message = _STAGES.get(stage)
    return message() if message else stage
