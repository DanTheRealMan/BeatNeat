"""0.8.20: a Plex sync's confirmation binds what changes, not how Plex found it.

Example: the desktop ran a sync's preview and its execute on two services. The
execute recomputed the preview; its comparison found the just-written track by the identity the
preview had cached (``cached_rating_key``) instead of by its path (``exact_path``), the
confirmation ID differed and the execute refused before anything reached Plex. The ID now leaves
``match_strategy`` out (``_plex_confirmation_scope``) and still binds the Plex item
(``rating_key``) and the changes. Synthetic MP3 files, a temporary database and a
transport-level fake Plex only.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from tests.unit.automation.plex_fakes import UpdatingPlex as FakePlex
from tests.unit.automation.test_v0782_plex_check import _mp3

from beatneat.application.plex_integration import PlexClient, PlexPathMapper
from beatneat.automation.service import AutomationService, _plex_confirmation_scope
from beatneat.config import AppPaths


def _open(
    base: Path, music: Path, plex: FakePlex, monkeypatch: pytest.MonkeyPatch
) -> AutomationService:
    service = AutomationService.open(AppPaths.from_base(base))
    client = PlexClient("http://127.0.0.1:32400", transport=plex)
    mapper = PlexPathMapper(str(music), "/music")
    monkeypatch.setattr(
        service, "_configured_plex", lambda **_kwargs: (service._settings(), client, mapper)
    )
    return service


@pytest.fixture
def setup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[Path, Path, FakePlex, list[AutomationService]]]:
    music = tmp_path / "Music"
    track = _mp3(music / "Coldplay - Talk.mp3", title="Talk", artist="Coldplay", album="X&Y")
    plex = FakePlex()
    plex.artist("10", "Coldplay")
    plex.album("20", "Old Album", "10")
    plex.track("30", ["/music/Coldplay - Talk.mp3"], title="Old Title", album_key="20")
    first = _open(tmp_path / "app", music, plex, monkeypatch)
    first.update_settings(
        {
            "plex_enabled": True,
            "plex_library_key": "1",
            "plex_windows_root": str(music),
            "plex_server_root": "/music",
        }
    )
    first.add_root(music)
    first.scan(roots=[music])
    services = [first]
    try:
        yield tmp_path, track, plex, services
    finally:
        for service in services:
            service.close()


def test_a_second_service_finds_the_track_by_its_cached_identity_and_still_confirms(
    setup: tuple[Path, Path, FakePlex, list[AutomationService]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base, track, plex, services = setup
    preview = services[0].preview_plex_sync([track], scan_required=False)
    assert preview["preview"]["comparisons"][0]["match_strategy"] == "exact_path"
    services[0].flush_plex_path_identity_cache()

    # The desktop's execute used to run on a new service: its comparison finds the item by the
    # identity the first one cached.
    second = _open(base / "app", base / "Music", plex, monkeypatch)
    services.append(second)
    again = second.preview_plex_sync([track], scan_required=False)

    assert again["preview"]["comparisons"][0]["match_strategy"] == "cached_rating_key"
    assert again["confirmation_id"] == preview["confirmation_id"]
    result = second.execute_plex_sync(
        [track], confirmation_id=preview["confirmation_id"], scan_required=False
    )
    assert result["metadata_update_count"] >= 1
    assert plex.queries("PUT ") and "id=30" in plex.queries("PUT ")[0]


def test_a_different_plex_item_with_the_same_changes_is_refused(
    setup: tuple[Path, Path, FakePlex, list[AutomationService]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base, track, plex, services = setup
    preview = services[0].preview_plex_sync([track], scan_required=False)
    item = preview["preview"]["comparisons"][0]
    assert item["rating_key"] == "30"

    # Plex re-adds the same file as a new item: same path, same values, another rating key.
    del plex.tracks["30"]
    plex.track("31", ["/music/Coldplay - Talk.mp3"], title="Old Title", album_key="20")
    second = _open(base / "app2", base / "Music", plex, monkeypatch)
    services.append(second)
    monkeypatch.setattr(second, "_settings", services[0]._settings)
    monkeypatch.setattr(second, "session_factory", services[0].session_factory)
    again = second.preview_plex_sync([track], scan_required=False)
    moved = again["preview"]["comparisons"][0]

    assert moved["rating_key"] == "31"
    assert moved["differences"] == item["differences"]
    assert again["confirmation_id"] != preview["confirmation_id"]
    with pytest.raises(ValueError, match="does not match the current exact preview"):
        second.execute_plex_sync(
            [track], confirmation_id=preview["confirmation_id"], scan_required=False
        )
    assert not plex.queries("PUT ")


def test_the_bound_scope_drops_only_the_match_strategy() -> None:
    scope = {
        "library_key": "1",
        "comparisons": [
            {
                "source_path": "M:/a.mp3",
                "rating_key": "30",
                "status": "different",
                "differences": {"title": ["New", "Old"]},
                "match_strategy": "exact_path",
            }
        ],
    }

    bound = _plex_confirmation_scope(scope)

    assert bound["comparisons"] == [
        {
            "source_path": "M:/a.mp3",
            "rating_key": "30",
            "status": "different",
            "differences": {"title": ["New", "Old"]},
        }
    ]
    assert bound["library_key"] == "1"
    assert scope["comparisons"][0]["match_strategy"] == "exact_path"
