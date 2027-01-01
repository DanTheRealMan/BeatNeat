"""Trimming the start and end of songs: preview, execute and Undo (0.9.1).

``audio.trim.preview``, ``audio.trim.execute`` and ``audio.trim.undo`` take the cuts a person
chose (or the finder proposed) as trim requests. They add no transaction of their own: each file
goes through the lossless repairs' (``automation/audio_repair_operations``), as one more kind of
entry, ``edge_trim``, in the same journal:

The trimmed copy is made beside the song and proven, the original goes to the backup folder, and the
copy takes the song's place (``automation/media_repairs``, also for a stop in the middle and for
Undo). The song keeps its path, so Plex keeps its item with its rating, plays and playlist entries;
the Library row gets a new length, fingerprint and audit and keeps an approval
(``db/trimmed_audio``).

Nothing here runs by itself: Full Auto never trims.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from beatneat.application import audio_trim
from beatneat.application.filename_playlist_recovery import guard_rename_paths
from beatneat.application.mutation_plan import keep_artist_list_version
from beatneat.audio.audio_trim import AudioTrimError
from beatneat.automation.audio_repair_operations import (
    AudioRepairOperations,
    StageError,
)
from beatneat.automation.leveling_review import GONE
from beatneat.automation.recovery_transaction import words
from beatneat.db.plex_repair_journal import JournalEntry, validate_hex_id
from beatneat.db.repositories import InventoryRepository
from beatneat.db.trimmed_audio import approval_would_go
from beatneat.domain.audio_trim import TrimRequest
from beatneat.domain.not_in_library import NO_RECORD
from beatneat.domain.pipeline import ReviewState

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

_MISSING: Final = {
    "no_backup_directory": "Choose a backup folder in Settings first.",
    "ffmpeg_unavailable": "ffmpeg is not installed. A trim is checked by decoding both files.",
}


class AudioTrimOperations:
    """``audio.trim.*`` (see the module)."""

    def __init__(self, service: AutomationService) -> None:
        self._service = service
        self._repairs = AudioRepairOperations(service)

    def preview(
        self,
        requests: Sequence[object],
        *,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        """What each cut does, bound into a confirmation id; nothing is written.

        0.9.10: every song is decoded whole, so it counts them and stops between two; a stopped
        check has nothing to confirm."""

        if not requests:
            raise ValueError("Choose at least one song to trim.")
        planned = [
            request if isinstance(request, TrimRequest) else TrimRequest.from_document(request)
            for request in requests
        ]
        found = self._service._library_records(
            [Path(request.path) for request in planned], maximum=None
        )
        backup, ffmpeg = self._repairs._backup(), self._repairs._ffmpeg()
        folders = audio_trim.FolderNotes()
        done = _Finished(self._repairs)
        settings = self._service._settings()
        items: list[dict[str, Any]] = []
        for number, (request, (asked, record)) in enumerate(zip(planned, found, strict=True)):
            path = asked if record is None else Path(record.path)
            if progress is not None:
                progress(number, len(found), path.name)
            if is_cancelled is not None and is_cancelled():
                return {
                    "kind": audio_trim.KIND,
                    "items": items,
                    "confirmation_id": None,
                    "removed_seconds": 0.0,
                    "cancelled": True,
                }
            if record is None:  # 0.9.10: it was renamed or moved since; the others go on
                items.append(
                    {
                        "path": str(path),
                        "kind": audio_trim.KIND,
                        "status": "refused",
                        "reason": "not_in_library",
                        "error": GONE,
                    }
                )
                continue
            item = audio_trim.preview_item(
                request,
                path,
                folders,
                keep_artist_list_version=keep_artist_list_version(path, settings),
            )
            if item.get("reason") == "changed_since_plan" and done.already(request, path, item):
                item = {
                    "path": str(path),
                    "kind": audio_trim.KIND,
                    "status": "not_needed",
                    "reason": "already_trimmed",
                }
            if item["status"] == "ready":
                try:
                    guard_rename_paths(self._service.session_factory, (path,))
                except ValueError as error:
                    item.update(status="refused", reason="open_operation", error=str(error))
            self._repairs._prerequisites(item, backup, ffmpeg)
            if "error" not in item and item.get("reason") in _MISSING:
                item["error"] = _MISSING[item["reason"]]
            if item["status"] == "ready" and (note := self._library_note(path)) is not None:
                item["library_note"] = note
            items.append(item)
        if progress is not None:
            progress(len(found), len(found), "done")
        bound = {
            "flac_compression_level": settings.flac_compression_level,
        }
        result = self._repairs._previewed("edge_trim", items, bound, backup, ffmpeg)
        ready = [item for item in items if item["status"] == "ready"]
        result["removed_seconds"] = round(
            sum(
                item["removed"]["start_seconds"] + item["removed"]["end_seconds"] for item in ready
            ),
            3,
        )
        return result

    def _library_note(self, path: Path) -> str | None:
        """What the cut costs the song in Review, in plain words."""

        factory = self._service.session_factory
        with factory() as session:
            record = InventoryRepository(session).get_by_path(path)
        if record is not None and record.review_state == ReviewState.REQUIRED:
            return (
                "Its proposal in Review was made from the old audio. BeatNeat makes a new one "
                "when you identify the song again."
            )
        if approval_would_go(factory, path):
            return (
                "The file changed after its approval in Review, so the approval does not stay. "
                "Approve it again after the trim."
            )
        return None

    def execute(
        self,
        requests: Sequence[object],
        *,
        confirmation_id: str,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        """Trim each ready file of an unchanged preview, one complete file at a time."""

        current = self.preview(requests)
        result = self._repairs._execute(
            current, confirmation_id, self._stage, is_cancelled, progress
        )
        notes = {item["path"]: item.get("library_note") for item in current["items"]}
        for done in result["results"]:
            if done["state"] == "REPAIRED" and notes.get(done["path"]):
                done["library_note"] = notes[done["path"]]
        result["undo"] = {
            "operation": "audio.trim.undo",
            "arguments": {"run_id": result["run_id"]},
        }
        return result

    def _stage(self, path: Path, staged: Path, item: Mapping[str, Any]) -> dict[str, Any]:
        ffmpeg = self._repairs._ffmpeg()
        if ffmpeg is None:
            raise StageError("ffmpeg is not available.", code="ffmpeg_unavailable")
        try:
            settings = self._service._settings()
            return audio_trim.stage_trim(
                path,
                staged,
                item,
                ffmpeg=ffmpeg,
                compression_level=int(settings.flac_compression_level),
                keep_artist_list_version=keep_artist_list_version(path, settings),
            )
        except AudioTrimError as error:
            raise StageError(str(error), code=error.code, details=error.details) from error
        except Exception as error:  # one odd file never stops the songs after it
            raise StageError(f"The trim failed. {words(error)}", code="trim_failed") from error

    def undo(
        self,
        *,
        repair_ids: Sequence[str] | None = None,
        run_id: str | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        """Put trimmed songs back to their original bytes. Other repairs are not touched. A stop
        comes between songs, and another Undo takes the rest."""

        if (not repair_ids) == (run_id is None):
            raise ValueError("Name repair_ids or a run_id.")
        journal = self._repairs._journal()
        entries: list[JournalEntry] = []
        if run_id is not None:
            validate_hex_id(run_id, "A run id")
            entries = list(journal.run_entries(run_id))
        else:
            for value in repair_ids or ():
                validate_hex_id(value, "A trim's id")
                if (found := journal.entry(value)) is not None:
                    entries.append(found)
        if not entries or any(entry.started.get("kind") != audio_trim.KIND for entry in entries):
            raise ValueError(NO_RECORD)
        return self._repairs.undo(
            repair_ids=repair_ids, run_id=run_id, is_cancelled=is_cancelled, progress=progress
        )


class _Finished:
    """The trims this journal finished, read once and only when a planned file has changed."""

    def __init__(self, repairs: AudioRepairOperations) -> None:
        self._repairs = repairs
        self._entries: tuple[JournalEntry, ...] | None = None

    def already(self, request: TrimRequest, path: Path, item: Mapping[str, Any]) -> bool:
        """The file is what this very request made of it (a run that goes on after a stop)."""

        if self._entries is None:
            self._entries = tuple(
                entry
                for entry in self._repairs._journal().list_recent(limit=5_000, states=("REPAIRED",))
                if entry.started.get("kind") == audio_trim.KIND
            )
        for entry in self._entries:
            plan = entry.started.get("plan")
            if (
                entry.scope == str(path)
                and entry.outcome.get("sha256") == item.get("sha256")
                and isinstance(plan, Mapping)
                and plan.get("request") == request.document()
            ):
                return True
        return False


__all__ = ["AudioTrimOperations"]
