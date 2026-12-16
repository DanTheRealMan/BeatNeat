"""Desktop list layouts use independent, schema-checked app settings rows."""

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import AppSettingModel
from beatneat.db.ui_state_repository import ListLayoutRepository, ListLayoutState


def test_list_layouts_round_trip_and_reset_changed_columns(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "inventory.sqlite3")
    factory = create_session_factory(engine)
    state = ListLayoutState(("album", "track"), {"track": 210}, "album", True, 25)
    other = ListLayoutState(("source",), {}, None, False, 250)
    with factory.begin() as session:
        layouts = ListLayoutRepository(session)
        layouts.save("library-tracks", state)
        layouts.save("intake-inbox", other)
    engine.dispose()

    restarted = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with restarted() as session:
        layouts = ListLayoutRepository(session)
        assert layouts.load("library-tracks", ("track", "album")) == state
        assert layouts.load("intake-inbox", ("source",)) == other
        assert layouts.load("library-tracks", ("track", "artist")) == ListLayoutState(
            ("track", "artist"), {}, None, False, 25
        )
        rows = [
            session.get(AppSettingModel, "ui-list:library-tracks"),
            session.get(AppSettingModel, "ui-list:intake-inbox"),
        ]
        assert all(row is not None and json.loads(row.value)["schema"] == 1 for row in rows)


@pytest.mark.parametrize(
    "changes",
    [
        {"schema": True},
        {"schema": 2},
        {"columns": ["track", "track"]},
        {"columns": None},
        {"widths": {"album": 200}},
        {"widths": {"track": 2001}},
        {"sort": {"column": "album", "descending": True}},
        {"sort": {"column": "track", "descending": 1}},
    ],
)
def test_malformed_layout_falls_back_without_losing_valid_page_size(
    tmp_path: Path, changes: dict[str, object]
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    document = {
        "schema": 1,
        "columns": ["track"],
        "widths": {"track": 100},
        "sort": {"column": "track", "descending": True},
        "page_size": 50,
        **changes,
    }
    with factory.begin() as session:
        session.add(
            AppSettingModel(
                key="ui-list:library-tracks",
                value=json.dumps(document),
                updated_at=datetime.now(UTC),
            )
        )
    with factory() as session:
        assert ListLayoutRepository(session).load("library-tracks", ("track",)) == ListLayoutState(
            ("track",), {}, None, False, 50
        )


def test_invalid_page_size_keeps_the_valid_column_layout(tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with factory.begin() as session:
        session.add(
            AppSettingModel(
                key="ui-list:library-tracks",
                value=json.dumps(
                    {
                        "schema": 1,
                        "columns": ["track"],
                        "widths": {"track": 125},
                        "sort": {"column": "track", "descending": True},
                        "page_size": 999,
                    }
                ),
                updated_at=datetime.now(UTC),
            )
        )
    with factory() as session:
        assert ListLayoutRepository(session).load("library-tracks", ("track",)) == ListLayoutState(
            ("track",), {"track": 125}, "track", True, None
        )
