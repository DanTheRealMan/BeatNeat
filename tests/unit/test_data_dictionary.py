"""The data dictionary stays whole and current (0.8.61, the data model documentation).

``scripts/data_dictionary.py`` reads the schema of a database at the migration head and merges
the hand-written descriptions of ``docs/data-model/descriptions/`` into the pages under
``docs/data-model/``. These tests read the session's current-schema template (the same empty
database at the head every other test clones), so they build no database of their own:

* every table and every column has a description, and no description names a table, a column
  or a feature that does not exist;
* the generated pages and the index block are what the generator writes today.

A failure names what to describe or says to run ``uv run python scripts/data_dictionary.py
--write``.
"""

from __future__ import annotations

from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest
from scripts.data_dictionary import (
    BEGIN_MARKER,
    END_MARKER,
    INDEX_DOC,
    PAGE_MARKER,
    Area,
    Column,
    Descriptions,
    Index,
    Schema,
    Table,
    TableText,
    _allowed_values,
    _index_parts,
    coverage,
    load_descriptions,
    outputs,
    page_order,
    problems,
    read_schema,
    stale,
)


@pytest.fixture(scope="module")
def schema(current_schema_template: Path) -> Schema:
    return read_schema(current_schema_template)


def test_every_table_and_column_has_a_description(schema: Schema) -> None:
    found = problems(schema, load_descriptions())

    assert found == [], (
        "describe these in docs/data-model/descriptions/ (see docs/data-model.md, Keeping the "
        "dictionary current):\n  " + "\n  ".join(found)
    )
    counts = coverage(schema, load_descriptions())
    assert counts.tables_described == counts.tables > 100
    assert counts.columns_described == counts.columns


def test_the_data_dictionary_pages_are_current(schema: Schema) -> None:
    files = outputs(schema, load_descriptions())
    out_of_date = stale(files)

    assert out_of_date == [], (
        "the data dictionary is stale: run `uv run python scripts/data_dictionary.py --write`:\n  "
        + "\n  ".join(out_of_date)
    )
    index = files[INDEX_DOC]
    assert BEGIN_MARKER in index and END_MARKER in index
    for path, content in files.items():
        if path != INDEX_DOC:
            assert content.startswith(PAGE_MARKER + "\n"), path


def test_every_page_of_the_section_exists_and_is_linked_from_the_index(schema: Schema) -> None:
    descriptions = load_descriptions()
    index = INDEX_DOC.read_text(encoding="utf-8")

    for name, _title in page_order(descriptions):
        assert (INDEX_DOC.parent / "data-model" / name).is_file(), name
        assert f"data-model/{name}" in index, name


def test_a_missing_or_stale_description_is_named(schema: Schema) -> None:
    descriptions = load_descriptions()
    area = descriptions.areas[0]
    name, text = next(iter(area.tables.items()))
    column = schema.tables[name].columns[0].name
    columns = {key: value for key, value in text.columns.items() if key != column}
    columns["no_such_column"] = "A column the table does not have."
    broken = replace(
        descriptions,
        areas=(
            replace(
                area,
                tables={
                    **area.tables,
                    name: replace(text, columns=columns, written_by=("no-such-feature",)),
                    "no_such_table": TableText("no_such_table", "x", (), (), (), "x", {}, {}, {}),
                },
            ),
            *descriptions.areas[1:],
        ),
    )

    found = problems(schema, broken)

    assert f"{name}.{column}: the column has no description" in found
    assert f"{name}.no_such_column: described, but the table has no such column" in found
    assert f"{name}: unknown feature 'no-such-feature' (features.toml)" in found
    assert any(line.startswith("no_such_table: described in") for line in found)
    assert coverage(schema, broken).columns_described == coverage(schema, descriptions).columns - 1


def test_allowed_values_come_from_the_check_constraints() -> None:
    table = Table(
        name="example",
        sql=(
            "CREATE TABLE example (status VARCHAR(16) NOT NULL, kind TEXT, other_status TEXT, "
            "CHECK (status IN ('queued','running') AND (kind IS NULL OR kind = 'a' "
            "OR kind = 'b''c') AND other_status NOT IN ('x') AND status != 'gone' "
            "AND json_extract(kind, '$.status') = 'z'))"
        ),
        columns=(
            Column("status", "VARCHAR(16)", True, None, 0),
            Column("kind", "TEXT", False, None, 0),
            Column("other_status", "TEXT", False, None, 0),
        ),
        foreign_keys=(),
        indexes=(),
        triggers=(),
    )

    assert _allowed_values(table, "status") == ["queued", "running"]
    assert _allowed_values(table, "kind") == ["a", "b'c"]
    assert _allowed_values(table, "other_status") == []


def test_waiting_marks_document_both_phases(schema: Schema) -> None:
    table = schema.tables["waiting_change_marks"]
    assert _allowed_values(table, "phase") == ["MARKED", "REOPENED"]


def test_an_index_shows_its_columns_and_its_condition() -> None:
    assert _index_parts(
        "CREATE INDEX ix_a ON events (json_extract(payload, '$.a'), sequence) WHERE kind = 'apply'"
    ) == ("json_extract(payload, '$.a'), sequence", "kind = 'apply'")
    assert _index_parts('CREATE UNIQUE INDEX "ix_b" ON "events" (a, b)') == ("a, b", None)
    assert Index("ix_b", True, "c", "a, b", None).unique


def _synthetic_database(path: Path) -> Path:
    """A small database at a synthetic head: an ordinary, a stored generated and a virtual
    generated column."""

    from beatneat.db import sqlite_library

    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite_library.connect(str(path))) as connection:
        connection.executescript(
            "CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL PRIMARY KEY);"
            "INSERT INTO alembic_version VALUES ('0001_synthetic');"
            "CREATE TABLE example (id INTEGER PRIMARY KEY, original TEXT NOT NULL, "
            "derived TEXT GENERATED ALWAYS AS (lower(original)) STORED, "
            "shown TEXT GENERATED ALWAYS AS (upper(original)) VIRTUAL);"
        )
        connection.commit()
    return path


def _described(columns: dict[str, str]) -> Descriptions:
    text = TableText("example", "An example.", (), (), (), "Kept.", columns, {}, {})
    area = Area("example", "Example", 1, "An example.", "An example.", (), {"example": text})
    return Descriptions(groups=(), features={}, areas=(area,))


def test_a_generated_column_needs_a_description(tmp_path: Path) -> None:
    """T0971: ``table_xinfo`` reports a generated column hidden 2 (virtual) or 3 (stored); only a
    virtual table's hidden columns (1) are left out."""

    schema = read_schema(_synthetic_database(tmp_path / "inventory.sqlite3"))

    # Until T0971 only id and original were read.
    assert [column.name for column in schema.tables["example"].columns] == [
        "id",
        "original",
        "derived",
        "shown",
    ]
    found = problems(schema, _described({"id": "The row.", "original": "The text."}))
    assert "example.derived: the column has no description" in found
    assert "example.shown: the column has no description" in found
    counts = coverage(schema, _described({"id": "The row.", "original": "The text."}))
    assert counts.columns_described == counts.columns - 3  # derived, shown, alembic's column
    whole = _described(
        {"id": "The row.", "original": "The text.", "derived": "Lower.", "shown": "Upper."}
    )
    assert not [line for line in problems(schema, whole) if line.startswith("example.")]


@pytest.mark.parametrize("folder", ["Mixes #1", "Side %41", "50%2F50 #a%"])
def test_a_database_path_with_a_hash_or_a_percent_sign_is_read(tmp_path: Path, folder: str) -> None:
    """T0971: the path is an escaped file URI; until then "#" ended the path ("no such table:
    alembic_version") and "%" decoded into another name."""

    schema = read_schema(_synthetic_database(tmp_path / folder / "inventory.sqlite3"))

    assert schema.revision == "0001_synthetic"
    assert set(schema.tables) == {"alembic_version", "example"}
