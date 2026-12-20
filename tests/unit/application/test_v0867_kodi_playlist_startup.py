"""An interrupted Kodi playlist repair cannot leave its playlist missing on restart."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from beatneat.application import playlist_file_transactions as swaps
from beatneat.application.activity_feed import read_activity
from beatneat.application.kodi_playlist_repair import (
    apply_kodi_playlist_repair,
    preview_kodi_playlist_repair,
    saved_kodi_playlist_source,
)
from beatneat.application.media_server_settings import KodiConnection, NetworkPathMapping
from beatneat.application.metadata_mutation import MetadataMutationError
from beatneat.application.pending_file_recovery import retry_file_recovery, waiting_changes
from beatneat.application.playlist_catch_up import (
    CatchUpPlan,
    apply_confirmed_playlist_plan,
    undo_catch_up,
)
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.inventory_path_history import record_path_left
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import RootRepository, normalize_path
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.scope import ScanRoot

_BEFORE = b"#EXTM3U\r\nsmb://kodi.invalid/Music/Old.mp3\r\n"
_AFTER = _BEFORE.replace(b"Old.mp3", b"New.mp3")


class PowerCut(BaseException):
    """Nothing after retirement can perform ordinary error handling."""


def _cut(
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    undo: bool = False,
    before_retire: list[CatchUpPlan] | None = None,
) -> Path:
    music = root / "Music"
    music.mkdir()
    track = music / "New.mp3"
    track.write_bytes(b"synthetic song")
    folder = root / "Playlists"
    folder.mkdir()
    playlist = folder / "Evening.m3u8"
    playlist.write_bytes(_BEFORE)
    settings = UserSettings(
        backup_directory=str(root / "Recovery"),
        media_server_kodi=[
            KodiConnection(
                enabled=True,
                name="Den",
                mappings=(
                    NetworkPathMapping(
                        local_root=str(music), server_root="smb://kodi.invalid/Music"
                    ),
                ),
                playlist_folder=str(folder),
            )
        ],
    )
    engine = create_database(root / "test.sqlite3")
    factory = create_session_factory(engine)
    try:
        with factory.begin() as session:
            UserSettingsRepository(session).save(settings)
            RootRepository(session).upsert_root(ScanRoot(music), available=True)
            session.add(
                InventoryRecordModel(
                    id=1,
                    path=str(track),
                    normalized_path=normalize_path(track),
                    filename=track.name,
                    size_bytes=track.stat().st_size,
                    modified_time_ns=track.stat().st_mtime_ns,
                    status="ok",
                    discovered_at=datetime.now(UTC),
                )
            )
            session.flush()
            record_path_left(session, inventory_record_id=1, path=music / "Old.mp3", reason="apply")
        source = saved_kodi_playlist_source(settings, "Den")
        plan = preview_kodi_playlist_repair(factory, source)
        confirmation = plan.confirmation_id
        assert confirmation
        if undo:
            change = apply_kodi_playlist_repair(factory, "Den", confirmation)
            assert playlist.read_bytes() == _AFTER

        retire = swaps._retire

        def stop(snapshot: Any, operation_id: str) -> None:
            if before_retire is not None and snapshot.identity.path == playlist:
                before_retire.append(plan)
                raise PowerCut
            retire(snapshot, operation_id)
            if snapshot.identity.path == playlist:
                raise PowerCut

        with monkeypatch.context() as patch:
            patch.setattr(swaps, "_retire", stop)
            with pytest.raises(PowerCut):
                if undo:
                    undo_catch_up(factory, settings, change.operation_id)
                else:
                    apply_kodi_playlist_repair(factory, "Den", confirmation)
        assert playlist.exists() == (before_retire is not None)
        return playlist
    finally:
        engine.dispose()


def _restart(root: Path) -> SessionFactory:
    factory = create_session_factory(create_database(root / "test.sqlite3"))
    recover_media_transactions(factory)
    return factory


@pytest.mark.parametrize("undo", [False, True])
def test_start_recovers_the_vacant_kodi_playlist(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, undo: bool
) -> None:
    path = _cut(tmp_path, monkeypatch, undo=undo)
    factory = _restart(tmp_path)
    assert path.read_bytes() == _BEFORE
    rows = [row for row in read_activity(factory).entries if "playlist" in row.title.lower()]
    assert rows and all(row.outcome != "running" for row in rows)
    assert not waiting_changes(factory)
    assert list(path.parent.iterdir()) == [path]
    path.unlink()
    recover_media_transactions(factory)
    assert not path.exists()  # A later removal belongs to the person.


def test_a_disconnected_kodi_playlist_is_named_until_it_can_be_put_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _cut(tmp_path, monkeypatch)
    away = tmp_path / "offline"
    path.parent.rename(away)
    factory = _restart(tmp_path)
    assert not path.parent.exists()
    [waiting] = waiting_changes(factory)
    assert path.name in waiting.song and not waiting.can_mark
    assert all(row.outcome != "running" for row in read_activity(factory).entries)
    with factory() as session:
        settings = UserSettingsRepository(session).load()
    plan = preview_kodi_playlist_repair(factory, saved_kodi_playlist_source(settings, "Den"))
    assert path.name in str(plan.document()) and "Activity" in str(plan.document())
    away.rename(path.parent)
    retry_file_recovery(factory, waiting.operation_id)
    assert path.read_bytes() == _BEFORE
    assert not waiting_changes(factory)


def test_a_returned_playlist_stays_off_limits_until_its_interrupted_change_settles(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plans: list[CatchUpPlan] = []
    path = _cut(tmp_path, monkeypatch, before_retire=plans)
    factory = create_session_factory(create_database(tmp_path / "test.sqlite3"))
    try:
        with factory() as session:
            settings = UserSettingsRepository(session).load()
        source = saved_kodi_playlist_source(settings, "Den")
        [approved] = plans
        assert approved.confirmation_id
        away = tmp_path / "offline"
        path.parent.rename(away)
        recover_media_transactions(factory)
        [waiting] = waiting_changes(factory)
        away.rename(path.parent)
        # The approved original is back, unchanged. Even a trusted plan must check the hold.
        with pytest.raises(MetadataMutationError, match=r"Evening.*waiting"):
            apply_confirmed_playlist_plan(
                factory, approved.confirmation_id, lambda: (settings, approved)
            )
        other = path.with_name("Morning.m3u8")
        other.write_bytes(_BEFORE)
        plan = preview_kodi_playlist_repair(factory, source)
        assert [edit.path for edit in plan.edits] == [other]
        assert plan.confirmation_id
        apply_kodi_playlist_repair(factory, "Den", plan.confirmation_id)
        assert other.read_bytes() == _AFTER and path.read_bytes() == _BEFORE
        assert retry_file_recovery(factory, waiting.operation_id)["outcome"] == "rolled_back"
        again = preview_kodi_playlist_repair(factory, source)
        assert again.confirmation_id
        apply_kodi_playlist_repair(factory, "Den", again.confirmation_id)
        assert path.read_bytes() == _AFTER
    finally:
        factory.kw["bind"].dispose()


def test_a_second_undo_cannot_supersede_an_interrupted_playlist_undo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _cut(tmp_path, monkeypatch, undo=True, before_retire=[])
    away = tmp_path / "offline"
    path.parent.rename(away)
    factory = _restart(tmp_path)
    try:
        [waiting] = waiting_changes(factory)
        away.rename(path.parent)
        with factory() as session:
            settings = UserSettingsRepository(session).load()
        with pytest.raises(ValueError, match=r"Evening.*waiting"):
            undo_catch_up(factory, settings, waiting.operation_id)
        assert path.read_bytes() == _AFTER
        assert retry_file_recovery(factory, waiting.operation_id)["outcome"] == "committed"
        undo_catch_up(factory, settings, waiting.operation_id)
        assert path.read_bytes() == _BEFORE
    finally:
        factory.kw["bind"].dispose()


def test_start_leaves_a_later_playlist_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _cut(tmp_path, monkeypatch)
    path.write_bytes(b"later")
    factory = _restart(tmp_path)
    assert path.read_bytes() == b"later"
    assert all(row.outcome != "running" for row in read_activity(factory).entries)
    path.unlink()
    recover_media_transactions(factory)
    assert not path.exists()


def test_a_second_cut_after_publication_finishes_without_replacing_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _cut(tmp_path, monkeypatch)
    publish = swaps.publish_playlist_stage

    def stop_after_publish(stage: Any, target: Path) -> None:
        publish(stage, target)
        raise PowerCut

    with monkeypatch.context() as patch:
        patch.setattr(swaps, "publish_playlist_stage", stop_after_publish)
        with pytest.raises(PowerCut):
            _restart(tmp_path)
    assert path.read_bytes() == _BEFORE
    identity = path.stat().st_ino
    factory = _restart(tmp_path)
    assert path.stat().st_ino == identity and path.read_bytes() == _BEFORE
    assert all(row.outcome != "running" for row in read_activity(factory).entries)


@pytest.mark.parametrize("alter", ["stage", "receipt", "backup"])
def test_recovery_cannot_use_substituted_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, alter: str
) -> None:
    import json

    from beatneat.application.playlist_catch_up import RECEIPT_NAME

    path = _cut(tmp_path, monkeypatch)
    [receipt] = (tmp_path / "Recovery" / "playlist-catch-up").glob("*/" + RECEIPT_NAME)
    record = json.loads(receipt.read_text(encoding="utf-8"))
    member = record["playlists"][0]
    if alter == "receipt":
        member["old_places"] = ["not the original receipt"]
        receipt.write_text(json.dumps(record), encoding="utf-8")
    elif alter == "backup":
        Path(member["backup"]).write_bytes(b"different backup")
    else:
        next(path.parent.iterdir()).write_bytes(b"different stage")
    factory = _restart(tmp_path)
    assert not path.exists()
    assert len(list(path.parent.iterdir())) == 2
    assert all(row.outcome != "running" for row in read_activity(factory).entries)


def test_repaired_kodi_playlists_are_named_as_repairs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _cut(tmp_path, monkeypatch)
    factory = _restart(tmp_path)
    with factory() as session:
        source = saved_kodi_playlist_source(UserSettingsRepository(session).load(), "Den")
    plan = preview_kodi_playlist_repair(factory, source)
    assert plan.confirmation_id
    result = apply_kodi_playlist_repair(factory, "Den", plan.confirmation_id)
    assert path.read_bytes() == _AFTER
    assert result.message.startswith("Repaired 1 Kodi playlist")
    [row] = [r for r in read_activity(factory).entries if result.operation_id in r.operation_ids]
    assert row.title == "Repaired 1 Kodi playlist"
