"""Every table, setting and saved row that can hold a path says what a moved folder does to it."""

from __future__ import annotations

import re
import typing
from collections.abc import Iterator
from pathlib import Path

import pytest
from pydantic import BaseModel
from sqlalchemy import text

import beatneat
from beatneat.config import UserSettings
from beatneat.db.engine import create_database
from beatneat.db.path_decisions import (
    SAVED_ROW_MODULES,
    SETTING_PATHS,
    SETTINGS_WITHOUT_PATHS,
    TABLE_PATHS,
    saved_row_decision,
)

# A number, a truth value or a date is no path.
_NO_TEXT = ("INT", "FLOAT", "REAL", "BOOL", "DATETIME")


# The takeover itself carries these decisions out.
_TAKEOVER = ("db/moved_folder_rows.py", "application/moved_folder_values.py")


def test_every_text_column_has_a_decision(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "library.sqlite")
    try:
        with engine.connect() as connection:
            tables = connection.scalars(
                text(
                    "SELECT name FROM sqlite_schema WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                )
            ).all()
            found = {
                table: {
                    row.name
                    for row in connection.execute(text(f"PRAGMA table_info({table})"))
                    if not any(kind in row.type.upper() for kind in _NO_TEXT)
                }
                for table in tables
            }
    finally:
        engine.dispose()
    decided = {table: set(columns) for table, columns in TABLE_PATHS.items()}
    assert found == decided, "db/path_decisions.py: decide what a moved music folder does here"


def test_every_column_that_moves_is_carried_out() -> None:
    source = Path(beatneat.__file__).parent
    said = "".join((source / name).read_text("utf-8") for name in _TAKEOVER)
    forgotten = [
        f"{table}.{column}"
        for table, columns in TABLE_PATHS.items()
        for column, decision in columns.items()
        if decision == "moves" and not (_word(table, said) and _word(column, said))
    ]
    assert not forgotten, "The takeover never writes these"


def _word(name: str, said: str) -> bool:
    return re.search(rf"\b{name}\b", said) is not None


def _texts(model: type[BaseModel], before: str = "") -> Iterator[str]:
    """Each setting that can hold free text, also inside lists and other models."""

    for name, field in model.model_fields.items():
        pending: list[typing.Any] = [field.annotation]
        while pending:
            kind = pending.pop()
            if isinstance(kind, type) and issubclass(kind, BaseModel):
                yield from _texts(kind, f"{before}{name}.")
            elif hasattr(kind, "__value__"):
                pending.append(kind.__value__)
            elif typing.get_origin(kind) is not typing.Literal and typing.get_args(kind):
                pending.extend(typing.get_args(kind))
            elif kind in (str, Path, typing.Any):
                yield before + name


def test_every_setting_that_holds_text_has_a_decision() -> None:
    decided = {*SETTING_PATHS, *SETTINGS_WITHOUT_PATHS}
    assert set(_texts(UserSettings)) == decided, "db/path_decisions.py: decide this setting"
    assert not SETTINGS_WITHOUT_PATHS.intersection(SETTING_PATHS)


def test_every_module_that_keeps_a_saved_row_was_looked_at() -> None:
    source = Path(beatneat.__file__).parent
    found = {
        path.relative_to(source).as_posix()
        for path in source.rglob("*.py")
        if "migrations" not in path.parts and "AppSettingModel" in path.read_text("utf-8")
    } - {"db/models.py", "db/inventory_scope.py", *_TAKEOVER}
    assert found == SAVED_ROW_MODULES, "db/path_decisions.py: decide this row of app_settings"


@pytest.mark.parametrize(
    ("key", "decision"),
    [
        ("user-settings-v1", "moves"),
        ("saved-view-v1:library:1", "moves"),
        ("review.run.1", "history"),
        ("playlist-copies", "history"),
        ("startup-screen-sequence-v1", "none"),
    ],
)
def test_a_saved_row_is_known_by_its_key(key: str, decision: str) -> None:
    assert saved_row_decision(key) == decision
