"""A junk genre written in brackets, such as "<Unknown>", is the same junk genre."""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.application.genre_history_support import Track, build_library

from beatneat.domain.genre_policy import (
    DEFAULT_JUNK_GENRES,
    is_junk_genre,
    junk_keys,
    placeholder_genre,
    without_junk,
)

BRACKETED = ("<Unknown>", "(unknown)", "[ Unknown ]", "{NONE}", "<Other>")


@pytest.mark.parametrize("value", BRACKETED)
def test_a_bracketed_junk_genre_is_junk(value: str) -> None:
    junk = junk_keys(DEFAULT_JUNK_GENRES)
    assert is_junk_genre(value, junk)
    assert without_junk(f"Rock/{value}", junk) == "Rock"
    assert placeholder_genre(value) == ("other" if "Other" in value else "none")


@pytest.mark.parametrize("value", ["<Rock>", "Rock (Unknown artist)", "<Unknown", "(17)", "<>"])
def test_other_brackets_stay_as_they_are(value: str) -> None:
    assert not is_junk_genre(value, junk_keys(DEFAULT_JUNK_GENRES))


def test_a_junk_list_without_the_name_leaves_its_brackets_alone() -> None:
    assert not is_junk_genre("<Unknown>", junk_keys(["BadMusic"]))
    assert not is_junk_genre("<Unknown>", junk_keys([]))


def test_the_library_and_analytics_count_it_as_no_genre(tmp_path: Path) -> None:
    from sqlalchemy import func, select

    from beatneat.application.genre_history import reads
    from beatneat.db.analytics_expressions import genre_of, has_genre, lacks_genre
    from beatneat.db.models import InventoryRecordModel as Row

    factory, ids = build_library(
        tmp_path,
        [
            Track("A", None, "One", "First", 1990, ("<Unknown>",)),
            Track("A", None, "One", "Second", 1990, ("[unknown]", "Rock")),
            Track("A", None, "One", "Third", 1990, ("Rock",)),
            Track("A", None, "One", "Fourth", 1990, ("[ Unknown ]",)),
            Track("A", None, "One", "Fifth", 1990, ("< Other >",)),
            Track("A", None, "One", "Sixth", 1990, ("( Live )",)),
        ],
    )
    with factory() as session:
        assert session.scalars(select(Row.id).where(lacks_genre(Row))).all() == [
            ids[0],
            ids[3],
            ids[4],
        ]
        assert session.scalars(select(Row.id).where(has_genre(Row, ("<Unknown>",)))).all() == []
        assert session.scalars(select(Row.id).where(has_genre(Row, ("[ Unknown ]",)))).all() == []
        assert session.scalars(select(Row.id).where(has_genre(Row, ("( Live )",)))).all() == [
            ids[5]
        ]
        assert session.scalar(select(func.count(genre_of(Row)))) == 2
    families = {row.family: row.tracks for row in reads.read_overview(factory).families}
    assert families["none"] == 3 and families["rock"] == 2
