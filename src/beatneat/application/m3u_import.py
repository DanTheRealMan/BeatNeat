"""Match an M3U file by local file identity and exact Plex paths, preserving source order."""

from __future__ import annotations

import os
import stat
from collections import defaultdict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path
from typing import Any
from unicodedata import normalize

from sqlalchemy import select

from beatneat.application.batch_planning import plan_digest
from beatneat.application.companion_files import CompanionFileError
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    _assert_no_reparse_components,
)
from beatneat.application.playlist_file_updates import MAX_PLAYLIST_BYTES
from beatneat.application.plex_integration import (
    PlexClient,
    PlexIntegrationError,
    PlexListingChangedError,
    PlexPathMapper,
    plex_path_spelling,
)
from beatneat.application.plex_nfo_planning import (
    NfoFileSnapshot,
    SidecarReadLimitError,
    read_sidecar_file,
)
from beatneat.audio.formats import SUPPORTED_MEDIA_SUFFIXES
from beatneat.db.engine import SessionFactory
from beatneat.db.inventory_path_history import inventory_path_history
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import InventoryRecordModel
from beatneat.domain.playlist_files import (
    PLAYLIST_SUFFIXES,
    LocalPlaylistEntry,
    local_playlist_entries,
)

_REASONS = {
    "matched": "",
    "outside": "This file is outside the music folder shared with Plex.",
    "unscanned": "Wait for Plex to scan this song, then preview the playlist again.",
    "missing": "No file was found here or at a known new location.",
    "ambiguous": "More than one song fits.",
    "unsupported": "Use a local path to a supported song. Links and streams are skipped.",
    "changed": "The file could not be verified. Check its location and scan the folder again.",
}


@dataclass(frozen=True, slots=True)
class PlaylistMatches:
    source: NfoFileSnapshot
    encoding: str
    entries: list[dict[str, Any]]
    order: tuple[str, ...]
    plex_paths: tuple[str, ...]
    evidence: str
    # A weak Plex spelling must stay unclaimed until the final local check.
    unclaimed: tuple[Path, ...] = ()


@dataclass(frozen=True, slots=True)
class _Song:
    identifier: int
    path: Path
    size: int
    modified_ns: int
    status: str


@dataclass(frozen=True, slots=True)
class _Match:
    outcome: str
    plex_path: str | None = None
    moved_to: Path | None = None
    basis: tuple[int, ...] = ()
    local: Path | None = None


def read_playlist(
    source: Path, *, known: bool = False, importing: bool = False
) -> tuple[NfoFileSnapshot, bytes]:
    """``known``: a file the check of the Library's own folders found, also on a network path."""

    from beatneat.domain.playlist_files import IMPORT_SUFFIXES

    if (
        not source.is_absolute()
        or (
            source.suffix.casefold() not in PLAYLIST_SUFFIXES
            and not (importing and source.suffix.casefold() in IMPORT_SUFFIXES)
        )
        or ".." in source.parts
        or (not known and str(source).startswith(("//", "\\\\")))
        or ":" in str(source).removeprefix(source.drive)
    ):
        raise ValueError("Choose an absolute path to a local .m3u or .m3u8 file.")
    try:
        _assert_no_reparse_components(source)
        return read_sidecar_file(source, maximum_bytes=MAX_PLAYLIST_BYTES)
    except SidecarReadLimitError as exc:
        raise ValueError("The playlist file is larger than 8 MB.") from exc
    except (OSError, MetadataMutationError, CompanionFileError) as exc:
        raise ValueError("The playlist must be a readable, regular file without links.") from exc


def _records(
    factory: SessionFactory, paths: list[Path]
) -> tuple[dict[str, _Song], dict[str, dict[int, _Song | None]]]:
    """Read all claims in bounded SQL batches on one snapshot. Never prefer the newest."""
    current: dict[str, _Song] = {}
    previous: dict[str, dict[int, _Song | None]] = defaultdict(dict)
    track = InventoryRecordModel
    fields = track.id, track.path, track.size_bytes, track.modified_time_ns, track.status
    history = inventory_path_history.c
    with factory() as session:
        session.connection().exec_driver_sql("BEGIN")
        for start in range(0, len(paths), 400):
            keys = [normalize_path(path) for path in paths[start : start + 400]]
            for key, identifier, name, size, modified, status in session.execute(
                select(track.normalized_path, *fields).where(
                    track.normalized_path.in_(keys), track.status != "unavailable"
                )
            ):
                current[key] = _Song(identifier, Path(name), size, modified, status)
            for key, owner, identifier, name, size, modified, status in session.execute(
                select(history.normalized_path, history.inventory_record_id, *fields)
                .select_from(
                    inventory_path_history.outerjoin(track, history.inventory_record_id == track.id)
                )
                .where(history.normalized_path.in_(keys))
                .distinct()
            ):
                previous[key][owner] = (
                    _Song(identifier, Path(name), size, modified, status)
                    if identifier is not None
                    else None
                )
    return current, previous


def _mapped(mapper: PlexPathMapper, path: Path) -> str | None:
    if not path.is_absolute() or ".." in path.parts:
        return None
    try:
        mapped = mapper.to_plex(path)
    except PlexIntegrationError:
        return None
    return mapped if mapper.to_windows(mapped) == Path(normalize("NFC", str(path))) else None


def _file(path: Path) -> os.stat_result | None:
    _assert_no_reparse_components(path)
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("Not a regular file.")
    return info


def _find(
    path: Path, mapper: PlexPathMapper, current: _Song | None, previous: dict[int, _Song | None]
) -> _Match:
    if path.suffix.casefold() not in SUPPORTED_MEDIA_SUFFIXES:
        return _Match("unsupported")
    mapped = _mapped(mapper, path)
    if mapped is None:
        return _Match("outside")
    if len(previous) > 1 or (current and previous and current.identifier not in previous):
        return _Match("ambiguous")
    moved = None
    try:
        info = _file(path)
        if info is not None:
            if previous and current is None:
                return _Match("ambiguous")
        else:
            if current is not None or not previous:
                return _Match("missing")
            current = next(iter(previous.values()))
            if current is None or current.status == "unavailable":
                return _Match("missing")
            moved = current.path
            mapped = _mapped(mapper, moved)
            if mapped is None:
                return _Match("outside")
            info = _file(moved)
            if info is None:
                return _Match("missing")
    except (OSError, MetadataMutationError, ValueError):
        return _Match("changed")
    if current is not None and (
        current.status == "unavailable"
        or (current.size, current.modified_ns) != (info.st_size, info.st_mtime_ns)
    ):
        return _Match("changed")
    basis = (
        current.identifier if current else 0,
        info.st_size,
        info.st_mtime_ns,
        info.st_dev,
        info.st_ino,
    )
    return _Match("matched", mapped, moved, basis, moved or path)


def _fallback_spellings(
    mapper: PlexPathMapper,
    missing: list[Path],
    matches: dict[str, _Match],
) -> dict[str, Path]:
    """Check only missing spellings, from the mapped root down, without following links."""

    @lru_cache(maxsize=32)
    def listing(folder: str) -> dict[str, list[str]]:
        _assert_no_reparse_components(Path(folder))
        names: dict[str, list[str]] = defaultdict(list)
        with os.scandir(folder) as entries:
            for entry in entries:
                names[normalize("NFC", entry.name).lower()].append(entry.name)
        return names

    found = {}
    root = len(mapper.windows_root.parts)
    for path in missing:
        # _find already required a safe round trip through this mapping.
        parent = Path(*path.parts[:root])
        try:
            for name in path.parts[root:]:
                nfc = normalize("NFC", name)
                options = listing(str(parent)).get(nfc.lower(), [])
                if not options:
                    break
                exact = [s for s in options if s == name]
                canonical = [s for s in options if normalize("NFC", s) == nfc]
                choices = exact or canonical or options
                if len(choices) != 1:
                    matches[str(path)] = _Match("ambiguous")
                    break
                parent /= choices[0]
            else:
                if str(parent) != str(path):
                    found[str(path)] = parent
        except (OSError, MetadataMutationError):
            matches[str(path)] = _Match("changed")
    return found


def _local_matches(
    factory: SessionFactory,
    mapper: PlexPathMapper,
    records: tuple[LocalPlaylistEntry, ...],
    progress: Callable[[str], None],
) -> dict[str, _Match]:
    # Windows Path equality folds case. Plex may store both Song and SONG.
    paths = list({str(row.path): row.path for row in records if row.path is not None}.values())
    current, previous = _records(factory, paths)

    def resolve(path: Path) -> _Match:
        key = normalize_path(path)
        return _find(path, mapper, current.get(key), previous.get(key, {}))

    matches: dict[str, _Match] = {}
    with ThreadPoolExecutor(max_workers=6) as pool:
        for start in range(0, len(paths), 250):
            chunk = paths[start : start + 250]
            progress(f"Checking paths {start + 1:,} to {start + len(chunk):,} of {len(paths):,}.")
            matches.update(zip(map(str, chunk), pool.map(resolve, chunk), strict=True))
    missing = [
        path
        for path in paths
        if matches[str(path)].outcome == "missing" and normalize_path(path) not in previous
    ]
    alternatives = _fallback_spellings(mapper, missing, matches)
    if alternatives:
        original_records = current
        current, previous = _records(factory, list(alternatives.values()))
        for original, actual in alternatives.items():
            if normalize_path(original) in original_records:
                matches[original] = _Match("ambiguous")
                continue
            resolved = resolve(actual)
            if resolved.outcome == "matched" and resolved.moved_to is None:
                resolved = replace(resolved, plex_path=mapper.to_plex(original))
            matches[original] = resolved
    return matches


def _evidence(matches: dict[str, _Match]) -> str:
    return plan_digest(
        [(str(path), m.outcome, m.basis, m.plex_path, m.moved_to) for path, m in matches.items()]
    )


def playlist_unchanged(
    factory: SessionFactory,
    mapper: PlexPathMapper,
    source: Path,
    confirmed: PlaylistMatches,
    progress: Callable[[str], None],
) -> bool:
    """Recheck local evidence under the writer lease after the potentially long Plex scan."""
    snapshot, data = read_playlist(source)
    if snapshot != confirmed.source:
        return False
    _encoding, records = local_playlist_entries(source, data)
    matches = _local_matches(factory, mapper, records, progress)
    return _evidence(matches) == confirmed.evidence and not _claimed(factory, confirmed.unclaimed)


type _Candidates = dict[tuple[str, ...], set[tuple[str, str]]]


def _key(path: str) -> tuple[str, ...]:
    """Allow case and canonical accent spelling, never compatibility expansions."""
    return tuple(part.lower() for part in plex_path_spelling(normalize("NFC", path)))


def _claimed(factory: SessionFactory, paths: tuple[Path, ...]) -> set[Path]:
    """A distinct song may be present on disk or still claimed in the Library."""
    if not paths:
        return set()
    current, previous = _records(factory, list(paths))
    claimed = set()
    for path in paths:
        key = normalize_path(path)
        try:
            if key in current or key in previous or _file(path) is not None:
                claimed.add(path)
        except (OSError, MetadataMutationError, ValueError):
            claimed.add(path)
    return claimed


def _read_candidates(
    client: PlexClient,
    library: str,
    matches: dict[str, _Match],
    progress: Callable[[str], None],
    page_progress: Callable[[int, int], None] | None,
) -> _Candidates:
    wanted = {_key(row.plex_path) for row in matches.values() if row.plex_path}
    if not wanted:
        return {}
    for attempt in range(3):
        # Discard every partial result before restarting. A later page can reveal
        # a second item with the same path even if all names already matched.
        candidates: _Candidates = defaultdict(set)
        try:
            pages = client.iter_track_plays(
                library, page_size=500, verify_paths=True, page_progress=page_progress
            )
            for index, page in enumerate(pages, 1):
                progress(f"Checking Plex song paths, page {index:,}.")
                for track in page:
                    for item in track.file_paths:
                        key = _key(item)
                        if key in wanted:
                            candidates[key].add((track.rating_key, item))
            return candidates
        except PlexListingChangedError as exc:
            if attempt == 2:
                raise PlexListingChangedError(
                    "Plex kept changing while BeatNeat read the songs. "
                    "Wait for the scan to finish and preview again."
                ) from exc
            progress("The songs in Plex changed. Checking again from the start.")
    raise AssertionError("Unreachable playlist read.")


def _best_candidates(path: str, candidates: _Candidates) -> dict[str, str]:
    found = candidates.get(_key(path), set())
    if not found:
        return {}
    spelling = plex_path_spelling(path)
    canonical = plex_path_spelling(normalize("NFC", path))
    ranked: dict[int, dict[str, str]] = defaultdict(dict)
    for rating, actual in sorted(found):
        if actual == path:
            rank = 0
        elif plex_path_spelling(actual) == spelling:
            rank = 1
        elif plex_path_spelling(normalize("NFC", actual)) == canonical:
            rank = 2
        else:
            rank = 3
        ranked[rank][rating] = actual
    return ranked[min(ranked)]


def _checked_candidates(
    factory: SessionFactory,
    mapper: PlexPathMapper,
    matches: dict[str, _Match],
    candidates: _Candidates,
) -> tuple[dict[str, dict[str, str]], tuple[Path, ...]]:
    best: dict[str, dict[str, str]] = {}
    alternatives: dict[str, Path] = {}
    for match in matches.values():
        path, local = match.plex_path, match.local
        if path is None or local is None:
            continue
        best[path] = choices = _best_candidates(path, candidates)
        if len(choices) != 1:
            continue
        actual = next(iter(choices.values()))
        if plex_path_spelling(actual) == plex_path_spelling(path):
            continue
        # The normal Plex mapper NFC-normalizes every component. Preserve the
        # directory entry's literal spelling when checking for a second file.
        mapped = mapper.to_windows(actual)
        if mapped is None:
            best[path] = {}
            continue
        root = len(mapper.windows_root.parts)
        relative = plex_path_spelling(actual)[len(plex_path_spelling(str(mapper.plex_root))) :]
        alternate = Path(*local.parts[:root], *relative)
        if _mapped(mapper, alternate) is None or Path(normalize("NFC", str(alternate))) != mapped:
            best[path] = {}
        elif normalize_path(alternate) != normalize_path(local):
            alternatives[path] = alternate
    paths = tuple(dict.fromkeys(alternatives.values()))
    claimed = _claimed(factory, paths)
    for path, alternate in alternatives.items():
        if alternate in claimed:
            best[path] = {}
    return best, tuple(path for path in paths if path not in claimed)


def match_playlist(
    factory: SessionFactory,
    client: PlexClient,
    mapper: PlexPathMapper,
    library: str,
    source: Path,
    *,
    progress: Callable[[str], None] = lambda _: None,
    page_progress: Callable[[int, int], None] | None = None,
) -> PlaylistMatches:
    snapshot, data = read_playlist(source)
    encoding, records = local_playlist_entries(source, data)
    matches = _local_matches(factory, mapper, records, progress)
    candidates = _read_candidates(client, library, matches, progress, page_progress)
    checked, unclaimed = _checked_candidates(factory, mapper, matches, candidates)
    rows: list[dict[str, Any]] = []
    first: dict[str, int] = {}
    ordered_paths: list[str] = []
    for row in records:
        match = matches[str(row.path)] if row.path is not None else _Match("unsupported")
        outcome = match.outcome
        method = "history" if match.moved_to else "relative" if row.relative else "exact"
        position = None
        key = None
        if match.plex_path:
            keys = checked[match.plex_path]
            if len(keys) != 1:
                outcome = "ambiguous" if keys else "unscanned"
            else:
                key = next(iter(keys))
                if key in first:
                    outcome = "repeat"
                else:
                    first[key] = row.line
                    position = len(first)
                    ordered_paths.append(keys[key])
        rows.append(
            {
                "line": row.line,
                "path": row.text,
                "position": position,
                "current_path": str(match.moved_to) if match.moved_to else None,
                "method": method if row.path else None,
                "rating_key": key,
                "first_line": first[key] if key and outcome == "repeat" else None,
                "outcome": outcome,
                "reason": (
                    f"Repeated song. Kept line {first[key]}."
                    if key and outcome == "repeat"
                    else _REASONS[outcome]
                ),
            }
        )
    return PlaylistMatches(
        snapshot, encoding, rows, tuple(first), tuple(ordered_paths), _evidence(matches), unclaimed
    )
