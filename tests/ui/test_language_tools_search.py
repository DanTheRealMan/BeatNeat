"""Search shortcuts select commands by catalog intent, independently of the visible caption."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from beatneat.db.engine import create_database, create_session_factory
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace


@pytest.mark.parametrize(
    ("language", "query"),
    [
        ("de", "Lautstärke-Tags"),
        ("fr", "tags de volume"),
        ("es", "Etiquetas de volumen"),
        ("fr", " LOUDNESS TAGS "),
        ("en", "loudness tags"),
    ],
)
def test_leveling_search_shortcut(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, language: str, query: str
) -> None:
    factory = create_session_factory(create_database(tmp_path / "test.db"))
    with using_catalog(load_catalog(language)):
        window = MainWindow(factory)
        qtbot.addWidget(window)
        window.navigation.setCurrentRow(Workspace.TOOLS)
        tools = window.tools_workspace
        opened: list[str] = []
        try:
            monkeypatch.setattr(
                window.tools_wiring,
                "open_audio_leveling",
                lambda *, method=None: opened.append(method),
            )
            tools._finder.setText(query)
            results = tools.list_page.results
            assert tools.rows["sound_workshop"].isVisibleTo(tools)
            assert results.matches[0].action == "audio_leveling_tags"
            tools.rows["sound_workshop"].open_button.click()
            assert opened == ["tags"]
            assert tools._finder.text() == query
            tools._finder.clear()
            monkeypatch.setattr(tools, "open_tool", opened.append)
            tools._finder.setText("Audio leveling")
            tools.rows["sound_workshop"].open_button.click()
            assert opened == ["tags", "audio_leveling"]
        finally:
            window.close()
