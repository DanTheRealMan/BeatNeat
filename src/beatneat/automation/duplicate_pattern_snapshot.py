"""The last complete duplicate comparison, an atomic cache with byte offsets by pattern."""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
from bisect import bisect_left
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, BinaryIO, Final, cast
from unicodedata import normalize
from uuid import uuid4

from beatneat.application.duplicate_patterns import PATTERNS, PatternCount
from beatneat.automation.duplicate_plex_snapshot import PlexMarkedGroups

if TYPE_CHECKING:
    from beatneat.automation.duplicate_compare_checkpoint import CheckpointSession

_PREFIX: Final = b"MP3 Cleaner duplicate patterns 1 "
_EMPTY_HEADER: Final = _PREFIX + b"00000000000000000000\n"
_MAX_INDEX_BYTES: Final = 32 * 1024 * 1024
_MAX_GROUP_BYTES: Final = 8 * 1024 * 1024
PATTERN_IDS: Final = frozenset(pattern.id for pattern in PATTERNS)
SNAPSHOT_NAME: Final = "duplicate-patterns-v1.jsonl"
SAVED_SUBSETS: Final = frozenset(
    {"lossless", "many_copies", "skipped", "plex", "removable", "kept"}
)
_WORD = re.compile(r"[^\W_]+")
_NO_PLEX_FACTS: Final = PlexMarkedGroups()


@dataclass(frozen=True, slots=True)
class PatternReport:
    path: Path
    generation: str
    before_publish: Callable[[], None]
    # 0.8.61: the comparison's checkpoint (``automation/duplicate_compare_checkpoint``): the
    # groups are written to its partial file, which a Pause keeps and Continue goes on with.
    checkpoint: CheckpointSession | None = None


@contextmanager
def comparison_stream(path: Path, *, snapshot: PatternReport | None) -> Iterator[BinaryIO]:
    """Publish a saved comparison only after the writer completes the full audit."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if snapshot is None:
        with path.open("xb") as stream:
            yield stream
        return

    checkpoint = snapshot.checkpoint
    if checkpoint is not None:
        # 0.8.61: a paused (or interrupted) comparison keeps its partial file; a complete one
        # becomes the saved comparison, and its checkpoint goes.
        try:
            yield checkpoint.stream
        finally:
            checkpoint.close_stream()
        snapshot.before_publish()
        _replace(checkpoint.partial_path, path)
        checkpoint.published()
        return

    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(mode="w+b", dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            yield cast(BinaryIO, stream)
        snapshot.before_publish()
        _replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


# 0.8.60: Windows refuses to replace a file another handle has open (a page read in another
# thread or process, a virus scanner): the comparison waits briefly for it instead of failing
# after all its work.
_REPLACE_ATTEMPTS: Final = 20
_REPLACE_PAUSE_SECONDS: Final = 0.1


def _replace(source: Path, target: Path) -> None:
    for attempt in range(_REPLACE_ATTEMPTS):
        try:
            os.replace(source, target)
        except PermissionError:
            if attempt + 1 == _REPLACE_ATTEMPTS:
                raise
            time.sleep(_REPLACE_PAUSE_SECONDS)
        else:
            return


def write_line(stream: BinaryIO, document: Mapping[str, Any]) -> None:
    stream.write(json.dumps(document, ensure_ascii=False).encode("utf-8") + b"\n")


def _words(text: str) -> list[str]:
    return _WORD.findall(normalize("NFKC", text).casefold())


@dataclass(slots=True)
class _FilterIndex:
    """Saved offsets by title/artist word, subset and exact group ID."""

    words: dict[str, list[int]] = field(default_factory=dict)
    subsets: dict[str, list[int]] = field(default_factory=dict)
    groups: dict[str, int] = field(default_factory=dict)
    vocabulary: list[str] = field(default_factory=list, init=False)

    def add(self, position: int, item: Mapping[str, Any]) -> None:
        members = item["members"]
        words = {
            word
            for member in members
            for name in ("title", "artist")
            for word in _words(str(member.get(name) or ""))
        }
        for word in words:
            self.words.setdefault(word, []).append(position)
        # A lossless file made from a lossy one is found here too: its format is lossless.
        if any(member.get("lossless") or member.get("made_from") for member in members):
            self.subsets.setdefault("lossless", []).append(position)
        if len(members) >= 6:
            self.subsets.setdefault("many_copies", []).append(position)
        self.subsets.setdefault("removable" if item.get("removable") else "kept", []).append(
            position
        )
        self.groups[item["group_id"]] = position

    def document(self) -> dict[str, Any]:
        return {"words": self.words, "subsets": self.subsets, "groups": self.groups}

    def matching(
        self,
        offsets: list[int],
        search: str,
        subsets: Sequence[str],
        skipped_groups: Sequence[str],
        plex_groups: frozenset[str],
    ) -> set[int]:
        candidates = set(offsets)
        if search and not self.vocabulary:
            self.vocabulary = sorted(self.words)
        vocabulary = self.vocabulary
        for query in dict.fromkeys(_words(search)):
            found: set[int] = set()
            for index in range(bisect_left(vocabulary, query), len(vocabulary)):
                word = vocabulary[index]
                if not word.startswith(query):
                    break
                found.update(self.words[word])
            candidates.intersection_update(found)
        selected_groups = {"skipped": skipped_groups, "plex": plex_groups}
        for subset in subsets:
            if subset in selected_groups:
                candidates.intersection_update(
                    self.groups[group] for group in selected_groups[subset] if group in self.groups
                )
            else:
                candidates.intersection_update(self.subsets.get(subset, ()))
        return candidates


class ComparisonIndex:
    """Byte offsets of the full audit and of each deciding pattern within it."""

    def __init__(self, stream: BinaryIO, generation: str, *, header: bool = True):
        self._stream = stream
        self._generation = generation
        self._offsets: list[int] = []
        self._patterns: dict[str, list[int]] = {}
        self._filters: _FilterIndex | None = _FilterIndex()
        if header:
            stream.write(_EMPTY_HEADER)

    @classmethod
    def resume(cls, stream: BinaryIO, generation: str, length: int) -> ComparisonIndex:
        """0.8.61: go on with a paused comparison's partial file: its first ``length`` bytes (the
        header and every group written up to the checkpoint) are indexed again, anything after
        them (written after the last checkpoint) is cut off, and the next group is written at
        the end. Raises ``ValueError`` when the file does not hold whole groups up to there."""

        index = cls(stream, generation, header=False)
        stream.seek(0)
        first = stream.read(len(_EMPTY_HEADER))
        if first != _EMPTY_HEADER or length < len(first):
            raise ValueError("Unexpected comparison header.")
        position = len(first)
        while position < length:
            record = stream.readline(_MAX_GROUP_BYTES + 1)
            if not record.endswith(b"\n") or position + len(record) > length:
                raise ValueError("Incomplete comparison record.")
            document = _object(record)
            if document.get("kind") != "group":
                raise ValueError("Unexpected comparison record.")
            index._offsets.append(position)
            index._patterns.setdefault(cast(str, document.get("pattern")), []).append(position)
            if index._filters is not None:
                index._filters.add(position, document)
            position += len(record)
        stream.seek(length)
        stream.truncate()
        return index

    @property
    def groups(self) -> int:
        """The groups written so far."""

        return len(self._offsets)

    def add(self, pattern: str, document: Mapping[str, Any] | None = None) -> None:
        offset = self._stream.tell()
        self._offsets.append(offset)
        self._patterns.setdefault(pattern, []).append(offset)
        if document is None:
            self._filters = None
        if self._filters is not None and document is not None:
            self._filters.add(offset, document)

    def finish(
        self, *, summary: dict[str, Any], clusters: int, inventory: int, compared_at: str
    ) -> None:
        index_at = self._stream.tell()
        document = {
            "generation": self._generation,
            "comparison_id": uuid4().hex,
            "offsets": self._offsets,
            "patterns": self._patterns,
            "summary": summary,
            "clusters_total": clusters,
            "inventory_files": inventory,
            "compared_at": compared_at,
        }
        if self._filters is not None:
            document["filters"] = self._filters.document()
        encoded = json.dumps(document, ensure_ascii=False).encode("utf-8") + b"\n"
        if len(encoded) > _MAX_INDEX_BYTES and "filters" in document:
            # Keep an otherwise readable comparison usable at the existing cache size limit.
            # Its optional search index can still be built in memory on the first filtered read.
            del document["filters"]
            write_line(self._stream, document)
        else:
            self._stream.write(encoded)
        self._stream.seek(0)
        self._stream.write(_PREFIX + f"{index_at:020d}\n".encode("ascii"))


def _object(raw: bytes) -> dict[str, Any]:
    found = json.loads(raw)
    if not isinstance(found, dict):
        raise ValueError("Expected a comparison record.")
    return found


def _read_group(stream: BinaryIO, position: int, *, start: int, stop: int) -> dict[str, Any]:
    if type(position) is not int or not start <= position < stop:
        raise ValueError("Invalid comparison position.")
    stream.seek(position)
    record = stream.readline(_MAX_GROUP_BYTES + 1)
    if len(record) > _MAX_GROUP_BYTES:
        raise ValueError("Comparison group is too large.")
    item = _object(record)
    if item.pop("kind", None) != "group":
        raise ValueError("Unexpected comparison record.")
    return item


# Older comparisons remain useful without re-reading the library or rewriting the snapshot.
_cached_legacy: tuple[str, _FilterIndex] | None = None
_cached_filters: tuple[str, _FilterIndex] | None = None
_cached_index: tuple[tuple[int, ...], dict[str, Any]] | None = None


def _filters(stream: BinaryIO, index: Mapping[str, Any], *, start: int, stop: int) -> _FilterIndex:
    global _cached_filters, _cached_legacy
    identity = index["comparison_id"]
    document = index.get("filters")
    if isinstance(document, dict) and (
        "removable" in document["subsets"] or "kept" in document["subsets"]
    ):
        cached_filters = _cached_filters
        if cached_filters is not None and cached_filters[0] == identity:
            return cached_filters[1]
        filters = _FilterIndex(document["words"], document["subsets"], document["groups"])
        _cached_filters = (identity, filters)
        return filters
    cached = _cached_legacy
    if cached is not None and cached[0] == identity:
        return cached[1]
    built = _FilterIndex()
    for position in index["offsets"]:
        built.add(position, _read_group(stream, position, start=start, stop=stop))
    _cached_legacy = (identity, built)
    return built


def _comparison_index(stream: BinaryIO, index_at: int, *, cache: bool) -> dict[str, Any]:
    """Hold one immutable tail. The open file handle pins the result across atomic replacements."""
    global _cached_index
    status = os.fstat(stream.fileno())
    stamp = (status.st_dev, status.st_ino, status.st_size, status.st_mtime_ns, index_at)
    cached = _cached_index
    if cache and status.st_ino and cached is not None and cached[0] == stamp:
        return cached[1]
    stream.seek(index_at)
    index_line = stream.readline(_MAX_INDEX_BYTES + 1)
    if len(index_line) > _MAX_INDEX_BYTES:
        raise ValueError("Comparison index is too large.")
    index = _object(index_line)
    if cache and status.st_ino:
        _cached_index = (stamp, index)
    return index


def _read_page(
    stream: BinaryIO,
    *,
    generation: str,
    pattern: str | None,
    limit: int,
    offset: int,
    search: str,
    subsets: Sequence[str],
    skipped_groups: Sequence[str],
    plex: PlexMarkedGroups,
    cache_index: bool,
) -> dict[str, Any]:
    first = stream.read(len(_EMPTY_HEADER))
    if len(first) != len(_EMPTY_HEADER) or not first.startswith(_PREFIX):
        raise ValueError("Unexpected comparison header.")
    index_at = int(first[len(_PREFIX) :])
    if not len(first) <= index_at < stream.seek(0, os.SEEK_END):
        raise ValueError("Incomplete comparison.")
    index = _comparison_index(stream, index_at, cache=cache_index)
    offsets = index["offsets"] if pattern is None else index["patterns"].get(pattern, [])
    if not isinstance(offsets, list):
        raise ValueError("Invalid comparison offsets.")
    plex_current = (
        plex.comparison_id == index["comparison_id"] and index["generation"] == generation
    )
    summary = deepcopy(index["summary"])
    if search or subsets or skipped_groups:
        filters = _filters(stream, index, start=len(first), stop=index_at)
        # Every pattern is a choice, including when a different one is selected.
        # Match the words and subsets once, before paging, without changing the saved totals.
        matches = filters.matching(
            index["offsets"],
            search,
            subsets,
            skipped_groups,
            plex.group_ids if plex_current else frozenset(),
        )
        for entry in summary.get("patterns", ()):
            entry["matching_groups"] = len(
                matches.intersection(index["patterns"].get(entry["id"], ()))
            )
        offsets = [position for position in offsets if position in matches]
        skipped = {filters.groups[group] for group in skipped_groups if group in filters.groups}
        matching_skipped = len(skipped.intersection(offsets)) if skipped else 0
    else:
        matching_skipped = 0
    items = [
        _read_group(stream, position, start=len(first), stop=index_at)
        for position in offsets[offset : offset + limit]
    ]
    next_offset = offset + len(items)
    return {
        **{
            name: index[name]
            for name in (
                "clusters_total",
                "inventory_files",
                "compared_at",
                "comparison_id",
            )
        },
        "summary": summary,
        "matching_skipped": matching_skipped,
        "compared": True,
        "stale": index["generation"] != generation,
        "plex_facts_observed_at": plex.observed_at if plex_current else None,
        "items": items,
        "count": len(items),
        "matching": len(offsets),
        "next_offset": next_offset if next_offset < len(offsets) else None,
    }


def pattern_page(
    path: Path,
    *,
    generation: str,
    pattern: str | None,
    limit: int,
    offset: int,
    search: str = "",
    subsets: Sequence[str] = (),
    skipped_groups: Sequence[str] = (),
    plex: PlexMarkedGroups = _NO_PLEX_FACTS,
    cache_index: bool = True,
) -> dict[str, Any]:
    """Read one page and the complete comparison's counts without touching any music files."""
    try:
        with path.open("rb") as stream:
            page = _read_page(
                stream,
                generation=generation,
                pattern=pattern,
                limit=limit,
                offset=offset,
                search=search,
                subsets=subsets,
                skipped_groups=skipped_groups,
                plex=plex,
                cache_index=cache_index,
            )
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        page = {
            "summary": {"patterns": [PatternCount().document(item) for item in PATTERNS]},
            "clusters_total": 0,
            "inventory_files": 0,
            "compared_at": None,
            "comparison_id": None,
            "plex_facts_observed_at": None,
            "compared": False,
            "stale": False,
            "items": [],
            "count": 0,
            "matching": 0,
            "matching_skipped": 0,
            "next_offset": None,
        }
    return {
        **page,
        "pattern": pattern,
        "offset": offset,
        "limit": limit,
        "summary_scope": "library",
        "read_only": True,
    }
