"""0.9.8 (owner ruling, 21 Dec 2026): a tool that needs writing opens in a read-only window.

The tool designers found tools that still refused to open while another program wrote (the
integrity audit, its repairs, Trim, Genres) and writes that only said why in a status line
(Audio leveling) or never checked (Write a cover from Library, Albums or Review). Each opens
read-only now; the click that writes says why and asks "Switch this window to writing?".

Everything is synthetic: the 0.7.80 harness (a temporary database and a fake lease that an AI
app's helper holds, so nothing routes to a server) and a fake question that records what it
was asked.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.ui.test_v0775_writer_takeover_window import _flush
from tests.ui.test_v097_write_access_question import HELPER, _read_only

from beatneat.ui.action_availability import ReadOnlyReason, ask_at_click
from beatneat.ui.navigation_map import Workspace


@pytest.mark.parametrize(
    ("key", "action"),
    [("integrity", "check audio"), ("duration_header", "check files to repair")],
)
def test_the_integrity_audit_and_repairs_open_and_their_check_asks(
    qtbot: Any, tmp_path: Path, key: str, action: str
) -> None:
    window, _writer, _lease, _threads, transport, questions = _read_only(qtbot, tmp_path, HELPER)
    window.show()

    window.tools_wiring.open_tool_window(key)
    _flush(qtbot)

    assert questions.asked == [], "opening reads only: nothing to ask"
    assert window.navigation.currentRow() == Workspace.TOOLS
    page = window.tools_workspace.run_page
    assert page.adapter is not None and page.adapter.key == key
    page.audit()
    assert [ask.action for ask in questions.asked] == [action]
    assert "AI app's helper" in questions.asked[0].text
    assert not page.busy, "nothing runs before this window writes"
    assert transport.requests == []


def test_trim_opens_read_only_and_finding_songs_asks(qtbot: Any, tmp_path: Path) -> None:
    window, _writer, _lease, _threads, _transport, questions = _read_only(qtbot, tmp_path, HELPER)
    window.show()

    window.tools_wiring.open_audio_trim()
    _flush(qtbot)
    page = window.tools_workspace._audio_trim_page
    assert page is not None and page.isVisible()
    assert questions.asked == []

    page.find_button.click()
    assert [ask.action for ask in questions.asked] == ["trim songs"]
    assert not page.writing and not page._run


@pytest.mark.parametrize("origin", [Workspace.TOOLS, Workspace.LIBRARY])
def test_leveling_tempo_and_conversion_open_read_only_and_their_writes_ask(
    qtbot: Any, tmp_path: Path, origin: Workspace
) -> None:
    window, _writer, _lease, _threads, _transport, questions = _read_only(qtbot, tmp_path, HELPER)
    window.show()
    wiring = window.tools_wiring

    wiring.open_audio_leveling(origin)
    wiring.open_tempo_key(origin)
    wiring.open_format_conversion(origin)
    _flush(qtbot)
    assert questions.asked == [], "opening reads only: nothing to ask"
    workspace_pages = window.tools_workspace
    leveling = workspace_pages._audio_leveling_page
    tempo = workspace_pages._tempo_key_page
    conversion = workspace_pages._conversion_page
    assert leveling is not None and tempo is not None and conversion is not None

    leveling._preview = {"confirmation_id": "synthetic", "ready_count": 1}
    leveling._write()
    _flush(qtbot)  # each click is its own event (one click asks once)
    tempo._measure_or_review()
    _flush(qtbot)
    conversion._preview = {"confirmation_id": "synthetic"}
    conversion._write()

    assert [ask.action for ask in questions.asked] == [
        "level audio",
        "measure tempo and key",
        "convert formats",
    ]


def test_genres_opens_read_only_and_its_audit_asks(qtbot: Any, tmp_path: Path) -> None:
    window, _writer, _lease, _threads, _transport, questions = _read_only(qtbot, tmp_path, HELPER)
    window.show()

    window.tools_wiring.open_tool("genres")
    _flush(qtbot)
    page = window.tools_workspace._genres_page
    assert page is not None and window.tools_workspace.pages.currentWidget() is page
    assert questions.asked == []

    assert page.start_plan() is False
    assert [ask.action for ask in questions.asked] == ["audit genres"]
    assert not page.running


@pytest.mark.parametrize("origin", [Workspace.LIBRARY, Workspace.REVIEW, Workspace.TOOLS])
def test_write_a_cover_from_another_workspace_asks_at_write(
    qtbot: Any, tmp_path: Path, origin: Workspace
) -> None:
    window, _writer, _lease, _threads, _transport, questions = _read_only(qtbot, tmp_path, HELPER)
    window.show()

    window.reviewer_decisions_controller.open_cover_tool(origin=origin)
    _flush(qtbot)
    adapter = window.tools_workspace.run_page.adapter
    assert adapter is not None and adapter.key == "cover_only"

    reason = adapter.write_blocker(())  # type: ignore[attr-defined]
    assert isinstance(reason, ReadOnlyReason)
    ask_at_click(reason)
    assert [ask.action for ask in questions.asked] == ["write covers"]
