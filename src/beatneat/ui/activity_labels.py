"""Display Activity facts while retaining the original search and journal documents."""

from __future__ import annotations

from pathlib import PureWindowsPath

from beatneat.application.activity_feed import (
    CHANGES_IN_DETAIL,
    CHUNK_RUN_PREFIX,
    ActivityChunk,
    ActivityEntry,
    ActivityLink,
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
from beatneat.application.playlist_addition_words import place_name
from beatneat.application.plex_activity import NO_UNDO
from beatneat.application.program_activity import ProgramChange
from beatneat.db.bulk_write_runs import MOOD_FILL, TEMPO_KEY_FILL
from beatneat.domain.identification import (
    ARTIST_NAMES_PROVIDER,
    COMMENT_FRAMES_PROVIDER,
    CREDITS_PROVIDER,
    DUPLICATE_COPIES_PROVIDER,
    GENRE_REPAIR_PROVIDER,
    INBOX_WRITE_PROVIDER,
    RELEASE_IDS_PROVIDER,
    TAG_EDITOR_WRITE_PROVIDER,
)
from beatneat.messages import display_time, viewing_draft
from beatneat.ui import messages_activity as activity
from beatneat.ui import messages_pages as pages
from beatneat.ui import review_messages as msg
from beatneat.ui.activity_jobs import job_name
from beatneat.ui.home_activity import _change_title, day_label, series_words, undo_lost, with_older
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
    MOOD_FILL: (
        msg.TOOLS_CATALOG_MOOD_NAME,
        msg.ACTIVITY_MOOD_APPLIED,
        msg.ACTIVITY_MOOD_UNDONE,
    ),
    TEMPO_KEY_FILL: (
        msg.AUDIO_TEMPO_TITLE,
        msg.ACTIVITY_TEMPO_APPLIED,
        msg.ACTIVITY_TEMPO_UNDONE,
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


def said_undone(detail: str) -> str:
    """The line with "undone later" at its end, once."""
    later = " · " + msg.HOME_LATER_UNDONE()
    return detail.replace(later, "") + later


def match_name(hit: ActivityTrack) -> str:
    """A file name can itself contain the separator used for artist and album."""
    if hit.path and hit.title == PureWindowsPath(hit.path).name:
        return hit.title
    return hit.title.partition(" · ")[0]


def _matching_words(entry: ActivityEntry) -> tuple[str, str] | None:
    """Only a single matching receipt can supply the highlighted name."""
    hit = entry.match
    write = entry.description
    change = entry.change
    if not hit or entry.at_least or entry.outcome in {"failed", "stopped"}:
        return None
    name = match_name(hit)
    if isinstance(write, WorkflowDescription) and entry.source == "full_auto":
        if write.state != "COMPLETED" or write.fields_unverified or not write.written:
            return None
        title = activity.FOUND_CHANGE(name=name)
        details = [PureWindowsPath(hit.path).name] if hit.path else []
        if write.written > 1:
            title += " " + activity.FOUND_MORE(n=write.written - 1)
            details.append(activity.FOUND_PART(n=write.written))
        details.append(msg.ACTIVITY_WRITE_AUTO())
        return title, " · ".join(details)
    if not isinstance(write, WriteDescription):
        return None
    category = change.category if change else entry.journal
    parts = [PureWindowsPath(hit.path).name] if hit.path else []
    if entry.count > 1:
        parts.append(activity.FOUND_PART(n=entry.count))
    if hit.kept_path and hit.path == hit.kept_path:
        title = pages.ACTIVITY_KEPT_PATH(path=name)
        parts.insert(0, entry.title)
    elif change and change.is_undo:
        title = activity.FOUND_RESTORE(name=name)
    elif category in {"duplicate_removal", "recovery"}:
        # The other removals may have been different songs.
        title = activity.FOUND_REMOVE(name=name, n=1)
        if hit.destination:
            parts.append(
                pages.ACTIVITY_BIN()
                if hit.destination == "windows_recycle_bin"
                else pages.ACTIVITY_RECOVERY()
            )
    elif category == "artwork":
        title = activity.FOUND_COVER(name=name)
    elif category in {"tags", "batch", "file", "bulk"}:
        title = (
            activity.FOUND_GENRE if entry.source == GENRE_REPAIR_PROVIDER else activity.FOUND_CHANGE
        )(name=name)
        if entry.source in _TOOLS:
            parts.append(_TOOLS[entry.source][0]())
        elif entry.source == "full_auto":
            parts.append(msg.ACTIVITY_WRITE_AUTO())
        elif entry.source == "review":
            parts.append(msg.ACTIVITY_WRITE_REVIEW())
        if write.moved:
            parts.append(msg.ACTIVITY_WRITE_MOVED(n=write.moved))
    else:
        return None
    if entry.count > 1 and category not in {"duplicate_removal", "recovery"}:
        title += " " + activity.FOUND_MORE(n=entry.count - 1)
    if write.already_back and not entry.links:
        parts.append(msg.ACTIVITY_GROUP_BACK(n=write.already_back))
    if write.group_unavailable:
        parts.append(msg.ACTIVITY_GROUP_NO_BACKUP())
    if write.carry_unfinished:
        parts.append(msg.LOOK_ALIKES_CARRY_UNFINISHED())
    return title, " · ".join(parts)


def related_receipt(entry: ActivityEntry) -> ActivityLink | None:
    if not entry.links:
        return None
    if entry.matched_query and not entry.match:
        return None
    if not entry.match or (entry.change and entry.change.is_undo):
        return entry.links[0] if len(entry.links) == 1 else None
    return next((link for link in entry.links if entry.match.operation in link.copies), None)


def _linked_words(entry: ActivityEntry, detail: str) -> str:
    link = related_receipt(entry)
    if not entry.change:
        return detail
    if not link:
        write = entry.description
        if isinstance(write, WriteDescription) and write.already_back:
            return detail + " · " + msg.ACTIVITY_GROUP_BACK(n=write.already_back)
        return detail
    when = f"{day_label(link.at).lower()}, {display_time(link.at)}"
    if entry.change.is_undo:
        if entry.count == 1 and len(link.copies) > 1:
            note = activity.LINK_ORIGIN(n=len(link.copies), when=when)
        else:
            note = activity.LINK_GROUP(when=when)
        if not entry.match:
            detail = ", ".join(track.title.partition(" · ")[0] for track in entry.tracks[:3])
            if (
                isinstance(entry.description, WriteDescription)
                and entry.description.carry_unfinished
            ):
                note += " · " + msg.LOOK_ALIKES_CARRY_UNFINISHED()
    else:
        note = activity.LINK_BACK(n=len(link.copies), when=when)
    return " · ".join(filter(None, (detail, note)))


def entry_words(entry: ActivityEntry) -> tuple[str, str]:
    matched = _matching_words(entry)
    title, detail = matched or _entry_words(entry)
    if entry.links:
        detail = _linked_words(entry, detail)
    detail = " · ".join([detail, *undo_lost(entry)])
    if entry.related_steps:
        covers = sum(journal == "artwork" for journal, _ in entry.related_steps)
        if covers and entry.journal in {"file", "bulk"} and entry.outcome != "undone":
            detail += " · " + pages.ACTIVITY_COVERS_TOGETHER(n=covers)
        if entry.outcome == "undone":
            detail = said_undone(detail)
    if entry.refreshes and not matched:
        detail += " · " + " · ".join(track.title for track in entry.refreshes)
    return title, detail


def _entry_words(entry: ActivityEntry) -> tuple[str, str]:
    """Only replace captions assembled from structured facts. Preserve recorded reasons."""
    if (
        entry.source == "lossless_audio_repair"
        and entry.tracks
        and entry.tracks[0].operation == "hidden_songs"
    ):
        caption = {"done": activity.HIDDEN_DONE, "undone": activity.HIDDEN_UNDONE}.get(
            entry.outcome, activity.HIDDEN_STOPPED
        )
        songs = entry.tracks[0].title
        if entry.count > 1:
            songs += " " + msg.ACTIVITY_ROW_MORE(n=entry.count - 1)
        return caption(), entry.detail if entry.outcome == "failed" else songs
    if entry.source == "unreadable_entry":
        return msg.ACTIVITY_ENTRY_UNREADABLE(), ""
    facts = entry.description
    change = entry.change
    # An Undo of a part of the row has no facts: its title and detail name that part.
    if (
        change
        and isinstance(facts, WriteDescription)
        and entry.song_names
        and not entry.matched_query
        and not change.is_undo
        and not entry.at_least
    ):
        title, detail = _write(entry, facts) if viewing_draft() else (entry.title, entry.detail)
        names = ", ".join(entry.song_names[:3])
        if change.category == "duplicate_removal":
            if len(entry.tracks) == entry.count and not change.undone:
                places = {track.destination for track in entry.tracks}
                if places == {"windows_recycle_bin"}:
                    detail = pages.ACTIVITY_BIN()
                elif all(place and place != "windows_recycle_bin" for place in places):
                    detail = pages.ACTIVITY_RECOVERY()
            if len(entry.song_names) > 3:
                names += " " + msg.ACTIVITY_ROW_MORE(n=len(entry.song_names) - 3)
            return pages.ACTIVITY_COPIES_NAMED(name=names, n=entry.count), detail
        if entry.count > len(entry.song_names):
            names += " " + msg.ACTIVITY_ROW_MORE(n=entry.count - len(entry.song_names))
        if change.category in {"tags", "batch"} and entry.source == "review":
            return pages.ACTIVITY_SONGS_CHANGED(n=entry.count, names=names), detail
        return title, names + " · " + detail
    if isinstance(facts, ProgramChange):
        return program_words(facts)
    if isinstance(facts, ScanDescription):
        return _scan(entry, facts)
    if viewing_draft():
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
    if scan.status == "completed" and scan.unavailable_folders:
        title = msg.ACTIVITY_SCAN_NAME()
        parts = [msg.LIBRARY_SCAN_UNAVAILABLE()]
        if entry.count:
            parts.append(msg.ACTIVITY_SCAN_DONE(n=entry.count))
    elif scan.status == "completed" and not entry.count:
        title = msg.ACTIVITY_SCAN_NAME()
        parts = [msg.LIBRARY_SCAN_EMPTY()]
    elif scan.status == "completed":
        parts = [msg.ACTIVITY_SCAN_DONE(n=entry.count)]
    else:
        parts = [msg.LIBRARY_SCAN_SEEN(n=scan.completed)]
        if entry.count != scan.completed:
            parts.append(msg.ACTIVITY_SCAN_FOUND(n=entry.count))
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
            title = with_older(
                entry,
                msg.ACTIVITY_TOOL_UNIFIED(artist=write.unified_artist)
                if write.unified_artist is not None
                else (restored if undo else applied)(n=entry.count),
            )
            parts.append(name())
        elif entry.source == DUPLICATE_COPIES_PROVIDER:
            title = with_older(
                entry, (msg.HOME_RESTORED if undo else msg.HOME_WROTE)(n=change.count)
            )
            parts.append(msg.ACTIVITY_FILTER_DUPLICATES())
        elif entry.source == INBOX_WRITE_PROVIDER:
            parts.append(pages.ACTIVITY_INBOX_FOLDER())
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
        if write.carry_unfinished:
            parts.append(msg.LOOK_ALIKES_CARRY_UNFINISHED())
    if words := series_words(entry):
        parts.append(words)
    # A run that is partly undone says how many of its files are back.
    run = bool(entry.chunks) or entry.key.startswith(f"{CHUNK_RUN_PREFIX}:")
    if change.undone and not change.is_undo and not (run and write.already_back):
        parts.append(msg.HOME_LATER_UNDONE())
    if entry.chunks:
        parts.append(msg.ACTIVITY_WRITE_CHUNKS(n=len(entry.chunks)))
    if write.already_back and not entry.links:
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
    undone = entry.outcome == "undone" and entry.detail.endswith(" · undone later")
    said = entry.detail.removesuffix(" · undone later") if undone else entry.detail
    detail = tool_text(said.removeprefix(NO_UNDO))
    if said.startswith(NO_UNDO):
        detail = f"{msg.TOOL_PAGE_NO_UNDO()} · {detail}"
    if undone:
        detail += " · " + msg.HOME_LATER_UNDONE()
    if entry.source == "plex_sync":
        from beatneat.ui import messages_tools_plex as text

        if entry.undo_operation == "plex.sync.undo":
            detail += " " + text.PLEX_LOCK_QUESTION()
        elif workflow.fields_back:
            detail += " " + text.PLEX_LOCK_DONE()
        elif workflow.fields_unverified:
            detail += " " + text.PLEX_TOOLS_AGAIN_UNFINISHED()
        elif said.startswith(NO_UNDO):
            detail += " " + text.PLEX_LOCK_UNKNOWN()
    if workflow.name == "Sync to Plex":
        from beatneat.ui import messages_tools_plex as text

        if workflow.state not in _RESULTS:
            return text.ACTIVITY_SYNC_ATTENTION(), detail
        return _RESULTS[workflow.state](operation=text.ACTIVITY_SYNC_NAME()), detail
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
    if workflow.state not in _RESULTS:
        return entry.title, detail
    title = _RESULTS[workflow.state](operation=operation)
    if workflow.already_back:
        title += " · " + msg.ACTIVITY_GROUP_BACK(n=workflow.already_back)
    if workflow.written is None:
        return title, detail
    title += " · " + msg.ACTIVITY_WORKFLOW_WROTE(n=workflow.written)
    if entry.source == "full_auto":
        from beatneat.ui import messages_full_auto as auto

        if workflow.state in {"STARTED", "FAILED"} or entry.detail.startswith(
            auto.SPLIT.text.partition("{albums}")[0]
        ):
            return title, detail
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


def undo_item_words(entry: ActivityEntry, item: ActivityChunk) -> str:
    """What a row's details call one part with its own Undo."""

    facts = entry.description
    additions = facts.additions if isinstance(facts, ProgramChange) else ()
    return next(
        (place_name(songs) for songs in additions if songs.addition_id == item.operation_id),
        item.title,
    )


def track_words(entry: ActivityEntry, index: int, track: ActivityTrack) -> tuple[str, str]:
    if entry.journal == "artwork" and track.path and track.current_name:
        return track.title, pages.ACTIVITY_KEPT_NAME(name=track.current_name)
    if (
        track.path
        and entry.change
        and entry.change.category in {"duplicate_removal", "library_removal"}
        and track.operation
    ):
        lines = [pages.ACTIVITY_REMOVED_PATH(path=track.path)]
        if track.destination:
            if track.destination in {"managed_recovery", "windows_recycle_bin"}:
                lines.append(
                    pages.ACTIVITY_BIN()
                    if track.destination == "windows_recycle_bin"
                    else pages.ACTIVITY_RECOVERY()
                )
            else:
                lines[-1] += " → " + track.destination
        if track.kept_path:
            lines.append("\n" + pages.ACTIVITY_KEPT_PATH(path=track.kept_path))
            if track.kept_name and track.kept_name != track.title:
                lines.append(track.kept_name)
        if track.current_name:
            lines.append(pages.ACTIVITY_KEPT_NAME(name=track.current_name))
        if track.replacement:
            lines.append("\n" + pages.ACTIVITY_REPLACEMENT(path=track.replacement))
        if track.plays_to:
            lines.append("\n" + pages.ACTIVITY_PLAYS_TO(path=track.plays_to))
        if entry.change.is_undo:
            lines.append(msg.ACTIVITY_WRITE_RECOVERED())
        return track.title, " · ".join(lines).replace(" · \n", "\n")
    if not viewing_draft():
        return track.title, track.detail
    facts = entry.description
    if isinstance(facts, ScanDescription):
        return (
            msg.ACTIVITY_SCAN_FOLDERS(),
            msg.ACTIVITY_SCAN_SELECTED() if facts.selected_files else track.detail,
        )
    if track.addition is not None:
        songs, said = track.addition
        several = isinstance(facts, ProgramChange) and len(facts.additions) > 1
        return track.title, f"{place_name(songs)} · {said()}" if several else said()
    if isinstance(facts, ProgramChange) and facts.additions:
        songs = facts.additions[index]
        return place_name(songs), msg.PLEX_PLAYLISTS_SONGS(n=songs.count)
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
