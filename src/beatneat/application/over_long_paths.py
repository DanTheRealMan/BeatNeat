"""Paths too long to write (0.8.x, unreleased; setting ``over_long_paths``).

Files whose path is too long should still be included, renamed so they fit, by default.
Example: a genre repair stopped twice, once on 15 kept names with doubled underscores
("09 F__k That.mp3") and once, after 16,000 files, on 2 files whose path below the library root
was 242 and 246 characters long; the app's own Rename refused them too, because it checked the
*current* path's length before placing the new name.

* **A current path is judged on its structure, a new path on its fit**
  (``domain/naming.place_rendered_mp3_path``): a file whose path is already too long can be
  renamed to a shorter one.
* **A kept path is judged on safety** (``domain/naming.check_kept_path``): a forbidden character,
  a reserved name, a trailing dot or space or an over-long part refuses it, never a spelling the
  renderer would write differently.
* **A kept path that is too long** (over 240 UTF-16 units below the library root, or the stricter
  limit a full-path limit leaves) is, under ``over_long_paths``:

  * ``shorten`` (the default): renamed so it fits, as part of the same write.
    The new name is the standard name of the naming settings (Path template, in the current
    folder for a file-name template, or the template's folders), shortened at a word break until
    it fits; folders change only when the name alone cannot fit. A name another file holds gets
    the first free number, "Name (2).mp3".
  * ``skip``: left as it is, skipped with the reason ``path_too_long`` ("Skipped: the path is too
    long (setting)."); the run goes on.

Every write that otherwise keeps a path goes through ``write_target`` (Review and Full Auto under
Keep current path or a kept file name) or ``kept_write_target`` (the genre repair and the carry
tools), so the rename is the same journaled transaction with its backup, verification and Undo,
the playlist carry and the Plex resync of the new path. Plex indexes a renamed file as a new
item: its playlist entries are carried, and (0.8.x, unreleased: ``plex_rename_user_data_carry``
``carry``) its Plex stars, plays, collections and labels are given to the new item once Plex
indexes it (``PLEX_NOTE``; ``automation/rename_user_data``).

``unwritable_paths`` is the read-only library-wide check (``library.paths.check``).
"""

from __future__ import annotations

import os
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path, PureWindowsPath
from typing import Any, Final, Literal

from sqlalchemy import select

from beatneat.application.album_name_parts import (
    AlbumYear,
    album_namer,
    full_auto_rendered,
    year_of_new_folder,
)
from beatneat.application.library_boundaries import available_mutation_roots
from beatneat.application.path_readiness import filename_limits
from beatneat.application.taken_names import TakenNames
from beatneat.application.worker_reads import inventory_rows_estimate, read_in_worker
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.db.inventory_scope import library_filter, scope_expressions
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import RootRepository
from beatneat.domain.metadata import normalize_position
from beatneat.domain.naming import (
    DEFAULT_FILENAME_LIMITS,
    LITERAL_BACKSLASH_PATH_MESSAGE,
    FilenameLimits,
    KeptPathCheck,
    NamingError,
    NamingMetadata,
    check_kept_path,
    literal_backslash_reason,
    numbered_fitting_name,
    place_rendered_mp3_path,
    render_relative_media_path,
    windows_segment_is_safe,
    with_visible_filename,
    with_visible_folders,
)
from beatneat.domain.path_limits import utf16_length

type OverLongPolicy = Literal["shorten", "skip"]

OVER_LONG_PATH_POLICIES: Final[tuple[str, ...]] = ("shorten", "skip")
DEFAULT_OVER_LONG_PATHS: Final = "shorten"
SKIPPED_MESSAGE: Final = "Skipped: the path is too long (setting)."
PLEX_NOTE: Final = (
    "Plex indexes a renamed file as a new item. Its playlist entries are carried to the new "
    "name, and its Plex stars, play count, collections and labels are given to the new item "
    "once Plex indexes it, unless Ratings and plays is set to leave them to Plex (then the stars "
    "and plays stay only when Plex matches it to the same track again). The file's own rating "
    "and play-count tags stay in the file."
)
# The refusal reasons of a kept path, as the planners' ``refused`` vocabulary names them.
REASON_MESSAGES: Final[dict[str, str]] = {
    "path_too_long": SKIPPED_MESSAGE,
    "unsafe_name": (
        "The file's name has a character, ending or reserved name Windows refuses; rename it "
        "before writing it."
    ),
    "unsafe_folder": (
        "A folder of the file's path has a character, ending or reserved name Windows refuses; "
        "move the file before writing it."
    ),
    "hidden_name": "The file's name starts with '.'; rename it before writing it.",
    "no_fitting_name": (
        "The path is too long and no shortened name fits below the library root; move the file "
        "to a shorter folder."
    ),
    "fit_name_taken": (
        "The path is too long and every shortened name for it (up to '(99)') is taken by another "
        "file; rename one of them first."
    ),
}
_MAX_NUMBERED: Final = 99
CHECK_SCHEMA: Final = "mp3-cleaner-paths-check-v1"
MAX_CHECK_PAGE: Final = 1_000


class KeptPathRefused(ValueError):
    """A write can neither keep this file's current path nor rename it to fit (one file).

    ``reason`` is a planner refusal reason (``REASON_MESSAGES``); the run goes on without the
    file. Under ``over_long_paths`` ``skip`` an over-long path is refused with
    ``path_too_long``.
    """

    def __init__(self, reason: str, message: str, check: KeptPathCheck | None = None) -> None:
        super().__init__(message)
        self.reason = reason
        self.check = check

    def document(self, path: Path | str) -> dict[str, Any]:
        """A ``refused`` item: ``path``, ``reason``, ``message``, and the length and limit."""

        document: dict[str, Any] = {"path": str(path), "reason": self.reason, "message": str(self)}
        if self.check is not None:
            document["length"] = self.check.length
            document["limit"] = self.check.limit
        return document


@dataclass(frozen=True, slots=True)
class WriteTarget:
    """Where a write puts its file: ``relative`` below the library root.

    ``current`` is the file's current path (its visible spelling); ``renamed_to_fit`` says the
    write renames it only because that path was too long to keep (``over_long_paths``).
    ``album_year`` (0.9.2): its new folder holds a year that not all songs of the album carry.
    """

    relative: PureWindowsPath
    current: PureWindowsPath
    renamed_to_fit: bool = False
    album_year: AlbumYear | None = None

    def fit_document(
        self, library_root: Path, written: Path | None = None
    ) -> dict[str, Any] | None:
        """The preview's "Renamed to fit: old name -> new name" row, or ``None``.

        ``written``: the path the write's manifest actually names (a numbered name when the
        shortened one was taken), when it differs from ``relative``.
        """

        if not self.renamed_to_fit:
            return None
        relative = self.relative
        if written is not None:
            try:
                relative = PureWindowsPath(*written.relative_to(library_root).parts)
            except ValueError:
                relative = self.relative
        return {
            "path": str(library_root.joinpath(*self.current.parts)),
            "target_path": str(library_root.joinpath(*relative.parts)),
            "from": self.current.name,
            "to": relative.name,
            "length": utf16_length(str(self.current)),
            "new_length": utf16_length(str(relative)),
            "folders_changed": relative.parent != self.current.parent,
        }


def over_long_policy(settings: UserSettings | None) -> OverLongPolicy:
    """The saved ``over_long_paths`` (``shorten`` when unknown)."""

    value = getattr(settings, "over_long_paths", DEFAULT_OVER_LONG_PATHS)
    return "skip" if value == "skip" else "shorten"


def naming_metadata(
    *,
    title: str | None,
    artist: str | None,
    album_artist: str | None,
    album: str | None,
    track_number: int | None = None,
    track_total: int | None = None,
    disc_number: int | None = None,
    disc_total: int | None = None,
) -> NamingMetadata:
    """The renderer's fields from written values (blank values unknown, positions normalized)."""

    def clean(value: str | None) -> str | None:
        if not isinstance(value, str):
            return None
        cleaned = value.replace("\x00", "").strip()[:4096].strip()
        return cleaned or None

    track_number, track_total = normalize_position(track_number, track_total)
    disc_number, disc_total = normalize_position(disc_number, disc_total)
    written_artist = clean(artist)
    return NamingMetadata(
        album_artist=clean(album_artist) or written_artist,
        album=clean(album),
        title=clean(title),
        disc_number=disc_number,
        disc_total=disc_total,
        track_number=track_number,
        track_total=track_total,
        artist=written_artist,
    )


def metadata_from_values(values: Any) -> NamingMetadata:
    """``naming_metadata`` of a write's ``ManagedID3Values``."""

    return naming_metadata(
        title=values.title,
        artist=values.artist,
        album_artist=values.album_artist,
        album=values.album,
        track_number=values.track_number,
        track_total=values.track_total,
        disc_number=values.disc_number,
        disc_total=values.disc_total,
    )


def write_target(
    *,
    source: Path,
    library_root: Path,
    mode: Literal["standardized", "keep_current"],
    template: str,
    metadata: NamingMetadata,
    include_disc_when_single: bool,
    keep_filename: bool = False,
    limits: FilenameLimits = DEFAULT_FILENAME_LIMITS,
    over_long: str = DEFAULT_OVER_LONG_PATHS,
    visible_folders: bool = False,
    album_names: Callable[[NamingMetadata], NamingMetadata] | None = None,
) -> WriteTarget:
    """The path a metadata write promotes ``source`` to (see the module).

    ``standardized``: the template's path (the file-name format in the current folder, shortened
    to fit; its folders shortened too when the current path was already too long and the name
    alone cannot fit). ``keep_current`` or a kept file name: the current path (its visible
    spelling) when it is safe and fits; an over-long one is renamed to fit or refused by
    ``over_long`` (``KeptPathRefused``), an unsafe one refused.

    ``visible_folders`` (0.8.37, part LA; setting ``hidden_folders`` = ``make_visible``): a kept
    folder below the library root whose name starts with "." is kept in its visible spelling
    (``with_visible_folders``), so the write moves the file out of the hidden folder.

    ``album_names`` (0.9.2, ``album_name_parts.album_namer``) adds the values the song's whole
    album shares, such as the year, when a name is rendered; a template that holds one refuses
    to render without them.
    """

    def named() -> NamingMetadata:
        return metadata if album_names is None else album_names(metadata)

    source_relative = source.relative_to(library_root)
    if mode == "keep_current" and (refusal := literal_backslash_reason(source_relative)):
        raise KeptPathRefused(refusal, LITERAL_BACKSLASH_PATH_MESSAGE)
    raw_current = PureWindowsPath(*source_relative.parts)
    if visible_folders:
        raw_current = with_visible_folders(raw_current)
    current = with_visible_filename(raw_current)
    over_long_now = check_kept_path(current, limits).too_long
    if mode == "standardized" and not keep_filename:
        song = named()
        rendered = render_relative_media_path(
            template,
            song,
            source_suffix=source.suffix,
            include_disc_when_single=include_disc_when_single,
            limits=limits,
        )
        placed = place_rendered_mp3_path(
            current_relative_path=raw_current,
            rendered_path=full_auto_rendered(source, raw_current, rendered),
            limits=limits,
            shorten_folders=over_long_now,
        )
        year = year_of_new_folder(song, current=current, target=placed)
        return WriteTarget(placed, current, album_year=year)
    candidate: PureWindowsPath | None = current
    placement_error: NamingError | None = None
    song = metadata
    if mode == "standardized":
        try:
            song = named()
            rendered = render_relative_media_path(
                template,
                song,
                source_suffix=source.suffix,
                include_disc_when_single=include_disc_when_single,
                kept_filename=source.name,
                limits=limits,
            )
            candidate = place_rendered_mp3_path(
                current_relative_path=raw_current,
                rendered_path=full_auto_rendered(source, raw_current, rendered),
                limits=limits,
            )
        except NamingError as exc:
            candidate, placement_error = None, exc
        if candidate is not None and candidate.name != current.name:
            # The kept name would have been cut to fit its folder: it is too long to keep.
            candidate = None
    check = check_kept_path(current if candidate is None else candidate, limits)
    if candidate is not None and check.ok:
        year = year_of_new_folder(song, current=current, target=candidate)
        return WriteTarget(candidate, current, album_year=year)
    if check.unsafe_folder:
        raise KeptPathRefused("unsafe_folder", REASON_MESSAGES["unsafe_folder"], check)
    if not check.too_long and not (candidate is None and over_long_now):
        if check.unsafe_name:
            raise KeptPathRefused("unsafe_name", REASON_MESSAGES["unsafe_name"], check)
        if placement_error is not None:
            raise placement_error
    if over_long_policy_value(over_long) == "skip":
        raise KeptPathRefused("path_too_long", SKIPPED_MESSAGE, check)
    try:
        rendered = render_relative_media_path(
            template,
            named(),
            source_suffix=source.suffix,
            include_disc_when_single=include_disc_when_single,
            limits=limits,
        )
        fitted = place_rendered_mp3_path(
            current_relative_path=raw_current,
            rendered_path=rendered,
            limits=limits,
            shorten_folders=True,
        )
    except NamingError as exc:
        raise KeptPathRefused("no_fitting_name", REASON_MESSAGES["no_fitting_name"], check) from exc
    return WriteTarget(fitted, current, renamed_to_fit=True)


def over_long_policy_value(value: str) -> OverLongPolicy:
    """A policy value as given (``shorten`` unless it is ``skip``)."""

    return "skip" if value == "skip" else "shorten"


def free_fitting_target(
    target: WriteTarget,
    *,
    source: Path,
    library_root: Path,
    limits: FilenameLimits = DEFAULT_FILENAME_LIMITS,
    exists: Callable[[Path], bool] = Path.exists,
    taken: Iterable[str] = (),
    policy: TakenNames | None = None,
) -> WriteTarget:
    """``target``, or its first free numbered name when another file holds a renamed-to-fit name.

    ``taken``: normalized paths other files of the same batch were renamed to. A kept path is
    returned as it is (its collisions are the write's own rule).
    """

    if not target.renamed_to_fit:
        return target
    claimed = {os.path.normcase(str(path)) for path in taken}

    def free(relative: PureWindowsPath) -> bool:
        absolute = library_root.joinpath(*relative.parts)
        key = os.path.normcase(str(absolute))
        if key in claimed:
            return False
        if key == os.path.normcase(str(source)):
            return True
        return not exists(absolute)

    if free(target.relative):
        return target
    if policy is not None and policy.explicit:
        alternate = policy.alternative(
            source,
            library_root.joinpath(*target.relative.parts),
            library_root,
            reserved={Path(name) for name in claimed},
        )
        if alternate is not None:
            relative = PureWindowsPath(*alternate.relative_to(library_root).parts)
            if free(relative):
                return replace(target, relative=relative)
        raise KeptPathRefused("fit_name_taken", SKIPPED_MESSAGE)
    for number in range(2, _MAX_NUMBERED + 1):
        try:
            candidate = numbered_fitting_name(target.relative, number, limits)
        except NamingError:
            break
        if free(candidate):
            return WriteTarget(candidate, target.current, renamed_to_fit=True)
    raise KeptPathRefused("fit_name_taken", REASON_MESSAGES["fit_name_taken"])


def kept_write_target(
    path: Path,
    library_root: Path,
    values: Any,
    settings: UserSettings,
    *,
    exists: Callable[[Path], bool] = Path.exists,
    taken: Iterable[str] = (),
    session_factory: SessionFactory,
) -> WriteTarget:
    """The target of a write that keeps the file's path (the genre repair, the carry tools).

    The current path when it is safe and fits; under ``over_long_paths`` ``shorten`` an over-long
    one renamed to the standard name of the saved naming settings, rendered from the values the
    write writes (``write_target``); ``KeptPathRefused`` otherwise. A hidden name (starting with
    ".") is refused as before (``hidden_name``): these tools never rename to make a file visible.
    """

    if path.name.startswith("."):
        raise KeptPathRefused("hidden_name", REASON_MESSAGES["hidden_name"])
    limits = filename_limits(settings, library_root)
    target = write_target(
        source=path,
        library_root=library_root,
        mode="keep_current",
        template=settings.naming_template,
        metadata=metadata_from_values(values),
        include_disc_when_single=settings.include_disc_when_single,
        limits=limits,
        over_long=over_long_policy(settings),
        album_names=album_namer(
            session_factory,
            source=path,
            template=settings.naming_template,
            library_root=library_root,
            limits=limits,
            date=values.date,
            genre=values.genre,
        ),
    )
    return free_fitting_target(
        target,
        source=path,
        library_root=library_root,
        limits=limits,
        exists=exists,
        taken=taken,
        policy=TakenNames(session_factory, settings),
    )


def held_path_refusal(
    path: Path, library_root: Path, settings: UserSettings
) -> dict[str, Any] | None:
    """A refusal when a write that must keep ``path`` (it is bound elsewhere) cannot keep it.

    The duplicates removal binds the kept copy's path and Plex item as the successor of the
    removed copies' playlist entries and user data, so its carry cannot rename the kept copy in
    the same run: a kept copy whose path is too long (or unsafe) is refused with this reason
    under either ``over_long_paths`` value, and Library health's Shorten names renames it first.
    """

    relative = PureWindowsPath(*path.relative_to(library_root).parts)
    limits = filename_limits(settings, library_root)
    check = check_kept_path(with_visible_filename(relative), limits)
    reason = check.reason
    if reason is None:
        return None
    message = (
        (
            f"The kept copy's path is too long to write ({check.length} characters below the "
            f"library root, with a limit of {check.limit}). Shorten its name with Library "
            f"health > Shorten names, then try again."
        )
        if reason == "path_too_long"
        else REASON_MESSAGES[reason]
    )
    return {
        "path": str(path),
        "reason": reason,
        "message": message,
        "length": check.length,
        "limit": check.limit,
    }


def renamed_to_fit_rows(files: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The rows of a keep-path tool's preview whose file is renamed to fit (path != target)."""

    rows: list[dict[str, Any]] = []
    for item in files:
        path = str(item.get("path") or "")
        target = str(item.get("target_path") or item.get("target") or "")
        if path and target and os.path.normcase(path) != os.path.normcase(target):
            rows.append(
                {
                    "path": path,
                    "target_path": target,
                    "from": PureWindowsPath(path).name,
                    "to": PureWindowsPath(target).name,
                }
            )
    return rows


def fit_summary(
    files: Iterable[Mapping[str, Any]], refused: Iterable[Mapping[str, Any]] = ()
) -> dict[str, Any]:
    """What a keep-path tool's preview or result adds: the renamed-to-fit rows and their count,
    the over-long files skipped under ``skip``, and the Plex note when a file is renamed."""

    rows = renamed_to_fit_rows(files)
    skipped = sum(1 for item in refused if item.get("reason") == "path_too_long")
    return {
        "renamed_to_fit": rows[:500],
        "renamed_to_fit_count": len(rows),
        "skipped_path_too_long": skipped,
        "plex_note": PLEX_NOTE if rows else None,
    }


# -- the library-wide check --------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class UnwritablePath:
    """One current file a write would refuse to keep where it is."""

    record_id: int
    path: str
    reason: str
    length: int
    limit: int

    def document(self) -> dict[str, Any]:
        return {
            "record_id": self.record_id,
            "path": self.path,
            "reason": self.reason,
            "message": REASON_MESSAGES.get(self.reason, self.reason),
            "length": self.length,
            "limit": self.limit,
        }


def _path_key(path: str) -> str:
    """A path's key for prefix checks: Windows' case-insensitive spelling (``normcase``, with a
    cheaper lower-casing), POSIX's own."""

    return path.lower().replace("/", "\\") if os.name == "nt" else path


def _root_prefix(root: Path) -> str:
    """``root`` as a key prefix that ends with exactly one separator."""

    return _path_key(str(root)).rstrip("\\/") + os.sep


@dataclass(frozen=True, slots=True)
class RootIndex:
    """The library roots, most specific first, with their prefixes computed once."""

    entries: tuple[tuple[str, Path], ...]

    @classmethod
    def of(cls, roots: Iterable[Path]) -> RootIndex:
        ordered = sorted(roots, key=lambda root: len(root.parts), reverse=True)
        return cls(tuple((_root_prefix(root), root) for root in ordered))

    def match(self, path: str) -> tuple[Path, str] | None:
        """``(root, the path below it)`` for the most specific root holding ``path``."""

        key = _path_key(path)
        for prefix, root in self.entries:
            if key.startswith(prefix):
                return root, path[len(prefix) :]
        return None


def containing_root(path: str, roots: Sequence[Path] | RootIndex) -> Path | None:
    """The most specific of ``roots`` that contains ``path`` (string checks)."""

    index = roots if isinstance(roots, RootIndex) else RootIndex.of(roots)
    found = index.match(path)
    return None if found is None else found[0]


_LIMITS_CACHE: dict[tuple[str, int, int, str], FilenameLimits] = {}


def _limits_beside(settings: UserSettings, root: Path) -> FilenameLimits:
    """``filename_limits(settings, root)``, kept per root and limits (a library-wide check asks
    once per file)."""

    key = (
        str(root),
        int(settings.filename_max_characters),
        int(settings.filename_max_utf8_bytes),
        str(getattr(settings, "path_length_limit", "auto")),
    )
    found = _LIMITS_CACHE.get(key)
    if found is None:
        if len(_LIMITS_CACHE) > 256:
            _LIMITS_CACHE.clear()
        found = _LIMITS_CACHE[key] = filename_limits(settings, root)
    return found


def _plainly_kept(remainder: str, limit: int) -> bool:
    """A quick, conservative ``True`` for a path a write can surely keep: within ``limit``
    UTF-16 units, every part safe, a visible file name. ``False`` asks the exact check."""

    text = remainder.replace("/", "\\")
    if len(text) > limit:
        return False
    parts = text.split("\\")
    if parts[-1].startswith("."):
        return False
    last = len(parts) - 1
    return (
        all(
            windows_segment_is_safe(part, file_name=index == last)
            for index, part in enumerate(parts)
        )
        and utf16_length(text) <= limit
    )


def classify_current_path(
    path: str, roots: Sequence[Path] | RootIndex, settings: UserSettings
) -> tuple[str, int, int] | None:
    """``(reason, length, limit)`` when a write would refuse to keep ``path``, else ``None``.

    The same rules as the write: the path below its most specific available library root,
    judged by ``check_kept_path`` with the renderer's limits beside that root. A path outside
    every root, or not a supported media path, is not judged.
    """

    index = roots if isinstance(roots, RootIndex) else RootIndex.of(roots)
    found = index.match(path)
    if found is None:
        return None
    root, remainder = found
    limits = _limits_beside(settings, root)
    if _plainly_kept(remainder, limits.relative_path_characters):
        return None
    try:
        relative = PureWindowsPath(*PureWindowsPath(remainder.replace("/", "\\")).parts)
        check = check_kept_path(with_visible_filename(relative), limits)
    except (NamingError, ValueError, TypeError):
        return None
    if relative.name.startswith(".") and check.ok:
        return "hidden_name", check.length, check.limit
    reason = check.reason
    return None if reason is None else (reason, check.length, check.limit)


def unwritable_paths(
    session_factory: SessionFactory,
    settings: UserSettings,
    *,
    limit: int = 200,
    offset: int = 0,
    reasons: Sequence[str] | None = None,
) -> dict[str, Any]:
    """``library.paths.check`` (read-only): every current file a write would refuse to keep.

    Over-long paths (``path_too_long``: over 240 UTF-16 units below the library root, or the
    stricter limit of ``path_length_limit``), unsafe names or folders, and hidden names, by the
    same rules as the write. ``shorten`` names how many a write would rename to fit, and the
    action previews exactly those (``library.rename.preview`` with ``over_long_only``). Under
    ``over_long_paths`` ``skip`` the files are still listed.
    """

    if not 1 <= limit <= MAX_CHECK_PAGE or offset < 0:
        raise ValueError(f"A paths check page holds 1-{MAX_CHECK_PAGE} files.")
    wanted = None if not reasons else {str(reason) for reason in reasons}
    unknown = (wanted or set()) - set(REASON_MESSAGES)
    if unknown:
        raise ValueError(f"Unknown reasons: {', '.join(sorted(unknown))}.")
    with session_factory() as session:
        roots = RootIndex.of(
            available_mutation_roots(RootRepository(session).list_roots(), settings)
        )
        record = InventoryRecordModel
        # 0.9.10: your library's folders. The hidden files in them are read too: telling them is
        # what this check is for.
        folders = replace(library_filter(session), include_unavailable=True)
        rows = session.execute(
            select(record.id, record.path)
            .where(record.status == "ok", *scope_expressions(folders))
            .order_by(record.path)
        ).all()
    found: list[UnwritablePath] = []
    for record_id, path in rows:
        outcome = classify_current_path(str(path), roots, settings)
        if outcome is not None:
            found.append(UnwritablePath(int(record_id), str(path), *outcome))
    by_reason = Counter(item.reason for item in found)
    listed = [item for item in found if wanted is None or item.reason in wanted]
    policy = over_long_policy(settings)
    too_long = by_reason.get("path_too_long", 0)
    return {
        "schema": CHECK_SCHEMA,
        "checked": len(rows),
        "count": len(found),
        "by_reason": dict(sorted(by_reason.items())),
        "too_long": too_long,
        "over_long_paths": policy,
        "shorten": {
            "files": too_long,
            "operation": "library.rename.preview",
            "arguments": {"over_long_only": True},
            "note": (
                "Previews the rename of exactly these files to the standard name, shortened to "
                "fit. Confirm the rename in a separate step."
            ),
        },
        "files_total": len(listed),
        "files": [item.document() for item in listed[offset : offset + limit]],
        "limit": limit,
        "offset": offset,
        "line": attention_line(too_long),
        "labels": dict(REASON_MESSAGES),
    }


@dataclass(frozen=True, slots=True)
class HealthPaths:
    """Library health's paths line: the files whose path is too long to write, at most
    ``MAX_SHORTEN`` of them for Shorten names (``library.rename.preview`` takes 256)."""

    too_long: int
    paths: tuple[str, ...]

    @property
    def line(self) -> str | None:
        return attention_line(self.too_long)


MAX_SHORTEN: Final = 256
_HEALTH_CACHE: dict[tuple[object, ...], HealthPaths] = {}


def health_paths(session_factory: SessionFactory, settings: UserSettings) -> HealthPaths:
    """The files Library health's line counts (read-only; kept until the inventory changes).

    The library-wide check reads every current path (about 1.5 s for 147,000 files); the result
    is kept per database and limits and read again only when the inventory's change generation
    moved (``db/data_generations``), so Home's frequent reads cost one tiny query.

    0.8.37 (part SC, U-01): the check runs in a worker process of the shared pool
    (``worker_reads.read_in_worker``): Home reads it in the background, and checking every path
    took turns with the window and the other reads on this process's interpreter lock.
    """

    from beatneat.db.data_generations import read_generations

    generations = read_generations(session_factory, ("inventory",))
    with session_factory() as session:
        folders = library_filter(session)
    key: tuple[object, ...] | None = (
        None
        if generations is None
        else (
            id(session_factory),
            generations,
            folders,
            settings.filename_max_characters,
            settings.filename_max_utf8_bytes,
            getattr(settings, "path_length_limit", "auto"),
            settings.plex_enabled,
            settings.plex_windows_root,
        )
    )
    if key is not None and key in _HEALTH_CACHE:
        return _HEALTH_CACHE[key]
    result = read_in_worker(
        unwritable_paths,
        session_factory,
        (settings,),
        {"limit": MAX_SHORTEN, "reasons": ("path_too_long",)},
        rows=inventory_rows_estimate(session_factory),
    )
    found = HealthPaths(
        too_long=int(result["too_long"]),
        paths=tuple(str(item["path"]) for item in result["files"]),
    )
    if key is not None:
        if len(_HEALTH_CACHE) > 8:
            _HEALTH_CACHE.clear()
        _HEALTH_CACHE[key] = found
    return found


def attention_line(too_long: int) -> str | None:
    """Library health's line ("2 files have paths too long to write"), or ``None`` for none."""

    if too_long <= 0:
        return None
    noun = "file has a path" if too_long == 1 else "files have paths"
    return f"{too_long:,} {noun} too long to write"


__all__ = [
    "DEFAULT_OVER_LONG_PATHS",
    "MAX_SHORTEN",
    "OVER_LONG_PATH_POLICIES",
    "PLEX_NOTE",
    "REASON_MESSAGES",
    "SKIPPED_MESSAGE",
    "HealthPaths",
    "KeptPathRefused",
    "RootIndex",
    "UnwritablePath",
    "WriteTarget",
    "attention_line",
    "classify_current_path",
    "containing_root",
    "fit_summary",
    "free_fitting_target",
    "health_paths",
    "held_path_refusal",
    "kept_write_target",
    "metadata_from_values",
    "naming_metadata",
    "over_long_policy",
    "renamed_to_fit_rows",
    "unwritable_paths",
    "write_target",
]
