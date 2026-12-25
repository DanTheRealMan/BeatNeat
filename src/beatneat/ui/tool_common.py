"""What every tool adapter of the five-step page shares (0.8.37, part RD2).

The adapters of ``ui/tool_catalog.py`` (0.8.9-0.8.36) and the ones whose windows retired in 0.8.37
(``ui/tool_adapters_duplicates.py``, ``ui/plex_artists_tool.py``) read the automation service's
results with the same helpers: a mapping or a list of mappings out of a JSON-like value, a planned
value as one line, a preview's planned changes as the structured confirmation's rows, the files a
preview left out as problems, and counted nouns ("1 file", "3 files").
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import PureWindowsPath
from typing import Any, Final

from beatneat.application.activity_feed import short_folder
from beatneat.ui import review_messages as words
from beatneat.ui.write_confirmation import ChangeRow

MAX_FILES: Final = 256
# One audit page of the tools that page through their results (Load more reads the next).
AUDIT_PAGE: Final = 200


def mapping(value: object) -> Mapping[str, Any]:
    """``value`` when it is a mapping, else an empty one."""

    return value if isinstance(value, Mapping) else {}


def entries(value: object) -> list[Mapping[str, Any]]:
    """The mappings of a list (anything else: none)."""

    return (
        [entry for entry in value if isinstance(entry, Mapping)] if isinstance(value, list) else []
    )


def plural(count: int, noun: str, many: str | None = None) -> str:
    """'1 file', '1,024 files' (``many``: an irregular plural)."""

    return f"{count:,} {noun if count == 1 else (many or noun + 's')}"


def value_text(value: object) -> str | None:
    """A planned value as one line: lists joined with '; ', empty as None."""

    if value is None:
        return None
    if isinstance(value, list | tuple):
        parts = [
            " · ".join(str(part) for part in item) if isinstance(item, list | tuple) else str(item)
            for item in value
        ]
        text = "; ".join(part for part in parts if part)
        return text or None
    text = str(value)
    return text or None


def _path_field(*, keeps_paths: bool, moved: bool) -> str:
    if keeps_paths:
        return words.GENRE_SHORTENED()
    return words.FOLDER_ART_LOCATION() if moved else words.TOOL_ADAPTER_FILE_NAME()


def change_rows(
    files: Sequence[Mapping[str, Any]], *, label: Any = None, keeps_paths: bool = False
) -> tuple[ChangeRow, ...]:
    """Every planned change of a preview's files as the confirmation's rows, paths included.

    ``keeps_paths`` (a tool whose writes keep each file's path): a path that changes anyway was
    too long to keep and is renamed to fit (0.8.x, unreleased; ``over_long_paths``), so its row
    says "Renamed to fit".
    """

    rows: list[ChangeRow] = []
    for item in files:
        path = str(item.get("path") or "")
        track = PureWindowsPath(path).name or path
        for change in entries(item.get("changes")):
            field = str(change.get("label") or "") or (
                label(change.get("field")) if label else str(change.get("field") or "")
            )
            before = change.get("before", change.get("from"))
            after = change.get("after", change.get("to"))
            rows.append(
                ChangeRow(
                    track, field[:1].upper() + field[1:], value_text(before), value_text(after)
                )
            )
        target = str(item.get("target_path") or "")
        if target and target != path:
            moved = str(PureWindowsPath(target).parent) != str(PureWindowsPath(path).parent)
            rows.append(
                ChangeRow(
                    track,
                    _path_field(keeps_paths=keeps_paths, moved=moved),
                    short_folder(path) if moved else PureWindowsPath(path).name,
                    short_folder(target) if moved else PureWindowsPath(target).name,
                    f"{path} → {target}",
                    # Its field is translated, so it can't tell the summary what it is.
                    kind="names",
                )
            )
    return tuple(rows)


def refused_lines(refused: Sequence[Mapping[str, Any]]) -> tuple[str, ...]:
    """What a preview left out, one line per file (at most 20, then a count)."""

    lines = []
    for item in refused[:20]:
        name = PureWindowsPath(str(item.get("path") or item.get("identity_id") or "")).name
        message = str(item.get("message") or item.get("reason") or "refused")
        lines.append(f"{name or 'One file'} left out: {message}")
    if len(refused) > 20:
        lines.append(f"And {len(refused) - 20:,} more left out.")
    return tuple(lines)


# A finished write's status that needs no word in its Results line.
_DONE_STATUSES: Final = frozenset(
    {"", "ok", "completed", "complete", "verified", "written", "applied", "executed", "done"}
)


def status_note(value: object) -> str:
    """0.9.8: a write's status for its Results line, in words: nothing when it simply
    finished (it said "status ok"), else " · interrupted", " · partly done"..."""

    status = str(value or "").strip().casefold()
    if status in _DONE_STATUSES or status == "none":
        return ""
    return " · " + {"partial": "partly done"}.get(status, status.replace("_", " "))


def short_id(value: object) -> str:
    """The first 12 characters of an identifier (a confirmation, an operation)."""

    return str(value or "")[:12]


__all__ = [
    "AUDIT_PAGE",
    "MAX_FILES",
    "change_rows",
    "entries",
    "mapping",
    "plural",
    "refused_lines",
    "short_id",
    "status_note",
    "value_text",
]
