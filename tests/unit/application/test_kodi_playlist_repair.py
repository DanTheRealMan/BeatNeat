"""Read Kodi playlist repairs from current inventory and exact path history."""

from __future__ import annotations

import os
from codecs import BOM_UTF8
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from beatneat.application import playlist_file_transactions
from beatneat.application.kodi_playlist_repair import (
    apply_kodi_playlist_repair,
    preview_kodi_playlist_repair,
)
from beatneat.application.kodi_playlists import KodiPlaylistForm, KodiPlaylistSource
from beatneat.application.media_server_settings import KodiConnection, NetworkPathMapping
from beatneat.application.playlist_catch_up import CatchUpStopped, undo_catch_up
from beatneat.application.playlist_file_updates import playlist_replacement_data
from beatneat.automation.api import create_api_app
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.inventory_path_history import record_path_left
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import RootRepository, normalize_path
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.scope import ScanRoot


# Windows uses a loopback socket pair for TestClient's event loop. ASGI requests stay in process.
@pytest.mark.allow_loopback
def test_preview_repairs_only_unique_current_moves_and_preserves_every_other_byte(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    music = tmp_path / "Music"
    music.mkdir()
    folder = tmp_path / "Kodi playlists"
    folder.mkdir()
    source = KodiPlaylistSource(
        KodiPlaylistForm(
            "Living room",
            (
                NetworkPathMapping(
                    local_root=str(music),
                    server_root="smb://kodi.invalid/Music",
                ),
            ),
        ),
        folder,
    )
    database = tmp_path / "synthetic.sqlite3"
    engine = create_database(database)
    factory = create_session_factory(engine)
    with factory.begin() as session:
        RootRepository(session).upsert_root(ScanRoot(music), available=True)
        for identifier, name, previous in (
            (1, "New.mp3", "Old.mp3"),
            (2, "One.mp3", "Ambiguous.mp3"),
            (3, "Two.mp3", "Ambiguous.mp3"),
            (4, "Present.mp3", None),
        ):
            path = music / name
            path.write_bytes(b"synthetic audio")
            identity = path.stat()
            session.add(
                InventoryRecordModel(
                    id=identifier,
                    path=str(path),
                    normalized_path=normalize_path(path),
                    filename=path.name,
                    size_bytes=identity.st_size,
                    modified_time_ns=identity.st_mtime_ns,
                    status="ok",
                    discovered_at=datetime.now(UTC),
                )
            )
            session.flush()
            if previous:
                record_path_left(
                    session,
                    inventory_record_id=identifier,
                    path=str(music / previous),
                    reason="apply",
                )

    prefix = b"smb://KODI.invalid/Music/"
    old = prefix + b"Old.mp3"
    new = prefix + b"New.mp3"
    audio = folder / "Night.m3u8"
    original = (
        BOM_UTF8
        + b"#EXTM3U\r\n# keep this comment\n"
        + old
        + b"\r\n"
        + prefix
        + b"Ambiguous.mp3\n"
        + prefix
        + b"Missing.mp3\r\n"
        + prefix
        + b"Present.mp3\n"
        + b"https://outside.invalid/stream.mp3\n"
        + old
    )
    audio.write_bytes(original)
    protected = folder / "Private.m3u"
    private = old + b"\nsmb://synthetic-user:synthetic-password@kodi.invalid/Music/Old.mp3\n"
    protected.write_bytes(private)
    smart = folder / "Criteria.xsp"
    smart.write_text("<smartplaylist/>", encoding="utf-8")
    plan = preview_kodi_playlist_repair(factory, source)
    assert plan.confirmation_id
    [edit] = plan.edits
    assert edit.path == audio
    assert [(entry.line, entry.before, entry.after) for entry in edit.entries] == [
        (3, old.decode(), new.decode()),
        (8, old.decode(), new.decode()),
    ]
    assert playlist_replacement_data(edit, plan.changes) == original.replace(old, new)
    assert audio.read_bytes() == original and protected.read_bytes() == private
    details = str(plan.document())
    assert "ambiguous" in details.lower()
    assert "Missing.mp3" in details
    assert "outside the mapped" in details
    assert "Criteria.xsp" in details and "unsupported" in details.lower()
    assert "Private.m3u" in details and "password" in details
    assert "synthetic-user" not in details and "synthetic-password" not in details

    # The same byte-for-byte playlist can lose its repair proof after preview.
    target = music / "New.mp3"
    target_meta = target.stat()
    target.write_bytes(b"replacement with different bytes and size")
    changed = preview_kodi_playlist_repair(factory, source)
    assert not changed.edits and changed.confirmation_id is None
    assert audio.read_bytes() == original

    recovery = tmp_path / "Recovery"
    settings = UserSettings(
        backup_directory=str(recovery),
        media_server_kodi=[
            KodiConnection(
                enabled=True,
                name=source.name,
                mappings=source.form.mappings,
                playlist_folder=str(folder),
            ),
        ],
    )
    with factory.begin() as session:
        UserSettingsRepository(session).save(settings)

    with pytest.raises(ValueError, match="preview"):
        apply_kodi_playlist_repair(factory, source.name, plan.confirmation_id)
    assert audio.read_bytes() == original and not recovery.exists()

    target.write_bytes(b"synthetic audio")
    os.utime(target, ns=(target_meta.st_atime_ns, target_meta.st_mtime_ns))
    refreshed = preview_kodi_playlist_repair(factory, source)
    assert refreshed.confirmation_id is not None
    audio.write_bytes(original + b"\n# added after preview")
    with pytest.raises(ValueError, match="preview"):
        apply_kodi_playlist_repair(factory, source.name, refreshed.confirmation_id)
    assert audio.read_bytes() == original + b"\n# added after preview"
    assert not recovery.exists()
    audio.write_bytes(original)

    refreshed = preview_kodi_playlist_repair(factory, source)
    assert refreshed.confirmation_id is not None
    publish = playlist_file_transactions.publish_playlist_swap
    for after_publication in (False, True):

        def fail_publish(swap, operation_id, after=after_publication):
            if after:
                publish(swap, operation_id)
            raise OSError("synthetic publication fault")

        with monkeypatch.context() as fault:
            fault.setattr(playlist_file_transactions, "publish_playlist_swap", fail_publish)
            with pytest.raises(CatchUpStopped, match="synthetic publication fault") as stopped:
                apply_kodi_playlist_repair(factory, source.name, refreshed.confirmation_id)
        assert not stopped.value.result.changed
        assert audio.read_bytes() == original
        refreshed = preview_kodi_playlist_repair(factory, source)
        assert refreshed.confirmation_id is not None

    applied = apply_kodi_playlist_repair(factory, source.name, refreshed.confirmation_id)
    expected = original.replace(old, new)
    assert audio.read_bytes() == expected
    assert applied.changed == (audio,)
    assert len(applied.backups) == 1 and applied.backups[0].read_bytes() == original
    assert protected.read_bytes() == private and smart.read_bytes() == b"<smartplaylist/>"

    published = audio.stat()
    audio.write_bytes(expected + b"\n# added after Apply")
    with pytest.raises(ValueError, match=r"changed|edited"):
        undo_catch_up(factory, settings, applied.operation_id)
    assert audio.read_bytes() == expected + b"\n# added after Apply"
    audio.write_bytes(expected)
    os.utime(audio, ns=(published.st_atime_ns, published.st_mtime_ns))
    assert undo_catch_up(factory, settings, applied.operation_id).restored == (audio,)
    assert audio.read_bytes() == original

    paths = AppPaths(tmp_path, tmp_path / "cache", tmp_path / "logs", database)
    service = AutomationService(paths=paths, engine=engine, session_factory=factory)
    app = create_api_app(service, api_token="synthetic-test-bearer")
    base = "/v1/media-servers/kodi/playlists/repair"
    with TestClient(app, headers={"Authorization": "Bearer synthetic-test-bearer"}) as client:
        reply = client.post(f"{base}/preview", json={"device": source.name})
        assert reply.status_code == 200, reply.text
        proof = reply.json()
        assert proof["device"] == source.name and proof["folder"] == str(folder)
        assert proof["mappings"][0]["server_root"] == "smb://kodi.invalid/Music"
        committed = client.post(
            f"{base}/execute",
            json={"device": source.name, "confirmation_id": proof["confirmation_id"]},
        )
        assert committed.status_code == 200, committed.text
        result = committed.json()
        assert result["changed"] == [str(audio)]
        assert result["operation_id"] == result["undo_operation_id"]
        assert audio.read_bytes() == expected
        reverted = client.post(
            "/v1/library/playlists/catch-up/undo",
            json={"operation_id": result["undo_operation_id"]},
        )
        assert reverted.status_code == 200, reverted.text
        assert reverted.json()["restored"] == [str(audio)]
    assert audio.read_bytes() == original


def test_a_playlist_folder_that_is_away_at_apply_is_said_as_such(tmp_path: Path) -> None:
    """0.9.9: the folder can't be read, so nobody can say that the playlists changed."""

    music = tmp_path / "Music"
    music.mkdir()
    settings = UserSettings(
        media_server_kodi=[
            KodiConnection(
                enabled=True,
                name="Den",
                mappings=(
                    NetworkPathMapping(
                        local_root=str(music), server_root="smb://kodi.invalid/Music"
                    ),
                ),
                playlist_folder=str(tmp_path / "Away"),
            )
        ],
    )
    engine = create_database(tmp_path / "synthetic.sqlite3")
    try:
        factory = create_session_factory(engine)
        with factory.begin() as session:
            UserSettingsRepository(session).save(settings)
        with pytest.raises(ValueError, match=r"Nothing was changed\.$") as refused:
            apply_kodi_playlist_repair(factory, "Den", "a" * 64)
        assert "changed since" not in str(refused.value)
    finally:
        engine.dispose()
