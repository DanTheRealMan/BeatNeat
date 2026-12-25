"""0.9.9: what several changes gave is taken back in the reverse order they were made.

The clock of Windows moves in steps of about 16 ms, so two changes can begin at the same time, and a
corrected clock can even give the later one an earlier time. The place in the journal decides.
Synthetic data and in-process fakes only.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta, tzinfo
from itertools import count
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from tests.fake_mcws import FakeMCWS
from tests.unit.application.test_jriver_removed_copies import World, _world
from tests.unit.automation import (
    test_v0789_playlist_repair,
    test_v0798a_duplicate_user_data,
    test_v08xrc_rename_user_data,
)

from beatneat.application.jriver_follow_up import PLAYLIST_REPAIR_KIND
from beatneat.automation import jriver_playlist_operations, playlist_repair_operations
from beatneat.automation.jriver_playlist_operations import KIND, JRiverPlaylistRepair
from beatneat.automation.playlist_repair_operations import DuplicatePlaylistRepair
from beatneat.db import media_server_follow_up, plex_repair_journal
from beatneat.db.plex_repair_journal import (
    RENAME_USER_DATA_SPEC,
    USER_DATA_CARRY_SPEC,
    NewJournalEvent,
    RepairJournal,
)

_RUN = "a" * 32
_IDS = [("0" * 32, "f" * 32), ("f" * 32, "0" * 32)]
library = test_v0798a_duplicate_user_data.library
renames = test_v08xrc_rename_user_data.library
playlists = test_v0789_playlist_repair.library


@pytest.fixture(params=["stopped", "set_back"])
def clock(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """The journal's clock stands still, or each change reads an earlier time than the last."""

    moment = datetime(2026, 12, 1, 12, tzinfo=UTC)
    readings = count()

    class Clock(datetime):
        @classmethod
        def now(cls, tz: tzinfo | None = None) -> datetime:  # type: ignore[override]
            back = next(readings) if request.param == "set_back" else 0
            return (moment - timedelta(milliseconds=back)).astimezone(tz)

    monkeypatch.setattr(plex_repair_journal, "datetime", Clock)


def _ids(first: int, step: int) -> Any:
    """Entry ids that rise or fall, so a tie broken by the id is wrong every time (a random id is
    wrong every other time)."""

    numbers = count(first, step)
    return lambda: UUID(int=next(numbers))


def _gave(before: float | None, after: float) -> dict[str, Any]:
    return {
        "applied": {
            "target_rating_key": "101",
            "rating": {"before": before, "after": after},
            "plays_added": 0,
            "tags": {},
        }
    }


# -- ratings that removals and renames gave ----------------------------------------------------


@pytest.mark.usefixtures("clock")
@pytest.mark.parametrize(("first", "second"), _IDS)
def test_two_ratings_given_to_one_copy_are_taken_back_newest_first(
    library: test_v0798a_duplicate_user_data._Library, first: str, second: str
) -> None:
    journal = RepairJournal(library.service.session_factory, USER_DATA_CARRY_SPEC)
    for entry, before, after in ((first, None, 6.0), (second, 6.0, 8.0)):
        for event, details in (("STARTED", {}), ("CARRIED", _gave(before, after))):
            journal.append(
                NewJournalEvent(entry, event, _RUN, str(library.kept), "A carry.", details)
            )
    library.plex.set_user("101", userRating=8.0)

    undone = library.service._duplicate_user_data().undo(_RUN)

    assert [item["carry_id"] for item in undone["items"]] == [second, first]
    assert library.plex.user["101"]["userRating"] is None


@pytest.mark.usefixtures("clock")
@pytest.mark.parametrize("waited", [False, True], ids=["in_turn", "the_first_waited"])
@pytest.mark.parametrize(("first", "second"), _IDS)
def test_two_ratings_that_followed_renamed_files_are_taken_back_newest_first(
    renames: test_v08xrc_rename_user_data._Library, first: str, second: str, waited: bool
) -> None:
    """The order they were given counts: a song can wait for Plex and be served after others."""

    journal = RepairJournal(renames.service.session_factory, RENAME_USER_DATA_SPEC)
    song = str(renames.file("Harbor.mp3"))
    renames.plex.add_track("101", "/music/Harbor.mp3", None)
    for entry in (first, second):
        for event in ("STARTED", "MOVED"):
            journal.append(NewJournalEvent(entry, event, _RUN, song, "A rename.", {}))
    given = [second, first] if waited else [first, second]
    for entry, before, after in zip(given, (None, 6.0), (6.0, 8.0), strict=True):
        journal.append(
            NewJournalEvent(entry, "CARRIED", _RUN, song, "Given.", _gave(before, after))
        )
    renames.plex.set_user("101", userRating=8.0)

    undone = renames.service._rename_user_data().undo(_RUN)

    assert [item["carry_id"] for item in undone["items"]] == given[::-1]
    assert renames.plex.user["101"]["userRating"] is None


@pytest.mark.parametrize(("first", "second"), _IDS)
def test_an_undo_that_plex_missed_keeps_its_order_when_it_is_tried_again(
    renames: test_v08xrc_rename_user_data._Library, first: str, second: str
) -> None:
    """Each try that fails is journaled too, newest first; it must not turn the order around."""

    journal = RepairJournal(renames.service.session_factory, RENAME_USER_DATA_SPEC)
    song = str(renames.file("Harbor.mp3"))
    renames.plex.add_track("101", "/music/Harbor.mp3", None)
    for entry, before, after in ((first, None, 6.0), (second, 6.0, 8.0)):
        for event in ("STARTED", "MOVED"):
            journal.append(NewJournalEvent(entry, event, _RUN, song, "A rename.", {}))
        journal.append(
            NewJournalEvent(entry, "CARRIED", _RUN, song, "Given.", _gave(before, after))
        )
    renames.plex.set_user("101", userRating=8.0)
    operations = renames.service._rename_user_data()
    renames.plex.fail_reads = True
    for _try in range(2):
        missed = operations.undo(_RUN)
        assert [item["carry_id"] for item in missed["items"]] == [second, first]
        assert {item["result"] for item in missed["items"]} == {"undo_failed"}
    renames.plex.fail_reads = False

    undone = operations.undo(_RUN)

    assert [item["carry_id"] for item in undone["items"]] == [second, first]
    assert renames.plex.user["101"]["userRating"] is None


# -- playlists -------------------------------------------------------------------------------------


@pytest.mark.usefixtures("clock")
def test_two_repaired_places_of_one_plex_playlist_go_back_in_order(
    playlists: test_v0789_playlist_repair._Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(playlist_repair_operations, "uuid4", _ids(1, 1))
    keys = playlists.keys
    before = ["p", keys["mp3_copy"], keys["flac_copy"], "q"]
    playlists.plex.add_playlist("900", "Evening", before)
    test_v0789_playlist_repair._past_removal(playlists)
    preview = playlists.service.invoke("plex.playlists.duplicate_removals.repair.preview", {})
    result = playlists.service.invoke(
        "plex.playlists.duplicate_removals.repair.execute",
        {"confirmation_id": preview["confirmation_id"]},
    )
    assert result["counts"] == {"replaced": 1, "removed_stale": 1}
    assert playlists.plex.keys("900") == ["p", keys["flac"], "q"]

    undone = playlists.service.invoke(
        "plex.playlists.duplicate_removals.repair.undo",
        {"operation_id": result["undo"]["operation_id"]},
    )

    assert undone["counts"] == {"undone": 2}
    assert playlists.plex.keys("900") == before


@pytest.fixture
def world(
    tmp_path: Path, jriver_verified_fake_build: None, monkeypatch: pytest.MonkeyPatch
) -> Iterator[World]:
    monkeypatch.setattr(media_server_follow_up, "uuid4", _ids(1_000, -1))
    server = FakeMCWS().start()
    made, database = _world(tmp_path, server)
    try:
        yield made
    finally:
        database.dispose()
        server.close()


@pytest.mark.allow_loopback
@pytest.mark.usefixtures("clock")
def test_repaired_jriver_playlists_are_undone_newest_first(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    repair = JRiverPlaylistRepair(
        world.engine,
        removals=dict,
        current_files=lambda _paths: {},
        group_retained=DuplicatePlaylistRepair._group_retained,
        policy=lambda: "lossless",
        file_exists=lambda _path: True,
    )
    scope = world.engine.view().scope
    repair_id = "b" * 32
    started = [
        world.engine.journal.start(
            scope, "A repair.", {"server": "jriver", "kind": KIND, "repair_id": repair_id}
        )
        for _number in range(3)
    ]
    for event in started:
        world.engine.journal.append(event.entry_id, scope, "PREVIEWED", "Planned.", {"lines": []})
        world.engine.journal.append(event.entry_id, scope, "COMPLETED", "Sent.", {})
    asked: list[str] = []
    monkeypatch.setattr(jriver_playlist_operations, "UNDOABLE_HEADS", frozenset({"COMPLETED"}))
    monkeypatch.setattr(
        world.engine,
        "undo",
        lambda entry: asked.append(entry) or {"status": "undone", "follow_up_id": entry},
    )

    repair.undo(repair_id)

    assert asked == [event.entry_id for event in reversed(started)]


@pytest.mark.usefixtures("clock")
def test_the_batch_paused_first_is_offered_first(world: World) -> None:
    journal, scope = world.engine.journal, world.engine.view().scope
    confirmations = []
    for number in range(3):
        started = journal.start(scope, "Changes.", {"server": "jriver"})
        confirmations.append(f"{number:064x}")
        journal.append(
            started.entry_id,
            scope,
            "PREVIEWED",
            "Planned.",
            {"confirmation_id": confirmations[-1], "lines": []},
        )

    offer = world.engine._paused_offer(journal.open_entries(scope))

    assert offer is not None and offer["confirmation_id"] == confirmations[0]


@pytest.mark.usefixtures("clock")
@pytest.mark.parametrize("later", [False, True])
def test_only_a_later_playlist_repair_counts_for_a_restored_copy(world: World, later: bool) -> None:
    """A repair before the removal's own follow-up belongs to an earlier removal of the file."""

    journal, scope = world.engine.journal, world.engine.view().scope
    song, there = world.local_path("A", "01.mp3"), world.server_path("A", "01.mp3")

    def repaired() -> str:
        entry = journal.start(
            scope,
            "A repair.",
            {"server": "jriver", "kind": PLAYLIST_REPAIR_KIND, "removed_copies": [{"path": song}]},
        ).entry_id
        line = {
            "n": 1,
            "action": "playlist",
            "playlist_id": 7,
            "name": "Evening",
            "changes": [[1, 5, 6]],
            "paths": {"5": [there, there]},
        }
        for event, details in (
            ("PREVIEWED", {"lines": [line]}),
            ("ENTRY_BACKUP", {"n": 1, "values": {"snapshot_id": "c" * 32, "sha256": "d" * 64}}),
            ("ENTRY_APPLIED", {"n": 1}),
            ("COMPLETED", {}),
        ):
            journal.append(entry, scope, event, "Sent.", details)
        return entry

    repair = None if later else repaired()
    own = journal.start(scope, "The removal's follow-up.", {"server": "jriver"}).entry_id
    repair = repaired() if later else repair

    found = world.engine._standing_places(scope, 5, there, {"follow_up_id": own}, song, {})

    assert [place["follow_up_id"] for place in found] == ([repair] if later else [])
