"""The duplicate-copies tool on the five-step page (0.8.37, part RD2).

Duplicates > More > Duplicate copies tool opened a window of its own until 0.8.37
(``ui/duplicate_copies_dialog.py``, 0.7.61). Every function of it is here, on the five-step page
(``ui/tool_run.py``), and the window retired:

* **Audit** (read-only, a page of look-alike groups at a time, Load more for the next; the folder
  box narrows the listed groups at once, by their kept copy): each group
  of proven copies with the copy the duplicate-copies rule keeps and why, the files kept separate
  and the look-alikes nothing proves (``library.duplicates.audit``); the status filter as the
  window had it; Pause, Continue and Cancel (a paused page is compared again, its file checks
  are remembered);
* **Selected row**: the group in full (its copies, the proof, whole albums, each copy's
  audio-quality profile, the reviewed tags carried, why it is kept or not removed);
* **Preview / Remove copies…**: the checked removable groups, never cutting one album decision
  apart (at most 256 groups), through ``library.duplicates.remove`` and the same red removal
  confirmation Duplicates uses (``removal_confirmation``): copies go to the Windows Recycle Bin or
  verified managed recovery, never deleted; their Plex data and reviewed tags go to the kept copy;
* **Restore…**: ``library.duplicates.restore`` of the last removal;
* **More > Broken albums**: the whole albums past removals broke (read-only,
  ``library.duplicates.albums.audit``), in the Results tab;
* **More > Repair playlists…** (a write action): the Plex playlist entries that still point to
  copies past removals took away, pointed at the retained copies after one confirmation
  (``plex.playlists.duplicate_removals.repair.preview`` / ``.execute``).

The right-click menu of a row offers its copies (``row_paths``). Every call goes through the
shared automation service, the same operations as the HTTP API, MCP and the CLI.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path, PureWindowsPath
from typing import Any, Final

from beatneat.application.duplicate_copies import STATUSES as GROUP_STATUSES
from beatneat.application.removal_playlists import (
    PLAYLIST_REMOVAL_CHOICES,
    parse_playlist_removal_choice,
)
from beatneat.automation.duplicate_copy_operations import MAX_REMOVE_GROUPS
from beatneat.ui import review_messages as msg
from beatneat.ui.audit_controls import AuditInterrupted
from beatneat.ui.credit_details import code_text, in_folder
from beatneat.ui.duplicate_details import (
    ALBUM_STATUS_LABELS,
    GROUP_STATUS_LABELS,
    PROOF_SHORT,
    album_status,
    by_album_cluster,
    group_details_text,
    kept_kind,
    megabytes,
    why_text,
)
from beatneat.ui.gui_thread_priority import long_lived_build
from beatneat.ui.path_words import path_end
from beatneat.ui.service_task import Progress
from beatneat.ui.tool_common import AUDIT_PAGE, entries, mapping, plural, short_id, status_note
from beatneat.ui.tool_run import (
    ActionOutcome,
    ApplyOutcome,
    AuditOutcome,
    PreviewOutcome,
    ToolAction,
    ToolFilter,
    ToolRow,
)
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec

# The status filter, as the retired window listed it: (words, the audit's statuses; None: the
# copies and the files kept separate).
GROUP_STATUS_FILTERS: Final[tuple[tuple[str, tuple[str, ...] | None], ...]] = (
    ("Copies of one recording", ("copies",)),
    ("Copies and files kept separate", None),
    ("Kept separate", ("keep_separate",)),
    ("Kept: copies on different albums", ("kept_by_album_scope",)),
    ("Unproven look-alikes", ("unproven",)),
    ("Every group", GROUP_STATUSES),
)
# A playlist repair's confirmation lists at most this many entries (the Results tab has them all).
PLAYLIST_ROWS: Final = 200
# How the kept copy is chosen, every criterion in order (DOC-3; the retired window's introduction
# said it): the first line of the Results tab after an audit.
RANKING: Final = (
    "How the kept copy is chosen: lossless before lossy (the best lossless and the best lossy "
    "copy are both kept), then by default the audio-quality profile (file errors, missing audio, "
    "transcode signs, resolution, bit rate with VBR preferred, encoder, audio level, each within "
    "a tie band; the Basic model compares the bit rate, then the integrity audit); on a tie the "
    "copy in the preferred folder, then the copy whose folder fits its own tags, then the copy "
    "with reviewed tags, then the standard name, then the shorter path. A copy in a whole album "
    "is never removed for a loose copy, and of two whole copies of an album the better album is "
    "kept whole."
)


def _members(item: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    return entries(item.get("members"))


def _group_path(item: Mapping[str, Any]) -> str:
    """A group is listed by its kept (or first) file."""

    members = _members(item)
    return str(item.get("kept_path") or (members[0].get("path") if members else "") or "")


def _group_in_folder(row: ToolRow, folder: str) -> bool:
    """The window's folder box: a group is listed when its kept (or first) file is below it."""

    return in_folder(_group_path(mapping(row.payload)), folder)


class DuplicateCopiesTool:
    """Copies of one recording: the copy kept, and the confirmed removal of the others."""

    key = "duplicate_copies"
    name = "Duplicate copies"
    description = (
        "Copies of the same recording (identical audio, the same fingerprint or the same "
        "reviewed recording), a page of look-alike groups at a time. In each group the copy with "
        "the best audio is kept, whole albums stay together, and the other copies go to the "
        "Recycle Bin or the recovery folder, never deleted; their Plex data and reviewed tags go "
        "to the kept copy, and Restore brings them back."
    )
    help_topic = "duplicates"
    columns = ("Kept copy", "Status", "Proof", "Copies", "Frees")
    why_column = "Kept because / why not"
    noun = "group"
    # Pause and Cancel take effect at the next group compared; Continue compares that page again.
    cancellable = True
    resumable = True
    has_full_tool = False
    takes_query = True
    pages = True
    has_details = True
    rows_are_files = False
    # V-01: a removal is the red button; its Undo restores the copies.
    apply_kind = "remove"
    apply_text = "Remove copies…"
    undo_text = "Restore…"
    filters = (
        ToolFilter(
            "folder",
            "Show only groups whose kept copy is below this folder",
            placeholder="Show only groups below this folder (empty: all)",
            tooltip="Narrows the listed groups to one folder at once (by the kept copy); the "
            "audit itself compares every look-alike group, a page at a time.",
            live=True,
            match=_group_in_folder,
        ),
        ToolFilter(
            "statuses",
            "Show groups by status",
            kind="choice",
            choices=GROUP_STATUS_FILTERS,
            tooltip="Which look-alike groups the audit lists. Applies when you audit.",
        ),
        ToolFilter(
            "playlist_removal_choice",
            "Playlist handling for Recycle Bin",
            kind="choice",
            choices=(
                ("Review affected playlists first", None),
                *((label, value) for value, label in PLAYLIST_REMOVAL_CHOICES),
            ),
            tooltip="Choose this only when the preview lists playlists affected by removal.",
        ),
    )
    actions = (
        ToolAction(
            "broken_albums",
            "Show broken albums",
            "List the whole albums past duplicate removals broke, with each removed copy's "
            "restore, and the albums removed whole for a better whole copy, in the Results tab "
            "(read-only).",
            progress_text="Finding the whole albums past removals broke…",
            reads_only=True,
        ),
        ToolAction(
            "repair_playlists",
            "Repair playlists…",
            "Point the Plex playlist entries of copies past removals took away at the retained "
            "copies. It reads the playlists first and asks before Plex changes; media files "
            "never change.",
            progress_text="Reading the Plex playlists for entries of removed copies…",
            writes="change",
        ),
    )

    # -- rows -------------------------------------------------------------------------------------

    def row_paths(self, row: ToolRow) -> tuple[Path, ...]:
        """Every copy of the group (the right-click track menu)."""

        paths = [str(member.get("path")) for member in _members(mapping(row.payload))]
        return tuple(Path(path) for path in dict.fromkeys(paths) if path and path != "None")

    def details_text(self, row: ToolRow) -> str:
        return group_details_text(mapping(row.payload))

    def _row(self, item: Mapping[str, Any]) -> ToolRow:
        status = str(item.get("status"))
        members = _members(item)
        kept = item.get("kept_paths")
        also = len(kept) - 1 if isinstance(kept, list) and len(kept) > 1 else 0
        relation = str(item.get("folder_relation") or "").replace("_", " ")
        removable = bool(item.get("removable"))
        reason = why_text(item)
        label = GROUP_STATUS_LABELS.get(status, status)
        return ToolRow(
            key=str(item.get("group_id")),
            cells=(
                PureWindowsPath(_group_path(item)).name + (f" (+{also} kept)" if also else ""),
                label,
                PROOF_SHORT.get(str(item.get("proof_kind")), "-"),
                f"{len(members)}" + (f" ({relation})" if relation else ""),
                megabytes(item.get("bytes_freed")) if status == "copies" else "-",
            ),
            why=reason or label,
            selectable=removable,
            tooltip=_group_path(item),
            payload=item,
        )

    # -- audit ------------------------------------------------------------------------------------

    def audit(
        self,
        service: Any,
        progress: Progress,
        is_cancelled: Callable[[], bool],
        *,
        offset: int = 0,
        query: Mapping[str, Any] | None = None,
    ) -> AuditOutcome:
        values = mapping(query)
        statuses = values.get("statuses", ("copies",))
        seen = {"total": 0}

        def report(done: int, total: int | None, text: str) -> None:
            # The comparison stops at the next group (its own operation cannot stop between
            # files): the page is set aside and Continue compares it again.
            if is_cancelled():
                raise AuditInterrupted
            seen["total"] = int(total or 0)
            progress(done, total or 0, text)

        try:
            with long_lived_build():
                result = mapping(
                    service.audit_duplicate_copies(
                        statuses=None if statuses is None else list(statuses),
                        limit=AUDIT_PAGE,
                        offset=offset,
                        progress=report,
                    )
                )
        except AuditInterrupted:
            return AuditOutcome(
                rows=(),
                headline="",
                read_note="",
                found=0,
                cancelled=True,
                next_offset=offset,
                read=offset,
                total=max(seen["total"], offset),
            )
        rows = tuple(self._row(item) for item in entries(result.get("items")))
        summary = mapping(result.get("summary"))
        by_status = mapping(summary.get("by_status"))
        removable = sum(row.selectable for row in rows)
        compared = int(result.get("offset") or 0) + int(result.get("scanned") or 0)
        total = int(result.get("clusters_total") or compared)
        next_offset = result.get("next_offset")
        line = (
            f"Audit: {compared:,} of {plural(total, 'look-alike group')} compared · this page: "
            f"{int(by_status.get('copies') or 0):,} with copies "
            f"({int(summary.get('removable_groups') or 0):,} removable, "
            f"{megabytes(summary.get('removable_bytes'))}), "
            f"{int(by_status.get('keep_separate') or 0):,} kept separate, "
            f"{int(by_status.get('kept_by_album_scope') or 0):,} kept on different albums, "
            f"{int(by_status.get('unproven') or 0):,} unproven"
        )
        return AuditOutcome(
            rows=rows,
            headline=(
                f"{plural(len(rows), 'group')} listed, {removable:,} with copies to remove"
                if rows
                else "No copies to remove"
            ),
            read_note=(
                f"{compared:,} of {plural(total, 'look-alike group')} compared · "
                f"{megabytes(summary.get('removable_bytes'))} to free"
            ),
            found=removable,
            more_available=next_offset is not None,
            next_offset=next_offset if isinstance(next_offset, int) else None,
            read=compared,
            total=total,
            lines=(RANKING, line) if offset == 0 else (line,),
        )

    # -- removal ----------------------------------------------------------------------------------

    def preview(
        self, service: Any, rows: Sequence[ToolRow], query: Mapping[str, Any] | None = None
    ) -> PreviewOutcome:
        from beatneat.ui.duplicates_controller import removal_confirmation
        from beatneat.ui.duplicates_presenter import removal_preview_refusal

        groups = [dict(mapping(row.payload)) for row in rows if row.selectable]
        chosen = by_album_cluster(groups, MAX_REMOVE_GROUPS)
        lines: list[str] = []
        if len(groups) > len(chosen):
            lines.append(
                f"A removal plans at most {MAX_REMOVE_GROUPS} groups (never parting one album "
                f"decision): planning the first {len(chosen):,} of {len(groups):,}."
            )
        if not chosen:
            return PreviewOutcome(None, 0, "No checked group has copies to remove.")
        paths = [str(member.get("path")) for item in chosen for member in _members(item)]
        group_ids = [str(item.get("group_id")) for item in chosen]
        arguments = {"paths": [Path(path) for path in paths], "group_ids": group_ids}
        preview = mapping(service.preview_duplicate_copies_removal(**arguments))
        if preview.get("playlist_choice_required"):
            choice = parse_playlist_removal_choice((query or {}).get("playlist_removal_choice"))
            if choice is None:
                return PreviewOutcome(
                    None,
                    0,
                    "Undo needs a verified audio backup to restore local playlist entries. "
                    "Choose playlist handling and preview again.",
                    lines=tuple(str(path) for path in preview.get("affected_playlist_paths", ())),
                )
            preview = mapping(
                service.preview_duplicate_copies_removal(
                    **arguments, playlist_removal_choice=choice
                )
            )
        if reason := preview.get("removal_refusal"):
            return PreviewOutcome(None, 0, str(reason))
        planned = entries(preview.get("groups"))
        refused = entries(preview.get("refused"))
        for item in refused:
            codes = [str(entry.get("code")) for entry in entries(item.get("refused"))]
            lines.append(
                f"  not removed: {item.get('kept_path') or item.get('group_id')} · "
                + ", ".join(code_text(code) for code in codes or item.get("not_removable") or [])
            )
        if not planned or not preview.get("confirmation_id"):
            return PreviewOutcome(
                None,
                0,
                f"Nothing to remove · {plural(len(refused), 'group')} keep every copy (see "
                "Results).",
                lines=tuple(lines),
            )
        if reason := removal_preview_refusal(preview):
            return PreviewOutcome(None, 0, reason, lines=tuple(lines))
        removed = int(preview.get("files_removed") or 0)
        spec = removal_confirmation(preview)
        return PreviewOutcome(
            spec,
            removed,
            f"Preview ready: {plural(removed, 'copy', 'copies')} from "
            f"{plural(len(planned), 'group')} would leave the library "
            f"({megabytes(preview.get('bytes_freed'))}). Remove copies… asks once first.",
            context={
                "confirmation_id": str(preview["confirmation_id"]),
                "paths": paths,
                "group_ids": group_ids,
                "playlist_removal_choice": preview.get("playlist_removal_choice"),
            },
            lines=(
                f"Removal preview: {plural(len(planned), 'group')}, "
                f"{plural(removed, 'copy', 'copies')} · confirmation "
                f"{short_id(preview.get('confirmation_id'))}…",
                *lines,
            ),
        )

    def apply(self, service: Any, preview: PreviewOutcome, progress: Progress) -> ApplyOutcome:
        context = mapping(preview.context)
        choice = context.get("playlist_removal_choice")
        options = {"playlist_removal_choice": choice} if choice is not None else {}
        result = mapping(
            service.execute_duplicate_copies_removal(
                paths=[Path(str(path)) for path in context.get("paths") or []],
                confirmation_id=str(context["confirmation_id"]),
                group_ids=list(context.get("group_ids") or []) or None,
                progress=progress,
                **options,
            )
        )
        undo = mapping(result.get("undo"))
        removed = int(result.get("files_removed") or 0)
        from beatneat.ui.messages_duplicates import DUP_REVIEW_AFTER

        proposals = int(result.get("proposals_removed") or 0)
        failed = int(result.get("files_failed") or 0)
        removed_paths = [
            str(entry.get("path"))
            for outcome in entries(result.get("groups"))
            for entry in entries(outcome.get("removed"))
        ]
        return ApplyOutcome(
            f"Removed {plural(removed, 'copy', 'copies')} from "
            f"{plural(int(result.get('group_count') or 0), 'group')}, freeing "
            f"{megabytes(result.get('bytes_freed'))}."
            + (" " + DUP_REVIEW_AFTER(n=proposals) if proposals else ""),
            str(undo.get("run_id")) if undo.get("available") and undo.get("run_id") else None,
            removed,
            (f"{plural(failed, 'copy was', 'copies were')} not removed and stay.",)
            if failed
            else (),
            lines=removal_lines(result),
            context={"paths": removed_paths},
            result_files=tuple(removed_paths),
        )

    def undo(self, service: Any, operation_id: str) -> ActionOutcome:
        result = mapping(service.restore_duplicate_copies(operation_id))
        restored = int(result.get("restored_count") or 0)
        lines = [f"  restored: {entry.get('path')}" for entry in entries(result.get("restored"))]
        lines += [
            f"  in the Recycle Bin (restore it there): {entry.get('path')}"
            for entry in entries(result.get("recycle_bin"))
        ]
        lines += [
            f"  not restored: {entry.get('path')} · {entry.get('message')}"
            for entry in entries(result.get("failed"))
        ]
        lines += [
            f"  reviewed tags carried back ({short_id(entry.get('operation_id'))}): "
            f"{code_text(entry.get('status'))}"
            for entry in entries(result.get("metadata_carry_undo"))
        ]
        return ActionOutcome(
            f"Restored {plural(restored, 'copy', 'copies')} from the recovery folder.",
            tuple(lines),
            result_files=tuple(
                str(i["path"]) for i in entries(result.get("restored")) if i.get("path")
            ),
        )

    def undo_spec(self, outcome: ApplyOutcome) -> WriteConfirmationSpec:
        from beatneat.ui.duplicates_presenter import trash_label

        paths = [str(path) for path in mapping(outcome.context).get("paths") or []]
        count = len(paths) or max(1, outcome.count)
        title = f"Restore {plural(count, 'copy', 'copies')}"
        return WriteConfirmationSpec(
            title=title,
            eyebrow="Restores files",
            summary=msg.DUP_RESTORE_SUMMARY(trash=trash_label()),
            rows=tuple(
                ChangeRow(
                    PureWindowsPath(path).name,
                    "Location",
                    "Recycle Bin or the recovery folder",
                    path_end(PureWindowsPath(path).parent),
                    tooltip=path,
                )
                for path in paths
            ),
            steps=(
                "Check each recovery copy is the one the removal made.",
                "Copy it back to its folder (never over a file that is there now) and verify it.",
                msg.DUP_RESTORE_UNDO(),
                "Record the restore.",
            ),
            unchanged=("every other file",),
            confirm_label=title,
        ).for_files(paths, undo=True)

    def choose(self, service: Any, row: ToolRow, value: str) -> str:
        del service, row, value
        return "This tool has no choices to make."

    # -- More -------------------------------------------------------------------------------------

    def run_action(
        self, service: Any, key: str, rows: Sequence[ToolRow], query: Mapping[str, Any]
    ) -> ActionOutcome | PreviewOutcome:
        del rows, query
        if key == "broken_albums":
            return broken_albums_outcome(mapping(service.audit_duplicate_album_breaks(limit=1_000)))
        if key == "repair_playlists":
            return playlist_repair_preview(
                mapping(service.preview_duplicate_removal_playlist_repair())
            )
        return ActionOutcome("Nothing to do.")

    def apply_action(
        self, service: Any, key: str, preview: PreviewOutcome, progress: Progress
    ) -> ApplyOutcome:
        if key != "repair_playlists":
            return ApplyOutcome("Nothing to do.", None)
        context = mapping(preview.context)
        result = mapping(
            service.execute_duplicate_removal_playlist_repair(
                confirmation_id=str(context["confirmation_id"]), progress=progress
            )
        )
        counts = mapping(result.get("counts"))
        undo = mapping(result.get("undo"))
        replaced = int(counts.get("replaced") or 0)
        lines = [
            f"Playlist repair {result.get('status')}: "
            f"{plural(replaced, 'entry', 'entries')} pointed at the retained copy, "
            f"{int(counts.get('removed_stale') or 0):,} stale removed, "
            f"{int(counts.get('failed') or 0):,} failed, "
            f"{int(counts.get('changed') or 0):,} changed meanwhile"
        ]
        if undo.get("available"):
            lines.append(
                f"  To undo it: {undo.get('operation')} with operation {undo.get('operation_id')}"
            )
        return ApplyOutcome(
            f"Pointed {plural(replaced, 'playlist entry', 'playlist entries')} at the retained "
            "copies.",
            None,
            replaced,
            lines=tuple(lines),
        )


def removal_lines(result: Mapping[str, Any]) -> tuple[str, ...]:
    """What a removal did, group by group (the retired window's results log)."""

    lines = [
        f"Removed {plural(int(result.get('files_removed') or 0), 'copy', 'copies')} from "
        f"{plural(int(result.get('group_count') or 0), 'group')}, freeing "
        f"{megabytes(result.get('bytes_freed'))} · "
        f"{int(result.get('files_failed') or 0):,} failed{status_note(result.get('status'))}"
    ]
    held = int(result.get("carries_held_compilation_count") or 0)
    if held:
        # 0.7.68: a compilation album is not carried to the kept copy.
        lines.append(
            f"  {plural(held, 'reviewed tag carry', 'reviewed tag carries')} held back "
            "(compilation album)"
        )
    for outcome in entries(result.get("groups")):
        lines.append(
            f"  {outcome.get('group_id')}: {outcome.get('status')} · kept "
            f"{outcome.get('kept_path')}"
        )
        for entry in entries(outcome.get("removed")):
            lines.append(f"    removed {entry.get('path')} → {entry.get('destination')}")
        for entry in entries(outcome.get("failed")):
            lines.append(f"    failed {entry.get('path')}: {entry.get('message')}")
    for entry in entries(result.get("companion_completed")):
        lines.append(f"  companion recovered · {entry.get('path')}")
    for entry in entries(result.get("companion_failed")):
        lines.append(f"  companion not recovered · {entry.get('path')} · {entry.get('message')}")
    carry = mapping(result.get("metadata_carry"))
    if carry:
        lines.append(
            f"  reviewed tags carried to "
            f"{plural(int(carry.get('file_count') or 0), 'kept copy', 'kept copies')}; "
            f"{int(carry.get('failed_count') or 0):,} failed"
        )
    for entry in entries(result.get("carries_held_compilation")):
        lines.append(
            f"  carry held back (compilation album {entry.get('album')!r}, "
            f"{code_text(entry.get('reason'))}): {entry.get('kept_path')} keeps its own tags"
        )
    plex = mapping(result.get("plex_sync"))
    if plex:
        lines.append(f"  Plex sync: {plex.get('status')} {plex.get('note') or ''}".rstrip())
    return tuple(lines)


def broken_albums_outcome(
    result: Mapping[str, Any], *, listed_below: bool = False
) -> ActionOutcome:
    """0.7.66: the whole albums past removals broke, as the Results tab's lines."""

    summary = mapping(result.get("summary"))
    kinds = mapping(summary.get("by_kept_kind"))
    broken = int(summary.get("albums_broken") or 0)
    title = msg.DUP_ALBUMS_BROKEN_BY(
        n=broken,
        removals=msg.DUP_ALBUMS_REMOVALS(n=int(summary.get("removals_breaking") or 0)),
        loose=int(kinds.get("loose") or 0),
        same=int(kinds.get("album_same") or 0),
    )
    message = (
        title
        + " · "
        + msg.DUP_ALBUMS_COUNTS(
            again=int(summary.get("albums_whole_again") or 0),
            broken=int(summary.get("albums_still_broken") or 0),
            removed=int(summary.get("albums_removed_whole") or 0),
        )
    )
    superseded = int(summary.get("removals_superseded") or 0)
    if superseded:
        # 0.7.68: a position is judged by its latest removal.
        message += " · " + msg.DUP_ALBUMS_SUPERSEDED(n=superseded)
    lines = [message]
    order = tuple(ALBUM_STATUS_LABELS)
    listed = sorted(
        entries(result.get("items")),
        key=lambda album: (
            order.index(str(album.get("status"))) if album.get("status") in order else len(order)
        ),
    )
    for album in listed:
        status = str(album.get("status") or "")
        lines.append(
            "  "
            + msg.DUP_ALBUMS_ALBUM(
                status=album_status(status),
                album=str(album.get("album")),
                artist=str(album.get("album_artist")),
                folder=str(album.get("folder")),
            )
        )
        removals = entries(album.get("removals"))
        if status == "removed_whole":
            latest = [entry for entry in removals if not entry.get("superseded")]
            kept = sorted(
                {str(mapping(entry.get("kept_album")).get("folder") or "") for entry in latest}
                - {""}
            )
            earlier = len(removals) - len(latest)
            tracks = msg.DUP_ALBUMS_TRACKS(
                n=len(latest), folder=", ".join(kept) or msg.DUP_ALBUMS_OTHER_FOLDER()
            )
            if earlier:
                tracks += "; " + msg.DUP_ALBUMS_EARLIER(n=earlier)
            lines.append("    " + tracks)
            continue
        for entry in removals:
            position = mapping(entry.get("position"))
            state = (
                msg.DUP_ALBUMS_THEN()
                if entry.get("superseded")
                else msg.DUP_PAST_RESTORED()
                if entry.get("restored")
                else msg.DUP_ALBUMS_PRESENT()
                if entry.get("present_now")
                else msg.DUP_ALBUMS_RESTORABLE()
                if entry.get("restorable")
                else msg.DUP_ALBUMS_OUT()
            )
            lines.append(
                "    "
                + msg.DUP_ALBUMS_TRACK(
                    track=str(position.get("track")),
                    path=str(entry.get("path")),
                    state=state,
                    operation=str(entry.get("operation_id")),
                    kept=str(entry.get("kept_path")),
                    kind=kept_kind(entry),
                )
            )
    listing = msg.DUP_ALBUMS_BELOW if listed_below else msg.DUP_ALBUMS_LISTED
    return ActionOutcome(listing(summary=title), tuple(lines))


def playlist_repair_preview(preview: Mapping[str, Any]) -> PreviewOutcome:
    """0.7.89: the playlist entries of removed copies and their one confirmation."""

    counts = mapping(preview.get("counts"))
    changes = entries(preview.get("items"))
    stale = int(counts.get("stale_entries") or 0)
    message = msg.DUP_PLAYLIST_SUMMARY(
        n=stale,
        lists=msg.DUP_PLAYLIST_PLAYLISTS(n=int(counts.get("playlists") or 0)),
        replace=int(counts.get("replace") or 0),
        stale=int(counts.get("remove_stale") or 0),
        missing=int(counts.get("target_not_in_plex") or 0),
        none=int(counts.get("no_retained_copy") or 0),
    )
    policy = str(preview.get("policy_label"))
    label = {
        "lossless": msg.DUP_PLAYLIST_LOSSLESS,
        "lossy": msg.DUP_PLAYLIST_LOSSY,
        "same_class": msg.DUP_PLAYLIST_SAME,
    }.get(str(preview.get("policy")))
    if label is not None and policy == label.text:
        policy = label()
    lines = [msg.DUP_PLAYLIST_PREVIEW(policy=policy, summary=message)]
    actions = {
        "replace": msg.DUP_PLAYLIST_REPLACE,
        "remove_stale": msg.DUP_PLAYLIST_STALE,
        "target_not_in_plex": msg.DUP_PLAYLIST_MISSING,
        "no_retained_copy": msg.DUP_PLAYLIST_NONE,
    }
    for change in changes:
        action = actions.get(str(change.get("action")))
        lines.append(
            "  "
            + msg.DUP_PLAYLIST_CHANGE(
                title=str(change.get("playlist_title")),
                position=str(change.get("position")),
                source=str(change.get("removed_path")),
                target=str(change.get("target_path")),
                action=action() if action else code_text(change.get("action")),
            )
        )
    if not changes or not preview.get("confirmation_id"):
        return PreviewOutcome(None, 0, msg.DUP_PLAYLIST_EMPTY(summary=message), lines=tuple(lines))
    title = msg.DUP_PLAYLIST_TITLE(n=len(changes))
    effects = str(preview.get("effects") or "")
    if effects == msg.DUP_PLAYLIST_EFFECTS.text:
        effects = msg.DUP_PLAYLIST_EFFECTS()
    spec = WriteConfirmationSpec(
        title=title,
        kind="change",
        eyebrow=msg.DUP_MAINT_PLEX(),
        summary=f"{message}. {effects}".strip(),
        rows=tuple(
            ChangeRow(
                str(change.get("playlist_title") or msg.DUP_PLAYLIST_DEFAULT()),
                msg.DUP_PLAYLIST_ENTRY(position=str(change.get("position"))),
                PureWindowsPath(str(change.get("removed_path") or "")).name or None,
                PureWindowsPath(str(change.get("target_path") or "")).name or None,
                tooltip=f"{change.get('removed_path')} → {change.get('target_path')}",
            )
            for change in changes[:PLAYLIST_ROWS]
        ),
        steps=(
            msg.DUP_PLAYLIST_CHECK(),
            msg.DUP_PLAYLIST_POINT(),
            msg.DUP_PLAYLIST_RECORD(),
        ),
        problems=(
            (msg.DUP_PLAYLIST_ROWS(count=PLAYLIST_ROWS),) if len(changes) > PLAYLIST_ROWS else ()
        ),
        unchanged=(msg.DUP_PLAYLIST_MEDIA(), msg.DUP_PLAYLIST_OTHER()),
        confirm_label=title,
    )
    return PreviewOutcome(
        spec,
        len(changes),
        msg.DUP_PLAYLIST_PLANNED(summary=message),
        context={"confirmation_id": str(preview.get("confirmation_id"))},
        lines=tuple(lines),
    )


__all__ = [
    "GROUP_STATUS_FILTERS",
    "RANKING",
    "DuplicateCopiesTool",
    "broken_albums_outcome",
    "playlist_repair_preview",
    "removal_lines",
]
