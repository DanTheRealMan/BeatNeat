"""Find and review repeated Plex track occurrences on the shared Tools page."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from beatneat.application.plex_integration import PlexIntegrationError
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
    return f"Position {item['position']} of {total}"


def _track(item: Mapping[str, Any]) -> str:
    return f"{item['artist'] or 'Unknown artist'} · {item['title'] or 'Untitled'}"


def _entry_ids(item: Mapping[str, Any]) -> str:
    return f"Plex rating key {item['rating_key']} · Plex entry {item['playlist_item_id']}"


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
    title = receipt["started"]["title"]
    return ApplyOutcome(f"Repeat removal receipt for {title}", str(receipt["id"]), context=title)


class PlexPlaylistRepeatsTool:
    key = "plex_playlist_repeats"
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
        ),
        ToolAction(
            "verify",
            "Verify repeat restoration…",
            "Preview a scratch playlist check and confirm it separately.",
            needs_row=True,
            writes="write",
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
                needs_choice=True,
                tooltip=f"Plex playlist key {item['rating_key']}",
            )
            for item in service.invoke(f"{_OPERATIONS}.audit", {})["playlists"]
        )
        progress(1, 1, "Read static Plex music playlists")
        return AuditOutcome(
            rows,
            f"{len(rows):,} static Plex music playlists",
            "Select one playlist. More opens the original order or the restoration check.",
            len(rows),
            read=1,
            total=1,
            recent_undo=_recent_receipt(service),
        )

    def preview(self, service: Any, rows: Sequence[ToolRow]) -> PreviewOutcome:
        if len(rows) != 1:
            return PreviewOutcome(None, 0, "Select one static Plex music playlist.")
        key = rows[0].key
        result = service.invoke(f"{_OPERATIONS}.preview", {"playlist_key": key})
        title = result["playlist"]["title"]
        before, after = result["before"], result["after"]
        entries = {row["playlist_item_id"]: row for row in before}
        changes = []
        lines = [f"{title} · {result['remove_count']} repeated occurrences"]
        for decision in result["decisions"]:
            kept = entries[decision["kept"]["playlist_item_id"]]
            lines.append(f"{_track(kept)} · Keep {_position(kept, len(before))}")
            for removed in decision["removed"]:
                entry = entries[removed["playlist_item_id"]]
                track = _track(entry)
                position = _position(entry, len(before))
                lines.append(f"{track} · Remove {position}")
                changes.append(
                    ChangeRow(track, "Repeated entry", position, "Removed", _entry_ids(entry))
                )
        lines.extend(
            (
                "Original order",
                *(f"{_position(row, len(before))} · {_track(row)}" for row in before),
                "Proposed order",
                *(f"{_position(row, len(after))} · {_track(row)}" for row in after),
            )
        )
        if not result["removal_available"]:
            return PreviewOutcome(None, 0, str(result["reason"]), lines=tuple(lines))
        count = len(changes)
        spec = WriteConfirmationSpec(
            title=f"Remove {count} repeated Plex entries",
            summary=f"Remove the selected occurrences from {title}.",
            rows=tuple(changes),
            steps=("Verify the current order and remove the exact reviewed Plex entries.",),
            reversibility="Undo can re-add them at their original positions.",
            eyebrow="Changes a Plex playlist",
            scope=title,
            kind="remove",
            extra_details="\n".join(lines),
            extra_details_name="Original and proposed order",
        )
        return PreviewOutcome(
            spec,
            count,
            "Review the exact positions before removing repeats.",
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
            context=title,
        )

    def undo_spec(self, outcome: ApplyOutcome) -> WriteConfirmationSpec:
        return WriteConfirmationSpec(
            title="Restore repeated Plex entries",
            summary="Re-add the removed tracks at their original playlist positions.",
            rows=(
                ChangeRow(
                    str(outcome.context), "Playlist order", "After removal", "Original order"
                ),
            ),
            steps=("Check the last recorded order and verify each restored position.",),
            eyebrow="Changes a Plex playlist",
            scope=str(outcome.context),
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
            title="Verify Plex repeat restoration",
            summary="Create a scratch music playlist, test exact repeat restoration and delete it.",
            rows=(
                ChangeRow(
                    result["scratch_title"], "Scratch playlist", "Absent", "Absent after check"
                ),
                *(
                    ChangeRow(
                        _track(track),
                        "Source playlist",
                        _position(track, result["source_entry_count"]),
                        "Tested in two positions" if index == 0 else "Used for comparison",
                        _entry_ids(track),
                    )
                    for index, track in enumerate(tracks)
                ),
            ),
            steps=tuple(result["actions"]),
            eyebrow="Creates and deletes a scratch Plex playlist",
            scope=result["scratch_title"],
        )
        return PreviewOutcome(
            spec,
            1,
            "Review the scratch playlist check before starting.",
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
