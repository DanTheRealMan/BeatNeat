"""A spreadsheet can refer only to exact inventory rows."""

from __future__ import annotations

import csv
from io import StringIO
from pathlib import Path

import pytest

from beatneat.application.library_export import LibraryExportService
from beatneat.application.tag_import import (
    TagImportColumns,
    TagImportEncoding,
    TagImportError,
    match_tag_import,
    read_tag_import_csv,
)
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRepository

_FIELDS = frozenset({"title", "artist", "lyrics"})


def _csv(*rows: tuple[str, ...], encoding: TagImportEncoding = "utf-8-sig") -> bytes:
    stream = StringIO(newline="")
    csv.writer(stream).writerows(rows)
    return stream.getvalue().encode(encoding)


def _inventory(tmp_path: Path, *paths: Path) -> tuple[SessionFactory, list[int]]:
    sessions = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with sessions.begin() as session:
        repository = InventoryRepository(session)
        ids = [
            repository.upsert_discovered_file(
                path=file, size_bytes=12, modified_time_ns=34, status="ok"
            ).id
            for file in paths
        ]
    return sessions, ids


@pytest.mark.parametrize("encoding", ["utf-8-sig", "utf-16", "cp1252"])
def test_explicit_encodings_and_quoted_multiline_cells(encoding: TagImportEncoding) -> None:
    data = _csv(
        ("Track", "Title", "Lyrics"),
        ("1", "L'\u00e9t\u00e9, \u00e0 Paris", "first line\r\nsecond line"),
        ("2", "Another", ""),
        encoding=encoding,
    )

    table = read_tag_import_csv(data, encoding=encoding)

    assert table.headers == ("Track", "Title", "Lyrics")
    assert [row.line for row in table.rows] == [2, 4]
    assert table.rows[0].cells == (
        "1",
        "L'\u00e9t\u00e9, \u00e0 Paris",
        "first line\r\nsecond line",
    )


@pytest.mark.parametrize(
    ("data", "encoding", "error"),
    [
        (b"id,title\n1,\xff", "utf-8-sig", "cannot be decoded"),
        (b"i\x00d\x00", "utf-16", "byte-order mark"),
        (b"\xff\xfei\x00", "cp1252", "byte-order mark"),
        (b"id,id\n1,2", "utf-8-sig", "unique"),
        (b"id,\n1,2", "utf-8-sig", "empty"),
        (b'id,title\n1,"missing quote', "utf-8-sig", "CSV formatting"),
        (b"id,title\n1,bad\x00text", "utf-8-sig", "null character"),
    ],
)
def test_malformed_input_is_refused(data: bytes, encoding: TagImportEncoding, error: str) -> None:
    with pytest.raises(TagImportError, match=error):
        read_tag_import_csv(data, encoding=encoding)


def test_size_and_row_bounds_are_refused_before_looking_up_any_track() -> None:
    with pytest.raises(TagImportError, match="too large"):
        read_tag_import_csv(b"x" * (4 * 1024 * 1024 + 1), encoding="utf-8-sig")
    with pytest.raises(TagImportError, match="more than 1 row"):
        read_tag_import_csv(b"id,title\n1,a\n2,b\n", encoding="utf-8-sig", max_rows=1)


def test_absolute_path_export_round_trips_and_relative_values_cannot_match(tmp_path: Path) -> None:
    path = tmp_path / "Music" / "Album" / "Song.mp3"
    sessions, ids = _inventory(tmp_path, path)
    with sessions.begin() as session:
        record = session.get(InventoryRecordModel, ids[0])
        assert record is not None
        record.title = "Example"
    target = tmp_path / "example.csv"
    LibraryExportService(sessions).export(
        target=target, export_format="csv", path_privacy="absolute"
    )
    exported = read_tag_import_csv(target.read_bytes(), encoding="utf-8-sig")
    columns = TagImportColumns("path", "path", {"title": "title"})
    exact = match_tag_import(sessions, exported, columns, allowed_fields=_FIELDS)
    assert [(row.inventory_id, row.path, row.values) for row in exact.matches] == [
        (ids[0], path, {"title": "Example"}),
    ]
    assert exact.refusals == ()

    table = read_tag_import_csv(
        _csv(
            ("path", "title"),
            (path.name, "Same filename"),
            (str(path.parent / ".." / path.parent.name / path.name), "Path alias"),
            (str(path.with_suffix(".flac")), "Different extension"),
            (str(path), "Exact"),
        ),
        encoding="utf-8-sig",
    )
    result = match_tag_import(sessions, table, columns, allowed_fields=_FIELDS)
    assert [(row.line, row.values) for row in result.matches] == [(5, {"title": "Exact"})]
    assert [row.line for row in result.refusals] == [2, 3, 4]


def test_id_matching_refuses_duplicates_invalid_ids_missing_rows_and_ragged_rows(
    tmp_path: Path,
) -> None:
    one = tmp_path / "One.mp3"
    two = tmp_path / "Two.mp3"
    three = tmp_path / "Three.mp3"
    sessions, ids = _inventory(tmp_path, one, two, three)
    table = read_tag_import_csv(
        _csv(
            ("Track", "Title", "Artist"),
            (str(ids[0]), "One", "Before"),
            (str(ids[1]), "Two", ""),
            (str(ids[0]), "A duplicate", "After"),
            ("1e0", "Not an ID", ""),
            ("9223372036854775808", "Out of range", ""),
            ("9999999", "Unknown", ""),
            (str(ids[2]), "Missing a column"),
            (str(ids[2]), "", ""),
        ),
        encoding="utf-8-sig",
    )

    result = match_tag_import(
        sessions,
        table,
        TagImportColumns("Track", "id", {"Title": "title", "Artist": "artist"}),
        allowed_fields=_FIELDS,
    )

    assert [(row.inventory_id, row.path, row.values) for row in result.matches] == [
        (ids[1], two, {"title": "Two"})
    ]
    assert [refusal.line for refusal in result.refusals] == [2, 4, 5, 6, 7, 8]
    assert result.unchanged_lines == (9,)


def test_invalid_column_mapping_is_refused(tmp_path: Path) -> None:
    sessions, _ = _inventory(tmp_path)
    table = read_tag_import_csv(b"id,A,B\n1,t,u", encoding="utf-8-sig")
    for columns in (
        TagImportColumns("missing", "id", {"A": "title"}),
        TagImportColumns("id", "id", {"missing": "title"}),
        TagImportColumns("id", "id", {"A": "title", "B": "title"}),
        TagImportColumns("id", "id", {"id": "title"}),
        TagImportColumns("id", "id", {"A": "duration_seconds"}),
        TagImportColumns("id", "id", {}),
    ):
        with pytest.raises(TagImportError, match=r"column|field"):
            match_tag_import(sessions, table, columns, allowed_fields=_FIELDS)


def test_only_the_explicit_clear_policy_emits_clear_requests(tmp_path: Path) -> None:
    path = tmp_path / "Song.mp3"
    sessions, ids = _inventory(tmp_path, path)
    table = read_tag_import_csv(_csv(("Track", "Title"), (str(ids[0]), "")), encoding="utf-8-sig")
    columns = TagImportColumns("Track", "id", {"Title": "title"})

    keep = match_tag_import(sessions, table, columns, allowed_fields=_FIELDS)
    clear = match_tag_import(sessions, table, columns, allowed_fields=_FIELDS, blank_cells="clear")

    assert keep.matches == ()
    assert keep.unchanged_lines == (2,)
    assert clear.matches[0].values == {"title": None}


def test_unavailable_and_hidden_inventory_rows_cannot_match(tmp_path: Path) -> None:
    unavailable = tmp_path / "Gone.mp3"
    hidden = tmp_path / ".Hidden.mp3"
    sessions, ids = _inventory(tmp_path, unavailable, hidden)
    with sessions.begin() as session:
        inventory = session.get(InventoryRecordModel, ids[0])
        assert inventory is not None
        inventory.status = "unavailable"
    table = read_tag_import_csv(
        _csv(("track", "title"), (str(ids[0]), "Gone"), (str(ids[1]), "Hidden")),
        encoding="utf-8-sig",
    )

    result = match_tag_import(
        sessions, table, TagImportColumns("track", "id", {"title": "title"}), allowed_fields=_FIELDS
    )

    assert result.matches == ()
    assert [refusal.line for refusal in result.refusals] == [2, 3]
