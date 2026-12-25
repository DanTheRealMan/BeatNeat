"""Display Activity facts while retaining the original search and journal documents."""

from __future__ import annotations

from beatneat.application.activity_feed import (
    CHANGES_IN_DETAIL,
    ActivityEntry,
    ActivityTrack,
    DecisionDescription,
    FieldChange,
    InterruptedReviewDescription,
    PictureSelectionDescription,
    RepairCleanupDescription,
    ScanDescription,
    TrimDescription,
    WorkflowDescription,
    WriteDescription,
)
from beatneat.application.program_activity import ProgramChange
from beatneat.domain.identification import (
    ARTIST_NAMES_PROVIDER,
    COMMENT_FRAMES_PROVIDER,
    CREDITS_PROVIDER,
    DUPLICATE_COPIES_PROVIDER,
    GENRE_REPAIR_PROVIDER,
    RELEASE_IDS_PROVIDER,
    TAG_EDITOR_WRITE_PROVIDER,
)
from beatneat.messages import viewing_draft
from beatneat.ui import review_messages as msg
from beatneat.ui.activity_jobs import job_name
from beatneat.ui.home_activity import _change_title
from beatneat.ui.program_words import program_words
from beatneat.ui.tool_texts import tool_text

_REVIEW_ACTIONS = {
    "review.apply.execute": msg.ACTIVITY_WORKFLOW_APPLY,
    "review.apply.bulk_execute": msg.RECOVERY_ROW_BULK,
    "review.approve_all.confirmed": msg.RECOVERY_ROW_APPROVE,
    "review.undo": msg.RECOVERY_ROW_UNDO_APPLY,
    "review.bulk_undo": msg.RECOVERY_ROW_UNDO_BULK,
    "review.stopped_batch_undo.execute": msg.RECOVERY_ROW_UNDO_STOPPED,
    "artwork.undo": msg.RECOVERY_ROW_UNDO_COVER,
}
_SCANS = {
    "completed": msg.ACTIVITY_SCAN_COMPLETED,
    "running": msg.ACTIVITY_SCAN_RUNNING,
    "queued": msg.ACTIVITY_SCAN_QUEUED,
    "interrupted": msg.ACTIVITY_SCAN_INTERRUPTED,
    "cancelled": msg.ACTIVITY_SCAN_CANCELLED,
    "failed": msg.ACTIVITY_SCAN_FAILED,
}
_WORKFLOWS = {
    "full_auto": msg.ACTIVITY_WORKFLOW_RUN,
    "backup_clear": msg.ACTIVITY_WORKFLOW_CLEAN,
    "metadata_apply": msg.ACTIVITY_WORKFLOW_APPLY,
    "bulk_apply": msg.ACTIVITY_WORKFLOW_BATCH,
    "artwork_embed": msg.ACTIVITY_WORKFLOW_COVER,
}
_RESULTS = {
    "COMPLETED": msg.ACTIVITY_WORKFLOW_COMPLETED,
    "FAILED": msg.ACTIVITY_WORKFLOW_FAILED,
    "CANCELLED": msg.ACTIVITY_WORKFLOW_CANCELLED,
    "BLOCKED": msg.ACTIVITY_WORKFLOW_BLOCKED,
    "STARTED": msg.ACTIVITY_WORKFLOW_STARTED,
}
_TOOLS = {
    ARTIST_NAMES_PROVIDER: (
        msg.ACTIVITY_TOOL_ARTIST_NAMES,
        msg.ACTIVITY_TOOL_NAMES_APPLIED,
        msg.ACTIVITY_TOOL_NAMES_UNDONE,
    ),
    CREDITS_PROVIDER: (
        msg.ACTIVITY_TOOL_CREDITS,
        msg.ACTIVITY_TOOL_CREDITS_APPLIED,
        msg.ACTIVITY_TOOL_CREDITS_UNDONE,
    ),
    RELEASE_IDS_PROVIDER: (
        msg.ACTIVITY_TOOL_RELEASE_IDS,
        msg.ACTIVITY_TOOL_IDS_APPLIED,
        msg.ACTIVITY_TOOL_IDS_UNDONE,
    ),
    COMMENT_FRAMES_PROVIDER: (
        msg.ACTIVITY_TOOL_COMMENT_FRAMES,
        msg.ACTIVITY_TOOL_COMMENTS_APPLIED,
        msg.ACTIVITY_TOOL_COMMENTS_UNDONE,
    ),
    GENRE_REPAIR_PROVIDER: (
        msg.ACTIVITY_TOOL_GENRES,
        msg.ACTIVITY_TOOL_GENRES_APPLIED,
        msg.ACTIVITY_TOOL_GENRES_UNDONE,
    ),
    TAG_EDITOR_WRITE_PROVIDER: (
        msg.ACTIVITY_TOOL_TAG_EDITOR,
        msg.ACTIVITY_TOOL_TAGS_APPLIED,
        msg.ACTIVITY_TOOL_TAGS_UNDONE,
    ),
}
_FIELDS = {
    "title": msg.FIELD_TITLE,
    "artist": msg.FIELD_ARTIST,
    "album": msg.FIELD_ALBUM,
    "album_artist": msg.FIELD_ALBUM_ARTIST,
    "date": msg.ACTIVITY_TRACK_DATE,
    "genre": msg.FIELD_GENRE,
    "composer": msg.FIELD_COMPOSER,
    "disc_title": msg.FIELD_WRITTEN_DISC_TITLE,
    "song_artists": msg.FIELD_SONG_ARTISTS,
    "tag_version": msg.FIELD_TAG_VERSION,
    "conductor": msg.FIELD_CONDUCTOR,
    "orchestra": msg.FIELD_ORCHESTRA,
    "soloists": msg.FIELD_SOLOISTS,
}


def entry_words(entry: ActivityEntry) -> tuple[str, str]:
    """Only replace captions assembled from structured facts. Preserve recorded reasons."""
    facts = entry.description
    if isinstance(facts, ProgramChange):
        return program_words(facts)
    if viewing_draft():
        if isinstance(facts, ScanDescription):
            return _scan(entry, facts)
        if isinstance(facts, DecisionDescription):
            return _decision(entry, facts)
        if isinstance(facts, WriteDescription) and entry.change:
            return _write(entry, facts)
        if isinstance(facts, WorkflowDescription):
            return _workflow(entry, facts)
        if isinstance(facts, InterruptedReviewDescription):
            action = _REVIEW_ACTIONS.get(facts.operation)
            if action is not None:
                status = (
                    msg.RECOVERY_ROW_NOT_RUN if facts.before_write else msg.RECOVERY_ROW_INTERRUPTED
                )
                return status(operation=action()), entry.detail
        if isinstance(facts, RepairCleanupDescription):
            caption = msg.RECOVERY_ROW_RESTORED if facts.restored else msg.RECOVERY_ROW_REPAIRED
            return caption(), entry.detail
        if isinstance(facts, PictureSelectionDescription):
            title = msg.RECOVERY_ROW_PICTURES(
                saved=entry.count + facts.undone, n=len(entry.operation_ids)
            )
            if facts.undone:
                title += " · " + msg.RECOVERY_ROW_UNDONE(n=facts.undone)
            return title, entry.detail
        if isinstance(facts, TrimDescription):
            return _trim_title(len(entry.operation_ids), facts), entry.detail
    return entry.title, entry.detail


def _trim_title(total: int, trim: TrimDescription) -> str:
    # The row's track list can be truncated and its count is the number still undoable.
    if trim.trimmed:
        title = (
            msg.RECOVERY_ROW_SOME(done=trim.trimmed, n=total)
            if trim.trimmed < total
            else msg.RECOVERY_ROW_TRIM(n=total)
        )
    elif trim.still_open:
        title = msg.RECOVERY_ROW_PENDING(n=total)
    elif trim.undone:
        return msg.RECOVERY_ROW_UNDO_TRIM(n=trim.undone)
    else:
        return msg.RECOVERY_ROW_STOPPED(n=total)
    if trim.undone:
        title += " · " + msg.RECOVERY_ROW_UNDONE(n=trim.undone)
    if trim.still_open and trim.trimmed:
        title += " · " + msg.RECOVERY_ROW_OPEN(n=trim.still_open)
    return title


def _scan(entry: ActivityEntry, scan: ScanDescription) -> tuple[str, str]:
    title = _SCANS.get(scan.status, msg.ACTIVITY_SCAN_NAME)()
    parts = [
        msg.ACTIVITY_SCAN_DONE(n=entry.count)
        if scan.status == "completed"
        else msg.ACTIVITY_SCAN_PROGRESS(done=scan.completed, n=entry.count)
    ]
    if scan.errors:
        parts.append(msg.ACTIVITY_SCAN_ERROR(n=scan.errors))
    parts.append(msg.ACTIVITY_SCAN_NO_WRITE())
    return title, " · ".join(parts)


def _decision(entry: ActivityEntry, decision: DecisionDescription) -> tuple[str, str]:
    title = {
        "approved": msg.ACTIVITY_DECISION_APPROVED,
        "kept_unresolved": msg.ACTIVITY_DECISION_KEPT,
    }.get(decision.decision, msg.ACTIVITY_DECISION_OTHER)
    detail = msg.ACTIVITY_DECISION_NONE()
    if decision.decision == "approved":
        waiting = len(entry.revoke_paths)
        if 0 < waiting < entry.count:
            detail += " · " + msg.ACTIVITY_DECISION_WAITING(n=waiting)
        elif not waiting and decision.applied:
            detail = (
                msg.ACTIVITY_DECISION_APPLIED()
                if decision.applied == entry.count
                else msg.ACTIVITY_DECISION_SOME()
            )
    return title(n=entry.count), detail


def _write(entry: ActivityEntry, write: WriteDescription) -> tuple[str, str]:
    if write.release_fill:
        detail = msg.FILL_TITLE()
        if write.already_back:
            detail += " · " + msg.ACTIVITY_GROUP_BACK(n=write.already_back)
        return msg.FILL_HISTORY(n=entry.count), detail
    change = entry.change
    if change is None:
        return entry.title, entry.detail
    category = change.category
    undo = change.is_undo
    title = _change_title(entry)
    parts: list[str] = []
    if category in {"tags", "batch"}:
        tool = _TOOLS.get(entry.source)
        if tool:
            name, applied, restored = tool
            title = (
                msg.ACTIVITY_TOOL_UNIFIED(artist=write.unified_artist)
                if write.unified_artist is not None
                else (restored if undo else applied)(n=entry.count)
            )
            parts.append(name())
        elif entry.source == DUPLICATE_COPIES_PROVIDER:
            title = (msg.HOME_RESTORED if undo else msg.HOME_WROTE)(n=change.count)
            parts.append(msg.ACTIVITY_FILTER_DUPLICATES())
        elif entry.source == "full_auto":
            parts.append(msg.ACTIVITY_WRITE_AUTO())
        else:
            parts.append(msg.ACTIVITY_WRITE_REVIEW())
        if undo:
            parts.append(msg.ACTIVITY_WRITE_RESTORED())
        else:
            tagged = msg.ACTIVITY_WRITE_TAGGED(n=entry.count)
            if write.moved:
                tagged += ", " + msg.ACTIVITY_WRITE_MOVED(n=write.moved)
            parts.extend([tagged, msg.ACTIVITY_WRITE_VERIFIED()])
    else:
        if change.name:
            parts.append(change.name)
        action = {
            "artwork": msg.ACTIVITY_WRITE_COVERS if undo else msg.ACTIVITY_WRITE_EMBEDDED,
            "filename": msg.ACTIVITY_WRITE_NAMES if undo else msg.HOME_NAMES_ONLY,
            "duplicate_removal": (
                msg.ACTIVITY_WRITE_RECOVERED if undo else msg.ACTIVITY_WRITE_RECOVERABLE
            ),
            "folder_art": (msg.ACTIVITY_WRITE_RECOVERED if undo else msg.ACTIVITY_WRITE_FOLDER_ART),
            "library_removal": msg.ACTIVITY_WRITE_REMOVAL,
        }
        parts.append(action[category]())
    if change.undone and not (entry.chunks and write.already_back):
        parts.append(msg.HOME_LATER_UNDONE())
    if entry.chunks:
        parts.append(msg.ACTIVITY_WRITE_CHUNKS(n=len(entry.chunks)))
    if write.already_back:
        title += " · " + msg.ACTIVITY_GROUP_BACK(n=write.already_back)
    if write.group_unavailable:
        parts.append(
            msg.ACTIVITY_GROUP_COMPLETE()
            if write.already_back == len(entry.operation_ids)
            else msg.ACTIVITY_GROUP_NO_BACKUP()
        )
    return title, " · ".join(parts)


def _workflow(entry: ActivityEntry, workflow: WorkflowDescription) -> tuple[str, str]:
    # A fixed sentence of ours; a reason stays as recorded.
    undone = entry.outcome == "undone"
    detail = tool_text(entry.detail.removesuffix(" · undone later") if undone else entry.detail)
    if undone:
        detail += " · " + msg.HOME_LATER_UNDONE()
    if workflow.synced:
        return msg.ACTIVITY_WORKFLOW_SYNCED(), detail
    if entry.source in _WORKFLOWS:
        operation = _WORKFLOWS[entry.source]()
    elif entry.source in {"research", "plex_sync"}:
        names = {
            "Identification": msg.ACTIVITY_WORKFLOW_IDENTIFY,
            "Plex change": msg.ACTIVITY_WORKFLOW_PLEX,
        }
        operation = names[workflow.name]() if workflow.name in names else job_name(workflow.name)
    else:
        return entry.title, detail
    title = _RESULTS.get(workflow.state, msg.ACTIVITY_WORKFLOW_COMPLETED)(operation=operation)
    if workflow.already_back:
        title += " · " + msg.ACTIVITY_GROUP_BACK(n=workflow.already_back)
    if workflow.written is None:
        return title, detail
    title += " · " + msg.ACTIVITY_WORKFLOW_WROTE(n=workflow.written)
    return title, " · ".join(
        (
            msg.ACTIVITY_WRITE_AUTO(),
            msg.ACTIVITY_WRITE_TAGGED(n=workflow.written),
            msg.ACTIVITY_WRITE_VERIFIED(),
        )
    )


def field_words(change: FieldChange) -> str:
    if not viewing_draft() and change.field != "song_artists":
        return change.text()

    def value(text: str | None) -> str:
        if text is None:
            return msg.ACTIVITY_TRACK_NONE()
        return msg.ACTIVITY_TRACK_VALUE(
            value=text if change.field == "song_artists" or len(text) <= 60 else text[:59] + "…"
        )

    field = _FIELDS.get(change.field)
    return msg.ACTIVITY_TRACK_CHANGE(
        field=field() if field else change.label,
        before=value(change.before),
        after=value(change.after),
    )


def track_words(entry: ActivityEntry, index: int, track: ActivityTrack) -> tuple[str, str]:
    if not viewing_draft():
        return track.title, track.detail
    facts = entry.description
    if isinstance(facts, ScanDescription):
        return (
            msg.ACTIVITY_SCAN_FOLDERS(),
            msg.ACTIVITY_SCAN_SELECTED() if facts.selected_files else track.detail,
        )
    if isinstance(facts, ProgramChange) and facts.source in {
        "jriver_playlists",
        "plex_removed_copies",
    }:
        places = facts.items[index][1]
        return track.title, (msg.JRIVER_UNDO_NOW(n=places) if places else msg.JRIVER_UNDO_SHORT())
    if isinstance(facts, DecisionDescription) and index < len(facts.albums):
        if facts.decision != "approved":
            return track.title, msg.ACTIVITY_DECISION_UNCHANGED()
        album = facts.albums[index]
        return track.title, (
            msg.ACTIVITY_DECISION_ALBUM(album=album) if album else msg.ACTIVITY_DECISION_TRACK()
        )
    write = track.tag_write
    if write is None:
        return track.title, track.detail
    if write.undo:
        detail = msg.ACTIVITY_TRACK_RESTORED()
    elif track.changes:
        detail = "; ".join(field_words(change) for change in track.changes[:CHANGES_IN_DETAIL])
        if len(track.changes) > CHANGES_IN_DETAIL:
            detail += "; " + msg.ACTIVITY_RECOVERY_MORE(n=len(track.changes) - CHANGES_IN_DETAIL)
    elif write.album:
        detail = msg.ACTIVITY_TRACK_TAGS_ALBUM(album=write.album)
    else:
        detail = msg.ACTIVITY_TRACK_TAGS()
    if write.moved_to:
        detail += "; " + msg.ACTIVITY_TRACK_MOVED(folder=write.moved_to)
    elif write.renamed_to:
        detail += "; " + msg.ACTIVITY_TRACK_RENAMED(file=write.renamed_to)
    return track.title, detail
