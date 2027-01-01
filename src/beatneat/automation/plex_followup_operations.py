"""The automatic Plex follow-up, for calling clients (0.9.7).

* ``plex.followup.get``: what the follow-up still waits for, and for each file that needs you
  the reason in the words its sync gave (the same words the desktop's "Plex wasn't updated"
  banner and Activity show) and the steps that can work; the Plex artists kept.
* ``plex.followup.keep_artist``: keep the artist Plex lists a file under (an artist difference
  BeatNeat leaves): the follow-up stops asking about it. No file and nothing in Plex changes.
* ``plex.followup.reopen``: the Undo of a keep; the follow-up asks about the file again.

The follow-up belongs to one configured Plex library (``plex-followup-<profile>`` and
``plex-attention-<profile>``); it exists only while Plex is synchronized automatically.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final
from uuid import uuid4

from beatneat.application.plex_attention import (
    AttentionNote,
    keep_artists,
    notes_for,
    reopen_artists,
    unfinished_note,
)
from beatneat.application.plex_followup import (
    MAX_NIGHTLY_ATTEMPTS,
    automatic_plex_profile,
    merge_followup_scopes,
    restrict_followup_scope,
)
from beatneat.db.plex_followup_repository import (
    PlexAttentionDocument,
    PlexAttentionRepository,
    PlexFollowUpCheckpoint,
    PlexFollowUpRepository,
    PlexFollowUpScope,
    PlexKeptArtist,
)
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore
from beatneat.filesystem.path_identity import library_key

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

MAX_FOLLOWUP_PATHS: Final = 1_000
NOT_AUTOMATIC: Final = (
    "Plex is not synchronized automatically with a complete setup, so there is no Plex follow-up."
)


def note_document(note: AttentionNote, *, overnight_checks: int = 0) -> dict[str, Any]:
    document: dict[str, Any] = {
        "path": str(note.path),
        "kind": note.kind,
        "message": note.message,
        "steps": list(note.steps),
    }
    if note.plex_artist:
        document["plex_artist"] = note.plex_artist
    if note.expected_album_artist:
        document["expected_album_artist"] = note.expected_album_artist
    if note.other_fields:
        document["other_fields"] = list(note.other_fields)
    if overnight_checks:
        document["overnight_checks"] = overnight_checks
    return document


def kept_document(entry: PlexKeptArtist) -> dict[str, Any]:
    return {
        "path": str(entry.path),
        "plex_artist": entry.plex_artist,
        "expected_album_artist": entry.expected_album_artist,
        "message": entry.message,
        "kept_at": entry.kept_at.isoformat(),
    }


def keep_activity_message(paths: Sequence[Path], kept: Sequence[PlexKeptArtist]) -> str:
    """The Activity row of a keep: which file, which artist, what changes (nothing in Plex)."""

    if len(paths) == 1 and kept:
        return (
            f"Kept the artist Plex lists {paths[0].name} under (\u201c{kept[0].plex_artist}\u201d"
            "). The Plex follow-up stops asking about it; no file or Plex item changed."
        )
    return (
        f"Kept the artist Plex lists {len(paths):,} files under. The Plex follow-up stops "
        "asking about them; no file or Plex item changed."
    )


def reopen_activity_message(paths: Sequence[Path]) -> str:
    if len(paths) == 1:
        return f"The Plex follow-up asks about the artist of {paths[0].name} again."
    return f"The Plex follow-up asks about the artist of {len(paths):,} files again."


class PlexFollowUpOperations:
    def __init__(self, service: AutomationService) -> None:
        self._service = service

    def _profile(self) -> str | None:
        return automatic_plex_profile(self._service._settings())

    def _required_profile(self) -> str:
        profile = self._profile()
        if profile is None:
            raise ValueError(NOT_AUTOMATIC)
        return profile

    @staticmethod
    def _paths(paths: Sequence[Path]) -> tuple[Path, ...]:
        chosen = tuple(dict.fromkeys(Path(path) for path in paths))
        if not chosen:
            raise ValueError("Name at least one file.")
        if len(chosen) > MAX_FOLLOWUP_PATHS:
            raise ValueError(f"Name at most {MAX_FOLLOWUP_PATHS:,} files.")
        if any(not path.is_absolute() for path in chosen):
            raise ValueError("Each path must be absolute.")
        return chosen

    def get(self, *, limit: int = 500) -> dict[str, Any]:
        if not 1 <= limit <= MAX_FOLLOWUP_PATHS:
            raise ValueError(f"limit must be between 1 and {MAX_FOLLOWUP_PATHS:,}.")
        from beatneat.automation.plex_preparation import report
        from beatneat.db.plex_preparation import pending_songs, preparation_profile

        prepared = preparation_profile(self._service._settings())
        if prepared is not None:
            pending = pending_songs(self._service.session_factory, prepared)
            if pending is not None:
                return report(pending[1], limit)
        profile = self._profile()
        if profile is None:
            return {
                "status": "not_automatic",
                "message": NOT_AUTOMATIC,
                "waiting_count": 0,
                "paused": False,
                "needs_you_count": 0,
                "needs_you": [],
                "kept_count": 0,
                "kept": [],
            }
        factory = self._service.session_factory
        state = PlexFollowUpRepository(factory).load(profile) or PlexFollowUpCheckpoint()
        document = PlexAttentionRepository(factory).load(profile) or PlexAttentionDocument()
        failed = () if state.failed is None else state.failed.paths
        notes = notes_for(document, failed)
        checks = {library_key(entry.path): entry.attempts for entry in state.nightly_retries}
        waiting = {
            library_key(path)
            for scope in (*state.pending, *(() if state.paused is None else (state.paused,)))
            for path in scope.paths
        }
        return {
            "status": "needs_you" if failed else "waiting" if waiting else "clear",
            "waiting_count": len(waiting),
            "paused": state.paused is not None,
            "needs_you_count": len(failed),
            "needs_you": [
                note_document(
                    notes.get(path) or unfinished_note(path),
                    overnight_checks=checks.get(library_key(path), 0),
                )
                for path in failed[:limit]
            ],
            "overnight_needs_you_count": sum(
                attempts >= MAX_NIGHTLY_ATTEMPTS for attempts in checks.values()
            ),
            "kept_count": len(document.kept),
            "kept": [kept_document(entry) for entry in document.kept[-limit:]],
        }

    def keep_artist(self, paths: Sequence[Path]) -> dict[str, Any]:
        chosen = self._paths(paths)
        profile = self._required_profile()
        now = datetime.now(UTC)
        outcome: dict[str, Any] = {}

        def change(
            state: PlexFollowUpCheckpoint, document: PlexAttentionDocument
        ) -> tuple[PlexFollowUpCheckpoint, PlexAttentionDocument]:
            failed = () if state.failed is None else state.failed.paths
            updated, kept, skipped = keep_artists(
                document, notes_for(document, failed), chosen, now
            )
            done = {library_key(path) for path in kept}
            outcome.update(
                kept=kept,
                skipped=skipped,
                entries=tuple(entry for entry in updated.kept if library_key(entry.path) in done),
            )
            if not kept:
                return state, document
            remaining = tuple(path for path in failed if library_key(path) not in done)
            return (
                state.model_copy(
                    update={
                        "failed": (
                            None
                            if state.failed is None
                            else restrict_followup_scope(state.failed, remaining)
                        ),
                        "nightly_retries": tuple(
                            entry
                            for entry in state.nightly_retries
                            if library_key(entry.path) not in done
                        ),
                    }
                ),
                updated,
            )

        PlexAttentionRepository(self._service.session_factory).update_with_followup(profile, change)
        kept: tuple[Path, ...] = outcome["kept"]
        skipped: dict[Path, str] = outcome["skipped"]
        if kept:
            WorkflowActivityEventStore(self._service.session_factory).append(
                operation_kind="plex_sync",
                event_type="COMPLETED",
                operation_id=uuid4().hex,
                source_path=kept[0] if len(kept) == 1 else f"{len(kept):,} Plex library tracks",
                message=keep_activity_message(kept, outcome["entries"]),
            )
        return {
            "status": "kept" if kept else "unchanged",
            "kept_count": len(kept),
            "kept": [str(path) for path in kept],
            "skipped": [{"path": str(path), "reason": reason} for path, reason in skipped.items()],
            "undo": (
                {"operation": "plex.followup.reopen", "paths": [str(path) for path in kept]}
                if kept
                else None
            ),
        }

    def reopen(self, paths: Sequence[Path]) -> dict[str, Any]:
        chosen = self._paths(paths)
        profile = self._required_profile()
        outcome: dict[str, tuple[AttentionNote, ...]] = {}

        def change(
            state: PlexFollowUpCheckpoint, document: PlexAttentionDocument
        ) -> tuple[PlexFollowUpCheckpoint, PlexAttentionDocument]:
            updated, reopened = reopen_artists(document, chosen)
            outcome["reopened"] = reopened
            if not reopened:
                return state, document
            again = PlexFollowUpScope(
                paths=tuple(note.path for note in reopened), scan_required=False
            )
            failed = merge_followup_scopes(
                tuple(scope for scope in (state.failed, again) if scope is not None)
            )
            return state.model_copy(update={"failed": failed}), updated

        PlexAttentionRepository(self._service.session_factory).update_with_followup(profile, change)
        reopened = tuple(note.path for note in outcome["reopened"])
        found = {library_key(path) for path in reopened}
        if reopened:
            WorkflowActivityEventStore(self._service.session_factory).append(
                operation_kind="plex_sync",
                event_type="COMPLETED",
                operation_id=uuid4().hex,
                source_path=(
                    reopened[0] if len(reopened) == 1 else f"{len(reopened):,} Plex library tracks"
                ),
                message=reopen_activity_message(reopened),
            )
        return {
            "status": "reopened" if reopened else "unchanged",
            "reopened_count": len(reopened),
            "reopened": [str(path) for path in reopened],
            "skipped": [
                {"path": str(path), "reason": "Plex's artist was not kept for this file."}
                for path in chosen
                if library_key(path) not in found
            ],
        }
