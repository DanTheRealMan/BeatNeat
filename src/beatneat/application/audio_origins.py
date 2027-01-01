"""Which lossless files were made from a lossy one, from BeatNeat's own journals (0.9.9).

A FLAC file made from an MP3 file holds the MP3's audio in a bigger file. The duplicate ranking
counts such a file as its source (``domain.duplicate_copies.ranked_as``); this module says which
files those are:

- the format conversion journal names every file BeatNeat made and its source;
- the file is found again after a rename or a move, also one made outside BeatNeat and then
  scanned, and its later writes (tags, covers, repairs, volume, another lossless format) are
  followed by their exact bytes: it is known while its size and modification time are the ones
  such a write left;
- a FLAC file made since 0.9.9 is known by the checksum of its audio, whatever another program
  did to its tags, name or folder;
- any other file changed by another program since is ``certain=False``: it may still be the same
  audio with new tags, or another recording put in its place. Then a person decides.

0.9.11: :meth:`AudioOrigins.sound_of` says the same of the Sound workshop: what it did to a file
of any format, and whose copy the file is. Its files carry a note in their tags too
(``domain.sound_note``), for a file the journals don't know.

Nothing is written, and only a FLAC file that may be one of these is opened (its header).
"""

from __future__ import annotations

import threading
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path, PureWindowsPath
from typing import Any, Final, Protocol

from sqlalchemy.orm import Session, sessionmaker

from beatneat.db.audio_origin_repository import (
    AudioOriginRepository,
    ByteKey,
    ByteState,
    CopyTagWrite,
    KnownFile,
    MadeFile,
)
from beatneat.db.inventory_scope import normalize_path
from beatneat.domain.audio_quality import LossyOrigin
from beatneat.domain.duplicate_copies import FormatClass, format_class, lossless_suffix
from beatneat.domain.format_conversion import ConversionTarget
from beatneat.domain.sound_note import (
    SAVE_STEP,
    Mark,
    WorkshopSound,
    changes_beyond_format,
    stronger,
)

# A copied file keeps its modification time: to within a hundredth of a second, or to within two
# seconds on a file system that stores whole seconds only.
_SAME_TIME_NS: Final = 10_000_000
_SECOND_NS: Final = 1_000_000_000
# A file's length of history through conversions (MP3 to FLAC to WAV ...).
_MAXIMUM_CHAIN: Final = 16
_CODECS: Final = {
    ".mp3": "mp3",
    ".mp2": "mp2",
    ".m4a": "aac",
    ".m4b": "aac",
    ".mp4": "aac",
    ".aac": "aac",
    ".ogg": "vorbis",
    ".oga": "vorbis",
    ".opus": "opus",
    ".wma": "wma",
    ".mpc": "musepack",
    ".wv": "wavpack",
}
# A bitrate worked out from a file's size counts its cover too, so it is capped at a format's
# highest usual rate.
_HIGHEST_KBPS: Final = 320.0


class LibraryFile(Protocol):
    """The inventory facts of the file asked about (an audit's ``CopyRow``)."""

    @property
    def record_id(self) -> int: ...
    @property
    def path(self) -> str: ...
    @property
    def size_bytes(self) -> int: ...
    @property
    def modified_time_ns(self) -> int: ...
    @property
    def duration(self) -> float | None: ...


@dataclass(frozen=True, slots=True)
class ScannedFile:
    """One inventory file, for the callers that have no ``CopyRow``."""

    record_id: int
    path: str
    size_bytes: int
    modified_time_ns: int
    duration: float | None = None


@dataclass(frozen=True, slots=True)
class FoundOrigin:
    """The lossy file a lossless one was made from. Not ``certain``: the file changed outside
    BeatNeat since, or several conversions fit it and name different sources."""

    origin: LossyOrigin
    certain: bool = True


@dataclass(frozen=True, slots=True)
class _Fit:
    """The conversions whose file this is, newest first, and whether it is one for sure."""

    files: tuple[MadeFile, ...]
    certain: bool


@dataclass(slots=True)
class _Index:
    """The conversions of one library, by the files they are now."""

    by_record: dict[int, list[MadeFile]] = field(default_factory=lambda: defaultdict(list))
    by_path: dict[str, list[MadeFile]] = field(default_factory=lambda: defaultdict(list))
    # (size, suffix) of files that may have been moved outside BeatNeat: their last modification
    # time and what they were.
    moved: dict[tuple[int, str], list[tuple[int, MadeFile]]] = field(
        default_factory=lambda: defaultdict(list)
    )
    # The FLAC files with a known audio checksum, by their length in tenths of a second.
    marked: dict[int, list[MadeFile]] = field(default_factory=lambda: defaultdict(list))
    holders: dict[MadeFile, int | None] = field(default_factory=dict)
    sources: dict[MadeFile, KnownFile | None] = field(default_factory=dict)
    # The Library's records of all these files.
    known: dict[int, KnownFile] = field(default_factory=dict)
    # The file that took the place of another one, by the record of that one.
    replaced: dict[int, KnownFile] = field(default_factory=dict)
    writes: dict[ByteKey, list[ByteState]] = field(default_factory=dict)
    # The later corrections of the workshop's copies, oldest first.
    corrections: list[CopyTagWrite] = field(default_factory=list)


def flac_stream(path: Path | str) -> tuple[str, float | None] | None:
    """The checksum of the decoded audio a FLAC file states in its header, and its length in
    seconds (None: it states no checksum)."""

    from mutagen import MutagenError
    from mutagen.flac import FLAC

    try:
        opened: Any = FLAC(str(path))  # type: ignore[no-untyped-call]
        value = int(getattr(opened.info, "md5_signature", 0) or 0)
        seconds = getattr(opened.info, "length", None)
    except (MutagenError, OSError, ValueError, TypeError):
        return None
    return (f"{value:032x}", float(seconds) if seconds else None) if value else None


def flac_stream_md5(path: Path | str) -> str | None:
    stream = flac_stream(path)
    return None if stream is None else stream[0]


def same_time(written: int, found: int) -> bool:
    """Whether a file's modification time is the one a write of BeatNeat's left."""

    gap = abs(found - written)
    return gap <= _SAME_TIME_NS or (found % _SECOND_NS == 0 and gap <= 2 * _SECOND_NS)


class AudioOrigins:
    """The origins of one audit's files (thread-safe; the journals are read once, on demand)."""

    def __init__(
        self,
        session_factory: sessionmaker[Session] | None,
        *,
        stream_md5: Callable[[Path | str], str | None] = flac_stream_md5,
    ) -> None:
        self._session_factory = session_factory
        self._stream_md5 = stream_md5
        self._lock = threading.RLock()
        self._index: _Index | None = None
        self._states: dict[ByteState, dict[ByteKey, frozenset[int]]] = {}
        self._fits: dict[tuple[int, str, int, int], _Fit | None] = {}
        self._found: dict[tuple[int, str, int, int], FoundOrigin | None] = {}
        self._sounds: dict[tuple[int, str, int, int], WorkshopSound | None] = {}

    def _loaded(self) -> _Index:
        with self._lock:
            if self._index is None:
                self._index = self._load()
            return self._index

    def _load(self) -> _Index:
        index = _Index()
        if self._session_factory is None:
            return index
        with self._session_factory() as session:
            repository = AudioOriginRepository(session)
            made = repository.made_files()
            if not made:
                return index
            index.writes = repository.audio_writes()
            index.corrections = repository.copy_tag_writes()
            targets = repository.records_at(
                [(file.target_path, file.completed_at) for file in made]
            )
            sources = repository.records_at([(file.source_path, file.started_at) for file in made])
            known = index.known = repository.records(
                record_id for record_id in (*targets, *sources) if record_id is not None
            )
        for file, target, source in zip(made, targets, sources, strict=True):
            index.holders[file] = target
            index.sources[file] = None if source is None else known.get(source)
            holder = None if target is None else known.get(target)
            if source is not None and source != target and holder and not file.kept_source:
                index.replaced[source] = holder
            if target is None:
                index.by_path[file.target_path].append(file)
            else:
                index.by_record[target].append(file)
            if file.stream_md5 and file.stream_seconds and _own_audio(file):
                index.marked[round(file.stream_seconds * 10)].append(file)
            if file.modified_time_ns is not None:
                index.moved[(file.size_bytes, file.suffix)].append((file.modified_time_ns, file))
            if holder is not None:
                suffix = PureWindowsPath(holder.path).suffix.casefold()
                index.moved[(holder.size_bytes, suffix)].append((holder.modified_time_ns, file))
        return index

    # -- one file ------------------------------------------------------------------------------

    def of(self, row: LibraryFile) -> FoundOrigin | None:
        """What a file was made from (None: nothing says it came from a lossy one). A lossy file
        has one only if the Sound workshop made it."""

        index = self._loaded()
        if not index.holders:
            return None
        key = (row.record_id, row.path, row.size_bytes, row.modified_time_ns)
        with self._lock:
            if key not in self._found:
                fit = self._fit(index, row, key)
                self._found[key] = None if fit is None else self._origin(index, fit, row)
            return self._found[key]

    def sound_of(self, row: LibraryFile) -> WorkshopSound | None:
        """What the Sound workshop did to a file (None: it didn't make it)."""

        index = self._loaded()
        if not index.holders:
            return None
        key = (row.record_id, row.path, row.size_bytes, row.modified_time_ns)
        with self._lock:
            if key not in self._sounds:
                fit = self._fit(index, row, key)
                self._sounds[key] = None if fit is None else self._sound(index, fit)
            return self._sounds[key]

    def at(self, path: Path | str) -> LossyOrigin | None:
        """What the file at ``path`` was made from, by what the inventory holds, or last held,
        for it (None also when it isn't certain)."""

        if self._session_factory is None or not self._loaded().holders:
            return None
        with self._session_factory() as session:
            row = AudioOriginRepository(session).scanned(normalize_path(path))
        found = None if row is None else self.of(ScannedFile(*row))
        return found.origin if found is not None and found.certain else None

    def format_class(self, path: Path | str) -> FormatClass:
        """The format class the file at ``path`` counts as: by its name, and lossy when it was
        made from a lossy file."""

        lossless = lossless_suffix(PureWindowsPath(path).suffix)
        return format_class(lossless and self.at(path) is None)

    def _fit(self, index: _Index, row: LibraryFile, key: tuple[int, str, int, int]) -> _Fit | None:
        if key not in self._fits:
            self._fits[key] = self._find(index, row)
        return self._fits[key]

    def _find(self, index: _Index, row: LibraryFile) -> _Fit | None:
        candidates = [
            *index.by_record.get(row.record_id, ()),
            *index.by_path.get(normalize_path(row.path), ()),
        ]
        suffix = PureWindowsPath(row.path).suffix.casefold()
        if not candidates:
            candidates = [
                file
                for modified, file in index.moved.get((row.size_bytes, suffix), ())
                if same_time(modified, row.modified_time_ns)
            ]
        if not candidates and (copies := self._same_stream(index, row, suffix)):
            return _Fit(tuple(copies), certain=True)
        candidates.sort(key=lambda file: file.completed_at, reverse=True)
        known = [file for file in candidates if file.suffix == suffix]
        matching = [
            file
            for file in known
            if self._as_written(index, file, row.size_bytes, row.modified_time_ns)
        ]
        if not matching and suffix == ".flac" and any(file.stream_md5 for file in known):
            checksum = self._stream_md5(row.path)
            matching = [file for file in known if file.stream_md5 and file.stream_md5 == checksum]
        if matching:
            return _Fit(tuple(matching), certain=True)
        return _Fit((known[0],), certain=False) if known else None

    def _origin(self, index: _Index, fit: _Fit, row: LibraryFile) -> FoundOrigin | None:
        if fit.certain:
            return self._agreed(index, fit.files, row)
        return self._answer(index, fit.files[0], row, certain=False)

    def _sound(self, index: _Index, fit: _Fit) -> WorkshopSound | None:
        """What was done to the file on its whole way here. Where several writes fit it, the most
        that any of them did."""

        found: WorkshopSound | None = None
        for file in fit.files:
            chain, known = self._chain(index, file)
            said = [step for step in chain if step.sound is not None]
            if not said:
                continue
            certain = fit.certain and known
            sources = tuple(
                dict.fromkeys(
                    path
                    for step in chain
                    if (path := self._present_source(index, step)) is not None
                )
            )
            original = self._original(index, said[0]) if said[0].kept_source else None
            here = _workshop_sound(said, sources=sources, original=original, certain=certain)
            found = here if found is None or here.rank < found.rank else found
        return found

    def _agreed(
        self, index: _Index, files: Sequence[MadeFile], row: LibraryFile
    ) -> FoundOrigin | None:
        """What the conversions that fit a file say, newest first. When they disagree, nothing is
        certain, and the file may come from the one with the lowest bit rate."""

        answers = [self._answer(index, file, row, certain=True) for file in files]
        found = [answer for answer in answers if answer is not None]
        if not found:
            return None
        said = {(it.origin.codec, round(it.origin.bitrate_kbps or 0)) for it in found}
        if len(said) == 1 and len(found) == len(answers):
            return found[0]
        lowest = min(found, key=lambda answer: answer.origin.bitrate_kbps or 0.0)
        return replace(lowest, certain=False)

    def _original(self, index: _Index, file: MadeFile) -> str | None:
        """Where the song is that a copy was made from. It is still that song after new tags from
        any program, and when a conversion put another format in its place."""

        source = original_of(index, file)
        return source.path if source is not None and source.present else None

    def _as_written(self, index: _Index, file: MadeFile, size: int, modified: int | None) -> bool:
        """Whether a file has the size and the modification time that one of BeatNeat's own
        writes left. The size alone says nothing: every WAV file of one length has the same."""

        return modified is not None and any(
            same_time(written, modified)
            for (length, _sha), times in self._later(index, file).items()
            if length == size
            for written in times
        )

    def _same_stream(self, index: _Index, row: LibraryFile, suffix: str) -> list[MadeFile]:
        """The made FLAC files that ``row`` is a copy of, whatever its place and tags are now,
        newest first. Only a file of the same length has its header read."""

        if suffix != ".flac" or not row.duration or not index.marked:
            return []
        near = round(row.duration * 10)
        same = [file for key in (near - 1, near, near + 1) for file in index.marked.get(key, ())]
        checksum = self._stream_md5(row.path) if same else None
        return [file for file in reversed(same) if file.stream_md5 == checksum]

    def _later(self, index: _Index, file: MadeFile) -> dict[ByteKey, frozenset[int]]:
        start = ByteState((file.size_bytes, file.sha256), file.modified_time_ns)
        return self._later_states(index, start)

    def _later_states(self, index: _Index, start: ByteState) -> dict[ByteKey, frozenset[int]]:
        """Every state BeatNeat's writes gave a file, with its modification times then."""

        known = self._states.get(start)
        if known is None:
            if self._session_factory is None:
                return {}  # without journals no file was made, so nobody asks
            with self._session_factory() as session:
                known = AudioOriginRepository(session).later_states(start, index.writes)
            self._states[start] = known
        return known

    # -- where it came from ---------------------------------------------------------------------

    def _chain(self, index: _Index, file: MadeFile) -> tuple[list[MadeFile], bool]:
        """The conversions behind ``file``, newest first, and whether every step's bytes are
        known. A step from a lossy file ends it, unless that file was made here itself."""

        chain, certain = [file], True
        while len(chain) < _MAXIMUM_CHAIN:
            last = chain[-1]
            source = index.sources[last]
            earlier = [
                made
                for made in (
                    index.by_record.get(source.record_id, ())
                    if source is not None
                    else index.by_path.get(last.source_path, ())
                )
                if made.completed_at <= last.started_at and made not in chain
            ]
            if not earlier:
                break
            fits = [
                made
                for made in reversed(earlier)
                if (
                    self._as_written(index, made, last.source_size, last.source_modified_ns)
                    if last.source_sha256 is None
                    else (last.source_size, last.source_sha256) in self._later(index, made)
                )
            ]
            if last.from_lossy and not fits:
                break
            # Two different files that fit a size and a time prove neither.
            named = last.source_sha256 is not None or len({made.sha256 for made in fits}) == 1
            certain = certain and bool(fits) and named
            chain.append(fits[0] if fits else earlier[-1])
        return chain, certain

    def _answer(
        self, index: _Index, file: MadeFile, row: LibraryFile, *, certain: bool
    ) -> FoundOrigin | None:
        chain, known = self._chain(index, file)
        lossy = [
            _lossy_origin(step, index.sources[step], row.duration)
            for step in chain
            if step.from_lossy
        ]
        if not lossy:
            return None
        return FoundOrigin(
            replace(
                # The first one, unless a later one left even more out.
                min(reversed(lossy), key=lambda origin: origin.bitrate_kbps or 0.0),
                sources=tuple(
                    dict.fromkeys(
                        path
                        for step in chain
                        if (path := self._present_source(index, step)) is not None
                    )
                ),
            ),
            certain=certain and known,
        )

    def _present_source(self, index: _Index, file: MadeFile) -> str | None:
        """Where the file's source is now, while it is still the audio it was made from."""

        source = index.sources[file]
        if source is None or not source.present:
            return None
        if PureWindowsPath(source.path).suffix.casefold() != file.source_suffix:
            return None
        if source.size_bytes == file.source_size:
            return source.path
        if file.source_sha256 is None:
            return None
        states = self._later_states(index, ByteState((file.source_size, file.source_sha256)))
        return source.path if any(size == source.size_bytes for size, _sha in states) else None


def original_of(index: _Index, file: MadeFile) -> KnownFile | None:
    """The Library's record of the song a copy was made from, or of the file that took its place
    since. None: the Library never knew it."""

    source = index.sources[file]
    for _step in range(_MAXIMUM_CHAIN):
        if source is None or source.present or source.record_id not in index.replaced:
            break
        source = index.replaced[source.record_id]
    return source


def _workshop_sound(
    said: Sequence[MadeFile], *, sources: tuple[str, ...], original: str | None, certain: bool
) -> WorkshopSound:
    """The workshop's writes behind one file (newest first) as one."""

    mark: Mark = "keeps"
    changed = False
    steps: dict[str, None] = {}
    for step in reversed(said):
        if step.sound is None:
            continue
        own: Mark = step.sound.mark.value
        kinds = [str(each.get("step")) for each in step.sound.steps]
        if changes_beyond_format(own, kinds, lossless=lossless_target(step)):
            changed = True
            names = zip(kinds, step.sound.step_names, strict=True)
            steps.update((name, None) for kind, name in names if kind != SAVE_STEP)
        mark = stronger(mark, own)
    return WorkshopSound(
        mark,
        tuple(steps),
        changed,
        sources,
        kept=said[0].kept_source,
        original=original,
        certain=certain,
    )


def _own_audio(file: MadeFile) -> bool:
    """Whether the audio itself tells a file from the one it was made from. That of an unchanged
    copy of a lossless song is the song's, and every other copy's of it."""

    return file.from_lossy or (
        file.sound is not None
        and changes_beyond_format(
            file.sound.mark.value,
            [str(step.get("step")) for step in file.sound.steps],
            lossless=lossless_target(file),
        )
    )


def lossless_target(file: MadeFile) -> bool:
    """Whether a file of the workshop was saved in a lossless format. An MP4 file says so in its
    Save step; without one it kept the format it had."""

    if file.sound is None:
        return lossless_suffix(file.suffix)
    target = next(
        (str(step.get("target")) for step in file.sound.steps if step.get("step") == SAVE_STEP),
        None,
    )
    if target is None:
        return lossless_suffix(file.suffix) or (
            file.sound.source_lossless and file.suffix == file.source_suffix
        )
    try:
        return ConversionTarget(target).lossless
    except ValueError:
        return lossless_suffix(file.suffix)


def _number(value: Any) -> float | None:
    usable = isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0
    return float(value) if usable else None


def _lossy_origin(file: MadeFile, source: KnownFile | None, duration: float | None) -> LossyOrigin:
    """The source's codec and bitrate: from the conversion's own mark, else from what the
    inventory knows of the source, else from its size and the length of the song."""

    mark = file.mark
    kbps = _number(mark.get("bitrate_kbps"))
    mode = mark.get("bitrate_mode")
    rate = _number(mark.get("sample_rate"))
    same = source is not None and source.size_bytes == file.source_size
    if source is not None and same:
        kbps = kbps or (source.bitrate / 1000 if source.bitrate else None)
        rate = rate or _number(source.sample_rate)
    if kbps is None and duration:
        kbps = min(file.source_size * 8 / duration / 1000, _HIGHEST_KBPS)
    return LossyOrigin(
        codec=str(mark.get("codec") or _CODECS.get(file.source_suffix, "unknown")),
        bitrate_kbps=None if kbps is None else round(kbps, 1),
        bitrate_mode=mode if isinstance(mode, str) else None,
        sample_rate=None if rate is None else int(rate),
    )


def conversion_mark(source: Path) -> dict[str, Any]:
    """The lasting mark a conversion from a lossy file leaves in its journal: the source's codec,
    bitrate and sample rate as the duplicate ranking reads them."""

    from beatneat.audio.quality_analysis import read_header

    suffix = PureWindowsPath(source).suffix.casefold()
    mark: dict[str, Any] = {"codec": _CODECS.get(suffix) or suffix.lstrip(".") or "unknown"}
    try:
        header = read_header(source)
    except Exception:  # the conversion was verified; its mark never refuses it
        return mark
    if header.codec and header.codec != "unknown":
        mark["codec"] = header.codec
    mark["bitrate_kbps"] = header.bitrate_kbps
    mark["bitrate_mode"] = header.bitrate_mode
    mark["sample_rate"] = header.sample_rate
    return {name: value for name, value in mark.items() if value is not None}


__all__ = [
    "AudioOrigins",
    "FoundOrigin",
    "LibraryFile",
    "ScannedFile",
    "conversion_mark",
    "flac_stream",
    "flac_stream_md5",
    "original_of",
    "same_time",
]
