"""What one worker reads from a file for **Trim song starts and ends**, and how it is kept (0.9.1).

Two reads (``audio/edge_audio``) become two small documents: :func:`read_file_edges` takes the
quick look at both edges, :func:`read_exactly` the one complete decode, with the comparison of a
possible radio recording. The documents hold measurements, never a judgement, so a changed setting
or a changed rule judges again without reading a file. A file whose size or time differs from
what the Library knows, before or after the read, answers ``changed``.

One odd file never stops the others: whatever goes wrong while it is read is its own answer.
``unreadable`` is the decoder's finding about what is in the file. Everything else is ``failed``: a
read that ran out of time, a file or its other copy that was away, a decoder that failed. That says
nothing about the file, so the next run tries it again. Only a decoder that cannot start at all is
raised.
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Final, Literal

from beatneat.audio import song_edges
from beatneat.audio.edge_audio import (
    EDGE_SECONDS,
    MAXIMUM_DECODER_ERRORS,
    WholeRead,
    read_edges,
    read_whole,
)
from beatneat.audio.edge_texture import EdgeSound
from beatneat.domain.edge_silence import (
    DIGITAL_ZERO_DB,
    FRAME_SECONDS,
    EdgeQuiet,
    EdgeSilence,
    edge_quiet,
    quiet_pauses,
    song_level,
    sound_at_edge,
)
from beatneat.domain.trim_evidence import EdgeEvidence, SoundChange

# A new number measures every file again: the documents hold something else, or are measured
# in another way.
SCAN_VERSION: Final = 3
_PAUSE_LEVEL_DB: Final = -60.0
_PAUSE_SECONDS: Final = 0.15
_PAUSE_AFTER_SECONDS: Final = 2.0
_PAUSES_KEPT: Final = 4
# An edge this loud against the song is the middle of sound, not a beginning or an ending.
_ABRUPT_DB: Final = -45.0
_ABRUPT_BELOW_SONG_DB: Final = 30.0

# "changed": another file than the Library knows; "away": it cannot be reached now.
type ReadOutcome = Literal["read", "unreadable", "changed", "away", "failed"]
type ReadAnswer = tuple[ReadOutcome, dict[str, Any]]
type Pauses = tuple[tuple[float, float], ...]


@dataclass(frozen=True, slots=True)
class FileSnapshot:
    """One file as the Library knows it."""

    path: str
    size_bytes: int
    modified_time_ns: int

    def now(self) -> Literal["same", "changed", "away"]:
        try:
            status = os.stat(self.path)
        except OSError:
            return "away"
        same = (status.st_size, status.st_mtime_ns) == (self.size_bytes, self.modified_time_ns)
        return "same" if same else "changed"


@dataclass(frozen=True, slots=True)
class EdgeJob:
    file: FileSnapshot
    seconds: float | None


@dataclass(frozen=True, slots=True)
class ExactJob:
    """The complete decode of ``file``: with its clean ``copy`` and the seconds it is expected to
    differ by at each end, or with the pauses that may part two songs, or for its silence."""

    file: FileSnapshot
    copy: FileSnapshot | None = None
    extra_start: float = 0.0
    extra_end: float = 0.0
    pauses_start: Pauses = ()
    pauses_end: Pauses = ()

    @property
    def compares(self) -> bool:
        return self.copy is not None or bool(self.pauses_start or self.pauses_end)

    def asked(self) -> list[Any]:
        """What this measurement is for: another copy, or other pauses, ask again."""

        if self.copy is not None:
            return [
                "copy",
                self.copy.path,
                self.copy.size_bytes,
                self.copy.modified_time_ns,
                round(self.extra_start, 1),
                round(self.extra_end, 1),
            ]
        return ["pauses"] if self.compares else ["silence"]


# -- in a worker -----------------------------------------------------------------------------------


def read_file_edges(job: EdgeJob, *, ffmpeg: str) -> ReadAnswer:
    """The quick look at one file's edges."""

    return _own_answer(_file_edges, job, ffmpeg)


def read_exactly(job: ExactJob, *, ffmpeg: str) -> ReadAnswer:
    """The complete decode of one file, and of the other copy it is compared with."""

    return _own_answer(_exactly, job, ffmpeg)


def _own_answer[J](read: Callable[[J, str], ReadAnswer], job: J, ffmpeg: str) -> ReadAnswer:
    try:
        return read(job, ffmpeg)
    except Exception as error:
        if shutil.which(ffmpeg) is None:
            raise
        return _failed(type(error).__name__)


def _failed(why: str) -> ReadAnswer:
    return "failed", {"why": why}


def _verdict(read: WholeRead) -> ReadOutcome:
    """What a complete read says about its file: too many decoder errors are a finding too."""

    if read.state == "read":
        return "unreadable" if read.errors > MAXIMUM_DECODER_ERRORS else "read"
    return "unreadable" if read.state == "unreadable" else "failed"


def _file_edges(job: EdgeJob, ffmpeg: str) -> ReadAnswer:
    path = Path(job.file.path)
    if (now := job.file.now()) != "same":
        return now, {}
    found = read_edges(path, ffmpeg=ffmpeg, duration_seconds=job.seconds)
    start, end = found.start_levels, found.end_levels
    song = song_level((*start, *end))
    if found.state == "read" and not found.whole and song is not None:
        edge = any(
            sound_at_edge(levels, seconds=EDGE_SECONDS) <= _PAUSE_LEVEL_DB
            for levels in (start, end)
        )
        if edge:
            # One whole edge is silent: how long that goes on takes the whole file.
            whole = read_whole(path, ffmpeg=ffmpeg, keep_seconds=0)
            if whole.state == "read":
                start, end = tuple(whole.start_levels()), tuple(whole.end_levels())
                song = song_level(start)
    if (now := job.file.now()) != "same":
        return now, {}
    if found.state == "unreadable":
        return "unreadable", {}
    if found.state != "read":
        return _failed("the read stopped")
    return "read", _edges_document(start, end, song)


def _edges_document(
    start: Sequence[float], end: Sequence[float], song: float | None
) -> dict[str, Any]:
    document: dict[str, Any] = {"song_db": None if song is None else round(song, 1)}
    for name, levels in (("start", start), ("end", end)):
        pauses: Pauses = ()
        if song is not None:
            pauses = tuple(
                quiet_pauses(
                    levels[: round(EDGE_SECONDS / FRAME_SECONDS)],
                    level_db=_PAUSE_LEVEL_DB,
                    minimum_seconds=_PAUSE_SECONDS,
                    after_seconds=_PAUSE_AFTER_SECONDS,
                )
            )
        document[name] = {
            "quiet": _quiet_document(edge_quiet(levels, song_db=song)),
            "edge_db": round(sound_at_edge(levels), 1),
            "pauses": [list(pause) for pause in pauses[:_PAUSES_KEPT]],
        }
    return document


def _exactly(job: ExactJob, ffmpeg: str) -> ReadAnswer:
    if (now := job.file.now()) != "same":
        return now, {}
    path = Path(job.file.path)
    whole = read_whole(path, ffmpeg=ffmpeg)
    if (now := job.file.now()) != "same":
        return now, {}
    copy: WholeRead | None = None
    if job.copy is not None:
        # A copy that is away or that could not be read leaves the question open.
        there = job.copy.now() == "same"
        copy = read_whole(Path(job.copy.path), ffmpeg=ffmpeg) if there else None
        if copy is None or _verdict(copy) == "failed" or job.copy.now() != "same":
            return _failed("copy")
    verdict = _verdict(whole)
    if verdict == "failed":
        return _failed("the read stopped")
    if verdict != "read":
        return "unreadable", {}
    return "read", _exact_document(job, whole, copy)


def _exact_document(job: ExactJob, whole: WholeRead, copy: WholeRead | None) -> dict[str, Any]:
    starts, ends = whole.start_levels(), whole.end_levels()
    song = song_level(starts)
    document: dict[str, Any] = {
        "asked": job.asked(),
        "sample_rate": whole.sample_rate,
        "total_samples": whole.total_samples,
        "identity": whole.identity,
        "start": _quiet_document(edge_quiet(starts, song_db=song, sound=_sound(whole, "start"))),
        "end": _quiet_document(edge_quiet(ends, song_db=song, sound=_sound(whole, "end"))),
    }
    if job.copy is not None:
        if copy is not None and _verdict(copy) == "read":
            compared = song_edges.compare_edges(
                whole, copy, extra_start=job.extra_start, extra_end=job.extra_end
            )
            if compared is not None:
                document["edges"] = [asdict(compared.start), asdict(compared.end)]
                document["match"] = compared.match
                document["copy_seconds"] = round(copy.seconds, 3)
    elif job.compares:
        document["edges"] = [
            asdict(_at_pause(whole, whole.head, starts, song, job.pauses_start)),
            asdict(_at_pause(whole, whole.tail, ends, song, job.pauses_end, backwards=True)),
        ]
    return document


def _sound(whole: WholeRead, side: Literal["start", "end"]) -> EdgeSound:
    data = whole.head if side == "start" else whole.tail
    return EdgeSound(
        data, whole.sample_rate, whole.channels, whole.total_samples, at_end=side == "end"
    )


def _at_pause(
    whole: WholeRead,
    data: bytes,
    levels: Sequence[float],
    song: float | None,
    pauses: Pauses,
    *,
    backwards: bool = False,
) -> EdgeEvidence:
    """The edge of a file without another copy, split at the pause that best parts two songs."""

    plain = EdgeEvidence(0.0, abrupt=is_abrupt(sound_at_edge(levels), song))
    if not plain.abrupt or not pauses:
        return plain
    samples = song_edges.heard(data, whole.sample_rate, whole.channels)
    if backwards:
        samples = samples[::-1]
    return max(
        (song_edges.pause_change(samples, pause) for pause in pauses),
        key=lambda edge: (
            edge.change is not None and edge.change.different,
            edge.pause_seconds,
        ),
    )


# -- the kept documents ----------------------------------------------------------------------------


def documents_fit(edges: Mapping[str, Any], exact: Mapping[str, Any] | None) -> bool:
    """Whether what was kept about a file can be read again; if not, the file is measured anew."""

    try:
        for name in ("start", "end"):
            if not isinstance(edges[name], Mapping):
                return False
        kept_edge(edges, "start")
        kept_edge(edges, "end")
        if exact is not None:
            if min(int(exact["sample_rate"]), int(exact["total_samples"])) <= 0:
                return False
            kept_quiet(exact.get("start"))
            kept_quiet(exact.get("end"))
            kept_evidence(exact.get("edges"))
            return bool(exact["asked"][0] and exact["identity"])
    except (AttributeError, LookupError, TypeError, ValueError):
        return False
    return True


def is_abrupt(edge_db: float, song_db: float | None) -> bool:
    """Whether a file starts or stops in the middle of sound."""

    return song_db is not None and edge_db > max(_ABRUPT_DB, song_db - _ABRUPT_BELOW_SONG_DB)


@dataclass(frozen=True, slots=True)
class KeptEdge:
    """One edge of the quick look, as it was kept."""

    quiet: EdgeQuiet = field(default_factory=EdgeQuiet)
    edge_db: float = DIGITAL_ZERO_DB
    pauses: Pauses = ()
    abrupt: bool = False


def kept_edge(edges: Mapping[str, Any], name: Literal["start", "end"]) -> KeptEdge:
    document = edges.get(name)
    if not isinstance(document, Mapping):
        return KeptEdge()
    song = edges.get("song_db")
    edge_db = float(document.get("edge_db", DIGITAL_ZERO_DB))
    return KeptEdge(
        kept_quiet(document.get("quiet")),
        edge_db,
        tuple((float(first), float(last)) for first, last in document.get("pauses") or ()),
        is_abrupt(edge_db, float(song) if isinstance(song, int | float) else None),
    )


def _quiet_document(quiet: EdgeQuiet) -> dict[str, Any]:
    return {
        "digital": None if quiet.digital is None else asdict(quiet.digital),
        "near": None if quiet.near is None else asdict(quiet.near),
    }


def kept_quiet(document: object) -> EdgeQuiet:
    if not isinstance(document, Mapping):
        return EdgeQuiet()
    parts = [
        EdgeSilence(**value) if isinstance(value, Mapping) else None
        for value in (document.get("digital"), document.get("near"))
    ]
    return EdgeQuiet(parts[0], parts[1])


def kept_evidence(document: object) -> tuple[EdgeEvidence, EdgeEvidence] | None:
    """Both edges of a comparison, or None when there was none."""

    if not isinstance(document, list) or len(document) != 2:
        return None
    found: list[EdgeEvidence] = []
    for value in document:
        if not isinstance(value, Mapping):
            return None
        change = value.get("change")
        if isinstance(change, Mapping):
            tempos = change.get("tempos") or (None, None)
            keys = change.get("keys") or (None, None)
            change = SoundChange(
                float(change["timbre_db"]),
                change.get("harmony"),
                (tempos[0], tempos[1]),
                (keys[0], keys[1]),
            )
        found.append(EdgeEvidence(**{**value, "change": change}))
    return found[0], found[1]


__all__ = [
    "SCAN_VERSION",
    "EdgeJob",
    "ExactJob",
    "FileSnapshot",
    "KeptEdge",
    "Pauses",
    "ReadAnswer",
    "ReadOutcome",
    "documents_fit",
    "is_abrupt",
    "kept_edge",
    "kept_evidence",
    "kept_quiet",
    "read_exactly",
    "read_file_edges",
]
