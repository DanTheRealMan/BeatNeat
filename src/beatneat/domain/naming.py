"""Deterministic, non-executable Windows MP3 naming templates."""

from __future__ import annotations

import os
import re
import string
import unicodedata
from collections.abc import Callable, Iterator
from contextlib import suppress
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import PurePath, PureWindowsPath
from typing import Final, Literal

from beatneat.audio.media import SUPPORTED_MEDIA_SUFFIXES
from beatneat.domain.naming_parts import (
    EDITION_LIMIT,
    OLDER_PARTS,
    PRIMARY_TYPES,
    RELEASE_PARTS,
    SPECIAL_TYPES,
    AlbumParts,
    Component,
    NamingPattern,
    PartField,
    first_letter,
    parse_naming_pattern,
    plausible_year,
)
from beatneat.domain.naming_parts import NamingError as NamingError
from beatneat.domain.path_limits import (
    MAX_NAME_UTF8_BYTES,
    MAX_NAME_UTF16_UNITS,
    name_within_limits,
    utf8_length,
    utf16_length,
)

_DEFAULT_TEMPLATE = "{album_artist}/{album}/{disc_track} - {title}.mp3"
_FORBIDDEN_WINDOWS_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED_WINDOWS_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{number}" for number in range(1, 10)}
    | {f"LPT{number}" for number in range(1, 10)}
)
_MAX_RELATIVE_PATH_LENGTH = 240
_MAX_COMPONENT_LENGTH = 255
# A rendered filename is at most 180 characters (the setting filename_max_characters). Until
# 0.7.60 this cap was meant to leave room for the operation-unique copies written beside the
# file (".{stem}.{64-hex manifest}.stage.mp3" adds 72 characters), in characters only, which a
# name of three-byte characters defeated on a NAS; every such copy now bounds its
# own name (``domain/path_limits``), and a rendered name is also bounded in UTF-8 bytes.
_MAX_RENDERED_FILENAME_LENGTH = 180
_TEXT_FIELDS = ("album_artist", "album", "artist", "title")
# A shortened value ends at its last word break when that keeps most of the allowance.
_WORD_BREAK_KEEP_RATIO = 0.6
_SHORTENED_TRAILING_CHARACTERS = " .,;:-_&+(["
# 0.7.27: a name that starts with "." is a hidden file or folder on the QNAP NAS (Linux, shared
# over SMB), and Plex, which runs there, never sees it. Full Auto rendered "{artist} - {title}"
# from the artist ".38 Special" as ".38 Special - Hold On Loosely.mp3" and Plex lost the track
# ("No unique Plex item matched ... after targeted-path retries"). Each leading dot is written as
# U+2024 ONE DOT LEADER, the filename-safe look-alike that ``repair_lookalike_punctuation``
# (application/metadata_comparison.py) reads back as ".", so the filename still names ".38
# Special"; "...And You Will Know Us by the Trail of Dead" keeps its three dots the same way.
_LEADING_DOTS = re.compile(r"^\.+")
_VISIBLE_DOT = "\N{ONE DOT LEADER}"
LITERAL_BACKSLASH_PATH_MESSAGE: Final = (
    "A file or folder name contains a literal backslash. Choose a new path or rename that "
    "file or folder before preparing a write that keeps its name."
)


@dataclass(frozen=True, slots=True)
class FilenameLimits:
    """The renderer's own limits, explicit in characters and UTF-8 bytes (0.7.60).

    ``filename_characters`` and ``filename_utf8_bytes`` bound a rendered file name (the settings
    ``filename_max_characters`` and ``filename_max_utf8_bytes``; a kept current name is the
    file's own). Every rendered folder or file name is also within both file-system name limits
    (255 UTF-8 bytes for a Linux NAS, 255 UTF-16 units for NTFS: ``domain/path_limits``).
    ``relative_path_characters`` bounds the path below the library root in UTF-16 units: 240,
    or less where the platform limits the full path (``for_library_root``).
    """

    filename_characters: int = _MAX_RENDERED_FILENAME_LENGTH
    filename_utf8_bytes: int = MAX_NAME_UTF8_BYTES
    relative_path_characters: int = _MAX_RELATIVE_PATH_LENGTH

    def __post_init__(self) -> None:
        for label, value, low, high in (
            ("filename_characters", self.filename_characters, 32, MAX_NAME_UTF16_UNITS),
            ("filename_utf8_bytes", self.filename_utf8_bytes, 64, MAX_NAME_UTF8_BYTES),
            ("relative_path_characters", self.relative_path_characters, 1, 240),
        ):
            if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
                raise NamingError(f"Filename limit {label} must be between {low} and {high}.")

    def for_library_root(self, root: object, max_path: int | None) -> FilenameLimits:
        """These limits beside ``root`` on a platform whose full paths are at most ``max_path``.

        ``None``: no full-path limit (long paths). Otherwise the relative path keeps
        ``root`` + separator + path within ``max_path`` (at least one character is left, so a
        root that is already too deep fails at render time rather than here).
        """

        if max_path is None:
            return self
        folder = str(root)
        separator = 0 if folder.endswith(("\\", "/")) else 1
        budget = max(
            1, min(self.relative_path_characters, max_path - utf16_length(folder) - separator)
        )
        if budget == self.relative_path_characters:
            return self
        return FilenameLimits(
            filename_characters=self.filename_characters,
            filename_utf8_bytes=self.filename_utf8_bytes,
            relative_path_characters=budget,
        )


DEFAULT_FILENAME_LIMITS = FilenameLimits()


@dataclass(frozen=True, slots=True)
class NamingPreset:
    """One allowlisted declarative naming choice presented to users."""

    preset_id: str
    label: str
    template: str

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[a-z][a-z0-9-]{0,63}", self.preset_id):
            raise NamingError("Naming preset IDs must be bounded lowercase slugs.")
        if not self.label or self.label != self.label.strip() or len(self.label) > 160:
            raise NamingError("Naming preset labels must be bounded non-blank text.")
        parse_naming_pattern(self.template)


@dataclass(frozen=True, slots=True)
class NamingMetadata:
    """The normalized fields available to the safe naming template."""

    album_artist: str | None
    album: str | None
    title: str | None
    disc_number: int | None
    disc_total: int | None
    track_number: int | None
    track_total: int | None
    artist: str | None = None
    # 0.9.2: the values the whole album shares (``application/album_name_parts``). A pattern that
    # holds one of them is refused without this, so no caller can forget it and split an album.
    album_parts: AlbumParts | None = None

    def __post_init__(self) -> None:
        for name in ("album_artist", "album", "artist", "title"):
            _validate_optional_text(name, getattr(self, name))
        _validate_position("disc", self.disc_number, self.disc_total)
        _validate_position("track", self.track_number, self.track_total)


@dataclass(frozen=True, slots=True)
class NamingPlanRequest:
    """One source identity and its proposed normalized metadata."""

    source_key: str
    metadata: NamingMetadata

    def __post_init__(self) -> None:
        _validate_source_key(self.source_key)
        if not isinstance(self.metadata, NamingMetadata):
            raise TypeError("metadata must be NamingMetadata.")


@dataclass(frozen=True, slots=True)
class NamingPlanItem:
    """One immutable dry-run path decision, including visible collision evidence."""

    source_key: str
    requested_relative_path: PureWindowsPath
    relative_path: PureWindowsPath
    collision_index: int | None

    @property
    def had_collision(self) -> bool:
        """Whether the requested path had to be disambiguated."""

        return self.collision_index is not None


def render_relative_mp3_path(
    template: str,
    metadata: NamingMetadata,
    *,
    include_disc_when_single: bool = True,
    limits: FilenameLimits = DEFAULT_FILENAME_LIMITS,
) -> PureWindowsPath:
    """Render one safe relative Windows MP3 path without filesystem access.

    Only the fields the template uses matter. A value too long for a Windows path (a 90-word
    album title, for example) is shortened deterministically in the rendered path only; tag
    values are never changed here. ``limits`` (0.7.60) are the renderer's own limits.
    """

    return _render_relative_path(
        template,
        metadata,
        include_disc_when_single=include_disc_when_single,
        suffix=".mp3",
        kept_filename=None,
        limits=limits,
    )


def render_relative_media_path(
    template: str,
    metadata: NamingMetadata,
    *,
    source_suffix: str,
    include_disc_when_single: bool = True,
    kept_filename: str | None = None,
    limits: FilenameLimits = DEFAULT_FILENAME_LIMITS,
) -> PureWindowsPath:
    """Render a safe path while preserving the source audio-container extension.

    ``kept_filename`` replaces the rendered filename (a locked or Keep Current filename). The
    template's filename fields are then irrelevant: only its folders are rendered, shortened
    around the kept name when the path would otherwise be too long. A kept name that starts with
    "." keeps its visible spelling (``visible_path_component``, 0.7.27). A kept name is the
    file's own: only the UTF-16 name limit applies to it, not ``limits`` (0.7.60).
    """

    suffix = source_suffix.casefold()
    if suffix not in SUPPORTED_MEDIA_SUFFIXES:
        raise NamingError("The source media extension is not supported.")
    if kept_filename is not None:
        kept = PureWindowsPath(kept_filename)
        if kept_filename != kept.name or kept.suffix.casefold() != suffix:
            raise NamingError("A kept filename must be one name with the source media extension.")
    return _render_relative_path(
        template,
        metadata,
        include_disc_when_single=include_disc_when_single,
        suffix=suffix,
        kept_filename=kept_filename,
        limits=limits,
    )


def place_rendered_mp3_path(
    *,
    current_relative_path: PureWindowsPath,
    rendered_path: PureWindowsPath,
    limits: FilenameLimits = DEFAULT_FILENAME_LIMITS,
    shorten_folders: bool = False,
) -> PureWindowsPath:
    """Keep filename-only formats in place; root folder-bearing formats at the library root.

    A filename-only format placed in a deep current folder is shortened (at a word break when
    possible) so the placed path stays within ``limits.relative_path_characters`` (UTF-16
    units since 0.7.60).

    The current path is checked for its structure only (relative, traversal-free, a supported
    extension), never for its length (0.8.x, unreleased): a file whose path is already too long
    can be renamed to a shorter one. The placed path must fit, as always.

    ``shorten_folders`` (a path renamed to fit, setting ``over_long_paths``): when the current
    folders leave the name less than ``MIN_FITTED_STEM`` characters, the folders are shortened
    too, each at a word break, until the name fits (``fit_name_in_folders``). Otherwise such a
    folder refuses the path, as before.
    """

    _validate_relative_media_structure(current_relative_path)
    _validate_relative_mp3_path(rendered_path)
    if len(rendered_path.parts) == 1:
        if shorten_folders:
            placed = fit_name_in_folders(
                current_relative_path.parent.parts, rendered_path.name, limits
            )
        else:
            placed = _fit_name(current_relative_path.parent, rendered_path.name, limits)
    else:
        placed = rendered_path
    _validate_relative_mp3_path(placed, limits)
    if len(current_relative_path.parts) == len(placed.parts):
        kept = PureWindowsPath(
            *(
                before if _differs_only_by_apostrophe_style(before, after) else after
                for before, after in zip(current_relative_path.parts, placed.parts, strict=True)
            )
        )
    elif _differs_only_by_apostrophe_style(current_relative_path.name, placed.name):
        kept = placed.with_name(current_relative_path.name)
    else:
        return placed
    if kept.parts != placed.parts:
        try:
            _validate_relative_mp3_path(kept, limits)
        except NamingError:
            pass  # A path shortened under the existing length policy still has to fit.
        else:
            return kept
    return placed


_APOSTROPHE_STYLES = str.maketrans(
    {
        "\N{LEFT SINGLE QUOTATION MARK}": "'",
        "\N{RIGHT SINGLE QUOTATION MARK}": "'",
        "\N{MODIFIER LETTER APOSTROPHE}": "'",
    }
)


def _differs_only_by_apostrophe_style(current: str, proposed: str) -> bool:
    old, new = (unicodedata.normalize("NFC", name).lower() for name in (current, proposed))
    return old != new and old.translate(_APOSTROPHE_STYLES) == new.translate(_APOSTROPHE_STYLES)


# 0.8.x (unreleased, setting over_long_paths): a name renamed to fit keeps at least this many
# characters of its stem (or all of a shorter stem) before its folders are shortened too.
MIN_FITTED_STEM = 24


def _fit_name(folder: PureWindowsPath, name: str, limits: FilenameLimits) -> PureWindowsPath:
    """``folder / name`` with the name's stem cut (at a word break) until the path fits."""

    rendered = PureWindowsPath(name)
    placed = folder / name
    stem = rendered.stem
    excess = utf16_length(str(placed)) - limits.relative_path_characters
    # The cut is counted in characters and the limit in UTF-16 units: a character outside
    # the BMP counts two, so the stem is cut again until the path fits (bounded by its
    # length).
    while 0 < excess < len(stem):
        stem = _shorten_text(stem, len(stem) - excess)
        placed = placed.with_name(_sanitize_segment(stem) + rendered.suffix)
        excess = utf16_length(str(placed)) - limits.relative_path_characters
    return placed


def fit_name_in_folders(
    folders: tuple[str, ...], name: str, limits: FilenameLimits = DEFAULT_FILENAME_LIMITS
) -> PureWindowsPath:
    """``name`` in ``folders``, shortened to fit; the folders too when the name alone cannot.

    The name's stem is cut at a word break until the path fits. Only when that would leave the
    stem fewer than ``MIN_FITTED_STEM`` characters (or less than all of a shorter stem) are the
    folders shortened as well: the longest first, to one shared cap, each at a word break and
    written in the renderer's safe spelling, the largest cap that leaves the name room. Raises
    ``NamingError`` when no folder cap makes room.
    """

    stem = PureWindowsPath(name).stem
    wanted = min(len(stem), MIN_FITTED_STEM)

    def attempt(parts: tuple[str, ...]) -> PureWindowsPath | None:
        placed = _fit_name(PureWindowsPath(*parts) if parts else PureWindowsPath(), name, limits)
        if (
            utf16_length(str(placed)) <= limits.relative_path_characters
            and len(placed.stem) >= wanted
        ):
            return placed
        return None

    kept = attempt(folders)
    if kept is not None:
        return kept
    longest = max((len(part) for part in folders), default=0)

    def capped(cap: int) -> tuple[str, ...]:
        return tuple(
            _sanitize_segment(_shorten_text(part, cap)) if len(part) > cap else part
            for part in folders
        )

    best: PureWindowsPath | None = None
    low, high = 1, longest - 1
    while low <= high:
        middle = (low + high) // 2
        found = attempt(capped(middle))
        if found is not None:
            best, low = found, middle + 1
        else:
            high = middle - 1
    if best is None:
        raise NamingError("A planned path exceeds the safe Windows length limit.")
    return best


def numbered_fitting_name(
    path: PureWindowsPath,
    number: int,
    limits: FilenameLimits = DEFAULT_FILENAME_LIMITS,
    *,
    fit_filename: bool = False,
) -> PureWindowsPath:
    """``path`` named "<stem> (<number>)<suffix>", its stem cut at a word break to fit."""

    if not 2 <= number <= 999:
        raise NamingError("A numbered name takes a number from 2 to 999.")
    marker = f" ({number})"
    stem = path.stem
    candidate = path.with_name(f"{stem}{marker}{path.suffix}")
    while len(stem) > 1:
        excess = max(
            utf16_length(str(candidate)) - limits.relative_path_characters,
            len(candidate.name) - limits.filename_characters if fit_filename else 0,
        )
        if excess <= 0:
            if not fit_filename or (
                utf8_length(candidate.name) <= limits.filename_utf8_bytes
                and name_within_limits(candidate.name)
            ):
                break
            excess = 1
        stem = _shorten_text(stem, max(1, len(stem) - excess))
        candidate = path.with_name(_sanitize_segment(f"{stem}{marker}") + path.suffix)
    _validate_relative_mp3_path(candidate, limits)
    return candidate


@dataclass(frozen=True, slots=True)
class KeptPathCheck:
    """Whether a write may keep a current path as it is (0.8.x, unreleased).

    A kept path is judged on safety, never on equality with the renderer's spelling: a name
    such as "09 F__k That.mp3" is safe although the renderer would write one underscore.
    ``too_long``: over ``limits.relative_path_characters`` UTF-16 units below the library root
    (240, or less under a full-path limit). ``unsafe_name`` / ``unsafe_folder``: a forbidden
    character, a reserved device name, a trailing dot or space, an empty part, a part over 255
    UTF-16 units, or (the file name only) a leading dot.
    """

    length: int
    limit: int
    too_long: bool
    unsafe_name: bool
    unsafe_folder: bool

    @property
    def ok(self) -> bool:
        return not (self.too_long or self.unsafe_name or self.unsafe_folder)

    @property
    def reason(self) -> str | None:
        """``unsafe_folder``, ``unsafe_name``, ``path_too_long`` or ``None`` when it may stay."""

        if self.unsafe_folder:
            return "unsafe_folder"
        if self.unsafe_name:
            return "unsafe_name"
        if self.too_long:
            return "path_too_long"
        return None


def check_kept_path(
    path: PureWindowsPath, limits: FilenameLimits = DEFAULT_FILENAME_LIMITS
) -> KeptPathCheck:
    """Judge a current path a write would keep (see ``KeptPathCheck``)."""

    _validate_relative_media_structure(path)
    parts = path.parts
    length = utf16_length(str(path))
    return KeptPathCheck(
        length=length,
        limit=limits.relative_path_characters,
        too_long=length > limits.relative_path_characters,
        unsafe_name=not windows_segment_is_safe(parts[-1], file_name=True),
        unsafe_folder=any(
            not windows_segment_is_safe(part, file_name=False) for part in parts[:-1]
        ),
    )


def literal_backslash_reason(path: PurePath) -> Literal["unsafe_name", "unsafe_folder"] | None:
    """Find a literal backslash before a native relative path is split as a Windows path."""

    if "\\" in path.name:
        return "unsafe_name"
    if any("\\" in part for part in path.parts[:-1]):
        return "unsafe_folder"
    return None


def windows_segment_is_safe(value: str, *, file_name: bool) -> bool:
    """Whether one existing path part is safe to keep on Windows and a NAS share.

    Safety, not the renderer's spelling: no forbidden character, no reserved device name, no
    trailing dot or space, not empty, at most 255 UTF-16 units, and (a file name) no leading
    dot, since such a name is hidden on the NAS and from Plex (0.7.27).
    """

    if not value or value in {".", ".."} or value[-1] in ". ":
        return False
    if _FORBIDDEN_WINDOWS_CHARS.search(value) is not None:
        return False
    if value.partition(".")[0].rstrip(" ").upper() in _RESERVED_WINDOWS_NAMES:
        return False
    if utf16_length(value) > MAX_NAME_UTF16_UNITS:
        return False
    return not (file_name and value.startswith("."))


def windows_media_paths_equivalent(left: PureWindowsPath, right: PureWindowsPath) -> bool:
    """Compare displayed Windows media paths without Unicode/case false positives.

    Either path may be a current one over the length limit (0.8.x, unreleased): only their
    structure is checked.
    """

    _validate_relative_media_structure(left)
    _validate_relative_media_structure(right)
    return _windows_path_key(left) == _windows_path_key(right)


def validate_naming_template(template: str) -> None:
    """Reject a template unless the production renderer can safely render it, with and without
    the values that can be missing."""

    sample = NamingMetadata(
        album_artist="Album Artist",
        album="Album",
        title="Title",
        disc_number=1,
        disc_total=1,
        track_number=1,
        track_total=1,
        artist="Artist",
        album_parts=AlbumParts(
            year="2001", genre="Genre", first_letter="A", edition="Remaster", release_type="Live"
        ),
    )
    render_relative_mp3_path(template, sample)
    if not parse_naming_pattern(template).plain:
        render_relative_mp3_path(
            template,
            replace(
                sample,
                disc_number=None,
                disc_total=None,
                track_number=None,
                track_total=None,
                album_parts=AlbumParts(),
            ),
        )


def plan_relative_mp3_paths(
    template: str,
    requests: tuple[NamingPlanRequest, ...],
    *,
    existing_paths: tuple[PureWindowsPath, ...] = (),
    include_disc_when_single: bool = True,
) -> tuple[NamingPlanItem, ...]:
    """Create a deterministic, collision-aware dry-run plan without filesystem access."""

    source_keys = [request.source_key for request in requests]
    if len(source_keys) != len(set(source_keys)):
        raise NamingError("A dry-run naming plan cannot contain duplicate source keys.")
    occupied: set[str] = set()
    for path in existing_paths:
        # An existing path may be over the length limit (0.8.x, unreleased): only its
        # structure matters for the collision key.
        _validate_relative_media_structure(path)
        occupied.add(_windows_path_key(path))

    planned: list[NamingPlanItem] = []
    for request in requests:
        requested = render_relative_mp3_path(
            template,
            request.metadata,
            include_disc_when_single=include_disc_when_single,
        )
        candidate = requested
        collision_index: int | None = None
        next_index = 2
        while _windows_path_key(candidate) in occupied:
            collision_index = next_index
            candidate = requested.with_name(
                f"{requested.stem} ({collision_index}){requested.suffix}"
            )
            _validate_relative_mp3_path(candidate)
            next_index += 1
        occupied.add(_windows_path_key(candidate))
        planned.append(
            NamingPlanItem(
                source_key=request.source_key,
                requested_relative_path=requested,
                relative_path=candidate,
                collision_index=collision_index,
            )
        )
    return tuple(planned)


def sanitize_windows_segment(value: str) -> str:
    """Return one deterministic Windows-safe path component.

    The component never starts with "." (0.7.27): ".38 Special" -> "<U+2024>38 Special".
    """

    sanitized = _sanitize_segment(value)
    if len(sanitized) > _MAX_COMPONENT_LENGTH:
        raise NamingError("A rendered path component exceeds the Windows length limit.")
    return sanitized


def visible_path_component(value: str) -> str:
    """``value`` with each leading "." written as U+2024 ONE DOT LEADER (0.7.27).

    ".38 Special - Hold On Loosely.mp3" -> "<U+2024>38 Special - Hold On Loosely.mp3": a name
    that starts with "." is hidden on the NAS and from Plex. Any other name is returned as is.
    """

    return _LEADING_DOTS.sub(lambda match: _VISIBLE_DOT * len(match.group(0)), value)


def with_visible_filename(path: PureWindowsPath) -> PureWindowsPath:
    """``path`` whose file name does not start with "." (``visible_path_component``, 0.7.27).

    Keep Current paths and the current-path fallback of a collision keep a file where it is; a
    file an earlier release named ".38 Special - Hold On Loosely.mp3" gets its visible spelling
    "<U+2024>38 Special - Hold On Loosely.mp3" instead of staying hidden from Plex. Folders are
    kept as they are: a kept folder is not rendered, and moving a file out of it is not keeping it.
    """

    if not isinstance(path, PureWindowsPath):
        raise TypeError("path must be a PureWindowsPath.")
    if not path.name:
        raise NamingError("Only a path with a file name can be made visible.")
    return path.with_name(visible_path_component(path.name))


def with_visible_folders(path: PureWindowsPath) -> PureWindowsPath:
    """``path`` (below a library root) whose folders do not start with "." (0.8.37, part LA).

    Setting ``hidden_folders`` = ``make_visible``: a write that keeps a
    file's folder moves it into the folder's visible spelling instead, each leading "." written as
    U+2024 like a hidden file name (``visible_path_component``): ".Archive\\Song.mp3" ->
    "<U+2024>Archive\\Song.mp3". The file name itself is left to ``with_visible_filename``.
    """

    if not isinstance(path, PureWindowsPath):
        raise TypeError("path must be a PureWindowsPath.")
    parts = path.parts
    if len(parts) < 2:
        return path
    return PureWindowsPath(*(visible_path_component(part) for part in parts[:-1]), parts[-1])


def _sanitize_segment(value: str) -> str:
    normalized = unicodedata.normalize("NFC", value)
    sanitized = _FORBIDDEN_WINDOWS_CHARS.sub("_", normalized).strip().rstrip(". ")
    sanitized = re.sub(r"_+", "_", sanitized)
    if not sanitized or sanitized in {".", ".."}:
        sanitized = "_"
    # 0.7.27: never a hidden name (see _LEADING_DOTS). "." and ".." became "_" above.
    sanitized = visible_path_component(sanitized)
    stem = sanitized.partition(".")[0].upper()
    if stem in _RESERVED_WINDOWS_NAMES:
        sanitized = f"_{sanitized}"
    return sanitized


def _render_relative_path(
    template: str,
    metadata: NamingMetadata,
    *,
    include_disc_when_single: bool,
    suffix: str,
    kept_filename: str | None,
    limits: FilenameLimits = DEFAULT_FILENAME_LIMITS,
) -> PureWindowsPath:
    """Render, then shorten over-long used fields to one shared cap until the path fits."""

    pattern = parse_naming_pattern(template or _DEFAULT_TEMPLATE)
    if not pattern.plain:
        return _render_parts(
            pattern,
            metadata,
            include_disc_when_single=include_disc_when_single,
            suffix=suffix,
            kept_filename=kept_filename,
            limits=limits,
        )
    components = tuple(pattern.text.replace("\\", "/").split("/"))
    values = {
        "album_artist": _sanitize_segment(metadata.album_artist or "Unknown Artist"),
        "album": _sanitize_segment(metadata.album or "Unknown Album"),
        "artist": _sanitize_segment(metadata.artist or "Unknown Artist"),
        "title": _sanitize_segment(metadata.title or "Untitled"),
        "disc_track": _format_disc_track(metadata, include_disc_when_single),
    }
    relevant = components if kept_filename is None else components[:-1]
    shortenable = frozenset(_template_fields(relevant)) & frozenset(_TEXT_FIELDS)

    def render(field_values: dict[str, str]) -> PureWindowsPath:
        rendered = tuple(
            _sanitize_segment(component.format_map(field_values)) for component in components
        )
        if not rendered[-1].casefold().endswith(".mp3"):
            raise NamingError("The naming template must produce an .mp3 filename.")
        result = PureWindowsPath(*rendered)
        if result.is_absolute() or result.drive or result.root:
            raise NamingError("The naming template must produce a relative path.")
        result = result.with_suffix(suffix)
        # A kept filename is kept visible (0.7.27): an earlier release's hidden
        # ".38 Special - Hold On Loosely.mp3" becomes "<U+2024>38 Special - Hold On Loosely.mp3".
        return (
            result
            if kept_filename is None
            else result.with_name(visible_path_component(kept_filename))
        )

    def fits(path: PureWindowsPath) -> bool:
        # 0.7.60: explicit in characters and UTF-8 bytes. Every rendered name is within both
        # file-system name limits; a kept filename is the file's own (UTF-16 limit only).
        name = path.name
        rendered_name_fits = (
            utf16_length(name) <= MAX_NAME_UTF16_UNITS
            if kept_filename is not None
            else len(name) <= limits.filename_characters
            and utf8_length(name) <= limits.filename_utf8_bytes
            and name_within_limits(name)
        )
        return (
            utf16_length(str(path)) <= limits.relative_path_characters
            and all(name_within_limits(part) for part in path.parts[:-1])
            and rendered_name_fits
        )

    return _fitted(values, shortenable, render, fits)


def _fitted[T](
    values: dict[str, str],
    shortenable: frozenset[str],
    render: Callable[[dict[str, str]], T],
    fits: Callable[[T], bool],
) -> T:
    """``render(values)``, its ``shortenable`` values cut to one shared cap when it is too long."""

    return _fitting(values, shortenable, render, fits)[1]


def _fitting[T](
    values: dict[str, str],
    shortenable: frozenset[str],
    render: Callable[[dict[str, str]], T],
    fits: Callable[[T], bool],
) -> tuple[dict[str, str], T]:
    """The values ``_fitted`` uses, and what they give."""

    def capped(limit: int, shorten: Callable[[str, int], str]) -> dict[str, str]:
        return {
            name: shorten(value, limit) if name in shortenable else value
            for name, value in values.items()
        }

    full = render(values)
    if fits(full):
        return values, full
    longest = max((len(values[name]) for name in shortenable), default=0)
    # Find the largest shared cap whose plain cut fits. Every probed cap is verified, so the
    # search stays safe where sanitization makes lengths slightly non-monotonic.
    best: int | None = None
    low, high = 1, longest - 1
    while low <= high:
        middle = (low + high) // 2
        if fits(render(capped(middle, _truncate_text))):
            best, low = middle, middle + 1
        else:
            high = middle - 1
    if best is None:
        raise NamingError(
            "The naming template cannot render a path within the Windows length limit."
        )
    tidy = capped(best, _shorten_text)
    shown = render(tidy)
    if fits(shown):
        return tidy, shown
    plain = capped(best, _truncate_text)
    return plain, render(plain)


# 0.9.2: a new part goes into an album's folder only while this much is left for the file names.
_FILE_NAME_ROOM = 80


def _part_values(
    metadata: NamingMetadata, *, include_disc_when_single: bool
) -> tuple[dict[str, str], frozenset[str]]:
    """Every part's text for one song, and the parts it really has."""

    parts = metadata.album_parts or AlbumParts()
    disc = metadata.disc_number
    if not include_disc_when_single and metadata.disc_total in {None, 1}:
        disc = None
    track = metadata.track_number
    values = {
        "album_artist": _sanitize_segment(metadata.album_artist or "Unknown Artist"),
        "album": _sanitize_segment(metadata.album or "Unknown Album"),
        "artist": _sanitize_segment(metadata.artist or "Unknown Artist"),
        "title": _sanitize_segment(metadata.title or "Untitled"),
        "disc_track": _format_disc_track(metadata, include_disc_when_single),
        "year": parts.year or "",
        "genre": _sanitize_segment(parts.genre) if parts.genre else "",
        "track": "" if track is None else f"{track:02d}",
        "disc": "" if disc is None else str(disc),
        "first_letter": parts.first_letter or "",
    }
    missing = {
        name for name in ("year", "genre", "track", "disc", "first_letter") if not values[name]
    }
    if parts.edition:
        values["edition"] = _sanitize_segment(parts.edition)
    if parts.release_type:
        values["release_type"] = _sanitize_segment(parts.release_type)
    missing.update(
        name
        for name, value in (
            ("album_artist", metadata.album_artist),
            ("album", metadata.album),
            ("artist", metadata.artist),
            ("title", metadata.title),
            ("disc_track", metadata.track_number),
        )
        if value is None
    )
    return values, frozenset(values) - missing


def _component_text(component: Component, values: dict[str, str]) -> str:
    return "".join(
        values[item.name] if isinstance(item, PartField) else item.text for item in component
    )


def _component_fields(components: tuple[Component, ...]) -> frozenset[str]:
    return frozenset(
        item.name for component in components for item in component if isinstance(item, PartField)
    )


@dataclass(frozen=True, slots=True)
class _Levels:
    """The folders of a pattern for one song: ``older`` from the parts 0.9.1 had, ``all`` with the
    parts of 0.9.2 as well."""

    older: tuple[Component, ...]
    all: tuple[Component, ...]
    values: dict[str, str]

    @property
    def shortenable(self) -> frozenset[str]:
        """What may be cut. A value the folders get with a new part only is never cut."""

        return _component_fields(self.older) & frozenset(_TEXT_FIELDS)


def _levels(
    pattern: NamingPattern, metadata: NamingMetadata, *, include_disc_when_single: bool = True
) -> _Levels:
    values, present = _part_values(metadata, include_disc_when_single=include_disc_when_single)
    return _Levels(
        pattern.components(present & OLDER_PARTS)[:-1], pattern.components(present)[:-1], values
    )


def _shown(components: tuple[Component, ...], values: dict[str, str]) -> tuple[str, ...]:
    return tuple(_sanitize_segment(_component_text(component, values)) for component in components)


def _within(folders: tuple[str, ...], room: int) -> bool:
    return not folders or (
        utf16_length(str(PureWindowsPath(*folders))) <= room
        and all(name_within_limits(folder) for folder in folders)
    )


def _new_folders(
    levels: _Levels, limits: FilenameLimits
) -> tuple[tuple[str, ...], tuple[str, ...] | None]:
    """The folders for an album that has none: without the new parts, and with them.

    The older parts have the room they have in 0.9.1 for a song with a short title, so an album
    with a long name keeps what tells it from another ("... Volume 1", "... Volume 2"). The new
    parts are added to that when the file names keep enough room; None: they don't fit.
    """

    values, older = _fitting(
        levels.values,
        levels.shortenable,
        lambda found: _shown(levels.older, found),
        lambda folders: _within(folders, limits.relative_path_characters - _SHORT_NAME),
    )
    if levels.all == levels.older:
        return older, older
    folders = _shown(levels.all, values)
    room = limits.relative_path_characters
    return older, folders if _within(folders, room - min(_FILE_NAME_ROOM, room // 2) - 1) else None


def render_album_folders(
    pattern: NamingPattern,
    metadata: NamingMetadata,
    *,
    include_disc_when_single: bool = True,
    limits: FilenameLimits = DEFAULT_FILENAME_LIMITS,
) -> tuple[str, ...]:
    """The folders of a pattern that is not plain, for one song and its album's values.

    The folder the album has is used as it is. A new one depends on the folders' own values and
    the limits only, never on the song's title, so all songs of an album get the same one.
    """

    parts = metadata.album_parts
    if pattern.album_folder_fields and parts is None:
        raise NamingError(_UNSETTLED_ALBUM)
    if parts is not None and parts.folder is not None:
        folders = parts.folder
    else:
        older, found = _new_folders(
            _levels(pattern, metadata, include_disc_when_single=include_disc_when_single), limits
        )
        folders = older if found is None else found
    return (*folders, parts.disc_folder) if parts is not None and parts.disc_folder else folders


def folder_values(
    pattern: NamingPattern, metadata: NamingMetadata, parts: AlbumParts
) -> AlbumParts:
    """``parts`` without what the folders do not show: "< ({year}, {genre})>" needs both."""

    fields = _component_fields(_levels(pattern, replace(metadata, album_parts=parts)).all)
    return AlbumParts(
        year=parts.year if "year" in fields else None,
        genre=parts.genre if "genre" in fields else None,
        edition=parts.edition if "edition" in fields else None,
        release_type=parts.release_type if "release_type" in fields else None,
        first_letter=parts.first_letter if "first_letter" in fields else None,
    )


def new_parts_fit(
    pattern: NamingPattern,
    metadata: NamingMetadata,
    *,
    limits: FilenameLimits = DEFAULT_FILENAME_LIMITS,
) -> bool:
    """Whether a new folder for this song has room for its album's values."""

    return _new_folders(_levels(pattern, metadata), limits)[1] is not None


_UNSETTLED_ALBUM: Final = (
    "This naming pattern needs a value the whole album shares, and none was settled."
)


def base_folder_key(
    pattern: NamingPattern,
    metadata: NamingMetadata,
    *,
    limits: FilenameLimits = DEFAULT_FILENAME_LIMITS,
) -> str:
    """The folder the older parts of ``pattern`` give this song, as Windows compares it.

    When those parts hold the album title, songs with one key are one album for the parts of
    0.9.2: they shared a folder without them. The name 0.9.1 gives a folder also depends on the
    song's title when the whole path is too long; here the title is a short one.
    """

    levels = _levels(pattern, replace(metadata, album_parts=AlbumParts()))
    try:
        older, _all = _new_folders(levels, limits)
    except NamingError:
        older = _shown(levels.older, levels.values)
    return name_key("/".join(older))


def folder_of_0_9_1(
    pattern: NamingPattern,
    metadata: NamingMetadata,
    *,
    limits: FilenameLimits = DEFAULT_FILENAME_LIMITS,
) -> tuple[str, ...]:
    """The folder 0.9.1 gave this very song without the new parts, or ``()``.

    0.9.1 shortened a folder further for a long file name. So an album with a long name can be
    in two folders already; a new song goes to the one it would have gone to.
    """

    try:
        path = render_relative_media_path(
            pattern.without_new_parts,
            replace(metadata, album_parts=None),
            source_suffix=".mp3",
            include_disc_when_single=False,
            limits=limits,
        )
    except NamingError:
        return ()
    return tuple(path.parts[:-1])


def album_titles_of(pattern: NamingPattern, metadata: NamingMetadata) -> frozenset[str]:
    """Every album title (``name_key``) that can stand in the folder this song's title is in.

    "Alma - Live - Hits" is the album "Hits" of "Alma - Live" and the album "Live - Hits" of
    "Alma": a pattern that joins the artist and the album in one name files both together.
    """

    levels = _levels(pattern, replace(metadata, album_parts=AlbumParts()))
    found = {name_key(levels.values["album"])}
    folders = _shown(levels.older, levels.values)
    for component, text in zip(levels.older, folders, strict=True):
        if len(component) > 1 and any(
            isinstance(item, PartField) and item.name == "album" for item in component
        ):
            found.update(_titles_in(component, name_key(text)))
    return frozenset(found)


def _titles_in(component: Component, text: str, title: str | None = None) -> Iterator[str]:
    if not component:
        if not text and title is not None:
            yield title
        return
    item, rest = component[0], component[1:]
    if not isinstance(item, PartField):
        literal = name_key(item.text)
        if text.startswith(literal):
            yield from _titles_in(rest, text[len(literal) :], title)
        return
    following = name_key(rest[0].text) if rest and not isinstance(rest[0], PartField) else ""
    for end in range(1, len(text) + 1):
        if not rest and end < len(text):
            continue
        if following and not text.startswith(following, end):
            continue
        yield from _titles_in(rest, text[end:], text[:end] if item.name == "album" else title)


def album_parts_of_folder(
    pattern: NamingPattern,
    metadata: NamingMetadata,
    folders: tuple[str, ...],
    *,
    genres: tuple[str, ...] = (),
    letters: tuple[str, ...] = (),
    known_genres: frozenset[str] = frozenset(),
    limits: FilenameLimits = DEFAULT_FILENAME_LIMITS,
) -> AlbumParts | None:
    """The album values with which the pattern gives this song the ``folders`` it is in.

    None when the pattern cannot give them: the album has no folder of this pattern yet. Only
    true values count, so an intake folder is never read as a genre:

    * a year an album can have come out in;
    * the first letter of the song's album artist, or one of ``letters``;
    * one of ``genres`` (those of the album's songs), or a genre BeatNeat knows
      (``known_genres``: ``genre_folder_key`` of each);
    * a complete edition or type in its place in this pattern, even after the
      approval that originally supplied it has changed.

    The folder has to be the very one the pattern gives: at full length, as today's limits shorten
    it, or the one 0.9.1 gave this song without the new parts. A name that only begins like it is
    another album's. It is returned as it is spelled on disk. A disc folder ("CD1") below the
    album's folder is part of the answer.
    """

    if pattern.plain or not folders:
        return None
    fields = pattern.folder_fields
    options: list[tuple[tuple[str, ...], str | None]] = [(folders, None)]
    if len(folders) > 1 and DISC_FOLDER.match(folders[-1]):
        options.append((folders[:-1], folders[-1]))
    shown: list[str | None] = [None]
    if "first_letter" in fields:
        own = first_letter(metadata.album_artist or "Unknown Artist")
        # "B/Bert/…" is right as well when the folders name the song's artist instead.
        sung = [first_letter(metadata.artist)] if metadata.artist and "artist" in fields else []
        shown = list(dict.fromkeys((own, *letters, *sung, None)))
    named: list[str | None] = [None]
    if "genre" in fields:
        named += dict.fromkeys(genres)
        # The mark stands for a genre that is read from the folder.
        named += [_MARK] if known_genres else []
    for base, disc_folder in options:
        years: list[str | None] = [None]
        if "year" in fields:
            found = _FOLDER_YEARS.findall("/".join(base))
            years += [year for year in dict.fromkeys(found) if plausible_year(year)]
        values = [
            AlbumParts(year, genre, letter) for letter in shown for year in years for genre in named
        ]
        parts = _read(pattern, metadata, base, values, known_genres, limits)
        if parts is None and fields & RELEASE_PARTS:
            parts = _labelled_folder(pattern, metadata, base, values, known_genres, limits)
        if parts is not None:
            return replace(parts, disc_folder=disc_folder, folder=base)
    return None


_EDITION: Final = "\ue001"
_KIND: Final = "\ue002"
_KINDS: Final = "|".join((*PRIMARY_TYPES, *SPECIAL_TYPES)).lower()


@lru_cache(maxsize=4096)
def _label_expression(marked: str) -> re.Pattern[str]:
    """Match only the optional fields in the rendered pattern, including repeated fields."""

    fields = {
        _EDITION: ("edition", rf"[^/]{{1,{EDITION_LIMIT}}}"),
        _KIND: ("release_type", _KINDS),
        _MARK: ("genre", "[^/]+?"),
    }
    seen = set()
    pieces = []
    for item in re.split(f"([{_EDITION}{_KIND}{_MARK}])", marked):
        if item not in fields:
            pieces.append(re.escape(item))
            continue
        name, choices = fields[item]
        pieces.append(f"(?P={name})" if name in seen else f"(?P<{name}>{choices})")
        seen.add(name)
    return re.compile("".join(pieces))


def _labelled_folder(
    pattern: NamingPattern,
    metadata: NamingMetadata,
    base: tuple[str, ...],
    values: list[AlbumParts],
    known: frozenset[str],
    limits: FilenameLimits,
) -> AlbumParts | None:
    """Read the old spelling in at most three tries per ordinary folder pattern.

    Always render the result again. A literal title, a shorter path or a marker
    in the input must never turn an unrelated directory into this album.
    """

    wanted = folder_key(base)
    original = unicodedata.normalize("NFC", "/".join(base))
    if any(mark in wanted for mark in (_EDITION, _KIND, _MARK)):
        return None
    # Read the older parts first. Otherwise "(1972) (UK)" can be read as
    # one edition "1972) (UK", losing a retained year on the next Rename.
    for parts in sorted(values, key=lambda p: (p.year is None, p.genre is None)):
        for edition, kind in ((_EDITION, _KIND), (None, _KIND), (_EDITION, None)):
            if (edition and "edition" not in pattern.folder_fields) or (
                kind and "release_type" not in pattern.folder_fields
            ):
                continue
            probe = replace(parts, edition=edition, release_type=kind)
            levels = _levels(pattern, replace(metadata, album_parts=probe))
            if len(levels.all) != len(base):
                continue
            marked = folder_key(_shown(levels.all, levels.values))
            if (edition and edition not in marked) or (kind and kind not in marked):
                continue
            match = _label_expression(marked).fullmatch(wanted)
            if match is None:
                continue
            fields = {key: original[slice(*match.span(key))] for key in match.groupdict()}
            if "genre" in fields and not _is_genre(match["genre"], known):
                continue
            if "edition" in fields and not fields["edition"].strip(" ._"):
                continue
            found = replace(
                parts,
                edition=fields.get("edition"),
                release_type=fields.get("release_type"),
                genre=fields.get("genre", parts.genre),
            )
            if _read(pattern, metadata, base, [found], known, limits) is not None:
                return found
    return None


def _read(
    pattern: NamingPattern,
    metadata: NamingMetadata,
    base: tuple[str, ...],
    values: list[AlbumParts],
    known: frozenset[str],
    limits: FilenameLimits,
) -> AlbumParts | None:
    """The one of ``values`` whose folder is ``base``."""

    wanted = folder_key(base)
    for parts in values:
        levels = _levels(pattern, replace(metadata, album_parts=parts))
        # A value counts only where the folders show it.
        given = {name for name in _ALBUM_VALUES if getattr(parts, name) is not None}
        if len(levels.all) != len(base) or not given <= _component_fields(levels.all):
            continue
        shown = [_shown(levels.all, levels.values)]
        with suppress(NamingError):
            shown.append(_new_folders(levels, limits)[1] or ())
        if not given:
            shown.append(folder_of_0_9_1(pattern, metadata, limits=limits))
        for text in map(folder_key, shown):
            if parts.genre != _MARK:
                if text == wanted:
                    return parts
                continue
            span = _genre_in(text, wanted)
            if span is not None and _is_genre(wanted[slice(*span)], known):
                whole = unicodedata.normalize("NFC", "/".join(base))
                return replace(parts, genre=whole[slice(*span)])
    return None


def _genre_in(marked: str, wanted: str) -> tuple[int, int] | None:
    """Where ``wanted`` has a genre in place of the mark in ``marked``, or None."""

    pieces = marked.split(_MARK)
    if len(pieces) < 2:
        return None
    found = re.fullmatch("([^/]+?)".join(map(re.escape, pieces)), wanted)
    return found.span(1) if found is not None and len(set(found.groups())) == 1 else None


def _is_genre(text: str, known: frozenset[str]) -> bool:
    """Whether a folder text is a genre, or several joined by the sign a name has for "/"."""

    if text in known:
        return True
    if genre_folder_key(text) != text:
        return False
    several = [part.strip() for part in re.split(r"[_;,]", text)]
    return len(several) > 1 and all(part in known for part in several)


def genre_folder_key(genre: str) -> str:
    """A genre as a folder name spells it, for comparing."""

    return _alike(_sanitize_segment(genre))


@lru_cache(maxsize=65_536)
def name_key(value: str) -> str:
    """A name as the file system compares it: two names with one key are one folder.

    Windows folds one character to one other, so "Straße" and "STRASSE" are two folders. Elsewhere
    the same is done with Python's table.
    """

    if os.name == "nt":
        return os.path.normcase(value).replace("\\", "/")
    return value.translate(_ONE_TO_ONE)


class _OneToOne(dict[int, str]):
    def __missing__(self, code: int) -> str:
        lower = chr(code).lower()
        self[code] = found = lower if len(lower) == 1 else chr(code)
        return found


_ONE_TO_ONE: Final = _OneToOne()


def folder_key(folders: tuple[str, ...]) -> str:
    """Folders for recognising a name, not for telling two folders apart: also the composition of
    accents and the style of apostrophes fall together, which a file system keeps apart."""

    return _alike("/".join(folders))


def _alike(value: str) -> str:
    return name_key(unicodedata.normalize("NFC", value).translate(_APOSTROPHE_STYLES))


_ALBUM_VALUES: Final = ("year", "genre", "first_letter", "edition", "release_type")
_MARK: Final = "\ue000"
_FOLDER_YEARS: Final = re.compile(r"(?<!\d)([12]\d{3})(?!\d)")
DISC_FOLDER: Final = re.compile(r"(?:cd|disc|disk)[ _-]?\d{1,2}$", re.IGNORECASE)
# A short file name with its separator, such as "\\01 - Tide.mp3".
_SHORT_NAME: Final = 14
# An album's folder is used when it leaves a file name this much room, as every folder 0.9.1 gave
# a song with a short title does.
_SHORTEST_NAME: Final = _SHORT_NAME - 1


def _render_parts(
    pattern: NamingPattern,
    metadata: NamingMetadata,
    *,
    include_disc_when_single: bool,
    suffix: str,
    kept_filename: str | None,
    limits: FilenameLimits,
) -> PureWindowsPath:
    """Render a pattern with the parts of 0.9.2: first the album's folders, then the file name
    in the room they leave."""

    if pattern.album_fields and metadata.album_parts is None:
        raise NamingError(_UNSETTLED_ALBUM)
    folders = render_album_folders(
        pattern, metadata, include_disc_when_single=include_disc_when_single, limits=limits
    )
    kept = None if kept_filename is None else visible_path_component(kept_filename)
    values, present = _part_values(metadata, include_disc_when_single=include_disc_when_single)
    component, older = (pattern.components(shown)[-1] for shown in (present, present & OLDER_PARTS))
    lettered = pattern.components(present | {"first_letter"})[-1]
    if "first_letter" in _component_fields((lettered,)):
        # The letter in a file name is the song's own, whatever the folders have.
        component = lettered
        values["first_letter"] = first_letter(
            metadata.album_artist or metadata.artist or "Unknown Artist"
        )

    def named(folders: tuple[str, ...]) -> PureWindowsPath | None:
        room = _room_in(folders, limits)
        if kept is not None:
            fits = utf16_length(kept) <= min(room, MAX_NAME_UTF16_UNITS)
            return PureWindowsPath(*folders, kept) if fits else None
        if room < _SHORTEST_NAME:
            return None
        # Like the folders, a file name does without the new parts when the others need the room.
        before = len(_component_text(older, values))
        added = len(_component_text(component, values)) - before
        fits = room - added >= min(before, MIN_FITTED_STEM + len(suffix))
        try:
            name = _file_name(component if fits else older, values, suffix, room, limits)
        except NamingError:
            return None
        return PureWindowsPath(*folders, name)

    if (found := named(folders)) is not None:
        return found
    # 0.9.1 shortened the folder of a song whose name needs the room, for that song alone.
    path = render_relative_media_path(
        pattern.without_new_parts,
        replace(metadata, album_parts=None),
        source_suffix=suffix,
        include_disc_when_single=include_disc_when_single,
        kept_filename=kept_filename,
        limits=limits,
    )
    return named(tuple(path.parts[:-1])) or path


def _room_in(folders: tuple[str, ...], limits: FilenameLimits) -> int:
    """How long a file name in ``folders`` may be."""

    return limits.relative_path_characters - utf16_length(str(PureWindowsPath(*folders, "x"))) + 1


def _file_name(
    component: Component, values: dict[str, str], suffix: str, room: int, limits: FilenameLimits
) -> str:
    """The file name, its texts shortened until it is at most ``room`` characters long."""

    def render(field_values: dict[str, str]) -> str:
        name = _sanitize_segment(_component_text(component, field_values))
        return PureWindowsPath(name).with_suffix(suffix).name

    def fits(name: str) -> bool:
        return (
            utf16_length(name) <= room
            and len(name) <= limits.filename_characters
            and utf8_length(name) <= limits.filename_utf8_bytes
            and name_within_limits(name)
        )

    shortenable = _component_fields((component,)) & frozenset((*_TEXT_FIELDS, "genre"))
    return _fitted(values, shortenable, render, fits)


def _template_fields(components: tuple[str, ...]) -> tuple[str, ...]:
    formatter = string.Formatter()
    return tuple(
        field_name
        for component in components
        for _literal, field_name, _format_spec, _conversion in formatter.parse(component)
        if field_name
    )


def _truncate_text(value: str, limit: int) -> str:
    return value[:limit]


def _shorten_text(value: str, limit: int) -> str:
    """Cut ``value`` to at most ``limit`` characters, preferring its last word break."""

    if len(value) <= limit:
        return value
    cut = value[:limit]
    if not value[limit].isspace():
        word_break = cut.rfind(" ")
        if word_break >= int(limit * _WORD_BREAK_KEEP_RATIO):
            cut = cut[:word_break]
    return cut.rstrip(_SHORTENED_TRAILING_CHARACTERS) or value[:limit]


def _validate_relative_media_structure(path: PureWindowsPath) -> None:
    """A relative, traversal-free path to a supported media file; its length is not judged.

    A current path is validated this way (0.8.x, unreleased): a file whose path is already over
    the limit must still be renamable to a shorter one.
    """

    if not isinstance(path, PureWindowsPath):
        raise TypeError("Planned and existing paths must be PureWindowsPath values.")
    if path.is_absolute() or path.drive or path.root or ".." in path.parts:
        raise NamingError("Planned and existing paths must be relative and traversal-free.")
    if path.suffix.casefold() not in SUPPORTED_MEDIA_SUFFIXES:
        raise NamingError("Planned and existing filenames must use a supported media extension.")


def _validate_relative_mp3_path(
    path: PureWindowsPath, limits: FilenameLimits | None = None
) -> None:
    _validate_relative_media_structure(path)
    if (
        len(str(path)) > _MAX_RELATIVE_PATH_LENGTH
        or len(path.name) > _MAX_COMPONENT_LENGTH
        or (limits is not None and utf16_length(str(path)) > limits.relative_path_characters)
    ):
        raise NamingError("A planned path exceeds the safe Windows length limit.")


def _windows_path_key(path: PureWindowsPath) -> str:
    return unicodedata.normalize("NFC", str(path)).casefold()


def _format_disc_track(metadata: NamingMetadata, include_disc_when_single: bool) -> str:
    if metadata.track_number is None:
        return "Unknown Track"
    track = f"{metadata.track_number:02d}"
    if metadata.disc_number is None:
        return track
    if not include_disc_when_single and metadata.disc_total in {None, 1}:
        return track
    return f"{metadata.disc_number:02d}-{track}"


def _validate_optional_text(name: str, value: object) -> None:
    if value is None:
        return
    if not isinstance(value, str):
        raise TypeError(f"{name} must be text or None.")
    if not value or value != value.strip() or "\x00" in value or len(value) > 4096:
        raise NamingError(f"{name} is not a safe bounded metadata value.")


def _validate_source_key(value: object) -> None:
    if not isinstance(value, str):
        raise TypeError("source_key must be text.")
    if not value or value != value.strip() or "\x00" in value or len(value) > 1024:
        raise NamingError("source_key is not a safe bounded identity.")


def _validate_position(name: str, number: object, total: object) -> None:
    if number is None:
        if total is not None:
            raise NamingError(f"{name} total requires a {name} number.")
        return
    if not isinstance(number, int) or isinstance(number, bool) or not 1 <= number <= 9999:
        raise NamingError(f"{name} number must be an integer between 1 and 9999.")
    if total is None:
        return
    if not isinstance(total, int) or isinstance(total, bool) or not number <= total <= 9999:
        raise NamingError(f"{name} total must be between the {name} number and 9999.")


# 0.8.37 (part LE): a preset's label names its fields without an extension; every file keeps its
# own (an MP3 stays .mp3, a FLAC .flac, an M4A .m4a). A template still ends in ``.mp3``, which the
# renderer replaces with the file's own extension.
PRESET_EXTENSION_NOTE = "each file keeps its own extension"

NAMING_PRESETS: tuple[NamingPreset, ...] = (
    NamingPreset(
        preset_id="album-disc-track-title",
        label="Album Artist/Album/Disc-Track - Title",
        template=_DEFAULT_TEMPLATE,
    ),
    NamingPreset(
        preset_id="title-artist",
        label="Title - Artist",
        template="{title} - {artist}.mp3",
    ),
    NamingPreset(
        preset_id="artist-title",
        label="Artist - Title",
        template="{artist} - {title}.mp3",
    ),
    NamingPreset(
        preset_id="artist-album-disc-track-title",
        label="Artist/Album/Disc-Track - Title",
        template="{artist}/{album}/{disc_track} - {title}.mp3",
    ),
    NamingPreset(
        preset_id="album-title",
        label="Album Artist/Album/Title",
        template="{album_artist}/{album}/{title}.mp3",
    ),
    NamingPreset(
        preset_id="disc-track-artist-title",
        label="Disc-Track - Artist - Title",
        template="{disc_track} - {artist} - {title}.mp3",
    ),
    # 0.9.2: the album's year, and one folder per letter for a large library.
    NamingPreset(
        preset_id="album-year-disc-track-title",
        label="Album Artist/Album (Year)/Disc-Track - Title",
        template="{album_artist}/{album}< ({year})>/{disc_track} - {title}.mp3",
    ),
    NamingPreset(
        preset_id="year-album-disc-track-title",
        label="Album Artist/Year - Album/Disc-Track - Title",
        template="{album_artist}/<{year} - >{album}/{disc_track} - {title}.mp3",
    ),
    NamingPreset(
        preset_id="letter-album-year-disc-track-title",
        label="First letter/Album Artist/Album (Year)/Disc-Track - Title",
        template="{first_letter}/{album_artist}/{album}< ({year})>/{disc_track} - {title}.mp3",
    ),
)


def naming_preset_for_template(template: str) -> NamingPreset | None:
    """Return the matching built-in choice or None for an explicit custom template."""

    return next((preset for preset in NAMING_PRESETS if preset.template == template), None)


def naming_preset_by_id(preset_id: str) -> NamingPreset:
    """Resolve one closed preset ID without interpreting user-controlled expressions."""

    preset = next((item for item in NAMING_PRESETS if item.preset_id == preset_id), None)
    if preset is None:
        raise NamingError("Unknown naming preset.")
    return preset
