"""0.9.11: the Playlists page with the real writers: a playlist file, and a playlist in Plex."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from tests.fake_plex_server import FakePlexServer
from tests.ui.playlists_page_fakes import Asked, ready
from tests.ui.plex_playlist_page import PlaylistService, playlist_page
from tests.ui.test_v0911_playlists_page import said

from beatneat.application.playlist_index import forget_playlist_indexes
from beatneat.application.plex_integration import PlexPathMapper
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.repositories import RootRepository
from beatneat.domain.scope import ScanRoot
from beatneat.ui.playlists_page import PlaylistsPage

OLD = b"#EXTM3U\r\nA/one.mp3\r\nB/two.mp3\r\nA/one.mp3\r\nC/three.mp3\r\n"
NEW = b"#EXTM3U\r\nA/one.mp3\r\nB/two.mp3\r\nC/three.mp3\r\n"


@pytest.fixture
def desk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    forget_playlist_indexes()
    plex = FakePlexServer()
    settings = SimpleNamespace(plex_library_key="1", plex_windows_root=str(tmp_path))
    mapper = PlexPathMapper(str(tmp_path), "/music")
    with closing(AutomationService.open(AppPaths.from_base(tmp_path / "test-app"))) as service:
        service.update_settings({"backup_directory": str(tmp_path / "Recovery")})
        with service.session_factory.begin() as session:
            RootRepository(session).upsert_root(ScanRoot(tmp_path / "Music"), available=True)
        monkeypatch.setattr(service, "_configured_plex", lambda: (settings, plex.client(), mapper))
        yield SimpleNamespace(plex=plex, service=service)
    forget_playlist_indexes()


def _page(qtbot: Any, service: AutomationService) -> tuple[PlaylistsPage, Asked]:
    asked = Asked()
    page = PlaylistsPage(
        lambda: cast("Any", service),
        build=lambda: playlist_page(qtbot, PlaylistService())[0],
        confirm=asked,
        seed=lambda: 7,
        draw_delay=0,
        ask_name=lambda _parent, name: f"{name} (arranged)",
    )
    qtbot.addWidget(page)
    page.resize(1180, 860)
    page.show()
    ready(qtbot, page)
    return page, asked


@pytest.mark.parametrize("saved_since", [False, True], ids=["", "saved_since"])
@pytest.mark.parametrize("program", ["file", "plex"])
def test_repeats_leave_and_come_back_with_undo(
    qtbot: Any, desk: Any, tmp_path: Path, program: str, saved_since: bool
) -> None:
    drive = tmp_path / "Music" / "Drive.m3u8"
    drive.parent.mkdir()
    drive.write_bytes(OLD)
    key = desk.plex.add("Evening Drive", ["1", "2", "1", "3"])

    def now() -> object:
        return drive.read_bytes() if program == "file" else desk.plex.lists[key].songs

    before: object
    after: object
    before, after = (OLD, NEW) if program == "file" else (["1", "2", "1", "3"], ["1", "2", "3"])
    page, asked = _page(qtbot, desk.service)
    page.turn_on_repeats()  # as the retired tool's name does
    page.open_playlists([f"file:{drive}" if program == "file" else f"plex:{key}"])
    ready(qtbot, page)
    assert page.bar.apply_button.isEnabled(), said(page)
    page.bar.apply_button.click()
    ready(qtbot, page)
    assert "1 repeat leaves" in asked.specs[0].summary
    assert now() == after and page.outcome.tone == "ok", said(page)

    if saved_since:
        if program == "file":
            drive.write_bytes(NEW + b"D/four.mp3\r\n")
        else:
            desk.plex.lists[key].rows.append((9_999, "4"))
        after = now()
    page.bar.undo_button.click()
    ready(qtbot, page)
    # What another program saved since stays, and the page says so.
    assert now() == (after if saved_since else before), said(page)
    assert page.outcome.tone == ("danger" if saved_since else "ok"), said(page)
    assert ("changed" in said(page)) is saved_since
