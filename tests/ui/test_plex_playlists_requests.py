"""0.9.9 review: the preview that follows the edits asks Plex no more than it needs.

Plex reads the paths of all its files for each folder it is asked about. The preview asked about
every folder again at every edit, also after the next edit and after the page was closed.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtTest import QTest
from tests.ui.plex_http_library import HttpPlex, plex_library
from tests.ui.plex_playlist_page import settle

from beatneat.automation.service import AutomationService
from beatneat.ui import plex_playlists_dialog as playlists
from beatneat.ui.plex_playlists_dialog import PlexPlaylistsDialog
from beatneat.ui.write_confirmation import WriteConfirmationSpec

SONGS = 60
LIVE = {"status": 1, "playlists": 1}
# Explicit checks and reopening also refresh destinations and outstanding changes.
REFRESH = {"status": 2, "playlists": 3}


@pytest.fixture
def library(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[AutomationService, HttpPlex]]:
    service, plex = plex_library(tmp_path, monkeypatch, songs=SONGS)
    monkeypatch.setattr(playlists, "MANY_FOLDERS_PAUSE", 0.01)
    try:
        yield service, plex
    finally:
        plex.open.set()
        service.close()


def _page(qtbot: Any, service: AutomationService) -> tuple[Any, list[WriteConfirmationSpec]]:
    asked: list[WriteConfirmationSpec] = []

    def confirm(_page: object, spec: WriteConfirmationSpec) -> bool:
        asked.append(spec)
        return False

    page = PlexPlaylistsDialog(lambda: service, confirm=confirm, live_delay=0)
    qtbot.addWidget(page)
    page.resize(1200, 800)
    page.show()
    settle(qtbot, page)
    return page, asked


def _choose_jazz(page: Any) -> None:
    page.rules.add_rule("genre_branch")
    page.rules._choose(page.rules.pickers["genre_branch"], "Jazz")


def test_an_edit_asks_plex_once_for_each_song_and_a_name_asks_nothing(
    qtbot: Any, library: tuple[AutomationService, HttpPlex]
) -> None:
    service, plex = library
    page, asked = _page(qtbot, service)
    plex.taken()
    _choose_jazz(page)
    settle(qtbot, page)
    assert plex.taken() == {**LIVE, "paths": SONGS}
    assert page.summary.headline_label.text().startswith("60 tracks match")

    for word in ("Late", " night", " jazz"):
        QTest.keyClicks(page.destination.name, word)
        settle(qtbot, page)
    assert plex.taken() == {}
    assert page.apply_button.isEnabled()
    page.apply_button.click()
    assert [spec.title for spec in asked] == ["Create “Late night jazz” in Plex"]

    order = page.order.order
    order.setCurrentIndex(order.findData("field"))
    settle(qtbot, page)
    page.order.direction.setCurrentIndex(1)
    settle(qtbot, page)
    assert plex.taken() == {kind: 2 * count for kind, count in LIVE.items()}

    page.rules.add_rule("bpm")
    page.rules.bpm[1].setValue(90)
    settle(qtbot, page)
    assert plex.taken() == LIVE and page.comparison.changes == 31

    # The person asks: Plex answers for each song again.
    page.summary.check_button.click()
    settle(qtbot, page)
    assert plex.taken() == {**REFRESH, "paths": 31}
    page.shutdown()


@pytest.mark.parametrize("ends", ["edit", "leave", "shutdown"])
def test_an_outdated_preview_sends_nothing_more(
    qtbot: Any, library: tuple[AutomationService, HttpPlex], ends: str
) -> None:
    service, plex = library
    page, _ = _page(qtbot, service)
    plex.taken()
    plex.answered = 20
    plex.open.clear()
    _choose_jazz(page)
    # 20 answers, and the eight questions it asks at once.
    qtbot.waitUntil(lambda: plex.kinds.count("paths") == 28, timeout=10_000)
    qtbot.wait(50)
    if ends == "edit":
        for key in page.rules.shown:
            page.rules.remove_rule(key)
    elif ends == "leave":
        page.hide()
    else:
        page.shutdown()
    plex.open.set()
    qtbot.waitUntil(lambda: not page._live.busy, timeout=10_000)
    qtbot.wait(50)
    assert plex.taken() == {**LIVE, "paths": 28}
    if ends == "leave":
        # Back on the page: it goes on with the songs that have no answer yet.
        page.show()
        settle(qtbot, page)
        assert plex.taken() == {**REFRESH, "paths": SONGS - 20}
        assert page.summary.headline_label.text().startswith("60 tracks match")
    page.shutdown()


def test_many_folders_wait_for_a_longer_pause_and_the_page_says_so(
    qtbot: Any, library: tuple[AutomationService, HttpPlex], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, plex = library
    page, _ = _page(qtbot, service)
    plex.taken()
    monkeypatch.setattr(playlists, "MANY_FOLDERS_PAUSE", 30)
    _choose_jazz(page)
    text = page.summary.note_label.text
    qtbot.waitUntil(lambda: "60 folders" in text(), timeout=10_000)
    assert plex.taken() == LIVE
    # The next edit ends the wait; a small recipe is asked about at once.
    page.rules.add_rule("bpm")
    page.rules.bpm[1].setValue(80)
    settle(qtbot, page)
    assert plex.taken() == {**LIVE, "paths": 21}
    # Check again is a request of its own: it waits for nothing.
    page.rules.remove_rule("bpm")
    qtbot.waitUntil(lambda: "39 folders" in text() or not page._live.busy, timeout=10_000)
    plex.taken()
    page.summary.check_button.click()
    settle(qtbot, page)
    assert plex.taken() == {**REFRESH, "paths": SONGS}
    page.shutdown()


def test_a_song_plex_does_not_have_is_asked_about_again_later(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, plex = plex_library(tmp_path, monkeypatch, songs=6, missing=1)
    page, _ = _page(qtbot, service)
    plex.taken()
    _choose_jazz(page)
    settle(qtbot, page)
    assert plex.taken()["paths"] == 6
    assert "Not found" in page.comparison.skipped.toPlainText()
    assert page.comparison.model.rowCount() == 5
    page.order.order.setCurrentIndex(page.order.order.findData("field"))
    settle(qtbot, page)
    assert plex.taken() == LIVE
    page.hide()
    page.show()
    settle(qtbot, page)
    assert plex.taken() == {**REFRESH, "paths": 1}
    page.order.direction.setCurrentIndex(1)
    settle(qtbot, page)
    assert plex.taken() == LIVE
    page.shutdown()
    service.close()


def test_the_check_before_the_change_never_takes_kept_answers(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, plex = plex_library(tmp_path, monkeypatch, songs=6)
    page, _ = _page(qtbot, service)
    page._confirm = lambda _page, _spec: True
    _choose_jazz(page)
    page.destination.name.setText("Late night jazz")
    settle(qtbot, page)
    plex.taken()
    # Plex scans the library: every track gets another number.
    plex.tracks = {path: (f"9{key}", title) for path, (key, title) in plex.tracks.items()}
    page.apply_button.click()
    settle(qtbot, page)
    assert "changed since the preview" in page.outcome.message_label.text()
    # The fresh check asked for all six, and so did the new preview.
    assert plex.taken()["paths"] == 12
    assert service.invoke("plex.playlists.recipes.list", {})["changes"] == []
    page.shutdown()
    service.close()
