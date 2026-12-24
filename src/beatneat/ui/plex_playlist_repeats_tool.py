"""Find and review repeated Plex track occurrences on the shared Tools page."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from beatneat.application.plex_integration import PlexIntegrationError
from beatneat.messages import load_catalog, using_catalog, viewing_draft
from beatneat.ui import review_messages as msg
from beatneat.ui.service_task import Progress
from beatneat.ui.tool_run import (
    ActionOutcome,
    ApplyOutcome,
    AuditOutcome,
    PreviewOutcome,
    ToolAction,
    ToolRow,
)
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec

_OPERATIONS = "plex.playlists.repeats"


def _position(item: Mapping[str, Any], total: int) -> str:
    return msg.TOOL_REPEAT_POSITION(value=str(item["position"]), maximum=str(total))


def _track(item: Mapping[str, Any]) -> str:
    artist = item["artist"] or msg.TOOL_REPEAT_UNKNOWN_ARTIST()
    title = item["title"] or msg.TOOL_REPEAT_UNTITLED()
    return f"{artist} · {title}"


def _entry_ids(item: Mapping[str, Any]) -> str:
    return msg.TOOL_REPEAT_IDS(key=str(item["rating_key"]), entry=str(item["playlist_item_id"]))


def _removal_review(result: Mapping[str, Any]) -> tuple[list[ChangeRow], list[str]]:
    """Render the review; support evidence uses the same positions in English."""
    title = result["playlist"]["title"]
    before, after = result["before"], result["after"]
    entries = {row["playlist_item_id"]: row for row in before}
    changes = []
    count = result["remove_count"]
    lines = [msg.TOOL_REPEAT_OCCURRENCES(title=title, quantity=str(count), n=count)]
    for decision in result["decisions"]:
        kept = entries[decision["kept"]["playlist_item_id"]]
        keep = msg.TOOL_REPEAT_KEEP(position=_position(kept, len(before)))
        lines.append(f"{_track(kept)} · {keep}")
        for removed in decision["removed"]:
            entry = entries[removed["playlist_item_id"]]
            track = _track(entry)
            position = _position(entry, len(before))
            lines.append(f"{track} · {msg.TOOL_REPEAT_DROP(position=position)}")
            changes.append(
                ChangeRow(
                    track,
                    msg.TOOL_REPEAT_ENTRY(),
                    position,
                    msg.TOOL_REPEAT_REMOVED(),
                    _entry_ids(entry),
                )
            )
    lines.extend(
        (
            msg.TOOL_REPEAT_ORIGINAL(),
            *(f"{_position(row, len(before))} · {_track(row)}" for row in before),
            msg.TOOL_REPEAT_PROPOSED(),
            *(f"{_position(row, len(after))} · {_track(row)}" for row in after),
        )
    )
    return changes, lines


def _recent_receipt(service: Any) -> ApplyOutcome | None:
    try:
        history = service.invoke(f"{_OPERATIONS}.history", {})
    except (PlexIntegrationError, ValueError):
        return None
    receipt = next(
        (
            row
            for row in history["changes"]
            if row["started"].get("kind") == "remove"
            and row["state"] in {"STARTED", "EDIT_STEP", "EDITED", "UNDO_STARTED", "UNDO_STEP"}
        ),
        None,
    )
    if receipt is None:
        return None
    started = receipt["started"]
    title = started["title"]
    # 0.9.8: the playlist it belongs to; the page's Undo acts only while it is selected.
    return ApplyOutcome(
        f"Repeat removal receipt for {title}",
        str(receipt["id"]),
        context=(str(started.get("playlist_key") or ""), title),
    )


class PlexPlaylistRepeatsTool:
    key = "plex_playlist_repeats"
    apply_kind = "change"
    apply_progress = "Removing repeated entries from the Plex playlist…"
    undo_progress = "Restoring the Plex playlist entries…"
    name = "Plex playlist repeats"
    description = "Find repeated tracks in a static music playlist and preview the exact entries."
    help_topic = "plex"
    columns = ("Playlist", "Entries")
    why_column = "Playlist entries"
    noun = "playlist"
    cancellable = False
    has_full_tool = False
    apply_text = "Remove repeats…"
    undo_text = "Restore repeats…"
    actions = (
        ToolAction(
            "ordered_audit",
            "Read original playlist order",
            "Show the exact original position and Plex entry ID of every track.",
            needs_row=True,
            reads_only=True,
        ),
        ToolAction(
            "verify",
            "Verify repeat restoration…",
            "Preview a scratch playlist check and confirm it separately.",
            needs_row=True,
            writes="change",
        ),
    )

    def audit(
        self, service: Any, progress: Progress, _is_cancelled: Callable[[], bool]
    ) -> AuditOutcome:
        progress(0, 1, "Reading static Plex music playlists")
        rows = tuple(
            ToolRow(
                item["rating_key"],
                (
                    item["title"],
                    str(item["leaf_count"]) if item["leaf_count"] is not None else "",
                ),
                "Select this playlist to read its order or preview repeat removal.",
                # 0.9.8: one playlist is checked to preview; the others wait for no choice.
                starts_unchecked=True,
                tooltip=f"Plex playlist key {item['rating_key']}",
                display_text=lambda row: (
                    row.cells,
                    msg.TOOL_SERVERAUDIT_ORDER(),
                    msg.TOOL_SERVERAUDIT_PLAYLIST_KEY(key=str(row.key)),
                ),
            )
            for item in service.invoke(f"{_OPERATIONS}.audit", {})["playlists"]
        )
        progress(1, 1, "Read static Plex music playlists")
        count = len(rows)
        return AuditOutcome(
            rows,
            f"{count:,} static Plex music playlists",
            "Select one playlist. More opens the original order or the restoration check.",
            len(rows),
            read=1,
            total=1,
            recent_undo=_recent_receipt(service),
            display_summary=lambda: (
                msg.TOOL_SERVERAUDIT_LISTS_READ(n=count),
                msg.TOOL_SERVERAUDIT_SELECT(),
            ),
        )

    def preview(self, service: Any, rows: Sequence[ToolRow]) -> PreviewOutcome:
        if len(rows) != 1:
            return PreviewOutcome(None, 0, msg.TOOL_REPEAT_SELECT())
        key = rows[0].key
        result = service.invoke(f"{_OPERATIONS}.preview", {"playlist_key": key})
        title = result["playlist"]["title"]
        changes, details = _removal_review(result)
        lines = details
        if viewing_draft():
            with using_catalog(load_catalog("en")):
                _, lines = _removal_review(result)
        if not result["removal_available"]:
            return PreviewOutcome(None, 0, str(result["reason"]), lines=tuple(lines))
        count = len(changes)
        spec = WriteConfirmationSpec(
            title=msg.TOOL_REPEAT_REMOVE(n=count, quantity=str(count)),
            summary=msg.TOOL_REPEAT_SUMMARY(title=title),
            rows=tuple(changes),
            steps=(msg.TOOL_REPEAT_VERIFY(),),
            reversibility=msg.TOOL_REPEAT_REVERSIBLE(),
            eyebrow=msg.TOOL_REPEAT_CHANGES(),
            scope=title,
            kind="remove",
            extra_details="\n".join(details),
            extra_details_name=msg.TOOL_REPEAT_ORDER(),
        )
        return PreviewOutcome(
            spec,
            count,
            msg.TOOL_REPEAT_REVIEW(),
            context=(key, result["plan_id"], title),
            lines=tuple(lines),
        )

    def apply(self, service: Any, preview: PreviewOutcome, progress: Progress) -> ApplyOutcome:
        return self.apply_with_stop(service, preview, progress, lambda: False)

    def apply_with_stop(
        self,
        service: Any,
        preview: PreviewOutcome,
        progress: Progress,
        is_cancelled: Callable[[], bool],
    ) -> ApplyOutcome:
        key, plan_id, title = preview.context
        request = {"playlist_key": key}
        progress(0, 1, "Checking the reviewed Plex playlist")
        decision = service.invoke(f"{_OPERATIONS}.prepare", {**request, "plan_id": plan_id})
        result = service.execute_plex_playlist_repeats(
            key, decision["confirmation_id"], progress=progress, is_cancelled=is_cancelled
        )
        return ApplyOutcome(
            str(
                result.get("reason", f"Removed {result.get('removed_count', 0)} repeated entries.")
            ),
            result.get("change_id"),
            int(result.get("removed_count", 0)),
            context=(key, title),
        )

    def undo_row(self, outcome: ApplyOutcome) -> tuple[str, str] | None:
        """0.9.8: the playlist an Undo restores (its key, its title): the page offers the Undo
        only while that playlist is selected (it took the newest removal of any playlist)."""

        context = outcome.context
        if isinstance(context, tuple) and len(context) == 2 and context[0]:
            return str(context[0]), str(context[1])
        return None

    def undo_spec(self, outcome: ApplyOutcome) -> WriteConfirmationSpec:
        row = self.undo_row(outcome)
        title = row[1] if row is not None else str(outcome.context)
        return WriteConfirmationSpec(
            title=msg.TOOL_REPEAT_RESTORE(),
            summary=msg.TOOL_REPEAT_RESTORE_SUMMARY(),
            rows=(
                ChangeRow(
                    title,
                    msg.TOOL_REPEAT_PLAYLIST_ORDER(),
                    msg.TOOL_REPEAT_AFTER(),
                    msg.TOOL_REPEAT_ORIGINAL(),
                ),
            ),
            kind="change",
            steps=(msg.TOOL_REPEAT_RESTORE_VERIFY(),),
            eyebrow=msg.TOOL_REPEAT_CHANGES(),
            scope=title,
        )

    def undo(self, service: Any, operation_id: str) -> ActionOutcome:
        result = service.invoke(f"{_OPERATIONS}.undo", {"change_id": operation_id})
        return ActionOutcome(
            f"Restored {result['restored_count']} repeated entries in their original positions.",
            reaudit=True,
        )

    def run_action(
        self, service: Any, key: str, rows: Sequence[ToolRow], _query: Mapping[str, Any]
    ) -> ActionOutcome | PreviewOutcome:
        playlist_key = rows[0].key
        request = {"playlist_key": playlist_key}
        if key == "ordered_audit":
            result = service.invoke(f"{_OPERATIONS}.audit", request)
            entries = result["entries"]
            repeated_keys = {group["rating_key"] for group in result["repeat_groups"]}
            lines = tuple(
                f"{_position(item, len(entries))} · {_track(item)} · {_entry_ids(item)}"
                + (" · Repeated track" if item["rating_key"] in repeated_keys else "")
                for item in entries
            )
            return ActionOutcome(f"Read {len(entries):,} Plex playlist entries in order.", lines)
        result = service.invoke(f"{_OPERATIONS}.verify.preview", request)
        if blocked := result.get("write_blocked_reason"):
            return PreviewOutcome(None, 0, str(blocked), lines=tuple(result["actions"]))
        tracks = result["tracks"]
        spec = WriteConfirmationSpec(
            title=msg.TOOL_REPEAT_CHECK(),
            summary=msg.TOOL_REPEAT_SCRATCH_SUMMARY(),
            rows=(
                ChangeRow(
                    result["scratch_title"],
                    msg.TOOL_REPEAT_SCRATCH(),
                    msg.TOOL_REPEAT_ABSENT(),
                    msg.TOOL_REPEAT_ABSENT_AFTER(),
                ),
                *(
                    ChangeRow(
                        _track(track),
                        msg.TOOL_REPEAT_SOURCE(),
                        _position(track, result["source_entry_count"]),
                        msg.TOOL_REPEAT_TESTED() if index == 0 else msg.TOOL_REPEAT_COMPARISON(),
                        _entry_ids(track),
                    )
                    for index, track in enumerate(tracks)
                ),
            ),
            steps=tuple(result["actions"]),
            kind="change",
            eyebrow=msg.TOOL_REPEAT_SCRATCH_WARNING(),
            scope=result["scratch_title"],
        )
        return PreviewOutcome(
            spec,
            1,
            msg.TOOL_REPEAT_SCRATCH_REVIEW(),
            context=(playlist_key, result["confirmation_id"]),
            lines=tuple(result["actions"]),
        )

    def apply_action(
        self, service: Any, _key: str, preview: PreviewOutcome, progress: Progress
    ) -> ApplyOutcome:
        key, confirmation_id = preview.context
        progress(0, 1, "Checking repeat restoration on the scratch Plex playlist")
        result = service.invoke(
            f"{_OPERATIONS}.verify.execute",
            {"playlist_key": key, "confirmation_id": confirmation_id},
        )
        if result["status"] == "verified":
            return ApplyOutcome(
                "Plex verified exact restoration and deleted the scratch playlist.", None
            )
        attention = (
            f"Check the scratch playlist in Plex by title {result['scratch_title']}."
            if not result.get("scratch_deleted")
            else "Plex deleted the scratch playlist."
        )
        return ApplyOutcome("Plex did not verify repeat restoration.", None, problems=(attention,))
