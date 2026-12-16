"""Files with a video track in Duplicates (0.8.61).

By default, files with a video track stay out of Duplicates. They stay
in Library, and MP4 videos keep their tags writable, but they're never grouped, ranked or removed
as copies of a song. The setting ``duplicate_copies_video_tracks`` (Settings > Duplicates, *Files
with a video track in Duplicates*) chooses ``leave_out`` (the default) or ``include`` (as before
0.8.61).

**Detecting a video track.** One reader per media format (:data:`VIDEO_TRACK_READERS`, keyed by
``audio.formats.MediaFormat.key``) reads an open file's track list, bounded: for MP4 and M4A the
integrity audit's own box walk (``audio_integrity.mp4_video_tracks``: box headers and each track's
handler, never media data), where a ``vide`` track is a video track; for WMA the audit's ASF header
walk (``asf_media.read_asf_layout``), where a video stream is one (a WMV video named ``.wma``).
A file whose name is another format's (an MP4 video named ``.mp3``) is known by its stored
integrity audit, which audits a file as the container its bytes are and names the video track
(:data:`VIDEO_FINDING_CODES`).

**One verdict per file version** (:class:`VideoTrackIndex`), cheapest first:

1. the file's stored integrity audit names a video track (any file name);
2. this process read the file at that size and modification time before (:data:`MEMORY`);
3. a remembered check (``file_check_memory``, kind ``video_track``, migration 0135) of the inventory
   record's size and modification time;
4. otherwise the file is read (formats with a reader only), many at once off the GUI thread, with
   a progress report, and remembered by a process that may write the database.

A file that cannot be read has no verdict and is compared as before (a removal reads and checks
every file it relies on). A removal plan (``remember=False``) reads its files again and remembers
nothing; only a stored audit's video finding is taken as it is (it can only leave a file out).

0.8.62 (T0994): no verdict is not "no video" where one is needed. A Matroska or WebM file
(:data:`READ_ONLY_VIDEO_FORMATS`) whose tracks cannot be read is left out until it can be
checked, under either setting, and so is every file of a format this index reads when the index
requires a verdict (``require_verdict``: a removal's plan and its batches, which depend on it).
The files left out that way are reported apart (``LeftOutFile.unknown``, ``unknown`` in
:meth:`VideoTrackIndex.document` and in :func:`left_out_line`'s words); a removal refuses them as
``video_track_unknown``. A re-read that fails again never turns into "no video track".

**Matroska and WebM (0.8.62).** Their reader (``matroska_media.matroska_video_tracks``: the
Tracks element before the first Cluster, bounded) is registered under both format keys,
``matroska`` (``.mka`` and ``.mkv``) and ``webm``, where a video (or complex) track is a video
track; their stored finding is ``matroska_contains_video``. Such a file is a read-only
Library row, never removed or changed, so it stays out of Duplicates under either setting
(:data:`READ_ONLY_VIDEO_FORMATS`): under Include, the index still decides the files of those
formats (and of the stored finding :data:`READ_ONLY_FINDING_CODES` names, under any file name) and
leaves their videos out, while MP4 and WMA videos are grouped as before 0.8.61
(:attr:`VideoTrackIndex.leaves_any_out`, :meth:`VideoTrackIndex.stored_condition`). The 0.8.62
branch's own filter in ``duplicate_copies.load_rows`` is gone: this index decides every format.

Nothing here writes a media file; the only write is the derived ``file_check_memory`` row.
"""

from __future__ import annotations

import json
import os
import stat
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO, Final, Literal

from sqlalchemy import Boolean, ColumnElement, String, cast, literal_column, or_, text
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application.batch_reads import ordered_reads
from beatneat.application.file_checks import CHECK_VERSIONS, FileCheckMemory, identity_of
from beatneat.application.gui_yield import pause_for_gui
from beatneat.audio.formats import MEDIA_FORMATS
from beatneat.db.inventory_scope import normalize_path

type VideoTrackPolicy = Literal["leave_out", "include"]
VIDEO_TRACK_POLICIES: Final[tuple[VideoTrackPolicy, ...]] = ("leave_out", "include")
LEAVE_OUT: Final = "leave_out"
INCLUDE: Final = "include"
# The setting's label in Settings (user-facing text names a setting by it).
SETTING_LABEL: Final = "Files with a video track in Duplicates"
CHECK_KIND: Final = "video_track"
CHECK_VERSION: Final = CHECK_VERSIONS[CHECK_KIND]
# Files read at once (network shares answer several reads at once; the audits use eight).
READ_WORKERS: Final = 8
# The verdicts one process remembers (about 300 bytes each).
MEMORY_LIMIT: Final = 100_000
# The video files this process found that a Library filter lists beside the stored ones.
KNOWN_VIDEO_LIMIT: Final = 2_000
_RECALL_BATCH: Final = 500
_PROGRESS_SECONDS: Final = 0.25


@dataclass(frozen=True, slots=True)
class VideoTrackFacts:
    """Whether a file holds a video track, and the video tracks' codecs."""

    video: bool
    codecs: tuple[str, ...] = ()

    def document(self) -> dict[str, Any]:
        return {"video": self.video, "codecs": list(self.codecs)}

    @classmethod
    def from_document(cls, document: object) -> VideoTrackFacts | None:
        if not isinstance(document, Mapping) or not isinstance(document.get("video"), bool):
            return None
        codecs = document.get("codecs")
        names = tuple(str(name) for name in codecs) if isinstance(codecs, list) else ()
        return cls(video=bool(document["video"]), codecs=names[:16])


type VideoTrackReader = Callable[[BinaryIO, int], VideoTrackFacts | None]


def _mp4_reader(handle: BinaryIO, size: int) -> VideoTrackFacts | None:
    # Imported on first use: the integrity audit is not needed at start-up.
    from beatneat.application.audio_integrity import mp4_video_tracks

    codecs = mp4_video_tracks(handle, size)
    return None if codecs is None else VideoTrackFacts(video=bool(codecs), codecs=codecs)


def _asf_reader(handle: BinaryIO, size: int) -> VideoTrackFacts | None:
    # WMA (ASF): the integrity audit's header walk; a video stream is a WMV video named .wma.
    import struct

    from beatneat.audio.asf_media import (
        VIDEO_STREAM_GUID,
        AsfStructureError,
        read_asf_layout,
    )

    try:
        kinds = read_asf_layout(handle, size).stream_types()
    except (AsfStructureError, struct.error):
        return None
    video = VIDEO_STREAM_GUID in kinds
    return VideoTrackFacts(video=video, codecs=("Windows Media Video",) if video else ())


def _matroska_reader(handle: BinaryIO, size: int) -> VideoTrackFacts | None:
    # Matroska and WebM (0.8.62): the Tracks element before the first Cluster, bounded.
    from beatneat.audio.matroska_media import matroska_video_tracks

    codecs = matroska_video_tracks(handle, size)
    return None if codecs is None else VideoTrackFacts(video=bool(codecs), codecs=codecs)


# One bounded reader of an open file per media format key (``MediaFormat.key``): 0.8.62's
# Matroska reader serves both of its formats (``matroska``: .mka and .mkv; ``webm``).
VIDEO_TRACK_READERS: Final[dict[str, VideoTrackReader]] = {
    "mp4": _mp4_reader,
    "wma": _asf_reader,
    "matroska": _matroska_reader,
    "webm": _matroska_reader,
}
# The stored integrity-audit findings that name a video track.
VIDEO_FINDING_CODES: Final[set[str]] = {
    "mp4_contains_video",
    "asf_contains_video",
    "matroska_contains_video",
}
# 0.8.62: the formats whose files with a video track are read-only Library
# rows, never removed or changed, so they stay out of Duplicates under either setting (Include
# groups only the other formats' videos), and the stored findings that name such a file.
READ_ONLY_VIDEO_FORMATS: Final[frozenset[str]] = frozenset({"matroska", "webm"})
READ_ONLY_FINDING_CODES: Final[frozenset[str]] = frozenset({"matroska_contains_video"})


type _Suffixes = dict[str, VideoTrackReader]
_SUFFIXES: list[tuple[tuple[tuple[str, int], ...], _Suffixes, _Suffixes]] = []


def _suffix_maps() -> tuple[_Suffixes, _Suffixes]:
    """Each extension's reader, and those of the read-only formats, worked out once while the
    registry stays as it is (a comparison asks for every file of the library)."""

    registry = tuple(sorted((key, id(reader)) for key, reader in VIDEO_TRACK_READERS.items()))
    if _SUFFIXES and _SUFFIXES[0][0] == registry:
        return _SUFFIXES[0][1], _SUFFIXES[0][2]
    found = {
        suffix: VIDEO_TRACK_READERS[media_format.key]
        for media_format in MEDIA_FORMATS
        if media_format.key in VIDEO_TRACK_READERS
        for suffix in media_format.suffixes
    }
    read_only = {
        suffix: VIDEO_TRACK_READERS[media_format.key]
        for media_format in MEDIA_FORMATS
        if media_format.key in VIDEO_TRACK_READERS and media_format.key in READ_ONLY_VIDEO_FORMATS
        for suffix in media_format.suffixes
    }
    _SUFFIXES[:] = [(registry, found, read_only)]
    return found, read_only


def _reader_suffixes() -> _Suffixes:
    return _suffix_maps()[0]


def _read_only_suffixes() -> _Suffixes:
    return _suffix_maps()[1]


def video_reader_suffixes(*, read_only: bool = False) -> frozenset[str]:
    """The file extensions whose format has a video-track reader (``.m4a``, ``.mp4``, ``.mkv``
    ...); ``read_only``: only those of :data:`READ_ONLY_VIDEO_FORMATS`."""

    return frozenset(_read_only_suffixes() if read_only else _reader_suffixes())


def _suffix(path: str) -> str:
    """A path's extension, lower case ("" without one): a cheap test for every library row."""

    dot = path.rfind(".")
    if dot <= max(path.rfind("\\"), path.rfind("/")):
        return ""
    return path[dot:].casefold()


def reader_for(path: str) -> VideoTrackReader | None:
    """The video-track reader of the format a path's extension names, else None."""

    return _reader_suffixes().get(_suffix(path))


def stored_video_finding(findings: object, codes: Iterable[str] | None = None) -> bool:
    """Whether a stored integrity audit's findings (JSON text) name a video track (one of
    ``codes``; by default :data:`VIDEO_FINDING_CODES`)."""

    if not isinstance(findings, str) or "video" not in findings:
        return False
    return any(
        f'"{code}"' in findings for code in (VIDEO_FINDING_CODES if codes is None else codes)
    )


def read_video_tracks(
    path: str, *, reader: VideoTrackReader | None = None
) -> VideoTrackFacts | None:
    """Read one file's track list (bounded); None when it has no reader, cannot be read, is not a
    regular file or changed while it was read."""

    reader = reader or reader_for(path)
    if reader is None:
        return None
    try:
        before = os.lstat(path)
        if not stat.S_ISREG(before.st_mode):
            return None
        with open(path, "rb") as handle:
            opened = os.fstat(handle.fileno())
            if (opened.st_size, opened.st_mtime_ns) != (before.st_size, before.st_mtime_ns):
                return None
            facts = reader(handle, int(before.st_size))
        after = os.lstat(path)
    except (OSError, ValueError):
        return None
    if (after.st_size, after.st_mtime_ns) != (before.st_size, before.st_mtime_ns):
        return None
    return facts


# -- the process's verdicts --------------------------------------------------------------------

type _Key = tuple[str, int, int]


class _Memory:
    """The verdicts this process read, by (normalized path, size, modification time)."""

    def __init__(self, limit: int = MEMORY_LIMIT) -> None:
        self._limit = limit
        self._facts: OrderedDict[_Key, VideoTrackFacts] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: _Key) -> VideoTrackFacts | None:
        with self._lock:
            found = self._facts.get(key)
            if found is not None:
                self._facts.move_to_end(key)
            return found

    def put(self, key: _Key, facts: VideoTrackFacts) -> None:
        with self._lock:
            self._facts[key] = facts
            self._facts.move_to_end(key)
            while len(self._facts) > self._limit:
                self._facts.popitem(last=False)

    def videos(self, limit: int = KNOWN_VIDEO_LIMIT) -> list[_Key]:
        """The newest ``limit`` file versions found to hold a video track."""

        with self._lock:
            found = [key for key, facts in reversed(self._facts.items()) if facts.video]
        return found[:limit]

    def clear(self) -> None:
        with self._lock:
            self._facts.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._facts)


MEMORY: Final = _Memory()


def clear_video_track_memory() -> None:
    """Forget every verdict this process read (tests, measurements: as after a restart)."""

    MEMORY.clear()


def known_video_identities() -> list[_Key]:
    """The file versions this process found to hold a video track (normalized path, size,
    modification time), newest first, at most :data:`KNOWN_VIDEO_LIMIT`: the Library's filter
    lists them beside the stored ones (a read-only window stores none)."""

    return MEMORY.videos()


# -- SQL -----------------------------------------------------------------------------------------


def video_track_sql(alias: str = "inventory_records", *, read_only: bool = False) -> str:
    """SQL that is true for an inventory record whose file is known to hold a video track: its
    stored integrity audit names one, or a remembered check of the record's file version
    (``file_check_memory``) found one. ``alias`` names the inventory table in the query.

    ``read_only`` (0.8.62): only the files of :data:`READ_ONLY_VIDEO_FORMATS` (Matroska and
    WebM): their stored finding under any name, or a remembered check of a file named as one."""

    if not alias.isidentifier():
        raise ValueError("The inventory table's alias must be a plain name.")
    codes = READ_ONLY_FINDING_CODES if read_only else VIDEO_FINDING_CODES
    findings = " OR ".join(
        f"instr(COALESCE({alias}.audio_integrity_findings, ''), '\"{code}\"') > 0"
        for code in sorted(codes)
    )
    named = ""
    if read_only:
        suffixes = sorted(_read_only_suffixes())
        if not all(suffix[1:].isalnum() for suffix in suffixes):
            raise ValueError("A read-only format's extension must be plain letters and digits.")
        names = " OR ".join(f"lower({alias}.path) LIKE '%{suffix}'" for suffix in suffixes)
        named = f"AND ({names}) " if names else "AND 0 "
    # Only fixed module literals and a checked identifier are interpolated.
    return (
        f"({findings} OR EXISTS (SELECT 1 FROM file_check_memory AS video_check "  # nosec B608
        f"WHERE video_check.normalized_path = {alias}.normalized_path "
        f"AND video_check.check_kind = '{CHECK_KIND}' "
        f"AND video_check.check_version = {int(CHECK_VERSION)} "
        f"AND video_check.size_bytes = {alias}.size_bytes "
        f"AND video_check.modified_time_ns = {alias}.modified_time_ns "
        f"{named}"
        "AND json_extract(video_check.result, '$.video') = 1))"
    )


def stored_video_condition(
    alias: str = "inventory_records", *, read_only: bool = False
) -> ColumnElement[bool]:
    """:func:`video_track_sql` as a SQLAlchemy condition."""

    return literal_column(video_track_sql(alias, read_only=read_only), Boolean)


def video_track_condition() -> ColumnElement[bool]:
    """The Library's filter *With a video track* (``pipeline`` ``video_track``): the records
    known to hold a video track by their stored verdicts, or by this process's (a read-only
    window's comparison stores none), at their exact file version."""

    from beatneat.db.models import InventoryRecordModel as record

    stored = stored_video_condition(record.__tablename__)
    known = [f"{path}|{size}|{modified}" for path, size, modified in known_video_identities()]
    if not known:
        return stored
    identity = (
        record.normalized_path
        + "|"
        + cast(record.size_bytes, String)
        + "|"
        + cast(record.modified_time_ns, String)
    )
    return or_(stored, identity.in_(known))


# -- the index -----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class LeftOutFile:
    """A file the comparison left out because it holds a video track."""

    path: str
    artist: str | None
    title: str | None
    codecs: tuple[str, ...]
    # 0.8.62 (T0994): left out because its tracks could not be read (not checked yet).
    unknown: bool = False

    def document(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "artist": self.artist,
            "title": self.title,
            "codecs": list(self.codecs),
            "unknown": self.unknown,
        }


def _path_of(row: Any) -> str:
    return str(row.path)


def _key_of(row: Any, path: str | None = None) -> _Key:
    found = path or _path_of(row)
    normalized = (
        getattr(row, "normalized_path", None) if path is None or path == _path_of(row) else None
    )
    return (
        normalized if isinstance(normalized, str) else normalize_path(Path(found)),
        int(row.size_bytes),
        int(row.modified_time_ns),
    )


class VideoTrackIndex:
    """Which inventory rows hold a video track, decided once per file version (see the module).

    Rows are any objects with ``path``, ``size_bytes`` and ``modified_time_ns`` (and, when known,
    ``integrity_findings``, ``artist`` and ``title``): ``duplicate_copies.CopyRow`` and the
    look-alikes view's members. Safe to share between the comparison's worker threads."""

    def __init__(
        self,
        session_factory: sessionmaker[Session] | None,
        *,
        policy: str = LEAVE_OUT,
        may_store: bool = False,
        remember: bool = True,
        progress: Callable[[int, int | None, str], None] | None = None,
        workers: int = READ_WORKERS,
        require_verdict: bool = False,
    ) -> None:
        if policy not in VIDEO_TRACK_POLICIES:
            raise ValueError(f"Choose one of {', '.join(VIDEO_TRACK_POLICIES)}.")
        self._session_factory = session_factory
        self.policy: VideoTrackPolicy = "include" if policy == INCLUDE else "leave_out"
        self.remember = remember
        self.progress = progress
        self.workers = max(1, int(workers))
        # 0.8.62 (T0994): a file of a format this index reads is left out while it has no
        # verdict (a removal depends on one); the read-only formats always are.
        self.require_verdict = require_verdict
        self.checks = (
            FileCheckMemory(session_factory, may_store=may_store)
            if session_factory is not None and remember
            else None
        )
        self._lock = threading.Lock()
        # The verdicts of this index (None: no verdict), by the file version they describe.
        self._verdicts: dict[_Key, VideoTrackFacts | None] = {}
        self._left_out: dict[str, LeftOutFile] = {}
        self.read = 0
        self.recalled = 0
        self.stored_findings = 0
        self.unreadable = 0

    @classmethod
    def for_settings(
        cls,
        session_factory: sessionmaker[Session] | None,
        settings: Any,
        **options: Any,
    ) -> VideoTrackIndex:
        """The index of a ``UserSettings`` (its ``duplicate_copies_video_tracks``)."""

        policy = str(getattr(settings, "duplicate_copies_video_tracks", LEAVE_OUT))
        return cls(session_factory, policy=policy, **options)

    @property
    def leaves_out(self) -> bool:
        """The setting is Leave out: every file with a video track is left out."""

        return self.policy == LEAVE_OUT

    @property
    def leaves_any_out(self) -> bool:
        """0.8.62: whether this index leaves any file out: every file with a video track under
        Leave out; under Include, those of a read-only format (Matroska and WebM)."""

        return self.leaves_out or bool(_read_only_suffixes() or READ_ONLY_FINDING_CODES)

    def reader_suffixes(self) -> frozenset[str]:
        """The extensions this index reads: every reader's under Leave out, else the read-only
        formats' (0.8.62)."""

        return video_reader_suffixes(read_only=not self.leaves_out)

    def stored_condition(self, alias: str = "inventory_records") -> ColumnElement[bool] | None:
        """0.8.62: SQL true for the records this index leaves out by their stored verdicts (see
        :func:`video_track_sql`): every known video under Leave out, the read-only formats'
        under Include; None when it leaves nothing out."""

        if not self.leaves_any_out:
            return None
        return stored_video_condition(alias, read_only=not self.leaves_out)

    def _suffixes(self) -> Mapping[str, VideoTrackReader]:
        return _reader_suffixes() if self.leaves_out else _read_only_suffixes()

    def needs_verdict(self, row: Any) -> bool:
        """0.8.62 (T0994): whether a row without a verdict (its tracks could not be read) is
        left out until it can be checked: a file named as a read-only format, or, when this index
        requires a verdict, a file of any format it reads."""

        if not self.leaves_any_out:
            return False
        suffix = _suffix(_path_of(row))
        return suffix in _read_only_suffixes() or (
            self.require_verdict and suffix in self._suffixes()
        )

    def _stored(self, findings: object) -> bool:
        return stored_video_finding(
            findings, VIDEO_FINDING_CODES if self.leaves_out else READ_ONLY_FINDING_CODES
        )

    # -- verdicts ---------------------------------------------------------------------------

    def may_hold_video(self, row: Any) -> bool:
        """Whether a row needs a verdict at all: this index reads its format, or its stored
        audit names a video track this index leaves out (every other file is compared with no
        read)."""

        return _suffix(_path_of(row)) in self._suffixes() or self._stored(
            getattr(row, "integrity_findings", None)
        )

    def candidates(self, rows: Iterable[Any]) -> list[Any]:
        """The rows that may hold a video track: :meth:`may_hold_video`, as one cheap test per
        row (a comparison asks it of every file of the library; no file is read). 0.8.64: it
        pauses for a busy window at each row (``gui_yield``)."""

        endings = tuple(self._suffixes())
        width = max((len(ending) for ending in endings), default=0)
        found: list[Any] = []
        for row in rows:
            pause_for_gui()
            path = row.path if isinstance(row.path, str) else str(row.path)
            if endings and path[-width:].lower().endswith(endings):
                found.append(row)
                continue
            findings = getattr(row, "integrity_findings", None)
            if findings and self._stored(findings):
                found.append(row)
        return found

    def prepare(self, rows: Iterable[Any]) -> None:
        """Decide every row that may hold a video track, reading the undecided ones in bulk."""

        if not self.leaves_any_out:
            return
        pending: dict[_Key, Any] = {}
        for row in self.candidates(rows):
            pause_for_gui()
            key = _key_of(row)
            with self._lock:
                if key in self._verdicts:
                    continue
            if self._stored(getattr(row, "integrity_findings", None)):
                self._decide(key, VideoTrackFacts(video=True))
                with self._lock:
                    self.stored_findings += 1
                continue
            if self.remember and (found := MEMORY.get(key)) is not None:
                self._decide(key, found)
                continue
            pending.setdefault(key, row)
        if not pending:
            return
        if self.remember:
            for key, facts in self._recall(list(pending)).items():
                self._decide(key, facts)
                MEMORY.put(key, facts)
                pending.pop(key, None)
        self._read_all(list(pending.items()))

    def _decide(self, key: _Key, facts: VideoTrackFacts | None) -> None:
        with self._lock:
            self._verdicts[key] = facts

    def _recall(self, keys: Sequence[_Key]) -> dict[_Key, VideoTrackFacts]:
        """The remembered checks of exactly these file versions (one query per batch)."""

        if self._session_factory is None:
            return {}
        wanted = {key[0]: key for key in keys}
        found: dict[_Key, VideoTrackFacts] = {}
        paths = sorted(wanted)
        try:
            with self._session_factory() as session:
                for start in range(0, len(paths), _RECALL_BATCH):
                    batch = paths[start : start + _RECALL_BATCH]
                    marks = ", ".join(f":p{index}" for index in range(len(batch)))
                    rows = session.execute(
                        text(
                            "SELECT normalized_path, size_bytes, modified_time_ns, "
                            "check_version, result FROM file_check_memory "
                            f"WHERE check_kind = '{CHECK_KIND}' "  # nosec B608 # fixed literal
                            f"AND normalized_path IN ({marks})"  # bound parameters only
                        ),
                        {f"p{index}": path for index, path in enumerate(batch)},
                    )
                    for path, size, modified, version, result in rows:
                        key = wanted.get(str(path))
                        if key is None or (int(size), int(modified)) != key[1:]:
                            continue
                        if int(version) != CHECK_VERSION:
                            continue
                        try:
                            facts = VideoTrackFacts.from_document(json.loads(str(result)))
                        except ValueError:
                            facts = None
                        if facts is not None:
                            found[key] = facts
        except Exception:  # an older or a busy database: read as without memory
            return {}
        self.recalled += len(found)
        return found

    def _read_one(self, item: tuple[_Key, Any]) -> tuple[_Key, VideoTrackFacts | None]:
        key, row = item
        path = getattr(row, "_video_read_path", None) or _path_of(row)
        before = identity_of(path)
        facts = read_video_tracks(path, reader=reader_for(_path_of(row)))
        if facts is not None and self.remember:
            MEMORY.put(key, facts)
            if self.checks is not None and before == key[1:]:
                self.checks.remember(path, CHECK_KIND, facts.document(), before)
        return key, facts

    def _read_all(self, items: Sequence[tuple[_Key, Any]]) -> None:
        if not items:
            return
        total = len(items)
        reported = 0.0
        progress = self.progress
        if progress is not None:
            progress(0, total, _checking_text(0, total))
        try:
            for done, (key, facts) in enumerate(
                ordered_reads(
                    self._read_one,
                    items,
                    workers=self.workers,
                    thread_name_prefix="video-tracks",
                ),
                start=1,
            ):
                self._decide(key, facts)
                with self._lock:
                    self.read += 1
                    if facts is None:
                        self.unreadable += 1
                now = time.monotonic()
                if progress is not None and (done == total or now - reported >= _PROGRESS_SECONDS):
                    reported = now
                    progress(done, total, _checking_text(done, total))
        finally:
            if self.checks is not None:
                self.checks.flush()

    def facts(self, row: Any, *, at: str | None = None) -> VideoTrackFacts | None:
        """The verdict of one row (read now when undecided). ``at``: read the file there instead
        (a removed copy waiting in managed recovery, with the row's size and modification
        time)."""

        if not self.leaves_any_out or not self.may_hold_video(row):
            return None
        key = _key_of(row, at)
        with self._lock:
            if key in self._verdicts:
                return self._verdicts[key]
        if at is not None and at != _path_of(row):
            if self._stored(getattr(row, "integrity_findings", None)):
                self._decide(key, VideoTrackFacts(video=True))
                return VideoTrackFacts(video=True)
            probe = _Probe(
                path=_path_of(row),
                size_bytes=int(row.size_bytes),
                modified_time_ns=int(row.modified_time_ns),
                _video_read_path=at,
            )
            if self.remember and (found := MEMORY.get(key)) is not None:
                self._decide(key, found)
                return found
            self._read_all([(key, probe)])
        else:
            self.prepare([row])
        with self._lock:
            return self._verdicts.get(key)

    def is_video(self, row: Any, *, at: str | None = None) -> bool:
        """Whether the setting leaves this row out: it holds a video track, or (0.8.62, T0994)
        its tracks could not be read where a verdict is needed (:meth:`needs_verdict`): left
        out until it can be checked."""

        found = self.facts(row, at=at)
        if found is not None:
            return found.video
        return self.may_hold_video(row) and self.needs_verdict(row)

    def leave_out(self, rows: Sequence[Any]) -> list[Any]:
        """``rows`` without those holding a video track (0.8.62: under Include, without the
        read-only formats' videos only); the files left out are kept for :meth:`left_out` and
        the counts."""

        if not self.leaves_any_out or not rows:
            return list(rows)
        candidates = self.candidates(rows)
        if not candidates:
            return list(rows)
        self.prepare(candidates)
        # The rows left out: a video track (its facts), or no verdict where one is needed.
        videos: dict[int, VideoTrackFacts | None] = {}
        for row in candidates:
            pause_for_gui()
            facts = self.facts(row)
            if facts is not None and facts.video:
                videos[id(row)] = facts
            elif facts is None and self.needs_verdict(row):
                videos[id(row)] = None
        if not videos:
            return list(rows)
        for row in candidates:
            pause_for_gui()
            if id(row) not in videos:
                continue
            found = videos[id(row)]
            entry = LeftOutFile(
                path=_path_of(row),
                artist=getattr(row, "artist", None),
                title=getattr(row, "title", None),
                codecs=() if found is None else found.codecs,
                unknown=found is None,
            )
            with self._lock:
                self._left_out[_key_of(row)[0]] = entry
        return [row for row in rows if id(row) not in videos]

    def left_out(self) -> list[LeftOutFile]:
        with self._lock:
            return sorted(self._left_out.values(), key=lambda entry: entry.path.casefold())

    def document(self, *, files: int = 20) -> dict[str, Any]:
        """The setting and the files left out, for a comparison's result (plain words in
        ``line``)."""

        left = self.left_out()
        unknown = sum(entry.unknown for entry in left)
        return {
            "setting": self.policy,
            "left_out": len(left),
            # 0.8.62 (T0994): of them, those whose tracks could not be read (not checked yet).
            "unknown": unknown,
            "line": left_out_line(len(left), unknown) if self.leaves_out or left else None,
            "files": [entry.document() for entry in left[:files]],
            "read": self.read,
            "recalled": self.recalled,
            "stored_findings": self.stored_findings,
            "unreadable": self.unreadable,
        }


@dataclass(frozen=True, slots=True)
class _Probe:
    """A row read at another place (a removed copy in managed recovery)."""

    path: str
    size_bytes: int
    modified_time_ns: int
    _video_read_path: str


def _checking_text(done: int, total: int) -> str:
    return f"Checking files for a video track: {done:,} of {total:,}."


def left_out_line(count: int, unknown: int = 0) -> str:
    """The Duplicates page's note, in plain words. ``unknown`` (0.8.62, T0994): how many of the
    ``count`` files were left out because their tracks could not be read."""

    videos = max(0, count - unknown)
    if videos == 0 and not unknown:
        return "No file with a video track was left out."
    parts: list[str] = []
    if videos == 1:
        parts.append("1 file with a video track was left out; it stays in Library.")
    elif videos:
        parts.append(f"{videos:,} files with a video track were left out; they stay in Library.")
    if unknown == 1:
        parts.append(
            "1 file could not be checked for a video track, so it is left out until it can be "
            "read; it stays in Library."
        )
    elif unknown:
        parts.append(
            f"{unknown:,} files could not be checked for a video track, so they are left out "
            "until they can be read; they stay in Library."
        )
    return " ".join(parts)


__all__ = [
    "CHECK_KIND",
    "INCLUDE",
    "LEAVE_OUT",
    "MEMORY",
    "READ_ONLY_FINDING_CODES",
    "READ_ONLY_VIDEO_FORMATS",
    "SETTING_LABEL",
    "VIDEO_FINDING_CODES",
    "VIDEO_TRACK_POLICIES",
    "VIDEO_TRACK_READERS",
    "LeftOutFile",
    "VideoTrackFacts",
    "VideoTrackIndex",
    "VideoTrackPolicy",
    "clear_video_track_memory",
    "known_video_identities",
    "left_out_line",
    "read_video_tracks",
    "reader_for",
    "stored_video_finding",
    "video_reader_suffixes",
    "video_track_condition",
    "video_track_sql",
]
