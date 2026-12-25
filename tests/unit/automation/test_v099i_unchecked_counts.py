"""0.9.9: the checks of Artist names and Genres count the files that they said nothing about.

The desktop says "all is fine" only when these counts are zero. Synthetic files only."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from tests.unit.automation.test_v0746_artist_names import _library, write_mp3
from tests.unit.automation.test_v0836lm_multi_value_genre_repair import (  # noqa: F401
    _copy,
    library,
)

from beatneat.automation.artist_name_operations import invalidate_artist_name_model_cache
from beatneat.db.genre_repair_repository import genre_repair_writes_since


@pytest.fixture(autouse=True)
def _fresh() -> None:
    invalidate_artist_name_model_cache()


def _mark(service: Any, path: Path, **values: Any) -> None:
    names = ", ".join(f"{name} = :{name}" for name in values)
    with service.session_factory.begin() as session:
        changed = session.execute(
            text(f"UPDATE inventory_records SET {names} WHERE path = :path"),
            {**values, "path": str(path)},
        )
        assert changed.rowcount == 1


def test_the_artist_check_counts_unread_files_and_those_with_several_artists(
    tmp_path: Path,
) -> None:
    service, folder, _plex = _library(tmp_path)
    try:
        before = service.audit_artist_names(limit=500, refresh=True)["sources"]
        assert before["files_unread"] == before["files_with_several_artists"] == 0
        added = []
        for name in ("Broken", "Waiting", "Gone", "Several"):
            path = folder / "More" / f"{name}.mp3"
            write_mp3(
                path,
                title=name,
                artist="Ada; Bix" if name == "Several" else "Ada",
                album_artist="Ada; Bix" if name == "Several" else "Ada",
                album="More",
            )
            added.append(path)
        service.scan(roots=[folder])
        _mark(service, added[0], status="error")
        _mark(service, added[1], status="pending", artist=None, album_artist=None)
        _mark(service, added[2], status="unavailable")
        after = service.audit_artist_names(limit=500, refresh=True)["sources"]
        # Both could not be read. A file that is gone is no part of the library any more.
        assert after["files_unread"] == 2
        # One file, although both of its tags name two artists.
        assert after["files_with_several_artists"] == 1
        assert after["multi_valued_values_skipped"] == before["multi_valued_values_skipped"] + 2
        assert after["library_rows"] == before["library_rows"] + 1
    finally:
        service.close()


def test_the_genre_check_counts_what_it_did_not_look_at(library: Any) -> None:  # noqa: F811
    seeded, service = library
    first = service.plan_genre_repair()["stats"]
    assert first["examined"] >= 1
    assert first["files_unread"] == first["read_required"] == first["missing_left_out"] == 0
    assert first["not_reached"] == 0
    broken = _copy(service, seeded, "Broken", ["Rock"])
    old = _copy(service, seeded, "Old", ["Rock"])
    none = _copy(service, seeded, "None", [])
    _mark(service, broken, status="error")
    _mark(service, old, genres=None)
    service.update_settings({"genre_repair_scope": "junk_only"})
    stats = service.plan_genre_repair()["stats"]
    assert stats["examined"] == first["examined"] + 2
    assert (stats["files_unread"], stats["read_required"], stats["missing_left_out"]) == (1, 1, 1)
    # Only the named files are counted.
    named = service.plan_genre_repair(paths=[broken, none])["stats"]
    assert (named["examined"], named["files_unread"], named["read_required"]) == (1, 1, 0)


def test_the_genre_order_check_counts_what_it_did_not_look_at(library: Any) -> None:  # noqa: F811
    seeded, service = library
    service.update_settings({"genre_hierarchy": "prefer_specific"})
    odd = _copy(service, seeded, "Odd", ["Rock", "Folk Rock"], version=4)
    broken = _copy(service, seeded, "Broken", ["Rock"])
    _mark(service, broken, status="error")
    plan = service.plan_genre_repair(paths=[odd, broken], compare_hierarchy=True)
    assert plan["counts"]["files"] == 1
    assert (plan["stats"]["files_unread"], plan["stats"]["unwritable"]) == (1, 0)
    # A genre with a semicolon can't be written as one of several values.
    _mark(service, odd, genres='["Rock","Folk Rock","A;B"]')
    plan = service.plan_genre_repair(paths=[odd], compare_hierarchy=True)
    assert plan["counts"]["files"] == 0 and plan["stats"]["unwritable"] == 1


def test_the_journal_says_how_many_tracks_a_repair_wrote(library: Any) -> None:  # noqa: F811
    seeded, service = library
    for name in ("One", "Two"):
        _copy(service, seeded, name, ["Hard Rock/Rock Music"])
    began = datetime.now(UTC)

    def wrote(since: datetime) -> int:
        with service.session_factory() as session:
            return genre_repair_writes_since(session, since)

    assert wrote(began) == 0
    plan = service.plan_genre_repair()
    preview = service.preview_genre_repair(plan_id=plan["plan_id"])
    assert preview["confirmation_id"], preview
    result = service.execute_genre_repair(
        confirmation_id=preview["confirmation_id"], synchronize_plex=False
    )
    assert result["written"] >= 2 and wrote(began) == result["written"]
    assert wrote(datetime.now(UTC) + timedelta(seconds=1)) == 0
    # What was put back is not changed any more, as after a batch that failed.
    service.undo_genre_repair(result["batches"][0]["undo_operation_id"])
    assert wrote(began) == 0
