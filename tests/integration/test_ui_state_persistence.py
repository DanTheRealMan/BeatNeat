"""Validated persistence for table presentation preferences."""

from datetime import UTC, datetime
from pathlib import Path

import pytest

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import AppSettingModel
from beatneat.db.ui_state_repository import (
    REVIEW_WHY_KEY,
    ReviewWhyState,
    ReviewWhyStateRepository,
    TableLayoutRepository,
    TableLayoutState,
    TourProgressRepository,
    TourProgressState,
)


@pytest.mark.parametrize("prior", ["invalid JSON", "[]", '{"sections":{"rules":true},"share":0.7}'])
def test_remembering_the_why_fold_preserves_existing_layout(tmp_path: Path, prior: str) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with factory.begin() as session:
        session.add(AppSettingModel(key=REVIEW_WHY_KEY, value=prior, updated_at=datetime.now(UTC)))
    with factory.begin() as session:
        repository = ReviewWhyStateRepository(session)
        repository.save_expanded(True)
        older_layout = prior.startswith("{")
        assert repository.load() == ReviewWhyState(
            rules_open=older_layout, share=0.7 if older_layout else None, expanded=True
        )
        repository.save_expanded(False)
        assert not repository.load().expanded


def test_table_layouts_round_trip_independently(tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    library = TableLayoutState(widths=(180, 220, 90), sort_column=1, descending=True)
    history = TableLayoutState(widths=(120, 160), sort_column=0, descending=False)

    with session_factory() as session:
        repository = TableLayoutRepository(session)
        repository.save("library-inventory", library)
        repository.save("review-history", history)
        session.commit()

    with session_factory() as session:
        repository = TableLayoutRepository(session)
        assert repository.load("library-inventory", column_count=3) == library
        assert repository.load("review-history", column_count=2) == history
        assert repository.load("library-inventory", column_count=2) is None


def test_table_layouts_ignore_malformed_documents(tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        session.add(
            AppSettingModel(
                key="ui-table-layouts-v1",
                value='{"library-inventory":{"widths":[12],"sort_column":0}}',
                updated_at=datetime.now(UTC),
            )
        )
        session.commit()

    with session_factory() as session:
        assert TableLayoutRepository(session).load("library-inventory", column_count=1) is None


@pytest.mark.parametrize(
    "state",
    (
        TableLayoutState(widths=(56,), sort_column=0, descending=False),
        TableLayoutState(widths=(2000,), sort_column=0, descending=True),
    ),
)
def test_table_layout_accepts_documented_width_boundaries(state: TableLayoutState) -> None:
    assert state.widths[0] in {56, 2000}


def test_table_layout_rejects_unsafe_shape() -> None:
    with pytest.raises(ValueError, match="between 56 and 2000"):
        TableLayoutState(widths=(55,), sort_column=0, descending=False)
    with pytest.raises(ValueError, match="sort column"):
        TableLayoutState(widths=(100,), sort_column=1, descending=False)


def test_tour_progress_round_trips_and_defaults_to_never_started(tmp_path: Path) -> None:
    """0.8.4 (part D): the guided tour's progress is per-user interface state."""

    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        assert TourProgressRepository(session).load() == TourProgressState()

    stopped = TourProgressState(status="stopped", step="review-decide", dont_show_again=True)
    with session_factory() as session:
        TourProgressRepository(session).save(stopped)
        session.commit()
    with session_factory() as session:
        assert TourProgressRepository(session).load() == stopped
        # The table layouts' document is left alone.
        assert TableLayoutRepository(session).load("library-inventory", column_count=1) is None
        model = session.get(AppSettingModel, "ui-guided-tour-v1")
        assert model is not None
        assert model.value == '{"dont_show_again":true,"status":"stopped","step":"review-decide"}'


@pytest.mark.parametrize(
    "value",
    (
        "not json",
        '{"status":"paused","step":"navigation","dont_show_again":false}',
        '{"status":"stopped","step":"../../x","dont_show_again":false}',
        '{"status":"stopped","step":"navigation","dont_show_again":"yes"}',
        '{"status":"stopped"}',
    ),
)
def test_tour_progress_ignores_malformed_documents(tmp_path: Path, value: str) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        session.add(
            AppSettingModel(key="ui-guided-tour-v1", value=value, updated_at=datetime.now(UTC))
        )
        session.commit()

    with session_factory() as session:
        assert TourProgressRepository(session).load() == TourProgressState()


def test_tour_progress_rejects_unsafe_values() -> None:
    with pytest.raises(ValueError, match="Tour status"):
        TourProgressState(status="paused")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="short alphanumeric"):
        TourProgressState(status="stopped", step="a b")
