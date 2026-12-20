"""File-system name and path limits, and the bounded names of a write's own copies (0.7.60).

Example (``library.artist_names.unify.execute``): two DJ-mix tracks whose title tag holds a
medley were renamed to a 176-character, 190-byte name ("Willie Hutch _ Chemical Brothers -
Brother's Gonna Work It Out / Not Another Drugstore ... It's.mp3"). The name was valid, but the
staged copy beside it, ``.<target stem>.<64-hex manifest id>.stage.mp3``, adds 72 characters: 248
characters and 262 UTF-8 bytes. A NAS (QNAP, ext4 shared over SMB) allows 255 bytes per name, so
creating the staged copy failed with ``OSError`` and the bulk Apply rolled back the files it had
already written. The renderer capped the target name at 180 *characters* to leave room for
such siblings, which is not enough when a name is not ASCII (``'`` and ``/`` look-alikes are
three bytes each).

The cause is a derived name that can grow without bound. Every name a write derives from a
file's name (its staged copy, an Undo's staged copy, a rename's or conversion's staging copy, a
rollback copy, a temporary copy) is now built by ``bounded_operation_name``: exactly the name
earlier releases used whenever it is within the limits below, otherwise the same name with the
file's stem shortened (never the operation token, the marker or the extension), so a derived
name is valid whenever the file's own folder is.

The limits, each explicit:

* ``MAX_NAME_UTF8_BYTES`` (255): one name on ext4, btrfs, XFS and ZFS, the file systems behind a
  Linux NAS, counted in UTF-8 bytes.
* ``MAX_NAME_UTF16_UNITS`` (255): one name on NTFS, ReFS, exFAT and FAT long names, counted in
  UTF-16 code units. A name within 255 UTF-8 bytes is always within 255 UTF-16 units.
* ``WINDOWS_MAX_PATH`` (259): a full path for a Windows program without long-path support
  (``MAX_PATH`` 260 less the terminating NUL), counted in UTF-16 code units, and
  ``WINDOWS_MAX_DIRECTORY_PATH`` (247) for a folder it creates (``MAX_PATH`` less 12 for an 8.3
  name and the NUL). A derived name is also kept within ``WINDOWS_MAX_PATH`` whenever its folder
  leaves room for that, so it does not depend on the machine that writes it.

Nothing here touches the file system. ``filesystem/long_paths`` says whether this process may
use longer paths; ``application/write_readiness`` checks a planned write's paths against both.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import PurePath
from typing import Final, Literal

MAX_NAME_UTF8_BYTES: Final = 255
MAX_NAME_UTF16_UNITS: Final = 255
WINDOWS_MAX_PATH: Final = 259
WINDOWS_MAX_DIRECTORY_PATH: Final = 247
# The digest that names a shortened copy whose name has no operation token of its own (the
# rollback copy): 16 hexadecimal digits of the SHA-256 of the full original name.
_NAME_DIGEST_LENGTH: Final = 16
# Characters a shortened stem does not end with: a name part that ends with a space or a dot
# reads as damaged, and Windows drops both at the end of a name.
_TRAILING: Final = " ."

type LimitKind = Literal[
    "name_utf8_bytes",
    "name_utf16_units",
    "path_length",
    "directory_path_length",
]


def utf8_length(text: str) -> int:
    """The UTF-8 length of ``text`` in bytes (a lone surrogate counts as three)."""

    return len(text.encode("utf-8", "surrogatepass"))


def utf16_length(text: str) -> int:
    """The UTF-16 length of ``text`` in code units (a character outside the BMP counts two)."""

    return len(text.encode("utf-16-le", "surrogatepass")) // 2


def name_within_limits(name: str) -> bool:
    """Whether one name is valid on every supported file system (bytes and UTF-16 units)."""

    return utf8_length(name) <= MAX_NAME_UTF8_BYTES and utf16_length(name) <= MAX_NAME_UTF16_UNITS


def legacy_operation_name(*, stem: str, token: str, marker: str, suffix: str = "") -> str:
    """The derived name every release before 0.7.60 used: ``.{stem}.{token}.{marker}{suffix}``."""

    return f".{stem}.{token}.{marker}{suffix}"


def bounded_operation_name(
    *,
    stem: str,
    token: str,
    marker: str,
    suffix: str = "",
    parent: PurePath | str | None = None,
) -> str:
    """``.{stem}.{token}.{marker}{suffix}``, the stem shortened only as far as the limits need.

    Deterministic for its arguments, so a journal can bind it and recovery can find it again:
    the legacy name (``legacy_operation_name``) whenever it is within ``MAX_NAME_UTF8_BYTES``,
    ``MAX_NAME_UTF16_UNITS`` and, beside ``parent``, ``WINDOWS_MAX_PATH``; otherwise the longest
    prefix of ``stem`` (trailing spaces and dots removed) that keeps it so, or no stem at all
    (``.{token}.{marker}{suffix}``). When even that cannot keep the full path within
    ``WINDOWS_MAX_PATH`` (the folder itself is that deep, so the platform must have long paths),
    only the name limits apply. ``token``, ``marker`` and ``suffix`` are never shortened.
    """

    fixed = f"{token}.{marker}{suffix}"
    budget = _name_budget(parent, minimal=f".{fixed}")
    legacy = f".{stem}.{fixed}"
    if _fits(legacy, budget):
        return legacy
    prefix = _longest_prefix(stem, lambda candidate: _fits(f".{candidate}.{fixed}", budget))
    return f".{prefix}.{fixed}" if prefix else f".{fixed}"


def operation_name_candidates(
    *,
    stem: str,
    token: str,
    marker: str,
    suffix: str = "",
    parent: PurePath | str | None = None,
) -> tuple[str, ...]:
    """The names a derived copy may have: the bounded one, then the pre-0.7.60 one if different.

    Recovery and journal validation accept either: a copy named by an earlier release keeps its
    legacy name, and both are exact functions of the same operation token.
    """

    bounded = bounded_operation_name(
        stem=stem, token=token, marker=marker, suffix=suffix, parent=parent
    )
    legacy = legacy_operation_name(stem=stem, token=token, marker=marker, suffix=suffix)
    return (bounded,) if bounded == legacy else (bounded, legacy)


def bounded_marked_name(*, name: str, marker: str, parent: PurePath | str | None = None) -> str:
    """``.{name}.{marker}``, or ``.{shortened name}.{digest}.{marker}`` when that is too long.

    For a copy whose name carries no operation token (the hidden rollback copy beside a file):
    the 16-hex digest of the full ``name`` keeps two long names that share a prefix apart.
    """

    legacy = f".{name}.{marker}"
    if _fits(legacy, _name_budget(parent, minimal=f".{'0' * _NAME_DIGEST_LENGTH}.{marker}")):
        return legacy
    digest = hashlib.sha256(name.encode("utf-8", "surrogatepass")).hexdigest()
    return bounded_operation_name(
        stem=name, token=digest[:_NAME_DIGEST_LENGTH], marker=marker, parent=parent
    )


def bounded_plain_name(
    *, prefix: str, stem: str, suffix: str, parent: PurePath | str | None = None
) -> str:
    """``{prefix}{stem}{suffix}`` (a visible copy, such as a numbered backup), stem shortened.

    The shortest form is ``{prefix}{suffix}``; ``prefix`` and ``suffix`` are never shortened.
    """

    budget = _name_budget(parent, minimal=f"{prefix}{suffix}")
    whole = f"{prefix}{stem}{suffix}"
    if _fits(whole, budget):
        return whole
    kept = _longest_prefix(stem, lambda candidate: _fits(f"{prefix}{candidate}{suffix}", budget))
    return f"{prefix}{kept}{suffix}"


@dataclass(frozen=True, slots=True)
class PathLimitViolation:
    """One path a write would create that a file system or Windows would refuse."""

    role: str
    path: str
    limit: LimitKind
    actual: int
    maximum: int

    def summary(self) -> str:
        unit = {
            "name_utf8_bytes": "UTF-8 bytes in its name",
            "name_utf16_units": "UTF-16 characters in its name",
            "path_length": "characters in its full path",
            "directory_path_length": "characters in its folder path",
        }[self.limit]
        return f"{self.role.replace('_', ' ')}: {self.actual} {unit} (at most {self.maximum})"

    def document(self) -> dict[str, object]:
        return {
            "role": self.role,
            "path": self.path,
            "limit": self.limit,
            "actual": self.actual,
            "maximum": self.maximum,
        }


def path_limit_violations(
    path: PurePath,
    *,
    role: str,
    max_path: int | None,
    strict_name: bool = True,
    directory: bool = False,
) -> tuple[PathLimitViolation, ...]:
    """What keeps ``path`` (one file or folder a write creates) from being created, if anything.

    ``strict_name``: the name must fit both name limits (a name the write invents); otherwise
    only the UTF-16 limit, the one every file system enforces at least (a name the file already
    has, valid where it is). ``max_path``: the platform's full-path limit (``None``: none);
    a folder must leave room for an 8.3 name (``WINDOWS_MAX_DIRECTORY_PATH``).
    """

    violations: list[PathLimitViolation] = []
    name = path.name
    text = str(path)
    if strict_name and utf8_length(name) > MAX_NAME_UTF8_BYTES:
        violations.append(
            PathLimitViolation(
                role, text, "name_utf8_bytes", utf8_length(name), MAX_NAME_UTF8_BYTES
            )
        )
    if utf16_length(name) > MAX_NAME_UTF16_UNITS:
        violations.append(
            PathLimitViolation(
                role, text, "name_utf16_units", utf16_length(name), MAX_NAME_UTF16_UNITS
            )
        )
    if max_path is not None:
        maximum = min(max_path, WINDOWS_MAX_DIRECTORY_PATH) if directory else max_path
        if utf16_length(text) > maximum:
            violations.append(
                PathLimitViolation(
                    role,
                    text,
                    "directory_path_length" if directory else "path_length",
                    utf16_length(text),
                    maximum,
                )
            )
    return tuple(violations)


def _name_budget(parent: PurePath | str | None, *, minimal: str) -> int | None:
    """The UTF-16 units a name may use beside ``parent`` within ``WINDOWS_MAX_PATH``.

    ``None`` (no path budget) without a parent, or when not even ``minimal`` would fit: the
    folder is deeper than a program without long-path support can use at all.
    """

    if parent is None:
        return None
    folder = str(parent)
    separator = 0 if folder.endswith(("\\", "/")) else 1
    budget = WINDOWS_MAX_PATH - utf16_length(folder) - separator
    return budget if utf16_length(minimal) <= budget else None


def _fits(name: str, budget: int | None) -> bool:
    return name_within_limits(name) and (budget is None or utf16_length(name) <= budget)


def _longest_prefix(stem: str, accept: Callable[[str], bool]) -> str:
    """The longest prefix of ``stem`` (trailing spaces and dots removed) that ``accept`` takes."""

    low, high = 0, len(stem)
    best = ""
    # Every length is a candidate; the name only grows with its prefix, so a binary search over
    # the raw prefix length finds the longest one that fits, verified after trimming.
    while low <= high:
        middle = (low + high) // 2
        candidate = stem[:middle].rstrip(_TRAILING)
        if accept(candidate):
            best = candidate if len(candidate) > len(best) else best
            low = middle + 1
        else:
            high = middle - 1
    return best


__all__ = [
    "MAX_NAME_UTF8_BYTES",
    "MAX_NAME_UTF16_UNITS",
    "WINDOWS_MAX_DIRECTORY_PATH",
    "WINDOWS_MAX_PATH",
    "LimitKind",
    "PathLimitViolation",
    "bounded_marked_name",
    "bounded_operation_name",
    "bounded_plain_name",
    "legacy_operation_name",
    "name_within_limits",
    "operation_name_candidates",
    "path_limit_violations",
    "utf8_length",
    "utf16_length",
]
