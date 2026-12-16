"""Read tag values from declarative patterns and bounded relative paths."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal, cast

from beatneat.domain.tag_editor import (
    TAG_FIELDS,
    SetTag,
    TagField,
    TagValue,
    validate_typed_tag_value,
)

MAX_NAME_PATTERN: Final = 512
DEFAULT_FILE_PATTERN: Final = "{artist} - {title}"
NAME_PATTERN_PRESETS: Final = (
    ("Artist - Title", DEFAULT_FILE_PATTERN, None),
    ("Track number. Title", "{tracknumber}. {title}", None),
    (
        "Album artist / Album / Track number. Title",
        "{tracknumber}. {title}",
        "{albumartist}/{album}",
    ),
    ("Title", "{title}", None),
)
_FIELD_TOKEN = re.compile(r"\{([a-z_]+)\}")
_ALIASES: Final[Mapping[str, TagField]] = {
    "albumartist": "album_artist",
    "tracknumber": "track_number",
    "tracktotal": "track_total",
    "discnumber": "disc_number",
    "disctotal": "disc_total",
}
_PREFERRED_FIELD_NAMES: Final[dict[str, str]] = {field: alias for alias, field in _ALIASES.items()}
_POSITION_FIELDS = frozenset({"track_number", "track_total", "disc_number", "disc_total"})


def name_pattern_field(field: str) -> str:
    return _PREFERRED_FIELD_NAMES.get(field, field)


class TagNameNoMatch(ValueError):
    """A name pattern has no unique match for a selected track."""


@dataclass(frozen=True, slots=True)
class NameSource:
    kind: Literal["file", "folder"]
    name: str
    levels_up: int

    def document(self) -> dict[str, str | int]:
        return {"kind": self.kind, "name": self.name, "levels_up": self.levels_up}


@dataclass(frozen=True, slots=True)
class NameMatch:
    values: dict[TagField, str]
    sources: dict[TagField, NameSource]
    root: Path

    def actions(self, current: Mapping[str, TagValue], *, overwrite: bool) -> tuple[SetTag, ...]:
        return tuple(
            SetTag(field=field, value=value)
            for field, value in self.values.items()
            if overwrite or not any(entry.strip() for entry in current.get(field, ()))
        )

    def document(self) -> dict[str, object]:
        return {
            "values": self.values,
            "sources": {field: source.document() for field, source in self.sources.items()},
        }


@dataclass(frozen=True, slots=True)
class _Component:
    fields: tuple[TagField, ...]
    literals: tuple[str, ...]

    def match(self, text: str, context: str) -> dict[TagField, str]:
        if len(text) > MAX_NAME_PATTERN or not text.startswith(self.literals[0]):
            raise TagNameNoMatch(f"The {context} does not match the pattern.")

        values = self._captures(text, 0, len(self.literals[0]), {})
        if len(values) > 1:
            raise TagNameNoMatch(f"The {context} matches the pattern in more than one way.")
        if not values:
            raise TagNameNoMatch(f"The {context} does not match the pattern.")
        matched = dict(zip(self.fields, values[0], strict=True))
        for field, value in matched.items():
            try:
                validate_typed_tag_value(field, value)
            except ValueError as exc:
                raise TagNameNoMatch(f"The {context} has an invalid value. {exc}") from exc
        return matched

    def _captures(
        self,
        text: str,
        field: int,
        start: int,
        memo: dict[tuple[int, int], tuple[tuple[str, ...], ...]],
    ) -> tuple[tuple[str, ...], ...]:
        if field == len(self.fields):
            return ((),) if start == len(text) else ()
        key = (field, start)
        if key in memo:
            return memo[key]
        literal = self.literals[field + 1]
        ends: tuple[int, ...]
        if field + 1 == len(self.fields):
            ends = (len(text) - len(literal),) if text.endswith(literal) else ()
        else:
            ends = _literal_positions(text, literal, start + 1)
        matches: list[tuple[str, ...]] = []
        for end in ends:
            if end <= start:
                continue
            value = _capture_value(self.fields[field], text[start:end])
            if value is None:
                continue
            tails = self._captures(text, field + 1, end + len(literal), memo)
            matches.extend((value, *tail) for tail in tails)
            if len(matches) > 1:
                break
        result = tuple(matches[:2])
        memo[key] = result
        return result


def _literal_positions(text: str, literal: str, start: int) -> tuple[int, ...]:
    positions = []
    while (found := text.find(literal, start)) >= 0:
        positions.append(found)
        start = found + 1
    return tuple(positions)


def _capture_value(field: TagField, raw: str) -> str | None:
    value = raw.strip()
    if not value or "\x00" in value or any("\ud800" <= char <= "\udfff" for char in value):
        return None
    if field in _POSITION_FIELDS:
        if not value.isascii() or not value.isdecimal():
            return None
        return value.lstrip("0") or None
    return value


def _parse_component(pattern: str) -> _Component:
    literals: list[str] = []
    fields: list[TagField] = []
    start = 0
    for token in _FIELD_TOKEN.finditer(pattern):
        literals.append(pattern[start : token.start()])
        name = token[1]
        field = _ALIASES.get(name, cast(TagField, name))
        if field not in TAG_FIELDS:
            raise ValueError("Use a field from the list, such as {artist}.")
        fields.append(field)
        start = token.end()
    literals.append(pattern[start:])
    if any("{" in literal or "}" in literal for literal in literals):
        raise ValueError("Use a field from the list inside braces, such as {artist}.")
    if not fields and (not pattern or pattern in {".", ".."}):
        raise ValueError("Each name pattern component needs a name or a replacement field.")
    if any(not literal for literal in literals[1:-1]):
        raise ValueError("Put text such as ' - ' between two fields.")
    return _Component(tuple(fields), tuple(literals))


@dataclass(frozen=True, slots=True)
class TagNamePattern:
    file: _Component
    folders: tuple[_Component, ...]

    @classmethod
    def compile(cls, file_pattern: str, folder_pattern: str | None = None) -> TagNamePattern:
        if (
            not file_pattern
            or len(file_pattern) > MAX_NAME_PATTERN
            or any(char in file_pattern for char in "/\\\x00")
        ):
            raise ValueError("Enter a file name pattern without folder separators.")
        if folder_pattern is not None and (
            not folder_pattern
            or len(folder_pattern) > MAX_NAME_PATTERN
            or any(char in folder_pattern for char in "\\\x00")
        ):
            raise ValueError("Use / between folders in the folder name pattern.")
        file = _parse_component(file_pattern)
        folders = (
            tuple(_parse_component(part) for part in (folder_pattern or "").split("/"))
            if (folder_pattern is not None)
            else ()
        )
        fields = [*file.fields, *(field for folder in folders for field in folder.fields)]
        if not fields or len(fields) != len(set(fields)):
            raise ValueError("Use at least one replacement field and use each field only once.")
        return cls(file, folders)

    def match(self, path: Path, root: Path) -> NameMatch:
        """Match only the immediate folders below the selected track's Library root."""
        if path.name.startswith(".") and not path.suffix:
            raise TagNameNoMatch("The file has only an extension and no name to match.")
        parents = path.relative_to(root).parts[:-1]
        depth = len(self.folders)
        if depth > len(parents):
            raise TagNameNoMatch(
                "There are too few folders below the Library root for this pattern."
            )
        values = self.file.match(path.stem, "file name")
        sources = {field: NameSource("file", path.name, 0) for field in values}
        for index, (pattern, folder) in enumerate(
            zip(self.folders, parents[len(parents) - depth :], strict=True)
        ):
            matched = pattern.match(folder, f'folder "{folder}"')
            values.update(matched)
            sources.update(
                (field, NameSource("folder", folder, depth - index)) for field in matched
            )
        return NameMatch(values, sources, root)
