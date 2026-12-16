"""A paused desktop job's exact remaining work, kept on disk so Continue works after a restart.

Every long job has Start, Pause, Continue and
Cancel, and Pause keeps the progress **on disk**, lets go of the database writer and the workers,
and survives closing BeatNeat's window or restarting the computer. The jobs that run in the
window's own process (fingerprinting, the integrity audit, identification, conversions, cover
look-ups ...) kept what a Pause left in memory only until 0.8.62, so closing the window lost the
exact files left and the place to start from. Each now writes one small checkpoint when it pauses,
also when closing the window pauses it:

- **Where:** ``job-checkpoints/<job>.json.gz`` in the database's own folder, so another library
  database never sees it. It is written atomically (a temporary file, then a rename) and is bound
  to the database: its path and the file's identity (device and file number), so neither a copied
  folder nor a database replaced at the same path (a restore) is mistaken for this library's.
- **What:** the exact remaining scope in order (paths, or the job's own item keys), how many items
  of the whole scope were done (the position), the measured active seconds (so the time left
  carries on from the measured rate), a few job-specific details (its options;
  ``application/job_checkpoint_details.py`` names and checks them) and a generation number.
- **When it goes:** when the job finishes or is cancelled, and when Start over replaces it.

**Checked before it is offered (0.8.62, T0991).** Reading a checkpoint never stops BeatNeat from
starting. One that can't be read, has the wrong types, belongs to another database (or none) or to
a job that keeps no checkpoint, is *set aside* (moved to ``job-checkpoints/set-aside/`` with a time
stamp) with a plain notice naming the job, and is never offered for Continue.

**Never an old place (0.8.62, T0991).** When a Continue starts from a checkpoint, a small marker
(``<job>.in-use``) records its generation first. Each later checkpoint the job saves has a new
generation and removes the marker. A checkpoint whose marker still names it was continued and its
new place was never saved (BeatNeat ended, or the disk refused the write): offering it again
would repeat work silently, so it is set aside with a notice instead. A failed write is reported
(``notify``) and the job can be continued only until the window closes. When neither the marker nor
the old file's removal can be written, the Continue is refused (``mark_in_use`` answers False).

No database row and no media file is written. When the folder can't be written (an in-memory test
database) the checkpoint stays in memory for this session, as before 0.8.62.
"""

from __future__ import annotations

import gzip
import json
import os
import re
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from beatneat.application.job_checkpoint_details import details_valid, job_name, known_job

# 0.8.62 (T0991): version 2 binds the checkpoint to the database's identity and numbers it.
CHECKPOINT_VERSION: Final = 2
FOLDER_NAME: Final = "job-checkpoints"
SET_ASIDE_FOLDER: Final = "set-aside"
_SUFFIX: Final = ".json.gz"
_IN_USE_SUFFIX: Final = ".in-use"
# A job key is the job's own name (``WindowJob.key``): letters, digits and underscores.
_KEY: Final = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
# The longest remaining scope a checkpoint keeps (a whole large library, by path).
MAX_ITEMS: Final = 2_000_000
# A rename onto a checkpoint another handle is reading waits this many times this long.
_REPLACE_ATTEMPTS: Final = 20
_REPLACE_PAUSE_SECONDS: Final = 0.05

# Why a checkpoint was set aside, in the words of its notice (the job's name first).
SET_ASIDE_WORDS: Final[Mapping[str, str]] = {
    "unreadable": "what it kept when it paused could not be read",
    "other_database": "it was saved for another copy of the library database",
    "unknown_job": "it was saved by a job this version doesn't continue",
    "continued": (
        "it was continued after it paused, and where it got to since could not be saved, so "
        "continuing from the old place would repeat work"
    ),
}
WRITE_FAILED: Final = (
    "{name}: BeatNeat couldn't save where this job paused, so it can be continued only until "
    "you close the window."
)
CONTINUE_REFUSED: Final = (
    "{name} can't continue safely: BeatNeat can't write in the job checkpoints folder beside "
    "the library database to note that it continues. Nothing was changed."
)

_generation_lock = threading.Lock()
_last_generation = 0


def next_generation() -> int:
    """A number larger than every earlier one (nanoseconds, never repeated in this process)."""

    global _last_generation
    with _generation_lock:
        _last_generation = max(time.time_ns(), _last_generation + 1)
        return _last_generation


@dataclass(frozen=True, slots=True)
class JobCheckpoint:
    """What a paused job left: its exact remaining scope and where it was (see the module)."""

    job: str
    remaining: tuple[str, ...]
    done: int
    total: int
    unit: str = "files"
    label: str = ""
    active_seconds: float = 0.0
    paused_at: str = ""
    details: Mapping[str, Any] = field(default_factory=dict)
    # 0.8.62 (T0991): which save this is (``next_generation``); an in-use marker names it.
    generation: int = 0

    @property
    def left(self) -> int:
        return len(self.remaining)

    def paths(self) -> tuple[Path, ...]:
        """The remaining scope as paths (for a job whose items are files)."""

        return tuple(Path(item) for item in self.remaining)

    def document(self, database: Mapping[str, str] | None) -> dict[str, Any]:
        return {
            "version": CHECKPOINT_VERSION,
            "database": None if database is None else dict(database),
            "job": self.job,
            "generation": self.generation,
            "remaining": list(self.remaining),
            "done": self.done,
            "total": self.total,
            "unit": self.unit,
            "label": self.label,
            "active_seconds": round(max(0.0, self.active_seconds), 3),
            "paused_at": self.paused_at,
            "details": dict(self.details),
        }


def checkpoint_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def make_checkpoint(
    job: str,
    remaining: Sequence[str | os.PathLike[str]],
    *,
    total: int | None,
    unit: str = "files",
    label: str = "",
    active_seconds: float = 0.0,
    details: Mapping[str, Any] | None = None,
) -> JobCheckpoint:
    """A checkpoint for ``remaining`` of a scope of ``total`` items: the position is the whole
    scope less what is left (never below 0), so it is exact however the run was split."""

    items = tuple(os.fspath(item) for item in remaining)
    scope = max(len(items), int(total or 0))
    return JobCheckpoint(
        job=job,
        remaining=items,
        done=scope - len(items),
        total=scope,
        unit=unit,
        label=label,
        active_seconds=max(0.0, float(active_seconds)),
        paused_at=checkpoint_now(),
        details=dict(details or {}),
        generation=next_generation(),
    )


def database_binding(database: Path) -> dict[str, str]:
    """What a checkpoint is bound to: the database's path and its file's identity (device and
    file number; empty when it can't be read)."""

    try:
        info = os.stat(database)
        identity = f"{info.st_dev}:{info.st_ino}"
    except OSError:
        identity = ""
    return {"path": str(database), "identity": identity}


def _int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _check_envelope(
    document: object, *, job: str, database: Mapping[str, str] | None
) -> tuple[JobCheckpoint | None, str]:
    """``document`` read back: the checkpoint, or None and why (a ``SET_ASIDE_WORDS`` key; ""
    for nothing to set aside). Every type is checked before it is used."""

    if not isinstance(document, Mapping) or _int(document.get("version")) != CHECKPOINT_VERSION:
        return None, "unreadable"
    if document.get("job") != job:
        return None, "unreadable"
    saved_database = document.get("database")
    if database is not None:
        # A disk-backed store needs the binding, of the right types, naming this database.
        if not isinstance(saved_database, Mapping):
            return None, "other_database"
        path, identity = saved_database.get("path"), saved_database.get("identity")
        if not isinstance(path, str) or not isinstance(identity, str):
            return None, "other_database"
        if not database.get("identity") or path != database.get("path"):
            return None, "other_database"
        if identity != database.get("identity"):
            return None, "other_database"
    remaining = document.get("remaining")
    done, total = _int(document.get("done")), _int(document.get("total"))
    generation = _int(document.get("generation"))
    unit, label = document.get("unit", "files"), document.get("label", "")
    seconds, paused_at = document.get("active_seconds", 0.0), document.get("paused_at", "")
    details = document.get("details", {})
    if (
        not isinstance(remaining, list)
        or not remaining
        or len(remaining) > MAX_ITEMS
        or not all(isinstance(item, str) and item for item in remaining)
        or done is None
        or total is None
        or generation is None
        or not 0 <= done <= total
        or total < len(remaining)
        or not isinstance(unit, str)
        or not isinstance(label, str)
        or not isinstance(paused_at, str)
        or isinstance(seconds, bool)
        or not isinstance(seconds, (int, float))
        or not isinstance(details, Mapping)
    ):
        return None, "unreadable"
    if not details_valid(job, details):
        return None, "unreadable" if known_job(job) else "unknown_job"
    return (
        JobCheckpoint(
            job=job,
            remaining=tuple(remaining),
            done=done,
            total=total,
            unit=unit or "files",
            label=label,
            active_seconds=max(0.0, float(seconds)),
            paused_at=paused_at,
            details=dict(details),
            generation=generation,
        ),
        "",
    )


def parse_checkpoint(
    document: object,
    *,
    job: str,
    database: Path | Mapping[str, str] | None,
) -> JobCheckpoint | None:
    """A checkpoint document read back (None: another version, job or database, or damaged)."""

    binding = database_binding(database) if isinstance(database, Path) else database
    return _check_envelope(document, job=job, database=binding)[0]


def set_aside_notice(job: str, reason: str, label: str = "") -> str:
    """The plain notice for a checkpoint set aside: the job, why, and that nothing changed."""

    words = SET_ASIDE_WORDS.get(reason, SET_ASIDE_WORDS["unreadable"])
    return (
        f"{job_name(job, label)} could not be continued: {words}. It was set aside, and nothing "
        "was changed; start it again when you want."
    )


class JobCheckpointStore:
    """The paused desktop jobs' checkpoints beside one database (see the module)."""

    def __init__(self, directory: Path | None, *, database: Path | None = None) -> None:
        self.directory = directory
        self.database = database
        # This session's copy of each checkpoint, also when the folder can't be written.
        self._memory: dict[str, JobCheckpoint] = {}
        # 0.8.62 (T0991): what was set aside or could not be written, in plain words (newest
        # last), and who shows it (the window: ``ui/durable_job.checkpoint_store``). ``notify``
        # may be called from a job's own thread.
        self.notices: list[str] = []
        self.notify: Callable[[str], None] | None = None
        self._lock = threading.Lock()

    @classmethod
    def beside(cls, database: Path | None) -> JobCheckpointStore:
        """The store of the database at ``database`` (None, an in-memory database: memory only)."""

        if database is None:
            return cls(None)
        return cls(database.parent / FOLDER_NAME, database=database)

    @property
    def durable(self) -> bool:
        return self.directory is not None

    def binding(self) -> dict[str, str] | None:
        return None if self.database is None else database_binding(self.database)

    def path_of(self, job: str) -> Path | None:
        if not _KEY.match(job):
            raise ValueError(f"Not a job name: {job!r}.")
        return None if self.directory is None else self.directory / f"{job}{_SUFFIX}"

    def _marker_of(self, job: str) -> Path | None:
        path = self.path_of(job)
        return None if path is None else path.with_name(f"{job}{_IN_USE_SUFFIX}")

    def _tell(self, text: str) -> None:
        with self._lock:
            self.notices.append(text)
        notify = self.notify
        if notify is not None:
            with suppress(Exception):  # a notice never stops a job
                notify(text)

    # ---- writing -----------------------------------------------------------------------------

    def save(self, checkpoint: JobCheckpoint) -> bool:
        """Keep ``checkpoint`` (replacing the job's earlier one); True when it is on disk. A
        failed write keeps it in memory for this session, removes the job's older file where it
        can (it is no longer where the job is) and says so (``notify``)."""

        path = self.path_of(checkpoint.job)
        if not checkpoint.remaining:
            self.clear(checkpoint.job)
            return False
        if len(checkpoint.remaining) > MAX_ITEMS:
            raise ValueError(f"A paused job keeps at most {MAX_ITEMS:,} items.")
        if checkpoint.generation == 0:
            # Made by hand, not by ``make_checkpoint``: still a new save.
            checkpoint = replace(checkpoint, generation=next_generation())
        self._memory[checkpoint.job] = checkpoint
        if path is None:
            return False
        if self._write(path, checkpoint):
            # The newer save is where the job is now: an in-use marker no longer names it.
            marker = self._marker_of(checkpoint.job)
            if marker is not None:
                with suppress(OSError):
                    marker.unlink(missing_ok=True)
            return True
        with suppress(OSError):
            path.unlink(missing_ok=True)
        self._tell(WRITE_FAILED.format(name=job_name(checkpoint.job, checkpoint.label)))
        return False

    def _write(self, path: Path, checkpoint: JobCheckpoint) -> bool:
        payload = json.dumps(
            checkpoint.document(self.binding()), ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
        # 0.8.62 (fork C): one temporary file per thread (a job's worker may keep its exact rest
        # while the window keeps what it knew), and the rename waits briefly for a reader:
        # Windows refuses to replace a file another handle has open.
        temporary = path.with_name(f"{path.name}.{os.getpid()}-{threading.get_ident()}.tmp")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with temporary.open("wb") as stream:
                stream.write(gzip.compress(payload, compresslevel=5))
                stream.flush()
                os.fsync(stream.fileno())
            for attempt in range(_REPLACE_ATTEMPTS):
                try:
                    os.replace(temporary, path)
                    break
                except PermissionError:
                    if attempt + 1 == _REPLACE_ATTEMPTS:
                        raise
                    time.sleep(_REPLACE_PAUSE_SECONDS)
        except OSError:
            with suppress(OSError):
                temporary.unlink(missing_ok=True)
            return False
        return True

    def mark_in_use(self, checkpoint: JobCheckpoint) -> bool:
        """A Continue starts from ``checkpoint``: record that first (see the module). When the
        marker can't be written the old file is removed instead (this session keeps its copy);
        False, with a notice, when neither can be done: the Continue must not start."""

        marker = self._marker_of(checkpoint.job)
        path = self.path_of(checkpoint.job)
        if marker is None or path is None or not path.exists():
            return True
        temporary = marker.with_name(f"{marker.name}.{os.getpid()}-{threading.get_ident()}.tmp")
        try:
            temporary.write_text(
                json.dumps({"generation": checkpoint.generation, "at": checkpoint_now()}),
                encoding="utf-8",
            )
            os.replace(temporary, marker)
            return True
        except OSError:
            with suppress(OSError):
                temporary.unlink(missing_ok=True)
        try:
            path.unlink(missing_ok=True)
            return True
        except OSError:
            self._tell(CONTINUE_REFUSED.format(name=job_name(checkpoint.job, checkpoint.label)))
            return False

    def release_in_use(self, job: str) -> None:
        """A Continue did not go ahead after all (its new confirmation was declined): the
        checkpoint is where the job is again."""

        marker = self._marker_of(job)
        if marker is not None:
            with suppress(OSError):
                marker.unlink(missing_ok=True)

    # ---- reading -----------------------------------------------------------------------------

    def load(self, job: str) -> JobCheckpoint | None:
        """The job's checkpoint: this session's, else the one on disk. One that can't be
        continued is set aside with a notice (see the module); reading never raises."""

        path = self.path_of(job)
        if job in self._memory:
            return self._memory[job]
        if path is None:
            return None
        binding = self.binding()
        try:
            if not path.is_file() or (binding is not None and not binding["identity"]):
                # Nothing kept, or the database can't be read now (it can't be told apart).
                return None
            document: object = json.loads(gzip.decompress(path.read_bytes()).decode("utf-8"))
        except (OSError, ValueError, EOFError):
            self.set_aside(job, "unreadable")
            return None
        try:
            checkpoint, reason = _check_envelope(document, job=job, database=binding)
        except Exception:  # a checkpoint never stops the window from opening
            checkpoint, reason = None, "unreadable"
        label = document.get("label") if isinstance(document, Mapping) else ""
        if checkpoint is None:
            self.set_aside(job, reason or "unreadable", label if isinstance(label, str) else "")
            return None
        if self._continued(checkpoint):
            self.set_aside(job, "continued", checkpoint.label)
            return None
        self._memory[job] = checkpoint
        return checkpoint

    def _continued(self, checkpoint: JobCheckpoint) -> bool:
        """An in-use marker names ``checkpoint``: it was continued and its new place never saved
        (a marker that can't be read counts too; one naming an older save is removed)."""

        marker = self._marker_of(checkpoint.job)
        if marker is None:
            return False
        try:
            found = json.loads(marker.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return False
        except (OSError, ValueError):
            return True
        generation = _int(found.get("generation")) if isinstance(found, dict) else None
        if generation is None or generation == checkpoint.generation:
            return True
        with suppress(OSError):
            marker.unlink(missing_ok=True)
        return False

    def set_aside(self, job: str, reason: str, label: str = "") -> None:
        """Move the job's checkpoint (and its marker) out of the way with a time stamp, so it is
        never offered for Continue, and say so; delete it when it can't be moved."""

        path = self.path_of(job)
        marker = self._marker_of(job)
        self._memory.pop(job, None)
        if path is None or self.directory is None:
            return
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
        folder = self.directory / SET_ASIDE_FOLDER
        for source in (path, marker):
            if source is None or not source.exists():
                continue
            try:
                folder.mkdir(parents=True, exist_ok=True)
                os.replace(source, folder / f"{stamp}-{source.name}")
            except OSError:
                with suppress(OSError):
                    source.unlink(missing_ok=True)
        self._tell(set_aside_notice(job, reason, label))

    def clear(self, job: str) -> None:
        """The job finished, was cancelled or starts over: its checkpoint goes."""

        path = self.path_of(job)
        marker = self._marker_of(job)
        self._memory.pop(job, None)
        for item in (path, marker):
            if item is not None:
                with suppress(OSError):
                    item.unlink(missing_ok=True)

    def jobs(self) -> tuple[str, ...]:
        """The jobs with a checkpoint on disk (and in this session)."""

        found = set(self._memory)
        if self.directory is not None and self.directory.is_dir():
            for path in self.directory.glob(f"*{_SUFFIX}"):
                name = path.name[: -len(_SUFFIX)]
                if _KEY.match(name):
                    found.add(name)
        return tuple(sorted(found))


__all__ = [
    "CHECKPOINT_VERSION",
    "CONTINUE_REFUSED",
    "FOLDER_NAME",
    "MAX_ITEMS",
    "SET_ASIDE_FOLDER",
    "SET_ASIDE_WORDS",
    "WRITE_FAILED",
    "JobCheckpoint",
    "JobCheckpointStore",
    "checkpoint_now",
    "database_binding",
    "make_checkpoint",
    "next_generation",
    "parse_checkpoint",
    "set_aside_notice",
]
