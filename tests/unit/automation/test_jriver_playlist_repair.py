"""Repair JRiver playlists: past removals' places go to the kept copies (0.8.64).

``media_servers.jriver.playlists.repair.preview`` / ``.execute`` / ``.undo`` and ``.journal``
against the fake MCWS server, with synthetic removals. The fake fails and records any playlist
call on a Smartlist, any delete with a mode and any change without the "don't touch the file"
flag.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest
from tests.fake_mcws import FakeMCWS
from tests.unit.application.test_jriver_removed_copies import World, _world

from beatneat.automation.jriver_playlist_operations import (
    KIND,
    VERIFY_NOTE,
    JRiverPlaylistRepair,
)
from beatneat.automation.playlist_repair_operations import DuplicatePlaylistRepair, Removal
from beatneat.db.repositories import normalize_path
from beatneat.domain.duplicate_playlist_target import RetainedCopy
from beatneat.providers import media_server_jriver
from beatneat.providers.media_server_jriver import PLAYLIST_CLEAR

pytestmark = [pytest.mark.allow_loopback, pytest.mark.usefixtures("jriver_verified_fake_build")]


@pytest.fixture
def fake() -> Iterator[FakeMCWS]:
    server = FakeMCWS().start()
    try:
        yield server
    finally:
        server.close()


@pytest.fixture
def verified(monkeypatch: pytest.MonkeyPatch) -> None:
    build = frozenset({(34, 0, 31)})
    monkeypatch.setattr(media_server_jriver, "VERIFIED_PLAYLIST_EDIT_BUILDS", build)
    monkeypatch.setattr(media_server_jriver, "VERIFIED_DELETE_BUILDS", build)


class Repair:
    """A repair over one synthetic library: the removals and the current Library files."""

    def __init__(self, world: World) -> None:
        self.world = world
        self.removals: dict[str, Removal] = {}
        self.current: set[str] = set()
        self.engine = JRiverPlaylistRepair(
            world.engine,
            removals=lambda: self.removals,
            current_files=self._current_files,
            group_retained=DuplicatePlaylistRepair._group_retained,
            policy=lambda: "lossless",
            file_exists=lambda path: path in world.exists,
        )

    def _current_files(self, paths: Sequence[str]) -> dict[str, Any]:
        return {
            normalize_path(Path(path)): {"path": path}
            for path in paths
            if normalize_path(Path(path)) in self.current
        }

    def removed(self, removed: str, kept: str, *, operation: str = "a" * 32) -> None:
        """A past duplicate removal took ``removed`` (a local name) away for ``kept``; each
        removal comes later in the removal journal than the one before."""

        path, kept_path = self.world.local_path("A", removed), self.world.local_path("A", kept)
        self.removals[normalize_path(Path(path))] = Removal(
            operation_id=operation,
            path=path,
            run_id="r" * 32,
            group_id=f"group-{removed}",
            kept_path=kept_path,
            destination="managed_recovery",
            recovery_path=None,
            retained=(RetainedCopy(kept_path, "lossless", 0),),
            playlist_target=kept_path,
            sequence=len(self.removals) + 1,
        )
        self.current.add(normalize_path(Path(kept_path)))
        self.world.exists.add(kept_path)


@pytest.fixture
def repair(tmp_path: Path, fake: FakeMCWS) -> Iterator[Repair]:
    world, database = _world(tmp_path, fake, jriver_old_entries="remove")
    try:
        yield Repair(world)
    finally:
        database.dispose()


def _songs(repair: Repair) -> tuple[int, int, int]:
    fake, world = repair.world.fake, repair.world
    old = fake.add(world.server_path("A", "01.mp3"), plays=4)
    kept = fake.add(world.server_path("A", "01.flac"))
    other = fake.add(world.server_path("B", "x.mp3"))
    fake.disk.discard(world.server_path("A", "01.mp3"))
    repair.removed("01.mp3", "01.flac")
    return old, kept, other


def test_the_preview_lists_the_places_and_smartlists_but_waits_for_a_verified_build(
    repair: Repair,
) -> None:
    old, kept, other = _songs(repair)
    road = repair.world.fake.add_playlist("Road trip", [other, old])
    smart = repair.world.fake.add_playlist("Top rated", [old], kind="Smartlist")
    preview = repair.engine.preview()
    assert preview["status"] == "waits_for_verification"
    assert preview["confirmation_id"] is None and preview["attention"] == VERIFY_NOTE
    (item,) = preview["items"]
    assert (item["playlist_name"], item["position"], item["action"]) == ("Road trip", 2, "replace")
    assert item["target_key"] == kept and item["stale_key"] == old
    assert preview["smartlists"] == [
        {
            "playlist_id": smart,
            "name": "Top rated",
            "path": "Playlists\\Top rated",
            "type": "Smartlist",
        }
    ]
    assert preview["smartlist_note"] == (
        "Smartlist rules aren't read; check rules that name a folder yourself."
    )
    with pytest.raises(ValueError, match="wait until this JRiver build is verified"):
        repair.engine.execute(confirmation_id="f" * 32)
    assert repair.world.fake.playlists[road].keys == [other, old]
    assert repair.world.fake.violations == []


@pytest.mark.usefixtures("verified")
def test_the_repair_gives_the_places_at_the_same_positions_and_undo_rebuilds_exactly(
    repair: Repair,
) -> None:
    old, kept, other = _songs(repair)
    road = repair.world.fake.add_playlist("Road trip", [old, other, kept, old])
    repair.world.fake.add_playlist("Top rated", [old], kind="Smartlist")
    preview = repair.engine.preview()
    assert preview["status"] == "ready" and preview["counts"]["playlists_to_repair"] == 1
    assert [item["action"] for item in preview["items"]] == ["remove_stale", "remove_stale"]
    progress: list[tuple[int, int]] = []
    result = repair.engine.execute(
        confirmation_id=preview["confirmation_id"],
        progress=lambda done, total, _text: progress.append((done, total)),
    )
    assert result["status"] == "completed" and result["repaired_count"] == 1
    assert progress == [(1, 1)]  # "1 of 1 playlists done"
    # The playlist held the kept copy already: the removed copy's places go.
    assert repair.world.fake.playlists[road].keys == [other, kept]
    journal = repair.engine.journal()
    (record,) = journal["repairs"]
    assert record["operation_id"] == result["operation_id"]
    assert [item["state"] for item in record["playlists"]] == ["ENTRY_APPLIED"]

    undone = repair.engine.undo(result["operation_id"])
    assert undone["status"] == "undone" and undone["undone_count"] == 1
    assert repair.world.fake.playlists[road].keys == [old, other, kept, old]
    assert repair.world.fake.violations == []


@pytest.mark.usefixtures("verified")
def test_long_jriver_repair_preserves_every_position_for_undo(repair: Repair) -> None:
    old, kept, other = _songs(repair)
    original = [old, other] * 5_001
    playlist = repair.world.fake.add_playlist("Long", original)
    preview = repair.engine.preview()
    assert preview["status"] == "ready"
    assert preview["counts"]["playlists_to_repair"] == 1
    result = repair.engine.execute(confirmation_id=preview["confirmation_id"])
    assert result["status"] == "completed"
    assert repair.world.fake.playlists[playlist].keys == [kept, *([other] * 5_001)]
    assert repair.engine.undo(result["operation_id"])["status"] == "undone"
    assert repair.world.fake.playlists[playlist].keys == original
    assert not repair.world.fake.violations


@pytest.mark.usefixtures("verified")
def test_a_repair_is_bound_to_the_jriver_library_it_was_previewed_in(repair: Repair) -> None:
    old, kept, other = _songs(repair)
    road = repair.world.fake.add_playlist("Road trip", [other, old])
    preview = repair.engine.preview()
    repair.world.fake.library_name = "Another library"
    with pytest.raises(ValueError, match="changed since the preview"):
        repair.engine.execute(confirmation_id=preview["confirmation_id"])
    assert repair.world.fake.playlists[road].keys == [other, old]
    repair.world.fake.library_name = "Main Library"
    result = repair.engine.execute(confirmation_id=preview["confirmation_id"])
    assert repair.world.fake.playlists[road].keys == [other, kept]
    entry = next(iter(repair.engine._repair_entries(result["operation_id"])))
    previewed = [
        event
        for event in repair.world.engine.journal.events(entry.entry_id)
        if event.event_type == "PREVIEWED"
    ]
    assert previewed[-1].details["library"].startswith("Main Library\n")
    repair.world.fake.library_name = "Another library"
    with pytest.raises(ValueError, match="another library"):
        repair.engine.undo(result["operation_id"])
    assert repair.world.fake.playlists[road].keys == [other, kept]


@pytest.mark.usefixtures("verified")
def test_a_playlist_changed_since_the_preview_refuses_the_repair(repair: Repair) -> None:
    old, _kept, other = _songs(repair)
    road = repair.world.fake.add_playlist("Road trip", [other, old])
    preview = repair.engine.preview()
    repair.world.fake.playlists[road].keys.append(other)
    with pytest.raises(ValueError, match="changed since the preview"):
        repair.engine.execute(confirmation_id=preview["confirmation_id"])
    assert repair.world.fake.playlists[road].keys == [other, old, other]
    assert [p for c, p in repair.world.fake.requests if c == PLAYLIST_CLEAR] == []


@pytest.mark.usefixtures("verified")
def test_after_a_repair_the_old_entry_waits_for_its_own_confirmed_removal(
    repair: Repair,
) -> None:
    old, kept, other = _songs(repair)
    road = repair.world.fake.add_playlist("Road trip", [other, old])
    result = repair.engine.execute(confirmation_id=repair.engine.preview()["confirmation_id"])
    assert repair.world.fake.playlists[road].keys == [other, kept]
    assert old in repair.world.fake.entries  # the repair itself removes nothing
    waiting = repair.world.engine.waiting()
    assert waiting["change_count"] == 1
    preview = repair.world.engine.preview()
    assert [line["action"] for line in preview["lines"]] == ["carry", "forget"]
    repair.world.engine.send(preview["confirmation_id"])
    assert old not in repair.world.fake.entries and repair.world.fake.entries[kept].plays == 4
    assert result["undo"]["available"]
    assert repair.world.fake.violations == []


@pytest.mark.usefixtures("verified")
def test_a_carried_copy_is_never_carried_twice(
    repair: Repair, monkeypatch: pytest.MonkeyPatch
) -> None:
    old, kept, other = _songs(repair)
    repair.world.fake.add_playlist("Road trip", [other, old])
    # The removal's own follow-up ran before playlist edits were verified: the history went,
    # the place stayed, so the old entry stayed too.
    monkeypatch.setattr(media_server_jriver, "VERIFIED_PLAYLIST_EDIT_BUILDS", frozenset())
    repair.world.remove(("A", "01.mp3"), ("A", "01.flac"))
    repair.world.engine.send(repair.world.engine.preview()["confirmation_id"])
    assert repair.world.fake.entries[kept].plays == 4 and old in repair.world.fake.entries
    monkeypatch.setattr(
        media_server_jriver, "VERIFIED_PLAYLIST_EDIT_BUILDS", frozenset({(34, 0, 31)})
    )
    repair.engine.execute(confirmation_id=repair.engine.preview()["confirmation_id"])
    preview = repair.world.engine.preview()
    assert [line["action"] for line in preview["lines"]] == ["forget"]
    repair.world.engine.send(preview["confirmation_id"])
    assert repair.world.fake.entries[kept].plays == 4 and old not in repair.world.fake.entries
    assert repair.world.fake.violations == []


@pytest.mark.usefixtures("verified")
def test_keep_old_entries_queues_nothing_after_a_repair(tmp_path: Path, fake: FakeMCWS) -> None:
    world, database = _world(tmp_path, fake)  # jriver_old_entries: keep, the default
    try:
        repair = Repair(world)
        old, _kept, other = _songs(repair)
        fake.add_playlist("Road trip", [other, old])
        repair.engine.execute(confirmation_id=repair.engine.preview()["confirmation_id"])
        assert world.engine.waiting()["change_count"] == 0 and old in fake.entries
    finally:
        database.dispose()


@pytest.mark.usefixtures("verified")
def test_a_stopped_repair_continues_at_its_first_unfinished_playlist(repair: Repair) -> None:
    old, kept, other = _songs(repair)
    first = repair.world.fake.add_playlist("First", [old])
    second = repair.world.fake.add_playlist("Second", [other, old])
    preview = repair.engine.preview()
    # Pause once the first playlist is done.
    stopped = repair.engine.execute(
        confirmation_id=preview["confirmation_id"],
        is_cancelled=lambda: repair.world.fake.playlists[first].keys == [kept],
    )
    assert stopped["status"] == "paused"
    assert repair.world.fake.playlists[first].keys == [kept]
    assert repair.world.fake.playlists[second].keys == [other, old]
    # The waiting-changes preview never plans a repair again, nor sends it on its own.
    assert repair.world.engine.preview()["status"] == "no_changes"
    resumed = repair.engine.execute(confirmation_id=preview["confirmation_id"], continuing=True)
    assert resumed["status"] == "completed"
    assert repair.world.fake.playlists[second].keys == [other, kept]
    entries = repair.world.engine.journal.entries_of_kind(KIND)
    assert len(entries) == 1 and entries[0].state == "COMPLETED"
    assert repair.world.fake.violations == []


@pytest.mark.usefixtures("verified")
def test_a_repair_that_stopped_before_its_first_line_changed_nothing(repair: Repair) -> None:
    old, _kept, _other = _songs(repair)
    playlist = repair.world.fake.add_playlist("First", [old])
    preview = repair.engine.preview()
    with pytest.raises(ValueError) as refused:
        repair.engine.execute(confirmation_id=preview["confirmation_id"], continuing=True)
    assert str(refused.value) == "Nothing was changed in JRiver yet. Check the playlists again."
    assert repair.world.fake.playlists[playlist].keys == [old]


@pytest.mark.usefixtures("verified")
def test_the_preview_checks_only_removals_since_the_last_repair_unless_asked(
    repair: Repair,
) -> None:
    old, kept, other = _songs(repair)
    road = repair.world.fake.add_playlist("Road trip", [other, old])
    first = repair.engine.preview()
    assert first["removals"] == "all" and first["removals_note"] is None  # no repair yet
    result = repair.engine.execute(confirmation_id=first["confirmation_id"])
    assert result["status"] == "completed"
    # The old entry's place comes back in JRiver (someone added it again by hand).
    repair.world.fake.playlists[road].keys.append(old)
    since = repair.engine.preview()
    assert since["removals"] == "since_last_repair" and since["status"] == "nothing_to_repair"
    assert "Check all past removals" in since["removals_note"]
    assert repair.world.fake.requests[-1][0] != media_server_jriver.PLAYLIST_FILES
    everything = repair.engine.preview(all_removals=True)
    assert everything["removals"] == "all" and everything["status"] == "ready"
    # The execute plans the same scope as its preview: without all_removals it is refused.
    with pytest.raises(ValueError, match="Nothing to repair"):
        repair.engine.execute(confirmation_id=everything["confirmation_id"])
    repaired = repair.engine.execute(
        confirmation_id=everything["confirmation_id"], all_removals=True
    )
    assert repaired["status"] == "completed"
    assert repair.world.fake.playlists[road].keys == [other, kept]

    # A newer removal is checked by default.
    newer = repair.world.fake.add(repair.world.server_path("A", "02.mp3"))
    repair.world.fake.add(repair.world.server_path("A", "02.flac"))
    repair.world.fake.disk.discard(repair.world.server_path("A", "02.mp3"))
    repair.removed("02.mp3", "02.flac", operation="b" * 32)
    repair.world.fake.playlists[road].keys.append(newer)
    assert repair.engine.preview()["counts"]["stale_entries"] == 1
    assert repair.world.fake.violations == []
