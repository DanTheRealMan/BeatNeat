"""Select a transaction once, then verify the approved method before any album moves."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from sqlalchemy.orm import Session

from beatneat.application import move_without_copy as core
from beatneat.application.filename_playlist_recovery import guard_rename_plan
from beatneat.application.filename_rename import (
    FilenameRenameError,
    FilenameRenameMember,
    FilenameRenamePreview,
    FilenameRenameService,
    _require_retained_album_owner,
)
from beatneat.application.lyric_export_rename import ExportMove
from beatneat.db.rename_batches import STALE, Document

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

type Intent = Callable[[Session, str], None]


def capture(
    preview: FilenameRenamePreview, key: str, run: str, *, tracked_lyrics: bool = False
) -> tuple[Document | None, str]:
    """Do not offer a simple move where Rename needs an additional transaction."""
    plan = preview.plan
    if len(plan.moves) > core.MAX_MEMBERS:
        return None, (
            f"This album exceeds the limit of {core.MAX_MEMBERS:,} files for a move without "
            "copies. The count includes songs and their companion files."
        )
    if tracked_lyrics or any(isinstance(item, ExportMove) for item in plan.companion_moves):
        return None, "BeatNeat tracks exported lyrics for this album. Copies protect Undo."
    if plan.playlist_edits:
        return None, "A playlist needs a verified edit and its original."
    if any(item.copy for item in plan.companion_moves) or plan.kept_pictures:
        return None, "Shared pictures need the copy and ownership checks."
    if any(folder.files for folder in preview.moving_along):
        return None, "Other files in this folder need their own recovery record."
    if (
        preview.replaced_unavailable_paths
        or plan.folder_departures
        or plan.retains_album_companions
    ):
        return None, "The folder or its former songs need the full Rename transaction."
    members = []
    for ordinal, item in enumerate(plan.moves):
        captured = core.capture_member_quick(
            "song" if isinstance(item, FilenameRenameMember) else "companion",
            item.source.path,
            item.target_path,
            ordinal=ordinal,
        )
        if isinstance(captured, core.Ineligible):
            return None, captured.message
        if (
            captured.identity.sha256_hex
            or captured.identity.size_bytes != item.source.size_bytes
            or captured.identity.modified_ns != item.source.modified_time_ns
        ):
            raise FilenameRenameError(STALE)
        members.append(captured)
    result = core.album_plan(key, plan.members[0].library_root, members, run_id=run)
    if isinstance(result, tuple):
        return None, " ".join(dict.fromkeys(problem.message for problem in result))
    return result.document(), ""


def _approved_move(preview: FilenameRenamePreview, document: Document) -> core.AlbumMovePlan:
    """Only reconstruct from the verified page. The core checks the actual opened objects."""
    members = tuple(
        core.MoveMember(
            item["ordinal"],
            item["kind"],
            Path(item["source"]),
            Path(item["target"]),
            core.FileIdentity(**item["identity"]),
        )
        for item in document["members"]
    )
    plan = core.AlbumMovePlan(
        document["album_key"], Path(document["library_root"]), members, document["run_id"]
    )
    expected = preview.plan.moves
    if (
        plan.document() != document
        or len(members) != len(expected)
        or any(
            str(left.source) != str(right.source.path)
            or str(left.target) != str(right.target_path)
            or left.identity.sha256_hex
            or left.identity.size_bytes != right.source.size_bytes
            or left.identity.modified_ns != right.source.modified_time_ns
            or left.kind != ("song" if isinstance(right, FilenameRenameMember) else "companion")
            for left, right in zip(members, expected, strict=True)
        )
    ):
        raise FilenameRenameError(STALE)
    return plan


def transact(
    service: AutomationService,
    preview: FilenameRenamePreview,
    move: Document | None,
    on_intent: Intent,
) -> dict[str, Any]:
    """Keep both routes inside the common writer and server follow-up boundary."""
    paths = [member.source.path for member in preview.plan.members]
    service.require_tags_read_by_navidrome(paths)
    if move is None:
        return service._rename_previewed(
            preview,
            confirmation_id=preview.plan.plan_id,
            on_intent=on_intent,
        )
    plan = _approved_move(preview, move)
    guard_rename_plan(service.session_factory, preview.plan)
    FilenameRenameService(service.session_factory)._preflight_current(preview.plan)
    _require_retained_album_owner(preview.plan)
    with service._plex_playlists().scope(paths, operation_kind="library.rename") as carry:
        result = core.MoveWithoutCopy(service.session_factory).execute(
            plan, operation_id=uuid4().hex, on_intent=on_intent
        )
        if result.outcome != "committed":
            raise FilenameRenameError(result.message or "The album could not move safely.")
        moves = [(member.source, member.target) for member in plan.members if member.kind == "song"]
        for source, target in moves:
            carry.moved(source, target)
    outcome: Document = {
        "operation_id": result.operation_id,
        "renamed_count": len(moves),
        **service._plex_after_rename(moves, origin="library.rename.execute"),
    }
    carry_summary = carry.summary()
    if carry_summary is not None:
        outcome["playlist_carry"] = carry_summary
    return outcome


def undo_move(
    service: AutomationService,
    operation_id: str,
    *,
    preview: bool,
    before_undo: Callable[[], None] | None = None,
    synchronize_plex: bool = True,
) -> Document | None:
    from beatneat.application.companion_files import CompanionFileError
    from beatneat.application.filename_playlist_recovery import guard_rename_paths
    from beatneat.application.folder_image_owners import (
        recovered_cover_notes,
        returning_cover_notes,
    )
    from beatneat.application.mutation_plan import CompanionMove, PathIdentity
    from beatneat.db.rename_batches import move_for

    page = move_for(service.session_factory, operation_id)
    if page is None:
        return None
    mover = core.MoveWithoutCopy(service.session_factory)
    check = mover.check_undo(operation_id)
    if not check.ok:
        raise FilenameRenameError(check.message or "Check the moved songs before Undo.")
    members = page["move"]["members"]
    songs = {Path(m["source"]): Path(m["target"]) for m in members if m["kind"] == "song"}
    companions = []
    for item in members:
        if item["kind"] == "song":
            continue
        ident = item["identity"]
        companions.append(
            CompanionMove(
                PathIdentity(
                    Path(item["source"]),
                    ident["size_bytes"],
                    ident["modified_ns"],
                    page["hashes"][str(item["ordinal"])],
                ),
                Path(item["target"]),
                shared_folder=True,
            )
        )
    try:
        notes = returning_cover_notes(songs, companions)
    except CompanionFileError as exc:
        raise FilenameRenameError(str(exc)) from exc
    # Songs of the album that arrived since stay behind without the cover that goes back.
    notes += tuple(note.message for note in recovered_cover_notes(songs, companions))
    if preview:
        return dict(
            operation_id=operation_id,
            move_without_copy=True,
            restored_paths=list(map(str, songs)),
            restored_companion_paths=[str(c.source.path) for c in companions],
            folder_image_notes=list(notes),
        )
    guard_rename_paths(
        service.session_factory,
        (Path(m[k]) for m in members for k in ("source", "target")),
        FilenameRenameError,
    )
    targets = list(songs.values())
    service.require_tags_read_by_navidrome(targets)
    with service._plex_playlists().scope(targets, operation_kind="library.rename.undo") as carry:
        if before_undo is not None:
            before_undo()
        result = mover.undo(operation_id, undo_id=uuid4().hex)
        if result.outcome != "committed":
            raise FilenameRenameError(result.message or "Undo stopped. Check Recovery attention.")
        for source, target in songs.items():
            carry.moved(target, source)
    outcome: Document = dict(
        operation_id=result.operation_id,
        parent_operation_id=operation_id,
        restored_count=len(songs),
        move_without_copy=True,
        **({"folder_image_notes": list(notes)} if notes else {}),
    )
    if synchronize_plex:
        outcome.update(
            service._plex_after_rename(
                [(target, source) for source, target in songs.items()], origin="library.rename.undo"
            )
        )
    carry_summary = carry.summary()
    if carry_summary is not None:
        outcome["playlist_carry"] = carry_summary
    return outcome
