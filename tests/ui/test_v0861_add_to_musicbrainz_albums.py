"""0.8.61: the Albums details panel's More > Add to MusicBrainz… (synthetic albums only).

It is offered only for an album research looked for and found nothing for (disabled otherwise,
saying why and what to do first), hands the window the album's key, and the window prepares the
page on a worker and opens it in the browser (stubbed here).
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from sqlalchemy import update
from tests.ui.test_v08xav_albums_view import (  # noqa: F401 (fixtures)
    _open_albums,
    _select,
    _window,
    seeded,
    session_factory,
)

from beatneat.db.engine import SessionFactory
from beatneat.db.models import InventoryRecordModel
from beatneat.ui.albums_view import ADD_TO_MUSICBRAINZ_TIP


def _identify(factory: SessionFactory, album: str, state: str = "identified") -> None:
    with factory.begin() as session:
        session.execute(
            update(InventoryRecordModel)
            .where(InventoryRecordModel.album == album)
            .values(identification_state=state)
        )


def test_it_is_offered_only_for_an_album_research_found_nothing_for(
    qtbot: Any,
    session_factory: SessionFactory,  # noqa: F811
    seeded: list[Path],  # noqa: F811
) -> None:
    _identify(session_factory, "Hymns for Low Water")
    _identify(session_factory, "Glasshouse", "unresolved")
    # Live at the Orpheum keeps its seeded state: research hasn't looked for it yet.
    window = _window(qtbot, session_factory)
    asked: list[str] = []
    try:
        controller = _open_albums(qtbot, window)
        controller.host = replace(controller.host, add_to_musicbrainz=asked.append)
        view = window.albums_view
        view.details_toggle.setChecked(True)
        details = view.details
        action = details.more_actions["add_to_musicbrainz"]
        assert action.text() == "Add to MusicBrainz…"
        assert "nothing is sent until you do" in ADD_TO_MUSICBRAINZ_TIP

        _select(controller, "Glasshouse")
        qtbot.waitUntil(lambda: details.title.text() == "Glasshouse")
        assert action.isEnabled() and action.toolTip() == ADD_TO_MUSICBRAINZ_TIP
        action.trigger()
        assert len(asked) == 1 and "glasshouse" in asked[0]

        _select(controller, "Hymns for Low Water")
        qtbot.waitUntil(lambda: details.title.text() == "Hymns for Low Water")
        assert not action.isEnabled()
        assert "already identifies" in action.toolTip()

        _select(controller, "Live at the Orpheum")
        qtbot.waitUntil(lambda: details.title.text() == "Live at the Orpheum")
        assert not action.isEnabled()
        assert action.toolTip().startswith("Identify this album first")
    finally:
        window.close()


def test_the_window_prepares_the_page_on_a_worker_and_opens_it(
    qtbot: Any,
    session_factory: SessionFactory,  # noqa: F811
    seeded: list[Path],  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opened: list[QUrl] = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url) or True)
    _identify(session_factory, "Glasshouse", "unresolved")
    window = _window(qtbot, session_factory, cache_dir=tmp_path / "cache")
    try:
        controller = _open_albums(qtbot, window)
        view = window.albums_view
        view.details_toggle.setChecked(True)
        _select(controller, "Glasshouse")
        qtbot.waitUntil(lambda: view.details.title.text() == "Glasshouse")
        view.details.more_actions["add_to_musicbrainz"].trigger()
        qtbot.waitUntil(lambda: bool(opened), timeout=10_000)
        page = Path(opened[0].toLocalFile())
        assert page.is_file() and page.is_relative_to(tmp_path / "cache")
        text = page.read_text("utf-8")
        assert "https://musicbrainz.org/release/add" in text and "Glasshouse" in text
        # The status line names the local page, not the website's form.
        status = window.status_label.text()
        assert status.startswith("Opened the Add to MusicBrainz page for Glasshouse")
        assert "press Continue to MusicBrainz" in status
    finally:
        window.close()
