"""A Duplicates removal never waits for JRiver or Kodi, in either update mode (0.8.64, T1018).

JRiver never blocks Duplicates, and the same holds for Kodi. Under On
request and under With each Apply, the removal returns without a single call to the server, and
its follow-ups are queued for later.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest
from tests.fake_kodi import FakeKodi
from tests.fake_mcws import FakeMCWS
from tests.unit.application import test_jriver_removed_copies as jriver
from tests.unit.application import test_kodi_removed_copies as kodi
from tests.unit.automation.test_media_server_operations import FakeRefresh

from beatneat.automation.jriver_operations import JRiverOperations
from beatneat.automation.kodi_operations import KodiOperations
from beatneat.automation.media_server_operations import MediaServerOperations
from beatneat.automation.service import AutomationService
from beatneat.config import UserSettings
from beatneat.providers import media_server_jriver

pytestmark = pytest.mark.allow_loopback
MODES = ["on_request", "with_apply"]


@pytest.fixture
def jriver_world(
    tmp_path: Path, jriver_verified_fake_build: None, monkeypatch: pytest.MonkeyPatch
) -> Iterator[jriver.World]:
    build = frozenset({(34, 0, 31)})
    monkeypatch.setattr(media_server_jriver, "VERIFIED_PLAYLIST_EDIT_BUILDS", build)
    monkeypatch.setattr(media_server_jriver, "VERIFIED_DELETE_BUILDS", build)
    fake = FakeMCWS().start()
    world, database = jriver._world(tmp_path, fake)
    try:
        yield world
    finally:
        fake.close()
        database.dispose()


@pytest.fixture
def kodi_world(tmp_path: Path) -> Iterator[kodi.World]:
    fake = FakeKodi().start()
    world = kodi._world(tmp_path, [fake])
    try:
        yield world
    finally:
        fake.close()
        world._database.dispose()


def _remove(operations: MediaServerOperations, receipt: str, old: str) -> dict:
    client = SimpleNamespace(
        media_server_operations=operations,
        _settings=lambda: SimpleNamespace(full_auto_recovery_response="pause"),
        _duplicate_copies=lambda: SimpleNamespace(execute=lambda **_kw: {"operation_id": receipt}),
    )
    return AutomationService.execute_duplicate_copies_removal(
        client, paths=[Path(old)], confirmation_id="e" * 32
    )


@pytest.mark.parametrize("mode", MODES)
def test_a_duplicates_removal_returns_without_calling_jriver(
    jriver_world: jriver.World, tmp_path: Path, mode: str
) -> None:
    world = jriver_world
    world.settings["jriver_update_mode"] = mode
    _, kept = jriver._two_copies(world)
    old = world.local_path(*jriver.SONG)
    world.removals[(jriver.RECEIPT, old)] = {
        "kept_path": world.local_path(*jriver.FLAC),
        "playlist_target": world.local_path(*jriver.FLAC),
        "destination": "managed_recovery",
    }
    world.fake.disk.discard(world.server_path(*jriver.SONG))
    operations = JRiverOperations(
        world.engine._factory,
        lambda: UserSettings.model_validate(world.settings),
        health_data_directory=tmp_path,
        follow_up=world.engine,
    )
    refresh = MediaServerOperations(
        FakeRefresh(),
        lambda receipt: [(old, "deleted")] if receipt == jriver.RECEIPT else [],
        jriver=operations,
    )
    result = _remove(refresh, jriver.RECEIPT, old)
    assert result["media_server_refresh"]["receipt_count"] == 1
    assert (len(world.fake.requests), world.fake.entries[kept].plays) == (0, 2)
    assert world.engine.preview()["lines"], "the follow-up is queued for later"


@pytest.mark.parametrize("mode", MODES)
def test_a_duplicates_removal_returns_without_calling_kodi(
    kodi_world: kodi.World, tmp_path: Path, mode: str
) -> None:
    world = kodi_world
    world.settings["kodi_update_mode"] = mode
    kodi._two_copies(world)
    old = world.local_path(*kodi.REMOVED)
    kept = world.local_path(*kodi.KEPT)
    world.removals[(kodi.RECEIPT, old)] = {
        "kept_path": kept,
        "playlist_target": kept,
        "destination": "managed_recovery",
    }
    world.library.disk.pop(world.server_path(*kodi.REMOVED))
    operations = KodiOperations(
        world.engine._factory,
        lambda: UserSettings.model_validate(world.settings),
        health_data_directory=tmp_path,
        follow_up=world.engine,
    )
    refresh = MediaServerOperations(
        FakeRefresh(),
        lambda receipt: [(old, "deleted")] if receipt == kodi.RECEIPT else [],
        kodi=operations,
    )
    result = _remove(refresh, kodi.RECEIPT, old)
    assert result["media_server_refresh"]["receipt_count"] == 1
    assert world.fake.requests == []
    assert world.engine.preview()["lines"], "the follow-up is queued for later"


def test_a_restore_under_with_each_apply_also_sends_the_queued_removals(
    jriver_world: jriver.World, tmp_path: Path
) -> None:
    """T1018s: a removal only queues; the next write that sends (here a Duplicates restore of an
    unrelated copy) previews and sends every waiting change, the queued carry included."""

    world = jriver_world
    world.settings["jriver_update_mode"] = "with_apply"
    _, kept = jriver._two_copies(world)
    old = world.local_path(*jriver.SONG)
    world.removals[(jriver.RECEIPT, old)] = {
        "kept_path": world.local_path(*jriver.FLAC),
        "playlist_target": world.local_path(*jriver.FLAC),
        "destination": "managed_recovery",
    }
    world.fake.disk.discard(world.server_path(*jriver.SONG))
    other = world.local_path("B", "Other.mp3")
    world.restores[(jriver.RESTORE_RECEIPT, other)] = "f" * 32  # a removal never carried
    world.exists.add(other)
    world.fake.add(world.server_path("B", "Other.mp3"))
    receipts = {jriver.RECEIPT: [(old, "deleted")], jriver.RESTORE_RECEIPT: [(other, "created")]}
    operations = JRiverOperations(
        world.engine._factory,
        lambda: UserSettings.model_validate(world.settings),
        health_data_directory=tmp_path,
        follow_up=world.engine,
    )
    client = SimpleNamespace(
        _settings=lambda: SimpleNamespace(full_auto_recovery_response="pause"),
        media_server_operations=MediaServerOperations(
            FakeRefresh(), lambda receipt: receipts.get(receipt, []), jriver=operations
        ),
        _duplicate_copies=lambda: SimpleNamespace(
            execute=lambda **_kw: {"operation_id": jriver.RECEIPT},
            restore=lambda _run_id, **_kw: {"operation_id": jriver.RESTORE_RECEIPT},
        ),
    )
    AutomationService.execute_duplicate_copies_removal(
        client, paths=[Path(old)], confirmation_id="e" * 32
    )
    assert (len(world.fake.requests), world.fake.entries[kept].plays) == (0, 2)
    AutomationService.restore_duplicate_copies(client, "r" * 32)
    assert world.fake.entries[kept].plays == 12
