"""Read an explicitly encoded CSV and resolve its rows against the current Library."""

from __future__ import annotations

import csv
import re
from codecs import BOM_UTF8, BOM_UTF16_BE, BOM_UTF16_LE
from collections import Counter
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from io import StringIO
from pathlib import Path
from typing import Final, Literal

from sqlalchemy import select

from beatneat.db.engine import SessionFactory
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import InventoryRecordModel

TagImportEncoding = Literal["utf-8-sig", "cp1252", "utf-16"]
TagImportIdentity = Literal["path", "id"]
TagImportBlankCells = Literal["keep", "clear"]
# 0.8.58: what was wrong with a row (the import summary's problem), and what became of it.
TagImportProblem = Literal[
    "malformed_row",
    "invalid_value",
    "unmatched",
    "unavailable",
    "duplicate",
    "refused",
    "not_written",
]
TagImportOutcome = Literal["skipped", "refused"]
TAG_IMPORT_MAX_BYTES: Final = 4 * 1024 * 1024
_MAX_ROWS: Final = 256
_MAX_COLUMNS: Final = 256
_TRACK_ID: Final = re.compile(r"[1-9][0-9]{0,18}")
_MAX_TRACK_ID: Final = 2**63 - 1


class TagImportError(ValueError):
    """The spreadsheet or its column mapping cannot be used."""


@dataclass(frozen=True, slots=True)
class TagImportColumns:
    identity_column: str
    identity_kind: TagImportIdentity
    field_columns: Mapping[str, str]


@dataclass(frozen=True, slots=True)
class TagImportRow:
    line: int
    cells: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class TagImportRefusal:
    """A row left out: its line, the reason, the problem, the column it is about (``None``:
    the whole row) and whether the row was skipped (not a usable track row) or refused."""

    line: int
    reason: str
    problem: TagImportProblem = "unmatched"
    column: str | None = None
    outcome: TagImportOutcome = "skipped"


@dataclass(frozen=True, slots=True)
class TagImportTable:
    headers: tuple[str, ...]
    rows: tuple[TagImportRow, ...]
    refusals: tuple[TagImportRefusal, ...]


@dataclass(frozen=True, slots=True)
class TagImportMatch:
    line: int
    inventory_id: int
    path: Path
    values: dict[str, str | None]


@dataclass(frozen=True, slots=True)
class TagImportResult:
    matches: tuple[TagImportMatch, ...]
    refusals: tuple[TagImportRefusal, ...]
    unchanged_lines: tuple[int, ...]


def read_tag_import_file(path: Path) -> bytes:
    """Read a CSV selected on this computer, with the same cap as an inline upload."""
    if not path.is_file():
        raise TagImportError("The selected CSV file is unavailable.")
    try:
        with path.open("rb") as handle:
            data = handle.read(TAG_IMPORT_MAX_BYTES + 1)
    except OSError as exc:
        raise TagImportError("The selected CSV file could not be read.") from exc
    if len(data) > TAG_IMPORT_MAX_BYTES:
        raise TagImportError("This CSV is too large. Use a CSV no larger than 4 MiB.")
    return data


def read_tag_import_csv(
    data: bytes, *, encoding: TagImportEncoding, max_rows: int = _MAX_ROWS
) -> TagImportTable:
    """Read bounded CSV records and preserve the first physical line of each record."""
    if not 1 <= max_rows <= _MAX_ROWS:
        raise ValueError(f"Choose a row limit between 1 and {_MAX_ROWS}.")
    if len(data) > TAG_IMPORT_MAX_BYTES:
        raise TagImportError("This CSV is too large. Use a CSV no larger than 4 MiB.")
    text = _decode(data, encoding)
    reader = csv.reader(StringIO(text, newline=""), strict=True)
    rows: list[TagImportRow] = []
    refusals: list[TagImportRefusal] = []
    try:
        headers = tuple(next(reader, ()))
        if not headers or any(not header.strip() for header in headers):
            raise TagImportError("CSV column names cannot be empty.")
        if len(set(headers)) != len(headers):
            raise TagImportError("CSV column names must be unique.")
        if len(headers) > _MAX_COLUMNS:
            raise TagImportError(f"A CSV can have at most {_MAX_COLUMNS} columns.")
        while True:
            line = reader.line_num + 1
            cells = next(reader, None)
            if cells is None:
                break
            if len(rows) + len(refusals) >= max_rows:
                raise TagImportError(f"This CSV has more than {max_rows} rows.")
            if len(cells) != len(headers):
                refusals.append(
                    TagImportRefusal(
                        line,
                        "This row has a different number of cells than the header.",
                        problem="malformed_row",
                    )
                )
                continue
            rows.append(TagImportRow(line, tuple(cells)))
    except csv.Error as exc:
        raise TagImportError(f"Check the CSV formatting near line {reader.line_num}.") from exc
    return TagImportTable(headers, tuple(rows), tuple(refusals))


def _decode(data: bytes, encoding: TagImportEncoding) -> str:
    has_utf16_mark = data.startswith((BOM_UTF16_LE, BOM_UTF16_BE))
    if encoding not in {"utf-8-sig", "cp1252", "utf-16"}:
        raise TagImportError("Choose UTF-8, Windows-1252 or UTF-16 for this CSV.")
    if encoding == "utf-16" and not has_utf16_mark:
        raise TagImportError("A UTF-16 CSV needs a byte-order mark.")
    if (encoding != "utf-16" and has_utf16_mark) or (
        encoding == "cp1252" and data.startswith(BOM_UTF8)
    ):
        raise TagImportError("The CSV byte-order mark disagrees with the selected encoding.")
    try:
        text = data.decode(encoding, errors="strict")
    except UnicodeError as exc:
        raise TagImportError("This CSV cannot be decoded with the selected encoding.") from exc
    if "\x00" in text:
        raise TagImportError("The CSV contains a null character. Check its encoding.")
    return text


def match_tag_import(
    sessions: SessionFactory,
    table: TagImportTable,
    columns: TagImportColumns,
    *,
    allowed_fields: Collection[str],
    blank_cells: TagImportBlankCells = "keep",
) -> TagImportResult:
    """Resolve by indexed ID or exact absolute path without opening CSV-supplied paths."""
    identity_index, field_indexes = _column_indexes(table.headers, columns, allowed_fields)
    if blank_cells not in {"keep", "clear"}:
        raise TagImportError("Choose whether blank cells keep or clear the current value.")
    identities = [row.cells[identity_index] for row in table.rows]
    matching, unavailable = _inventory_matches(sessions, identities, columns.identity_kind)
    column = columns.identity_column
    # Count spreadsheet rows, including repeats of the same string.
    counts = Counter(matching[value][0] for value in identities if value in matching)
    matches: list[TagImportMatch] = []
    unchanged: list[int] = []
    refusals = list(table.refusals)
    for row, identity in zip(table.rows, identities, strict=True):
        record = matching.get(identity)
        if record is None:
            refusals.append(
                _unmatched(row.line, identity, column, columns.identity_kind, unavailable)
            )
            continue
        inventory_id, path = record
        if counts[inventory_id] > 1:
            refusals.append(
                TagImportRefusal(
                    row.line,
                    "More than one row names the same track.",
                    problem="duplicate",
                    column=column,
                )
            )
            continue
        values = {
            field: row.cells[index] or None
            for field, index in field_indexes
            if row.cells[index] or blank_cells == "clear"
        }
        if values:
            matches.append(TagImportMatch(row.line, inventory_id, path, values))
        else:
            unchanged.append(row.line)
    return TagImportResult(
        tuple(matches), tuple(sorted(refusals, key=lambda refusal: refusal.line)), tuple(unchanged)
    )


def _column_indexes(
    headers: tuple[str, ...], columns: TagImportColumns, allowed_fields: Collection[str]
) -> tuple[int, tuple[tuple[str, int], ...]]:
    fields = tuple(columns.field_columns.values())
    if columns.identity_kind not in {"path", "id"}:
        raise TagImportError("Match the chosen column by absolute path or track ID.")
    if columns.identity_column not in headers:
        raise TagImportError("The selected track identity column is missing from the CSV.")
    if not fields or any(field not in allowed_fields for field in fields):
        raise TagImportError("Map at least one CSV column to an editable tag field.")
    if len({field.casefold() for field in fields}) != len(fields):
        raise TagImportError("Map each tag field from only one CSV column.")
    if columns.identity_column in columns.field_columns or any(
        name not in headers for name in columns.field_columns
    ):
        raise TagImportError("Choose separate existing columns for track identity and tag values.")
    return headers.index(columns.identity_column), tuple(
        (field, headers.index(column)) for column, field in columns.field_columns.items()
    )


def _unmatched(
    line: int,
    identity: str,
    column: str,
    kind: TagImportIdentity,
    unavailable: Collection[str],
) -> TagImportRefusal:
    """Why a row's identity matched no available track (0.8.58: which problem it is)."""

    if kind == "id" and (_TRACK_ID.fullmatch(identity) is None or int(identity) > _MAX_TRACK_ID):
        return TagImportRefusal(
            line, "This is not a track ID.", problem="invalid_value", column=column
        )
    if kind == "path" and not Path(identity).is_absolute():
        return TagImportRefusal(
            line, "This is not an absolute path.", problem="invalid_value", column=column
        )
    if identity in unavailable:
        return TagImportRefusal(
            line,
            "This track is in the Library but is unavailable or hidden.",
            problem="unavailable",
            column=column,
        )
    return TagImportRefusal(
        line,
        "No available track matches this exact "
        + ("absolute path." if kind == "path" else "track ID."),
        problem="unmatched",
        column=column,
    )


def _inventory_matches(
    sessions: SessionFactory, identities: Collection[str], kind: TagImportIdentity
) -> tuple[dict[str, tuple[int, Path]], frozenset[str]]:
    """The available tracks the identities name exactly, and the identities that name an
    unavailable or hidden track (never matched)."""

    inventory = InventoryRecordModel
    if kind == "id":
        ids = {
            number
            for value in identities
            if _TRACK_ID.fullmatch(value) is not None and (number := int(value)) <= _MAX_TRACK_ID
        }
        query = inventory.id.in_(ids)
    else:
        keys = {normalize_path(path) for value in identities if (path := Path(value)).is_absolute()}
        query = inventory.normalized_path.in_(keys)
    with sessions() as session:
        records = session.execute(
            select(inventory.id, inventory.path, inventory.status, inventory.filename).where(query)
        ).all()
    # The normalized key uses the platform's path lookup conventions. A spreadsheet row
    # still has to name the exact recorded path, so path aliases never gain a match here.
    available: dict[str, tuple[int, Path]] = {}
    unavailable: set[str] = set()
    for inventory_id, raw_path, status, filename in records:
        key = str(inventory_id) if kind == "id" else raw_path
        if status == "unavailable" or str(filename).startswith("."):
            unavailable.add(key)
        else:
            available[key] = (inventory_id, Path(raw_path))
    return available, frozenset(unavailable)
