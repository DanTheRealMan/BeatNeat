"""Plex evidence is local, scoped and published only after a complete refresh."""

from __future__ import annotations

from pathlib import Path

from beatneat.automation.duplicate_plex_snapshot import (
    PlexFact,
    PlexFactIdentity,
    PlexFactsScope,
    PlexFactsStore,
)


def test_facts_checkpoint_does_not_replace_the_published_snapshot(tmp_path: Path) -> None:
    store = PlexFactsStore(tmp_path)
    first = PlexFactIdentity(11, "e:/synthetic/first.mp3", 1000, 10)
    second = PlexFactIdentity(22, "e:/synthetic/second.mp3", 2000, 20)
    old_scope = PlexFactsScope("comparison-1", "verified-server", "library", "settings")
    old = store.open_refresh(old_scope)
    old = store.checkpoint(old, (PlexFact(first, "120", "demo:one", 6.0, 5),), 11)
    assert store.facts("settings", (first,)) == {}
    store.publish(old, {first.inventory_id: 2}, {"match-in-playlist"})
    assert store.facts("settings", (first,))[11].playlist_count == 2

    new_scope = PlexFactsScope("comparison-2", "verified-server", "library", "settings")
    staged = store.open_refresh(new_scope)
    staged = store.checkpoint(staged, (PlexFact(second, "180", "demo:two", None, 4),), 22)
    assert store.facts("settings", (second,)) == {}
    assert store.facts("settings", (first,))[11].plays == 5
    reopened = PlexFactsStore(tmp_path)
    continued = reopened.open_refresh(new_scope)
    assert continued.key == staged.key and continued.cursor == 22
    reopened.publish(continued, {}, set())
    assert reopened.facts("settings", (first,)) == {}
    assert reopened.facts("settings", (second,))[22].plays == 4
    assert reopened.facts("different-settings", (second,)) == {}
    moved = PlexFactIdentity(22, "e:/synthetic/renamed.mp3", 2000, 20)
    assert reopened.facts("settings", (moved,)) == {}
    assert reopened.duplicate_groups("settings").comparison_id == "comparison-2"


def test_refresh_resumes_exact_records_and_ignores_wrong_playlist_paths(
    tmp_path: Path, monkeypatch
) -> None:
    from datetime import UTC, datetime
    from typing import Any
    from unittest.mock import Mock

    from beatneat.application.plex_integration import (
        PlexPathMapper,
        PlexPlaylistItem,
        PlexServerStatus,
    )
    from beatneat.automation import duplicate_plex_refresh
    from beatneat.config import AppPaths, UserSettings
    from beatneat.db.engine import create_database, create_session_factory
    from beatneat.db.inventory_scope import normalize_path
    from beatneat.db.models import InventoryRecordModel
    from beatneat.domain.plex_user_data import PlexUserData

    monkeypatch.setattr(duplicate_plex_refresh, "_CHUNK", 2)
    paths = AppPaths.from_base(tmp_path / "app")
    music = tmp_path / "music"
    settings = UserSettings(
        plex_enabled=True,
        plex_server_url="http://127.0.0.1:32400",
        plex_library_key="1",
        plex_credential_ref="keyring:synthetic-test-only/fake-reference",
        plex_windows_root=str(music),
        plex_server_root="/music",
    )
    synthetic = [music / f"{i}.mp3" for i in range(1, 4)]
    mapper = PlexPathMapper(str(music), "/music")
    engine = create_database(tmp_path / "inventory.sqlite3")
    factory = create_session_factory(engine)
    groups = []
    with factory.begin() as session:
        for index, path in enumerate(synthetic, 1):
            session.add(
                InventoryRecordModel(
                    id=index,
                    path=str(path),
                    normalized_path=normalize_path(path),
                    filename=path.name,
                    size_bytes=1000 + index,
                    modified_time_ns=3000 + index,
                    status="ok",
                    discovered_at=datetime.now(UTC),
                )
            )
            groups.append(
                {
                    "group_id": f"demo-group-{index}",
                    "members": [
                        {
                            "record_id": index,
                            "path": str(path),
                            "size_bytes": 1000 + index,
                            "modified_time_ns": 3000 + index,
                        },
                    ],
                }
            )

    class FakePlex:
        def status(self) -> PlexServerStatus:
            return PlexServerStatus("Demo server", "1", "fake-server-machine", True)

        def list_tracks_for_paths(self, library: str, *, path_titles, allow_catalog_fallback):
            assert library == "1" and allow_catalog_fallback is False
            return [
                Mock(
                    rating_key=str(100 + index),
                    file_paths=(mapper.to_plex(str(path)),),
                    file_path=mapper.to_plex(str(path)),
                )
                for index, path in enumerate(synthetic, 1)
                if mapper.to_plex(str(path)) in path_titles
            ]

        def read_user_data_with_parts(
            self, keys: list[str]
        ) -> list[tuple[PlexUserData, tuple[str, ...]]]:
            requested.append(tuple(keys))
            return [
                (
                    PlexUserData(
                        rating_key=key,
                        guid=f"demo:{key}",
                        user_rating=7.5 if key == "101" else None,
                        view_count=4,
                    ),
                    (mapper.to_plex(str(synthetic[int(key) - 101])),),
                )
                for key in keys
            ]

        def list_static_audio_playlists(self) -> tuple[Any, ...]:
            return (Mock(rating_key="50", smart=False), Mock(rating_key="60", smart=False))

        def list_playlist_items(self, rating_key: str) -> tuple[PlexPlaylistItem, ...]:
            playlist_requests.append(rating_key)
            if rating_key == "60":
                return ()
            assert rating_key == "50"
            return (
                PlexPlaylistItem(1, "102", "demo:102", None, None, ("/music/wrong-file.mp3",)),
                PlexPlaylistItem(
                    3, "102", "wrong-guid", None, None, (mapper.to_plex(str(synthetic[1])),)
                ),
                PlexPlaylistItem(
                    2, "103", "demo:103", None, None, (mapper.to_plex(str(synthetic[2])),)
                ),
            )

    requested: list[tuple[str, ...]] = []
    playlist_requests: list[str] = []
    fake = FakePlex()
    service = Mock(paths=paths, session_factory=factory)
    service.audit_duplicate_copies.return_value = {
        "comparison_id": "demo",
        "stale": False,
        "items": groups,
        "next_offset": None,
    }
    service._settings.return_value = settings
    service._configured_plex.return_value = (settings, fake, mapper)
    service.derived_writes_allowed.return_value = True
    captured: list[int] = []
    try:
        first = duplicate_plex_refresh.refresh_duplicate_plex_facts(
            service,
            "demo",
            progress=lambda done, *_args: captured.append(done),
            is_cancelled=lambda: bool(captured and captured[-1] >= 2),
        )
        assert first["stopped"] is True
        configuration = duplicate_plex_refresh.configuration_key(settings)
        assert configuration is not None
        store = PlexFactsStore(paths.cache_dir)
        assert store.duplicate_groups(configuration).observed_at is None
        captured.clear()
        second = duplicate_plex_refresh.refresh_duplicate_plex_facts(
            service,
            "demo",
            progress=lambda done, *_args: captured.append(done),
            is_cancelled=lambda: bool(captured and captured[-1] >= 4),
        )
        assert second["stopped"] is True
        assert playlist_requests == ["50"]
        assert store.duplicate_groups(configuration).observed_at is None
        third = duplicate_plex_refresh.refresh_duplicate_plex_facts(service, "demo")
        assert third["stopped"] is False
        assert playlist_requests == ["50", "60"]
        assert requested == [("101", "102"), ("103",)]
        marked = store.duplicate_groups(configuration)
        assert marked.group_ids == {"demo-group-1", "demo-group-3"}
        import pytest

        service.derived_writes_allowed.return_value = False
        with pytest.raises(ValueError, match="active database writer"):
            duplicate_plex_refresh.refresh_duplicate_plex_facts(service, "demo")
        service.derived_writes_allowed.return_value = True
        service.audit_duplicate_copies.return_value["stale"] = True
        with pytest.raises(ValueError, match="Compare copies again"):
            duplicate_plex_refresh.refresh_duplicate_plex_facts(service, "demo")
        assert store.duplicate_groups(configuration) == marked
    finally:
        engine.dispose()
