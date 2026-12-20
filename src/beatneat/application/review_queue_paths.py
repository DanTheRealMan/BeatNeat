"""What Apply would do with a Review row's path, for many rows at once (0.8.36, part RA).

:func:`review_item_path_change_kind` (before 0.8.36 in ``ui/review_items``, which still offers
it) projects a queue row through the naming policy Apply uses: keep the path, rename the file in
its folder, or move it to another folder. It depends on the row, the naming settings and the
library roots only. Review works it out for every row of its queue: when the queue is read, and
again when a naming or path setting is saved (98 s for 200,000 rows on the GUI thread before
0.8.36, about 40 s for production's 81,000).

Two costs went:

* the library root of a row was found with ``Path.is_relative_to`` for each root, which makes a
  ``Path`` of every parent of the file for each of them (most of the time: 58 s of 79 s for
  81,000 rows with production's 11 roots); the same answer comes from the roots' and the file's
  case-normalized texts (:func:`_library_root_of`);
* :func:`path_change_kinds` works the rows out in worker processes
  (``application.parallel_work``, the ``worker_processes`` setting), in the rows' order, with
  the same answers as one at a time.

No widgets: the worker processes import this module, not Qt.
"""

from __future__ import annotations

import functools
import os
from collections.abc import Callable, Sequence
from pathlib import Path, PureWindowsPath
from typing import Final, Literal

from beatneat.application.album_name_parts import (
    NamedSong,
    SessionSource,
    own_album_parts,
    with_album_parts,
)
from beatneat.application.parallel_work import ordered_map, worker_processes
from beatneat.application.path_readiness import filename_limits
from beatneat.config import UserSettings
from beatneat.domain.identification import ReviewQueueItem
from beatneat.domain.metadata import normalize_position
from beatneat.domain.naming import (
    NamingError,
    NamingMetadata,
    check_kept_path,
    place_rendered_mp3_path,
    render_relative_media_path,
    visible_path_component,
    windows_media_paths_equivalent,
)
from beatneat.domain.path_limits import utf16_length

KEEP_CURRENT_PATH_MODE: Final = "keep_current"
# Fewer rows than this are worked here: waking the worker processes costs more (a row takes
# about 0.15 ms).
PARALLEL_ROWS: Final = 2_000

type PathChangeKind = Literal["none", "rename", "move"]


def review_item_path_change_kind(
    item: ReviewQueueItem,
    *,
    settings: UserSettings,
    available_roots: tuple[Path, ...],
) -> PathChangeKind:
    """Whether Apply would keep the row's path, rename the file, or move it to another folder
    (0.8.5: the apply bar's counts)."""

    source = Path(item.path).absolute()
    if settings.path_update_mode == KEEP_CURRENT_PATH_MODE:
        # Keep Current changes only a hidden name, to its visible spelling (0.7.27), and
        # (0.8.x, unreleased) a path too long to keep, renamed to fit under over_long_paths.
        if visible_path_component(source.name) != source.name:
            return "rename"
        if settings.over_long_paths != "shorten":
            return "none"
        found = _library_root_of(source, available_roots)
        if found is None:
            return "none"
        root, relative = found
        try:
            limits = filename_limits(settings, root)
            if utf16_length(str(relative)) <= limits.relative_path_characters:
                return "none"
            # Only an over-budget path can be a rename candidate. Check its structure before
            # showing that change. Apply still validates the exact path before writing.
            check = check_kept_path(relative, limits)
        except (NamingError, ValueError):
            return "none"
        return "rename" if check.too_long else "none"
    placed = _rendered_placement(item, source, settings=settings, available_roots=available_roots)
    if placed is None:
        return "none"
    current_relative, target_relative = placed
    if windows_media_paths_equivalent(target_relative, current_relative):
        return "none"
    same_folder = (
        str(PureWindowsPath(target_relative).parent).casefold()
        == str(current_relative.parent).casefold()
    )
    return "rename" if same_folder else "move"


def review_item_proposed_relative_path(
    item: ReviewQueueItem,
    *,
    settings: UserSettings,
    available_roots: tuple[Path, ...],
    session_factory: SessionSource | None = None,
) -> tuple[str, str] | None:
    """The row's current and proposed path below its Library folder, as Apply would render
    them under the naming settings (0.8.62, Review in a browser), or None when Apply keeps the
    path or the path cannot be rendered. Folder-relative: no Library folder in it.

    ``session_factory`` (0.9.2): the Library, for a name that holds the album's year."""

    source = Path(item.path).absolute()
    if settings.path_update_mode == KEEP_CURRENT_PATH_MODE:
        return None
    placed = _rendered_placement(
        item,
        source,
        settings=settings,
        available_roots=available_roots,
        session_factory=session_factory,
    )
    if placed is None:
        return None
    current_relative, target_relative = placed
    if windows_media_paths_equivalent(target_relative, current_relative):
        return None
    return str(current_relative), str(PureWindowsPath(target_relative))


def _rendered_placement(
    item: ReviewQueueItem,
    source: Path,
    *,
    settings: UserSettings,
    available_roots: tuple[Path, ...],
    session_factory: SessionSource | None = None,
) -> tuple[PureWindowsPath, PureWindowsPath] | None:
    """The current and rendered relative paths of a row (None: the path cannot be rendered).

    0.9.2: without ``session_factory`` the album's year and genre come from the row itself.
    Whether the song stays in its folder is the same answer; only the name of a folder it would
    move to may differ from Apply's."""

    track_number, track_total = normalize_position(
        item.current_track_number, item.current_track_total
    )
    disc_number, disc_total = normalize_position(item.current_disc_number, item.current_disc_total)
    try:
        artist = item.proposed_artist or item.current_artist
        found = _library_root_of(source, available_roots)
        library_root = None if found is None else found[0]
        # 0.7.60: the renderer's limits of the settings, as Apply renders them.
        limits = filename_limits(settings, library_root)
        song = NamedSong(
            source,
            NamingMetadata(
                album_artist=item.current_album_artist or artist,
                album=item.proposed_album or item.current_album,
                title=item.proposed_title or item.current_title,
                disc_number=disc_number,
                disc_total=disc_total,
                track_number=track_number,
                track_total=track_total,
                artist=artist,
            ),
            item.proposed_date or item.current_date,
            item.proposed_genre or item.current_genre,
            # Before an approval the proposal's own date is what research found.
            None if item.review_state == "approved" else bool(item.proposed_date),
        )
        named = functools.partial(
            own_album_parts
            if session_factory is None
            else functools.partial(
                with_album_parts,
                session_factory,
                proposed_candidate_id=(
                    item.top_candidate_id if item.candidate_status == "proposed" else None
                ),
            ),
            song,
            template=settings.naming_template,
            library_root=library_root,
            limits=limits,
        )
        rendered = render_relative_media_path(
            settings.naming_template,
            named(),
            source_suffix=source.suffix,
            include_disc_when_single=settings.include_disc_when_single,
            limits=limits,
        )
        current_relative = PureWindowsPath(source.name) if found is None else found[1]
        target_relative = place_rendered_mp3_path(
            current_relative_path=current_relative,
            rendered_path=rendered,
            limits=limits,
            # 0.8.x (unreleased): an over-long current path may need its folders shortened.
            shorten_folders=check_kept_path(current_relative, limits).too_long,
        )
    except (NamingError, TypeError, ValueError):
        return None
    return current_relative, target_relative


@functools.lru_cache(maxsize=16)
def _root_prefixes(roots: tuple[Path, ...]) -> tuple[tuple[str, str, int, Path], ...]:
    """Each root's case-normalized text, the prefix its contents start with and its number of
    parts, deepest first (of two roots that contain a path, the deeper one is the longer)."""

    found = []
    for root in roots:
        text = os.path.normcase(os.fspath(root))
        prefix = text if text.endswith(("\\", "/")) else text + os.sep
        found.append((text, prefix, len(root.parts), root))
    return tuple(sorted(found, key=lambda entry: len(entry[0]), reverse=True))


def _library_root_of(source: Path, roots: tuple[Path, ...]) -> tuple[Path, PureWindowsPath] | None:
    """The deepest of ``roots`` that ``source`` is in (``source.is_relative_to(root)``) and the
    path below it (``PureWindowsPath(*source.relative_to(root).parts)``), or None: compared as
    case-normalized texts (``os.path.normcase``: ``Path`` equality on this platform)."""

    key = os.path.normcase(os.fspath(source))
    for root_text, prefix, depth, root in _root_prefixes(roots):
        if key == root_text or key.startswith(prefix):
            return root, PureWindowsPath(*source.parts[depth:])
    return None


def path_change_kinds(
    items: Sequence[ReviewQueueItem],
    *,
    settings: UserSettings,
    roots: tuple[Path, ...],
    processes: int | None = None,
    pause: Callable[[], None] | None = None,
) -> list[PathChangeKind]:
    """``review_item_path_change_kind`` of every row, in their order, worked in up to
    ``processes`` worker processes (default: the ``worker_processes`` setting; one works them
    here; fewer than :data:`PARALLEL_ROWS` rows are worked here). ``pause`` is called before each
    row worked in this process."""

    function = functools.partial(
        review_item_path_change_kind, settings=settings, available_roots=roots
    )
    count = worker_processes(settings) if processes is None else max(1, processes)
    if len(items) < PARALLEL_ROWS:
        count = 1
    return list(ordered_map(function, items, processes=count, pause=pause))


__all__ = [
    "KEEP_CURRENT_PATH_MODE",
    "PARALLEL_ROWS",
    "PathChangeKind",
    "path_change_kinds",
    "review_item_path_change_kind",
    "review_item_proposed_relative_path",
]
