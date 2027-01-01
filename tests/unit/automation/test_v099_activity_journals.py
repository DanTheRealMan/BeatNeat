"""0.9.9: Activity reads what the tools really write into the journals of Kodi, JRiver, the Plex
playlists and the given-back approvals, in every state in which a change can stop.

No journal here is written by the test: the services do it, against the in-process servers of their
own tests. What a stored line holds is theirs to decide, and one that Activity can't read would take
every other row and its Undo away. Synthetic data only.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from tests import program_journals
from tests.fake_kodi import FakeKodi, wrap_music
from tests.fake_mcws import FakeMCWS
from tests.unit.application import test_jriver_removed_copies, test_kodi_library
from tests.unit.application.test_kodi_library import SERVER_ROOT, Setup
from tests.unit.automation import (
    test_m3u_playlists,
    test_plex_entry_receipts,
    test_plex_playlist_recipes,
    test_plex_playlist_repeats,
    test_v0789_playlist_repair,
    test_v0863_rolled_back_approvals,
    test_v099h_jriver_cut_off,
)
from tests.unit.automation.test_jriver_playlist_repair import Repair
from tests.unit.automation.test_v099h_jriver_cut_off import _cancel, _cut, _run, _two, _well

from beatneat.application.activity_feed import (
    ACTIVITY_FILTERS,
    ActivityEntry,
    clear_fact_cache,
    entry_document,
    find_entry,
    read_activity,
    read_activity_detail,
    read_home_activity,
)
from beatneat.application.kodi_follow_up import FollowUpRefused
from beatneat.application.plex_integration import PlexIntegrationError
from beatneat.application.program_activity import clear_program_cache
from beatneat.automation import plex_playlist_recipes
from beatneat.automation.playlist_settlements import PlaylistSettlements
from beatneat.automation.plex_playlist_recipes import PlexPlaylistRecipes
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.media_server_follow_up import MediaServerFollowUpJournal

pytestmark = pytest.mark.allow_loopback
verified = test_v099h_jriver_cut_off.verified
recipes = test_plex_playlist_recipes.playlist_fixture
imports = test_m3u_playlists.case
repeats = test_plex_playlist_repeats.repeat_case
copies = test_v0789_playlist_repair.library

NO_UNDO = " · No Undo"
OPEN = " · Not finished"
UNDO_OPEN = "The Undo isn't finished. Undo again to finish it"


def _rows(factory: SessionFactory) -> list[ActivityEntry]:
    """The whole Activity: each filter, a search, Home's list, and each row by its key with its
    details. Reading on after new events and reading from the start say the same."""

    going_on = read_activity(factory).entries
    clear_program_cache()
    clear_fact_cache()
    rows = read_activity(factory).entries
    assert rows == going_on
    for chosen, _label in ACTIVITY_FILTERS:
        read_activity(factory, activity_filter=chosen)
    read_activity(factory, query="road")
    read_home_activity(factory)
    for row in rows:
        assert find_entry(factory, row.key) == row
        read_activity_detail(factory, row)
        entry_document(row)
    return list(rows)


def _row(factory: SessionFactory) -> ActivityEntry:
    [row] = _rows(factory)
    return row


# Kodi ---------------------------------------------------------------------------------------------


@pytest.fixture
def kodi() -> Iterator[FakeKodi]:
    server = FakeKodi().start()
    server.library.sources = [SERVER_ROOT + "/"]
    try:
        yield server
    finally:
        server.close()


@pytest.fixture
def setup(tmp_path: Path, kodi: FakeKodi) -> Iterator[Setup]:
    built = test_kodi_library._setup(tmp_path, [kodi])
    try:
        yield built
    finally:
        built.engine.dispose()


def _gone(setup: Setup, kodi: FakeKodi, *names: str) -> None:
    """Songs that Kodi lists and whose files are gone, beside one that stays."""

    if setup.local_path("A", "01.mp3") not in setup.files:
        setup.inventory(("A", "01.mp3"))
        kodi.library.add(setup.server_path("A", "01.mp3"))
    for name in names:
        kodi.library.add(setup.server_path("B", name))
        del kodi.library.disk[setup.server_path("B", name)]


def _steps(setup: Setup, follow_up: str) -> list[str]:
    return [event.event_type for event in setup.follow_up.journal.events(follow_up)]


def test_a_clean_that_was_only_checked_or_confirmed_too_late_is_no_row(
    setup: Setup, kodi: FakeKodi
) -> None:
    factory = setup.library._factory
    _gone(setup, kodi, "1.mp3", "2.mp3")
    ready = setup.library.preview_clean()
    assert ready["count"] == 2 and _rows(factory) == []
    later = datetime.now(UTC) + timedelta(days=1)
    setup.library._clock = lambda: later
    with pytest.raises(FollowUpRefused, match="expired"):
        setup.library.clean(ready["confirmation_id"])
    assert _rows(factory) == []
    setup.library.preview_clean()  # the new check takes the place of the old one
    assert _steps(setup, ready["follow_up_id"])[-1] == "CANCELLED"
    assert _rows(factory) == []


def test_a_confirmed_clean_says_how_many_songs_kodi_removed(setup: Setup, kodi: FakeKodi) -> None:
    factory = setup.library._factory
    _gone(setup, kodi, "1.mp3", "2.mp3")
    done = setup.library.clean(setup.library.preview_clean()["confirmation_id"])
    assert done["status"] == "completed"
    row = _row(factory)
    assert (row.title, row.outcome) == ("Kodi · Clean library", "done")
    assert row.detail == "Kodi removed 2 songs" + NO_UNDO
    # What the next check finds changes nothing about it.
    _gone(setup, kodi, "3.mp3")
    setup.library.preview_clean()
    assert _row(factory) == row


def test_a_clean_that_removed_more_than_it_listed_counts_them(setup: Setup, kodi: FakeKodi) -> None:
    test_kodi_library._kodi_22(kodi)
    _gone(setup, kodi, "1.mp3")
    setup.inventory(("C", "01.mp3"))
    kodi.library.add(setup.server_path("C", "01.mp3"))
    ready = setup.library.preview_clean()
    kodi.library.offline = {SERVER_ROOT + "/C/"}
    done = setup.library.clean(ready["confirmation_id"])
    assert _steps(setup, done["follow_up_id"])[-2:] == ["ENTRY_FAILED", "COMPLETED"]
    assert _row(setup.library._factory).detail == "Kodi removed 2 songs" + NO_UNDO


@pytest.mark.parametrize("saved", [False, True], ids=["at_once", "after_the_ratings_were_saved"])
def test_a_clean_that_stopped_before_kodi_was_asked_is_no_row_until_it_goes_on(
    setup: Setup, kodi: FakeKodi, saved: bool
) -> None:
    factory = setup.library._factory
    _gone(setup, kodi, "1.mp3")
    ready = setup.library.preview_clean()

    def stop() -> bool:
        return not saved or _steps(setup, ready["follow_up_id"])[-1] == "ENTRY_BACKUP"

    stopped = setup.library.clean(ready["confirmation_id"], is_cancelled=stop)
    assert stopped["status"] == "stopped" and kodi.cleans == 0
    assert _steps(setup, ready["follow_up_id"]) == [
        "STARTED",
        "PREVIEWED",
        *(["ENTRY_BACKUP"] if saved else []),
        "STOPPED",
    ]
    assert _rows(factory) == []
    assert setup.library.clean(ready["confirmation_id"])["status"] == "completed"
    assert _row(factory).detail == "Kodi removed 1 song" + NO_UNDO


def test_a_clean_that_the_last_look_refused_is_no_row(setup: Setup, kodi: FakeKodi) -> None:
    _gone(setup, kodi, "1.mp3")
    ready = setup.library.preview_clean()

    def meanwhile() -> bool:
        if (
            _steps(setup, ready["follow_up_id"])[-1] == "ENTRY_BACKUP"
            and len(kodi.library.songs) < 3
        ):
            _gone(setup, kodi, "2.mp3")
        return False

    refused = setup.library.clean(ready["confirmation_id"], is_cancelled=meanwhile)
    assert refused["status"] == "refused" and kodi.cleans == 0
    assert _steps(setup, ready["follow_up_id"])[-2:] == ["ENTRY_REFUSED", "COMPLETED"]
    assert _rows(setup.library._factory) == []


@pytest.mark.parametrize("ends", ["continued", "replaced"])
def test_a_clean_that_stopped_after_kodi_was_asked_is_not_finished(
    setup: Setup, kodi: FakeKodi, ends: str
) -> None:
    factory = setup.library._factory
    _gone(setup, kodi, "1.mp3")
    ready = setup.library.preview_clean()
    stopped = setup.library.clean(
        ready["confirmation_id"], is_cancelled=lambda: kodi.cleans > 0 and not kodi.scanning
    )
    assert stopped["status"] == "stopped" and kodi.cleans == 1
    row = _row(factory)
    assert (row.outcome, row.detail) == ("interrupted", "Not finished" + NO_UNDO)
    if ends == "continued":
        assert setup.library.clean(ready["confirmation_id"])["status"] == "completed"
        assert _row(factory).detail == "Kodi removed 1 song" + NO_UNDO
    else:
        _gone(setup, kodi, "2.mp3")
        setup.library.preview_clean()  # nobody counts the songs of the first one any more
        assert _steps(setup, ready["follow_up_id"])[-1] == "COMPLETED"
        replaced = _row(factory)
        assert replaced.detail == "A newer check took its place" + NO_UNDO
        assert replaced.outcome == "done"


def test_cached_pictures_are_a_row_from_the_first_one_kodi_forgot(
    setup: Setup, kodi: FakeKodi
) -> None:
    factory = setup.library._factory
    setup.inventory(("A", "01.mp3"), ("A", "02.mp3"))
    for name in ("01.mp3", "02.mp3"):
        kodi.library.add(setup.server_path("A", name))
        kodi.cache(wrap_music(setup.server_path("A", name)))
    ready = setup.library.preview_covers(setup.local_path("A"))
    assert ready["count"] == 2 and _rows(factory) == []

    def refresh(**more: Any) -> str:
        return str(setup.library.refresh_covers(ready["confirmation_id"], **more)["status"])

    assert refresh(is_cancelled=lambda: True) == "stopped"
    assert _rows(factory) == []
    assert refresh(is_cancelled=lambda: len(kodi.textures) == 1) == "stopped"
    row = _row(factory)
    assert (row.title, row.outcome) == ("Kodi · Cached pictures", "interrupted")
    assert row.detail == "Kodi forgot 1 picture" + OPEN + NO_UNDO
    assert refresh() == "completed"
    assert _row(factory).detail == "Kodi forgot 2 pictures" + NO_UNDO


def _shape(factory: SessionFactory) -> list[tuple[str, list[str], list[list[str]]]]:
    """What the newest journal entry of Kodi holds: each step's fields, and those of its lines."""

    journal = MediaServerFollowUpJournal(factory)
    events = journal.events(journal.recent(limit=1)[0].entry_id)
    return [
        (
            event.event_type,
            sorted(event.details),
            [sorted(line) for part in ("lines", "songs") for line in event.details.get(part) or ()],
        )
        for event in events
    ]


@pytest.mark.parametrize("change", ["clean", "pictures"])
def test_the_journals_other_tests_make_up_have_the_shape_of_the_real_ones(
    setup: Setup, kodi: FakeKodi, tmp_path: Path, change: str
) -> None:
    made = create_session_factory(create_database(tmp_path / "made.sqlite3"))
    if change == "clean":
        _gone(setup, kodi, "1.mp3")
        setup.library.clean(setup.library.preview_clean()["confirmation_id"])
        program_journals.kodi_clean(made, removed=1)
    else:
        setup.inventory(("A", "01.mp3"))
        kodi.library.add(setup.server_path("A", "01.mp3"))
        kodi.cache(wrap_music(setup.server_path("A", "01.mp3")))
        ready = setup.library.preview_covers(setup.local_path("A"))
        setup.library.refresh_covers(ready["confirmation_id"])
        program_journals.kodi_pictures(made, removed=1)
    assert _shape(made) == _shape(setup.library._factory)


# JRiver -------------------------------------------------------------------------------------------


@pytest.fixture
def repair(tmp_path: Path, jriver_verified_fake_build: None, verified: None) -> Iterator[Repair]:
    server = FakeMCWS().start()
    world, database = test_jriver_removed_copies._world(tmp_path, server)
    try:
        yield Repair(world)
    finally:
        database.dispose()
        server.close()


def _jriver(repair: Repair) -> SessionFactory:
    return repair.world.engine.journal._factory


def _parts(row: ActivityEntry) -> list[tuple[str, str]]:
    return [(track.title, track.detail) for track in row.tracks]


def test_a_repair_of_jriver_and_its_undo_are_one_row(repair: Repair) -> None:
    _two(repair)
    repair.engine.preview()
    assert _rows(_jriver(repair)) == []
    _confirmation, sent = _run(repair)
    row = _row(_jriver(repair))
    assert (row.title, row.outcome) == ("JRiver · Repaired 2 playlists", "done")
    assert _parts(row) == [("First", "1 place repaired"), ("Second", "1 place repaired")]
    assert row.undo_operation_id == sent["operation_id"] and row.undo_operation
    assert repair.engine.undo(str(row.undo_operation_id))["status"] == "undone"
    row = _row(_jriver(repair))
    assert (row.outcome, row.undo_operation) == ("undone", None)


@pytest.mark.parametrize("ends", ["continued", "undone", "cancelled"])
def test_a_repair_that_jriver_cut_off_names_the_playlist_without_all_its_songs(
    repair: Repair, monkeypatch: pytest.MonkeyPatch, ends: str
) -> None:
    _before, _after, second = _two(repair)
    _cut(monkeypatch, second)
    confirmation, sent = _run(repair)
    cut = [("First", "1 place repaired"), ("Second", "Only a part of its songs")]
    row = _row(_jriver(repair))
    assert (row.outcome, _parts(row)) == ("interrupted", cut)
    assert row.detail == "First, Second" + OPEN and row.undo_operation
    _well(monkeypatch)
    if ends == "continued":
        repair.engine.execute(confirmation_id=confirmation, continuing=True)
        row = _row(_jriver(repair))
        assert (row.outcome, row.title) == ("done", "JRiver · Repaired 2 playlists")
        return
    if ends == "cancelled":
        _cancel(repair.world, confirmation, sent)
        row = _row(_jriver(repair))
        assert (row.outcome, _parts(row)) == ("interrupted", cut) and row.undo_operation
    repair.engine.undo(str(row.undo_operation_id))
    assert _row(_jriver(repair)).outcome == "undone"


def test_a_repair_paused_between_two_playlists_and_one_jriver_refused(
    repair: Repair, monkeypatch: pytest.MonkeyPatch
) -> None:
    before, after, second = _two(repair)
    [first] = [key for key in before if key != second]
    confirmation = repair.engine.preview()["confirmation_id"]
    playlists = repair.world.fake.playlists
    repair.engine.execute(
        confirmation_id=confirmation, is_cancelled=lambda: playlists[first].keys == after[first]
    )
    row = _row(_jriver(repair))
    assert (row.outcome, _parts(row)) == ("interrupted", [("First", "1 place repaired")])
    playlists[second].keys.reverse()  # changed in JRiver before the repair goes on
    repair.engine.execute(confirmation_id=confirmation, continuing=True)
    row = _row(_jriver(repair))
    assert (row.outcome, row.detail) == ("done", "First · 1 playlist was not repaired")


def test_an_undo_of_a_repair_that_stays_open_or_leaves_a_playlist(
    repair: Repair, monkeypatch: pytest.MonkeyPatch
) -> None:
    before, _after, second = _two(repair)
    [first] = [key for key in before if key != second]
    _confirmation, sent = _run(repair)
    repair.world.fake.playlists[first].keys = []  # emptied by hand since
    _cut(monkeypatch, second, 1, None)
    assert repair.engine.undo(sent["operation_id"])["status"] == "stopped"
    row = _row(_jriver(repair))
    assert row.outcome == "interrupted" and UNDO_OPEN in row.detail and row.undo_operation
    assert _parts(row) == [("Second", "Only a part of its songs")]
    _well(monkeypatch)
    repair.engine.undo(sent["operation_id"])
    row = _row(_jriver(repair))
    assert row.outcome == "undone"
    assert row.detail.endswith("1 playlist that changed in JRiver since stays as it is")


# Plex playlists -----------------------------------------------------------------------------------


def test_a_playlist_recipe_in_plex_until_its_undo(recipes: Any) -> None:
    service, _plex, _settings, ids, _folder = recipes
    factory = service.session_factory
    ops = PlexPlaylistRecipes(service)
    key = ops.save({"name": "Road Songs", "track_ids": list(ids)})["recipe_id"]
    ready = ops.preview(key)
    others = _rows(factory)
    assert all(row.source != "plex_playlist" for row in others)

    def row() -> ActivityEntry:
        [found] = [row for row in _rows(factory) if row not in others]
        assert found.source == "plex_playlist"
        return found

    made = ops.execute(key, ready["confirmation_id"])["change_id"]
    assert (row().title, row().detail) == (
        "Plex playlists · Road Songs",
        "Created with 2 songs",
    )
    assert row().undo_operation_id == made
    ops.undo(made)
    assert (row().outcome, row().undo_operation) == ("undone", None)


@pytest.mark.parametrize("ends", ["restored", "left", "gone"])
def test_a_playlist_recipe_that_plex_interrupted(recipes: Any, ends: str) -> None:
    service, plex, settings, ids, _folder = recipes
    settings.plex_playlist_refresh_existing = True
    plex.lists["9"] = ("Road Songs", [plex._item("101")])
    ops = PlexPlaylistRecipes(service)
    key = ops.save({"name": "New mix", "track_ids": [ids[1]], "playlist_key": "9"})["recipe_id"]
    plex.failure = True
    with pytest.raises(ValueError, match="interrupted"):
        ops.execute(key, ops.preview(key)["confirmation_id"])

    def row() -> ActivityEntry:
        [found] = [r for r in _rows(service.session_factory) if r.source == "plex_playlist"]
        return found

    assert (row().outcome, row().detail) == ("interrupted", "Not finished")
    change = str(row().undo_operation_id)
    plex.failure = False
    if ends == "gone":
        plex.lists.clear()
        assert ops.undo(change)["status"] == "gone"
        assert "no longer in Plex" in row().detail and row().undo_operation is None
        return
    # 0.9.10: Plex never confirmed the song it was to add, so the person chooses on Playlists.
    with pytest.raises(ValueError, match="until you choose"):
        ops.undo(change)
    assert (row().outcome, row().detail) == ("interrupted", "Not finished")
    test_plex_entry_receipts._choose(service, change, "restore" if ends == "restored" else "leave")
    rows = [r for r in _rows(service.session_factory) if r.source == "plex_playlist"]
    if ends == "left":
        [row_left] = rows
        assert row_left.detail == "1 → 1 song · Kept as it was"
        assert row_left.undo_operation is None
        return
    # The restore is a change of its own. Its Undo is on the Playlists page.
    assert [(r.outcome, r.detail, r.undo_operation) for r in rows] == [
        ("done", "0 → 1 song", None),
        ("undone", "1 → 1 song", None),
    ]
    test_plex_entry_receipts._choose(service, change, "undo")
    assert [r.outcome for r in _rows(service.session_factory) if r.source == "plex_playlist"] == [
        "undone",
        "undone",
    ]


def test_the_undo_of_a_playlist_recipe_that_plex_interrupted(recipes: Any) -> None:
    service, plex, settings, ids, _folder = recipes
    settings.plex_playlist_refresh_existing = True
    plex.lists["9"] = ("Road Songs", [plex._item("101")])
    ops = PlexPlaylistRecipes(service)
    key = ops.save({"name": "New mix", "track_ids": [ids[1]], "playlist_key": "9"})["recipe_id"]
    change = ops.execute(key, ops.preview(key)["confirmation_id"])["change_id"]

    def row() -> ActivityEntry:
        [found] = [r for r in _rows(service.session_factory) if r.source == "plex_playlist"]
        return found

    assert row().detail == "1 → 1 song" and row().undo_operation
    plex.failure = True
    with pytest.raises((ValueError, PlexIntegrationError)):
        ops.undo(change)
    assert row().detail == UNDO_OPEN and row().undo_operation


def test_the_order_that_a_repair_saves_is_no_change_of_a_playlist(recipes: Any) -> None:
    service, _plex, _settings, _ids, _folder = recipes
    before = _rows(service.session_factory)

    PlaylistSettlements(service).repair_backup("1" * 32, "9", "Road Songs", "machine", [(1, "101")])

    assert _rows(service.session_factory) == before


def test_a_long_playlist_says_how_many_songs_it_had(
    recipes: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its orders are saved in parts, so the first event has only the counts."""

    service, plex, settings, ids, _folder = recipes
    settings.plex_playlist_refresh_existing = True
    monkeypatch.setattr(plex_playlist_recipes, "MAX_STATIC_PLAYLIST_ITEMS", 1)
    plex.lists["9"] = ("Road Songs", [plex._item("101")])
    ops = PlexPlaylistRecipes(service)
    key = ops.save({"name": "Mix", "track_ids": list(ids), "playlist_key": "9"})["recipe_id"]
    change = ops.execute(key, ops.preview(key)["confirmation_id"])["change_id"]
    entry = ops.journal.entry(change)
    assert entry is not None and entry.started["paged"] and not entry.started["before_order"]

    [row] = [r for r in _rows(service.session_factory) if r.source == "plex_playlist"]
    assert row.detail == f"1 → {len(ids)} songs"


def test_a_playlist_that_plex_never_made_is_open_until_it_is_closed(
    recipes: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, plex, _settings, ids, _folder = recipes
    ops = PlexPlaylistRecipes(service)
    key = ops.save({"name": "Road Songs", "track_ids": list(ids)})["recipe_id"]

    def refuse(_title: str) -> None:
        raise PlexIntegrationError("Synthetic interruption")

    monkeypatch.setattr(plex, "create_static_audio_playlist", refuse)
    with pytest.raises(ValueError, match="interrupted"):
        ops.execute(key, ops.preview(key)["confirmation_id"])
    [row] = [r for r in _rows(service.session_factory) if r.source == "plex_playlist"]
    assert row.detail == "Not finished"
    assert ops.undo(str(row.undo_operation_id))["status"] == "abandoned"
    assert all(r.source != "plex_playlist" for r in _rows(service.session_factory))


@pytest.mark.parametrize("ends", ["undone", "kept"])
def test_an_imported_playlist_whole_or_interrupted(imports: Any, ends: str) -> None:
    factory = imports.service.session_factory
    ready = imports.ops.preview(path=str(imports.source))
    assert _rows(factory) == []
    imports.client.stop_after = 1 if ends == "kept" else None
    change = imports.ops.execute(ready["confirmation_id"])["change_id"]
    row = _row(factory)
    assert (row.title, row.undo_operation_id) == ("Plex playlists · Sunrise", change)
    if ends == "undone":
        assert row.detail == "Created with 2 songs"
        assert imports.ops.undo(change)["status"] == "undone"
        assert _row(factory).outcome == "undone"
        return
    assert (row.outcome, row.detail) == ("interrupted", "Not finished")
    keep = imports.ops.undo(change, mode="preview_keep")["confirmation_id"]
    imports.ops.undo(change, mode="keep", confirmation_id=keep)
    row = _row(factory)
    assert row.detail.endswith("Kept as it was") and row.undo_operation is None


def test_removed_repeats_and_an_undo_that_plex_interrupts(repeats: Any) -> None:
    tool, plex, _settings = repeats
    factory = tool.service.session_factory
    test_plex_playlist_repeats._verify(tool, plex)
    assert _rows(factory) == []  # the check worked on a playlist of its own
    confirmation = test_plex_playlist_repeats._prepare(tool)
    assert _rows(factory) == []
    change = tool.execute("10", confirmation)["change_id"]
    row = _row(factory)
    assert row.title.startswith("Removed 1 repeat from ") and row.undo_operation_id == change
    plex.interrupt_action, plex.interrupt_after = "move", True
    with pytest.raises(RuntimeError, match="Synthetic"):
        tool.undo(change)
    row = _row(factory)
    assert UNDO_OPEN in row.detail and row.undo_operation_id == change
    tool.undo(change)
    assert _row(factory).outcome == "undone"


def test_repeats_that_plex_stopped_removing(repeats: Any) -> None:
    tool, plex, _settings = repeats
    test_plex_playlist_repeats._verify(tool, plex)
    confirmation = test_plex_playlist_repeats._prepare(tool)
    plex.interrupt_action, plex.interrupt_after = "remove", True
    with pytest.raises(RuntimeError, match="Synthetic"):
        tool.execute("10", confirmation)
    row = _row(tool.service.session_factory)
    assert row.outcome == "interrupted" and OPEN in row.detail and row.undo_operation
    tool.undo(str(row.undo_operation_id))
    assert _row(tool.service.session_factory).outcome == "undone"


def test_plex_entries_of_removed_copies_until_their_undo(copies: Any) -> None:
    service, keys = copies.service, copies.keys
    copies.plex.add_playlist("900", "Road Songs", ["p", keys["mp3_copy"], "q"])
    copies.plex.add_playlist("901", "Night Drive", [keys["mp3_copy"], keys["flac"], "q"])
    test_v0789_playlist_repair._past_removal(copies)
    before = _rows(service.session_factory)
    ready = service.invoke("plex.playlists.duplicate_removals.repair.preview", {})
    assert _rows(service.session_factory) == before

    def row() -> ActivityEntry:
        [found] = [r for r in _rows(service.session_factory) if r not in before]
        return found

    service.invoke(
        "plex.playlists.duplicate_removals.repair.execute",
        {"confirmation_id": ready["confirmation_id"]},
    )
    assert (row().title, row().outcome) == ("Plex · Repaired 2 playlists", "done")
    assert sorted(_parts(row())) == [
        ("Night Drive", "1 place repaired"),
        ("Road Songs", "1 place repaired"),
    ]
    service.invoke(str(row().undo_operation), {"operation_id": row().undo_operation_id})
    assert (row().outcome, row().undo_operation) == ("undone", None)


# The whole Activity -------------------------------------------------------------------------------


def test_every_program_s_changes_stand_beside_reviews_with_their_undo(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    kodi: FakeKodi,
    jriver_verified_fake_build: None,
    verified: None,
) -> None:
    """One library with the changes of Review, Kodi, JRiver and the given-back approvals."""

    approvals = test_v0863_rolled_back_approvals
    service, selections = approvals._library(tmp_path, "activity", 3)
    server = FakeMCWS().start()
    factory = service.session_factory
    try:
        for tests in (test_kodi_library, test_jriver_removed_copies):
            monkeypatch.setattr(tests, "create_database", lambda _path: service.engine)
            monkeypatch.setattr(tests, "create_session_factory", lambda _engine: factory)
        approvals._failed_bulk_apply_as_in_0861(service, selections, monkeypatch, failing=2)
        review = {row.key for row in _rows(factory)}
        assert review

        def sources() -> dict[str | None, ActivityEntry]:
            rows = _rows(factory)
            assert review <= {row.key for row in rows}
            return {row.source: row for row in rows if row.key not in review}

        ready = service.invoke(approvals.PREVIEW, {})
        service.invoke(approvals.EXECUTE, {"confirmation_id": ready["confirmation_id"]})
        assert sources()["approval_restore"].title == "Gave back 2 approvals"

        built = test_kodi_library._setup(tmp_path / "kodi", [kodi])
        _gone(built, kodi, "1.mp3")
        clean = built.library.preview_clean()
        assert sources().keys() == {"approval_restore"}
        built.library.clean(clean["confirmation_id"])

        world, _database = test_jriver_removed_copies._world(tmp_path / "jriver", server)
        repair = Repair(world)
        _two(repair)
        _run(repair)

        found = sources()
        assert found.keys() == {"approval_restore", "kodi_clean", "jriver_playlists"}
        back, playlists = found["approval_restore"], found["jriver_playlists"]
        Path(back.tracks[1].path or "").write_bytes(b"changed since")
        result = service.invoke(str(back.undo_operation), {"run_id": back.undo_operation_id})
        assert (result["undone_count"], result["left_count"]) == (1, 1)
        repair.engine.undo(str(playlists.undo_operation_id))
        found = sources()
        assert [found[key].outcome for key in ("approval_restore", "jriver_playlists")] == [
            "undone",
            "undone",
        ]
        assert "1 changed since and stays as it is" in found["approval_restore"].detail
        assert found["kodi_clean"].detail == "Kodi removed 1 song" + NO_UNDO
    finally:
        server.close()
        service.close()
