"""An Inbox write journals title and artist as labels. No reader takes the rest for a removal."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from sqlalchemy import select
from tests.unit.application.test_inbox_write import (
    _approve,
    _plan,
    _song,
    _store,
    allowed,  # noqa: F401
)
from tests.unit.application.test_inbox_write_edges import _only_tags

from beatneat.application.activity_feed import field_changes
from beatneat.application.duplicate_copies import TagHistory
from beatneat.application.field_policies import manifest_refusal
from beatneat.application.file_projection import FileProjectionService
from beatneat.application.inbox_write import InboxSong
from beatneat.application.metadata_mutation import MetadataMutationExecutor
from beatneat.application.navidrome_identity import changes_song_identity
from beatneat.application.written_twin import find_written_twin
from beatneat.audio import synthetic_media as fake
from beatneat.audio.wav_media import kept_info_clear
from beatneat.config import UserSettings
from beatneat.db.activity_repository import ActivityRepository
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.tag_editor import TagPatch


def _written(root: Path, song: InboxSong):
    """The song after its Inbox write, with the journal and the original's bytes."""
    (row,) = _plan(root, song)
    assert row.manifest is not None
    store = _store(root)
    original = song.source.path.read_bytes()
    receipt = MetadataMutationExecutor(event_store=store).apply(
        manifest=row.manifest,
        authorization=_approve(store, row.manifest),
        artwork=row.artwork,
    )
    FileProjectionService(session_factory=store.session_factory).project(receipt.operation_id)
    return store.session_factory, receipt.operation_id, original


def _shown(factory, operation: str) -> list[tuple[str, str | None, str | None]]:
    with factory() as session:
        payload = ActivityRepository(session).prepared_payloads([operation])[operation]
    return [(change.field, change.before, change.after) for change in field_changes(payload)]


def test_an_equal_copy_is_not_asked_to_lose_its_album(tmp_path: Path) -> None:
    song = _song(tmp_path)  # its album is Keep
    factory, operation, original = _written(tmp_path, song)
    copy = song.source.path.with_name("again.mp3")
    copy.write_bytes(original)
    with factory.begin() as session:
        about = copy.stat()
        record = InventoryRepository(session).upsert_discovered_file(
            path=copy, size_bytes=about.st_size, modified_time_ns=about.st_mtime_ns, status="ok"
        )
        session.execute(
            InventoryRecordModel.__table__.update()
            .where(InventoryRecordModel.id == record.id)
            .values(album="Keep")
        )
    with factory() as session:
        row = session.scalar(select(InventoryRecordModel).where(InventoryRecordModel.album != ""))
        assert row is not None
        assert find_written_twin(factory, row) is None
    # A duplicate that goes hands on its real tags, never the labels.
    assert TagHistory(factory).written_values(operation) is None


@pytest.mark.parametrize("tags", [True, False])
def test_history_and_undo_name_only_what_was_written(tmp_path: Path, tags: bool) -> None:
    song = _song(tmp_path)
    song = song if tags else replace(song, tags=None)
    factory, operation, _original = _written(tmp_path, song)
    assert _shown(factory, operation) == ([("title", None, "Dawn")] if tags else [])


def test_only_written_fields_move_a_navidrome_song(tmp_path: Path) -> None:
    song = _song(tmp_path)

    def moves(song: InboxSong) -> bool:
        (row,) = _plan(tmp_path, song)
        assert row.manifest is not None
        return changes_song_identity(song.source.path, row.manifest.managed_values)

    assert not moves(replace(song, tags=None))
    assert not moves(_only_tags(song, bpm="128"))
    assert not moves(_only_tags(song, album="Keep"))
    assert moves(_only_tags(song, album="New"))


def test_a_wave_file_keeps_its_older_list_without_a_false_refusal(tmp_path: Path) -> None:
    song = _song(tmp_path, "wav")
    path = song.source.path
    path.unlink()
    fake.write_wav(path, info={"IPRD": "Keep", "IGNR": "Rock"})

    def refusal(song: InboxSong) -> str | None:
        (row,) = _plan(tmp_path, replace(song, riff_info=False))
        assert row.manifest is not None
        return kept_info_clear(path, row.manifest.managed_values)

    assert refusal(_only_tags(song, bpm="128")) is None
    cleared = replace(song, tags=TagPatch.from_mapping({"album": ()}))
    assert "album" in (refusal(cleared) or "")


@pytest.mark.parametrize("policy", ["never_change", "fill_if_empty"])
@pytest.mark.parametrize("held,album", [("Keep", None), ("Keep", "New"), (None, "New")])
def test_a_protected_field_is_judged_by_what_is_written(
    tmp_path: Path, policy: str, held: str | None, album: str | None
) -> None:
    song = _song(tmp_path)
    song = _only_tags(song, bpm="128", **({"album": album} if album else {}))
    (row,) = _plan(tmp_path, song)
    assert row.manifest is not None
    store = _store(tmp_path)
    _approve(store, row.manifest)
    with store.session_factory.begin() as session:
        record = session.scalar(select(InventoryRecordModel))
        assert record is not None
        record.album, record.title, record.artist = held, "Dawn", "Echo"
    refused = manifest_refusal(
        store.session_factory, UserSettings(field_policy_album=policy), row.manifest
    )
    wanted = album is not None and not (policy == "fill_if_empty" and held is None)
    assert (refused is not None) == wanted
