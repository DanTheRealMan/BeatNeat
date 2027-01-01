"""Repair files: the four audio repairs and the opt-in Windows Hidden mark check.

Hidden songs delegates to the in-place transaction in hidden_repair. For visible songs use the
repairs that fit its format, in the order Apply uses (``REPAIR_ORDER``): the cut-short last frame
and the playing-time header of an MP3, the FLAC repair, and the size field of an MP4. The older
operations of the four stay as they are.

* **The preview** changes nothing. An MP3 can need two repairs. The second one is then planned on
  a temporary copy that already has the first one, so the person confirms what will really run.
* **A repair that may lose audio** needs a choice of its own per song (``accept_possible_loss``).
  Until then the whole song is left out.
* **The confirmation** binds the files, each repair, the settings and each song's newest repair
  receipts. So it works once, and any change refuses it.
* **Each repair** is the existing transaction with its own backup and receipt. A stop, or a repair
  that fails, leaves the repairs before it finished: the song is whole at every step.
* **The Library** follows an MP3's trim before its header is repaired, also when an earlier run made
  the trim. Else the song would be a new one to the Library, without its approval and research.
* **Undo** takes the receipts, newest first, each through its existing Undo. When a newer repair of
  a song cannot be undone, its older ones stay too.
"""

from __future__ import annotations

import hashlib
import json
import time
import uuid
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import batched
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Any, Final

from beatneat.application import hidden_songs, run_capacity
from beatneat.application.batch_reads import ordered_reads
from beatneat.application.frame_trim_receipts import active_intent
from beatneat.application.song_turns import song_key as _song
from beatneat.application.truncated_frame_repair import locate_truncated_final_frame
from beatneat.audio.media import MP4_MEDIA_SUFFIXES
from beatneat.automation import hidden_repair
from beatneat.automation.apply_repairs import UNDO_OPERATIONS as AUDIO_UNDO
from beatneat.automation.apply_repairs import _read_tail
from beatneat.automation.audio_repair_operations import accepted_paths, flac_may_lose_audio
from beatneat.automation.media_repairs import _UNFINISHED, _one_at_a_time
from beatneat.automation.recovery_transaction import is_write_protected, words
from beatneat.db.audio_repair_repository import (
    DONE,
    ROLLED_BACK,
    AudioRepairReceipt,
    AudioRepairRepository,
)
from beatneat.db.plex_repair_journal import validate_hex_id
from beatneat.db.repositories import normalize_path
from beatneat.domain.apply_damage import REPAIR_ORDER, TOOL_NAMES, RepairKind
from beatneat.media_reads import read_song_bytes

if TYPE_CHECKING:
    from beatneat.automation.audio_repair_operations import Stage
    from beatneat.automation.service import AutomationService

type Progress = Callable[[int, int, str], None]
type Cancelled = Callable[[], bool]

REPAIR_FILES_PREVIEW: Final = "audio.repair_files.preview"
REPAIR_FILES_EXECUTE: Final = "audio.repair_files.execute"
REPAIR_FILES_UNDO: Final = "audio.repair_files.undo"
# A second start of one confirmation: this one writes nothing, the first one goes on.
ALREADY_RUNNING: Final = "This confirmation is already being carried out."
# Apply also converts MPEG Layer II, which is no repair: it is lossy and has its own operation.
KINDS: Final[tuple[RepairKind, ...]] = tuple(
    kind for kind in REPAIR_ORDER if kind != "mp2_conversion"
)

# Hidden songs is deliberately absent from the audio defaults and Integrity check.
_CHECKS: Final[tuple[str, ...]] = (*KINDS, hidden_repair.KIND)
_LABELS: Final[dict[str, str]] = {
    **dict(TOOL_NAMES.items()),
    hidden_repair.KIND: hidden_repair.LABEL,
}
UNDO_OPERATIONS: Final[dict[str, str]] = {
    **dict(AUDIO_UNDO.items()),
    hidden_repair.KIND: "audio.lossless_repairs.undo",
}

# What an item of the older previews says of the file, not of the repair.
_OF_THE_FILE: Final = ("size_bytes", "modified_time_ns", "sha256")
_PROTECTED: Final = "This song is write-protected. Remove the protection, then check again."
_AGAIN: Final = "Check them again."
_LIBRARY_BEHIND: Final = (
    "The Library could not follow the first repair yet. Start BeatNeat again, then repair the "
    "rest of this song."
)
_NEWER_FIRST: Final = (
    "A newer repair of this song could not be undone, so this one stays. Undo the newer one first."
)


def repairs_for(path: Path) -> tuple[RepairKind, ...]:
    """The repairs that fit the file's format, in the order they run."""

    suffix = path.suffix.casefold()
    if suffix == ".mp3":
        return ("final_frames", "duration_header")
    if suffix == ".flac":
        return ("flac_rebuild",)
    return ("mp4_container",) if suffix in MP4_MEDIA_SUFFIXES else ()


@dataclass(frozen=True, slots=True)
class _Recorded:
    """One receipt of a repair, from either journal."""

    operation_id: str
    kind: str
    path: Path
    at: datetime
    undone: bool


@dataclass(frozen=True, slots=True)
class JournaledRepair:
    """What a journal holds of one repair. ``state``: ``repaired``, ``unfinished``, ``failed`` (the
    song is as it was) or ``undone``."""

    operation_id: str
    kind: str
    path: str
    state: str
    at: datetime


def trim_id(run_id: str, path: Path) -> str:
    """The receipt's id of the trim that one run makes of one song: the receipt has no field for
    the run, so its id says it."""

    return uuid.uuid5(uuid.UUID(run_id), normalize_path(path)).hex


def journaled_repairs(
    service: AutomationService, paths: Sequence[Path], *, run_id: str | None = None
) -> dict[str, JournaledRepair]:
    """0.9.10: every repair of these songs that a journal holds, by operation id; with ``run_id``
    only those of that run. So a window that lost the answer of the program that writes knows what
    its own request really wrote. It only reads."""

    with service.session_factory() as session:
        trims = AudioRepairRepository(session).list_for_paths(paths)
    if run_id is not None:
        trims = tuple(trim for trim in trims if trim.operation_id == trim_id(run_id, trim.path))
    found = [
        JournaledRepair(
            trim.operation_id,
            "final_frames",
            str(trim.path),
            # One that was rolled back has an ``undone_at``, too.
            "failed"
            if trim.state == ROLLED_BACK
            else "undone"
            if trim.undone_at is not None
            else "repaired"
            if trim.state == DONE
            else "unfinished",
            _aware(datetime.fromisoformat(trim.created_at)),
        )
        for trim in trims
    ]
    journal: Any = service._audio_repairs()._journal()
    for entry in journal.scope_entries([str(path) for path in paths]):
        if run_id not in (None, entry.run_id):
            continue
        # A failed Undo leaves the repair as it was.
        state = {"UNDONE": "undone", "UNDO_FAILED": "repaired"}.get(entry.state)
        found.append(
            JournaledRepair(
                entry.entry_id,
                str(entry.started.get("kind")),
                entry.scope,
                state or _state(entry.state),
                _aware(entry.started_at),
            )
        )
    return {repair.operation_id: repair for repair in found if repair.kind in _CHECKS}


def repaired_since(
    journaled: Mapping[str, JournaledRepair], operation_ids: Collection[str]
) -> dict[str, bool | None]:
    """0.9.10: for each of these undone repairs, whether its song was repaired once more since, by
    another window for example. None: a later repair is unfinished, or this one isn't in the
    journals (``journaled_repairs`` of the songs), so nobody knows."""

    others: dict[str, list[JournaledRepair]] = {}
    for repair in journaled.values():
        if repair.operation_id not in operation_ids:
            others.setdefault(normalize_path(Path(repair.path)), []).append(repair)
    told: dict[str, bool | None] = {}
    for operation_id in operation_ids:
        if (mine := journaled.get(operation_id)) is None:
            told[operation_id] = None
            continue
        same_song = others.get(normalize_path(Path(mine.path)), ())
        later = {repair.state for repair in same_song if repair.at >= mine.at}
        told[operation_id] = (
            True if "repaired" in later else None if "unfinished" in later else False
        )
    return told


class RepairFiles:
    """``audio.repair_files.preview``, ``.execute`` and ``.undo`` (see the module)."""

    def __init__(self, service: AutomationService) -> None:
        self._service = service
        self._ops: Any = service._audio_repairs()

    # -- the preview -------------------------------------------------------------------------------

    def check(
        self,
        paths: Sequence[Path],
        repairs: Sequence[str],
        *,
        workers: int,
        is_cancelled: Cancelled,
    ) -> Iterator[dict[str, Any]]:
        """Read the preview evidence in order without making a plan or a confirmation."""
        from beatneat.application.repair_candidates import still_in_library

        kinds = tuple(kind for kind in KINDS if kind in repairs)
        if not repairs or not set(repairs) <= set(_CHECKS):
            raise ValueError(f"Choose repairs from {', '.join(_CHECKS)}.")
        backup, ffmpeg = self._ops._backup(), self._ops._ffmpeg()

        def read(entry: tuple[Path, Any | None]) -> dict[str, Any]:
            path, record = entry
            reason, detail = "not_in_library", ""
            if record is not None:
                try:
                    return self._file(Path(record.path), kinds, backup, ffmpeg, accepted=False)
                except (OSError, ValueError) as error:
                    detail = str(error)
                    if path in still_in_library(self._service.session_factory, [path]):
                        reason = "unreadable"
            step = {"kind": "", "status": "refused", "reason": reason, "error": detail}
            return {"path": str(path), "status": "refused", "reason": reason, "repairs": [step]}

        def look(some: Sequence[Path]) -> Iterator[dict[str, Any]]:
            records = self._service._library_records(some, maximum=None)
            return ordered_reads(
                read, records, workers=workers, thread_name_prefix="repair-files", stop=is_cancelled
            )

        if hidden_repair.KIND in repairs:
            yield from hidden_repair.check(
                self._service.session_factory,
                paths,
                is_cancelled,
                audio=look if kinds else None,
            )
            return
        for batch in batched(paths, 500):
            if is_cancelled():
                break
            yield from look(batch)

    def preview(
        self,
        paths: Sequence[Path],
        *,
        repairs: Sequence[str] | None = None,
        accept_possible_loss: Sequence[Path] = (),
        is_cancelled: Cancelled | None = None,
        progress: Progress | None = None,
        dated: bool = True,
    ) -> dict[str, Any]:
        """Each song's repairs in the order they run, bound into one confirmation. A cancelled
        look has no confirmation and says ``cancelled``. It reads each song whole, so it counts
        them (0.9.10). ``dated``: a hidden song's day is for a person to read. The confirmation
        doesn't hold it."""

        kinds = KINDS if repairs is None else tuple(kind for kind in KINDS if kind in repairs)
        if repairs is not None and (not repairs or not set(repairs) <= set(_CHECKS)):
            raise ValueError(f"Choose repairs from {', '.join(_CHECKS)}.")
        hidden = repairs is not None and hidden_repair.KIND in repairs
        records = self._service._inventory_records([Path(path) for path in paths], maximum=None)
        files = [Path(record.path) for record in records]
        del records
        chosen = accepted_paths(accept_possible_loss, files)
        backup, ffmpeg = self._ops._backup(), self._ops._ffmpeg()
        items: list[dict[str, Any]] = []

        def audio(path: Path) -> dict[str, Any]:
            return self._file(path, kinds, backup, ffmpeg, accepted=normalize_path(path) in chosen)

        marked = (
            hidden_repair.check(
                self._service.session_factory,
                files,
                is_cancelled or (lambda: False),
                audio=(lambda some: map(audio, some)) if kinds else None,
                dated=dated,
            )
            if hidden
            else None
        )
        for number, path in enumerate(files):
            if is_cancelled is not None and is_cancelled():
                break
            if progress is not None:
                progress(number, len(files), path.name)
            item = next(marked, None) if marked is not None else audio(path)
            if item is None:
                break
            items.append(item)
        if progress is not None and len(items) == len(files):
            progress(len(files), len(files), "done")
        settings = self._service._settings()
        bound: dict[str, Any] = {
            "repairs": [*kinds, hidden_repair.KIND] if hidden else list(kinds),
            "flac_compression_level": settings.flac_compression_level,
            "backup_strategy": settings.backup_strategy,
            "backup_folder": None if backup is None else str(backup),
        }
        ready = [item for item in items if item["status"] == "ready"]
        cancelled = len(items) < len(files)
        go = bool(ready) and not cancelled
        capacity = self._room(ready, backup)
        room = run_capacity.proposal(backup, capacity) if go and backup and capacity else None
        if room:
            bound["room"] = room
        from beatneat.automation.serialization import jsonable

        return {
            "items": items,
            **(
                {"message": hidden_repair.WINDOWS_ONLY}
                if hidden and not hidden_songs.WINDOWS
                else {}
            ),
            "count": len(items),
            "ready_count": len(ready),
            "needs_choice_count": sum(item["status"] == "needs_choice" for item in items),
            "repair_count": sum(len(_ready(item)) for item in ready),
            "settings": bound,
            "ffmpeg": bool(ffmpeg),
            "recovery_capacity": jsonable(capacity) if capacity else None,
            **run_capacity.confirmation_fields(self._confirm(ready, bound) if go else None, room),
            "executable": go,
            "media_changed": False,
            **({"cancelled": True} if cancelled else {}),
        }

    def _room(self, ready: Sequence[Mapping[str, Any]], backup: Path | None) -> Any:
        count, size = _planned(ready)
        if not count or backup is None:
            return None
        return self._service._recovery_capacity(
            backup, planned_file_count=count, planned_bytes=size, reserve=False
        )

    def fitting_repairs(self, path: Path) -> tuple[str, ...]:
        """Read the same evidence as a preview, without creating a plan or granting a write."""
        item = self._file(path, KINDS, None, self._ops._ffmpeg(), accepted=False, inspect_only=True)
        steps = item["repairs"]
        if any(
            step.get("reason")
            in {"unreadable", "changed_while_read", "ffmpeg_unavailable", "ffmpeg_missing"}
            for step in steps
        ):
            raise ValueError("Could not check for a repair.")
        return tuple(step["kind"] for step in steps if step["status"] in {"ready", "needs_choice"})

    def _file(
        self,
        path: Path,
        kinds: Sequence[RepairKind],
        backup: Path | None,
        ffmpeg: str | None,
        *,
        accepted: bool,
        inspect_only: bool = False,
    ) -> dict[str, Any]:
        fitting = repairs_for(path)
        wanted = [kind for kind in fitting if kind in kinds]
        file: dict[str, Any] = {"path": str(path)}
        if not wanted:
            reason = "repair_not_chosen" if fitting else "no_repair_for_format"
            return {**file, "status": "skipped", "reason": reason, "repairs": []}
        steps: list[dict[str, Any]] = []
        trimmed: bytes | None = None
        for kind in wanted:
            if kind == "final_frames":
                item, trimmed = self._trim_item(path)
            elif trimmed is not None:
                item = self._header_after_trim(path, trimmed)
            else:
                item = self._look(kind, path, ffmpeg)
            if (
                not inspect_only
                and kind == "final_frames"
                and item["status"] == "ready"
                and backup is None
            ):
                item.update(status="refused", reason="no_backup_directory")
            elif not inspect_only and kind != "final_frames":
                self._ops._prerequisites(item, backup, ffmpeg)
            if not (kind == "duration_header" and trimmed is not None):
                file.update({name: item[name] for name in _OF_THE_FILE if name in item})
            left_out = ("path", "kind", *_OF_THE_FILE)
            told = {name: value for name, value in item.items() if name not in left_out}
            steps.append({"kind": kind, "label": TOOL_NAMES[kind], **told})
        if (
            not inspect_only
            and any(step["status"] == "ready" for step in steps)
            and is_write_protected(path)
        ):
            for step in steps:
                if step["status"] == "ready":
                    step.update(status="refused", reason="write_protected", error=_PROTECTED)
        lossy = [step for step in steps if step["status"] == "ready" and _may_lose_audio(step)]
        for step in lossy:
            step["may_lose_audio"] = True
            if not accepted:
                step.update(status="needs_choice", reason="may_lose_audio")
        file.update(_summary(steps), repairs=steps)
        if accepted and not lossy and file["status"] != "not_needed":
            raise ValueError(f"The songs with possible audio loss have changed. {_AGAIN}")
        return file

    def _look(self, kind: RepairKind, path: Path, ffmpeg: str | None) -> dict[str, Any]:
        """The older operation's own look at one file."""

        if kind == "duration_header":
            return dict(self._ops._duration_item(path, manual=True))
        if kind == "flac_rebuild":
            return dict(self._ops._flac_item(path, ffmpeg))
        return dict(self._ops._mp4_container_item(path))

    def _trim_item(self, path: Path) -> tuple[dict[str, Any], bytes | None]:
        """Whether the last frame is cut short, and then the file's bytes without it."""

        clean = {"status": "not_needed", "reason": "last_frame_complete"}
        try:
            if not path.is_file() or path.is_symlink():
                return {"status": "refused", "reason": "not_a_regular_file"}, None
            if locate_truncated_final_frame(_read_tail(path)) is None:
                return clean, None
            identity = self._ops._identity(path)
            data = read_song_bytes(path)
        except (OSError, ValueError) as error:
            return {"status": "refused", "reason": "unreadable", "error": words(error)}, None
        if hashlib.sha256(data).hexdigest() != identity["sha256"]:
            return {"status": "refused", "reason": "changed_while_read"}, None
        frame = locate_truncated_final_frame(data)
        if frame is None:
            return {**identity, **clean}, None
        trimmed = data[: frame.start] + data[frame.end :]
        plan = {
            "removed_bytes": frame.length,
            "removed_offset": frame.start,
            "after_sha256": hashlib.sha256(trimmed).hexdigest(),
        }
        return {
            **identity,
            "status": "ready",
            "action": "trim_final_frame",
            "plan": plan,
            "messages": [
                f"The last frame is cut short: its {frame.length} bytes cannot be played."
            ],
        }, trimmed

    def _header_after_trim(self, path: Path, trimmed: bytes) -> dict[str, Any]:
        """The header repair's plan for the file as the trim will leave it."""

        folder = self._service.paths.cache_dir
        try:
            folder.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(
                prefix="repair-preview-", dir=folder, ignore_cleanup_errors=True
            ) as scratch:
                copy = Path(scratch) / "song.mp3"
                copy.write_bytes(trimmed)
                item = dict(self._ops._duration_item(copy, manual=True))
                if "error" in item:
                    item["error"] = str(item["error"]).replace(str(copy), str(path))
        except OSError as error:
            item = {"status": "refused", "reason": "preview_copy_failed", "error": words(error)}
        return {**item, "after_repair": "final_frames"}

    def _confirm(self, ready: Sequence[Mapping[str, Any]], bound: Mapping[str, Any]) -> str:
        """What one preview binds. Every repair leaves a receipt, so a confirmation is good for one
        execution, also after an Undo gave a file its old bytes and time back."""

        paths = [str(item["path"]) for item in ready]
        newest = self._ops._journal().newest_sequences(paths)
        with self._service.session_factory() as session:
            repository = AudioRepairRepository(session)
            trims = [
                sorted(
                    (receipt.operation_id, receipt.state, receipt.undone_at or "")
                    for receipt in repository.list_for_path(Path(path))
                )
                for path in paths
            ]
        payload = json.dumps(
            {
                "operation": "audio.repair_files",
                "bound": bound,
                "files": [
                    {
                        "path": item["path"],
                        **{name: item[name] for name in _OF_THE_FILE},
                        "repairs": [
                            [step["kind"], step["action"], step["plan"], _may_lose_audio(step)]
                            for step in _ready(item)
                        ],
                    }
                    for item in ready
                ],
                "journal": [newest.get(path, 0) for path in paths],
                "trims": trims,
            },
            sort_keys=True,
            default=str,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    # -- the repairs -------------------------------------------------------------------------------

    def execute(
        self,
        paths: Sequence[Path],
        *,
        confirmation_id: str,
        repairs: Sequence[str] | None = None,
        accept_possible_loss: Sequence[Path] = (),
        is_cancelled: Cancelled | None = None,
        progress: Progress | None = None,
        run_id: str | None = None,
    ) -> dict[str, Any]:
        """Repair each ready song of an unchanged preview, one complete song after the other.
        ``run_id`` goes into the journals: who asked for the run finds its repairs by it."""

        run = run_id or uuid.uuid4().hex
        validate_hex_id(run, "A run id")
        current = self.preview(
            paths,
            repairs=repairs,
            accept_possible_loss=accept_possible_loss,
            is_cancelled=is_cancelled,
            dated=False,
        )
        if current.get("cancelled"):
            return _outcome([_not_started(str(path)) for path in paths], [])
        with _one_at_a_time(confirmation_id) as free:
            if not free:
                raise ValueError(ALREADY_RUNNING)
            ready = [item for item in current["items"] if item["status"] == "ready"]
            backup = self._ops._backup()
            count, size = _planned(ready)
            # The receipts may have gone on since ``current`` was made.
            if (
                not ready
                or (count and backup is None)
                or self._confirm(ready, current["settings"]) != confirmation_id
            ):
                raise ValueError(
                    f"The songs, repairs or settings differ from the preview. {_AGAIN}"
                )
            if count and backup is not None:
                with run_capacity.allowed_for_run(current["settings"].get("room")):
                    self._service._require_recovery_capacity(
                        self._service._recovery_capacity(
                            backup, planned_file_count=count, planned_bytes=size
                        )
                    )
            results: list[dict[str, Any]] = []
            for number, item in enumerate(ready):
                if is_cancelled is not None and is_cancelled():
                    results.append(_not_started(item["path"]))
                    continue
                if progress is not None:
                    progress(number, len(ready), Path(item["path"]).name)
                if is_cancelled is not None and is_cancelled():
                    results.extend(_not_started(other["path"]) for other in ready[number:])
                    break
                started = time.monotonic()
                result = self._repair_song(item, run, backup, is_cancelled)
                result["elapsed_seconds"] = round(time.monotonic() - started, 3)
                results.append(result)
            if progress is not None and not any(item.get("cancelled") for item in results):
                progress(len(ready), len(ready), "done")
        return _outcome(results, [item for item in current["items"] if item["status"] != "ready"])

    def _repair_song(
        self,
        item: Mapping[str, Any],
        run: str,
        backup: Path | None,
        is_cancelled: Cancelled | None,
    ) -> dict[str, Any]:
        """The song's repairs in order. Each one is finished, with its own backup and receipt,
        before the next begins on exactly the bytes it left."""

        path, sha256 = Path(str(item["path"])), str(item["sha256"])
        done: list[dict[str, Any]] = []
        problem, stopped = "", False
        for step in _ready(item):
            named = {"kind": step["kind"], "label": step["label"]}
            stopped = stopped or (bool(done) and is_cancelled is not None and is_cancelled())
            if stopped or problem:
                done.append({**named, "state": "not_started"})
                continue
            try:
                told = self._repair(path, item, step, sha256, run, backup)
            except Exception as error:  # nothing of this song moved; the others go on
                told = {"state": "failed", "code": "repair_failed", "error": words(error)}
            done.append({**named, **told})
            sha256 = str(told.get("after_sha256") or sha256)
            if told["state"] != "repaired":
                problem = str(told.get("error") or "The repair did not finish.")
            elif told.get("projection_pending"):
                problem = _LIBRARY_BEHIND
        states = [step["state"] for step in done]
        if all(state == "repaired" for state in states):
            state, problem = "repaired", ""
        elif stopped:
            state = "stopped"
        elif states[0] == "repaired":
            state = "partly_repaired"
        else:
            state = states[0]
        return {
            "path": str(path),
            "state": state,
            "repairs": done,
            **({"error": problem} if problem else {}),
            **({"cancelled": True} if stopped else {}),
        }

    def _repair(
        self,
        path: Path,
        item: Mapping[str, Any],
        step: Mapping[str, Any],
        sha256: str,
        run: str,
        backup: Path | None,
    ) -> dict[str, Any]:
        """One repair through its existing transaction, on a file with exactly these bytes."""

        kind = str(step["kind"])
        if kind == hidden_repair.KIND:
            planned = {**item, **step}
            told = dict(
                self._ops._alone(item, lambda: hidden_repair.repair(self._ops, planned, run))
            )
            told["operation_id"] = told.pop("repair_id", None)
            told["state"] = _state(told["state"])
        elif backup is None:  # the preview lets no other repair go on without one
            raise OSError("There is no backup folder.")
        elif kind == "final_frames":
            # The same turn and the same check for a protected file as the other repairs have.
            told = dict(
                self._ops._alone({"path": str(path)}, lambda: self._trim(path, sha256, run))
            )
            if told["state"] == "FAILED":
                told["state"] = "failed"
        else:
            if kind == "duration_header" and (owed := self._trim_owed(path)):
                raise ValueError(owed)
            planned = {"path": str(path), "kind": kind, **step}
            if step.get("after_repair"):
                planned = self._planned_again(path, step, sha256)
            else:
                planned.update({name: item[name] for name in _OF_THE_FILE})
            stages: dict[str, Stage] = {
                "duration_header": self._ops._stage_duration_header,
                "flac_rebuild": self._ops._stage_flac,
                "mp4_container": self._ops._stage_mp4_container,
            }
            told = dict(
                self._ops.repair_one(kind, planned, run=run, backup=backup, stage=stages[kind])
            )
            told["operation_id"] = told.pop("repair_id", None)
            told["state"] = _state(told["state"])
        for name in ("path", "kind"):
            told.pop(name, None)
        if told["state"] == "failed" and not told.get("undo_available"):
            told.pop("operation_id", None)  # nothing changed, so there is nothing to undo
        elif told.get("operation_id"):
            told["undo_operation"] = UNDO_OPERATIONS[step["kind"]]
        return told

    def _trim_owed(self, path: Path) -> str | None:
        """Settle an earlier trim of this song and let the Library follow it: why that is still
        owed, or None."""

        with _one_at_a_time(_song(path)) as free:
            if not free:
                return None  # the repair itself refuses a song that another one works on
            with active_intent(path):
                return self._service._unsettled_frame_trim(path)

    def _trim(self, path: Path, sha256: str, run: str) -> dict[str, Any]:
        operation_id = trim_id(run, path)  # known here, so an error cannot hide the receipt
        with self._service.session_factory() as session:
            earlier = AudioRepairRepository(session).list_for_paths([path])
        if any(trim.operation_id == operation_id for trim in earlier):
            operation_id = uuid.uuid4().hex  # a continued run trims this song once more
        try:
            item, result = self._service._repair_truncated_frame_with_result(
                path, expected_sha256=sha256, operation_id=operation_id
            )
        except Exception as error:
            if not self._may_have_trimmed(path, sha256, operation_id):
                raise
            return {
                "state": "unfinished",
                "error": words(error),
                "operation_id": operation_id,
                "undo_available": True,
            }
        told = {name: value for name, value in item.items() if name not in {"path", "outcome"}}
        if result is None or item.get("outcome") != "repaired":
            problem = str(told.pop("message", "") or "The cut-short last frame was not found.")
            # An open receipt: Undo, or the next start, settles it from its own evidence.
            state = "unfinished" if told.get("operation_id") else "failed"
            return {**told, "state": state, "error": problem}
        return {
            **told,
            "state": "repaired",
            "before_sha256": result.before_sha256,
            "after_sha256": result.after_sha256,
        }

    def _may_have_trimmed(self, path: Path, sha256: str, operation_id: str) -> bool:
        """Whether a trim that ended with an error left something to undo. Its receipt says so: it
        is written before anything moves, and is rolled back when the file is as it was."""

        try:
            with self._service.session_factory() as session:
                receipt = AudioRepairRepository(session).get(operation_id)
            return receipt is not None and receipt.state != ROLLED_BACK
        except Exception:  # the database cannot be read now; the file can
            return self._now(path) != sha256

    def _now(self, path: Path) -> str | None:
        try:
            return str(self._ops._identity(path)["sha256"])
        except (OSError, ValueError):
            return None

    def _planned_again(self, path: Path, step: Mapping[str, Any], sha256: str) -> dict[str, Any]:
        """The confirmed second repair, looked at once more on the real file."""

        planned = dict(self._ops._duration_item(path, manual=True))
        if planned.get("sha256") != sha256:
            raise ValueError(
                "The song changed after its first repair, so its second repair did not run."
            )
        if any(planned.get(name) != step[name] for name in ("status", "action", "plan")):
            raise ValueError("The second repair differs from the preview, so it did not run.")
        return planned

    # -- undo --------------------------------------------------------------------------------------

    def undo(
        self,
        operation_ids: Sequence[str],
        *,
        is_cancelled: Cancelled | None = None,
        progress: Progress | None = None,
    ) -> dict[str, Any]:
        """Undo the named repairs, newest first, each through its existing Undo."""

        if not operation_ids:
            raise ValueError("Choose at least one repair to undo.")
        if len(set(operation_ids)) != len(operation_ids):
            raise ValueError("Choose each repair only once.")
        recorded = [self._recorded(operation_id) for operation_id in operation_ids]
        recorded.sort(key=lambda repair: (repair.at, _CHECKS.index(repair.kind)), reverse=True)
        results: list[dict[str, Any]] = []
        kept: set[str] = set()  # songs with a newer repair that could not be undone
        stopped = False
        for number, repair in enumerate(recorded):
            stopped = stopped or (is_cancelled is not None and is_cancelled())
            if progress is not None and not stopped:
                progress(number, len(recorded), repair.path.name)
            song = normalize_path(repair.path)
            told: dict[str, Any]
            if stopped:
                told = {"state": "not_started"}
            elif repair.undone:
                told = {"state": "already_undone"}
            elif song in kept:
                told = {"state": "failed", "error": _NEWER_FIRST}
            else:
                told = self._undo_one(repair)
                if told["state"] == "failed":
                    kept.add(song)
            results.append(
                {
                    "operation_id": repair.operation_id,
                    "kind": repair.kind,
                    "label": _LABELS[repair.kind],
                    "path": str(repair.path),
                    **told,
                }
            )
        if progress is not None and not stopped:
            progress(len(recorded), len(recorded), "done")
        counts = _counts(results)
        undone, failed = counts.get("undone", 0), counts.get("failed", 0)
        return {
            "status": (
                "stopped"
                if stopped
                else "completed"
                if not failed
                else "partial"
                if undone
                else "refused"
            ),
            "stopped": stopped,
            "results": results,
            "count": len(results),
            "undone_count": undone,
            "already_undone_count": counts.get("already_undone", 0),
            "failed_count": failed,
            "not_started_count": counts.get("not_started", 0),
            "media_changed": undone > 0 or any(told.get("restored") for told in results),
        }

    def _recorded(self, operation_id: str) -> _Recorded:
        """The receipt of one of these repairs. Anything else refuses the whole request."""

        with self._service.session_factory() as session:
            trim: AudioRepairReceipt | None = AudioRepairRepository(session).get(operation_id)
        if trim is not None:
            # A repair that was rolled back changed nothing: there is nothing left to undo.
            over = trim.undone_at is not None or trim.state == ROLLED_BACK
            at = datetime.fromisoformat(trim.created_at)
            return _Recorded(operation_id, "final_frames", trim.path, _aware(at), over)
        entry = self._ops._journal().entry(operation_id)
        kind = None if entry is None else entry.started.get("kind")
        found = next((known for known in _CHECKS if known == kind), None)
        if entry is None or found is None:
            raise ValueError("Choose only repairs that Repair files or one of its four parts made.")
        over = entry.state in {"UNDONE", "FAILED"}
        return _Recorded(operation_id, found, Path(entry.scope), _aware(entry.started_at), over)

    def _undo_one(self, repair: _Recorded) -> dict[str, Any]:
        """One receipt's own Undo. One that fails stops no other song."""

        try:
            if repair.kind == "final_frames":
                told = self._service.undo_truncated_frame_repair(repair.operation_id)
                more = ("restored_from", "projection_pending", "message", "notice")
                return {"state": "undone", **{name: told[name] for name in more if name in told}}
            answer = self._service.undo_lossless_repairs(repair_ids=[repair.operation_id])
        except Exception as error:
            return {"state": "failed", "error": words(error)}
        (told,) = answer["results"]
        if told.get("already_undone"):
            return {"state": "already_undone"}
        # A stopped repair that its Undo found never moved the original changed nothing.
        if told["state"] == "UNDONE" or (told["state"] == "FAILED" and told.get("resumed")):
            return {"state": "undone", "message": told.get("message")}
        reason = told.get("error") or told.get("message") or "The repair could not be undone."
        # The original can be back although that could not be recorded; the next Undo records it.
        back = {"restored": True} if told.get("restored") else {}
        return {"state": "failed", "error": str(reason), **back}


def _ready(item: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [step for step in item["repairs"] if step["status"] == "ready"]


def _planned(ready: Iterable[Mapping[str, Any]]) -> tuple[int, int]:
    """How many backup copies the repairs make, and their size: one for each repair that writes a
    new file. A hidden song stays the same file."""

    sizes = [
        int(item["size_bytes"])
        for item in ready
        for step in _ready(item)
        if step["kind"] != hidden_repair.KIND
    ]
    return len(sizes), sum(sizes)


def _may_lose_audio(step: Mapping[str, Any]) -> bool:
    """Whether the repaired file can hold other audio than the person expects: an MP3 whose gaps
    may once have been audio, or a FLAC whose audio its own checksum does not confirm."""

    plan = step.get("plan") or {}
    if step["kind"] == "duration_header":
        return bool(plan.get("length_evidence") == "unknown")
    return step["kind"] == "flac_rebuild" and flac_may_lose_audio(plan)


def _summary(steps: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """The song's own status: it waits when one repair waits, and is ready when one can run."""

    for status in ("needs_choice", "ready", "refused", "not_needed", "skipped"):
        for step in steps:
            if step["status"] == status:
                told = {name: step[name] for name in ("reason", "error") if step.get(name)}
                return {"status": status, **told}
    raise AssertionError("a song without a repair is skipped before")  # pragma: no cover


def _state(journaled: str) -> str:
    """The state of a repair in plain words, from the state its journal ended in."""

    if journaled in _UNFINISHED:
        return "unfinished"
    return "repaired" if journaled == "REPAIRED" else "failed"


def _aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def _not_started(path: str) -> dict[str, Any]:
    return {"path": path, "state": "not_started", "cancelled": True, "repairs": []}


def _counts(results: Iterable[Mapping[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for result in results:
        counts[str(result["state"])] = counts.get(str(result["state"]), 0) + 1
    return counts


def _outcome(
    results: list[dict[str, Any]], not_ready: Sequence[Mapping[str, Any]]
) -> dict[str, Any]:
    """What ran, what was left out, and the receipts that Undo takes, newest first."""

    counts = _counts(results)
    receipts = [
        str(step["operation_id"])
        for result in results
        for step in result["repairs"]
        if step.get("operation_id")
    ]
    # A repair that stopped half way may have changed its file, too.
    changed = [
        str(result["path"])
        for result in results
        if any(step["state"] in {"repaired", "unfinished"} for step in result["repairs"])
    ]
    return {
        "results": results,
        "counts": counts,
        "repaired_count": counts.get("repaired", 0),
        "partly_repaired_count": counts.get("partly_repaired", 0) + counts.get("stopped", 0),
        "failed_count": counts.get("failed", 0),
        # Not settled: each start, and Undo, looks at them again.
        "unfinished_count": counts.get("unfinished", 0),
        "not_started_count": counts.get("not_started", 0),
        "not_ready": list(not_ready),
        "undo": (
            {"operation": REPAIR_FILES_UNDO, "arguments": {"operation_ids": receipts[::-1]}}
            if receipts
            else None
        ),
        "next_step": (
            {
                "operation": "plex.check.resync",
                "arguments": {"paths": changed},
                "note": "Plex reads the repaired files when it rescans them.",
            }
            if changed
            else None
        ),
        "media_changed": bool(changed),
    }


__all__ = [
    "KINDS",
    "REPAIR_FILES_EXECUTE",
    "REPAIR_FILES_PREVIEW",
    "REPAIR_FILES_UNDO",
    "JournaledRepair",
    "RepairFiles",
    "journaled_repairs",
    "repaired_since",
    "repairs_for",
    "trim_id",
]
