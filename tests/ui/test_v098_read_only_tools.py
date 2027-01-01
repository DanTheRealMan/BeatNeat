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
from tests.ui.measuring_pages import click_measure
from tests.ui.test_v0775_writer_takeover_window import _flush
from tests.ui.test_v097_write_access_question import HELPER, _read_only

from beatneat.ui.action_availability import ReadOnlyReason, ask_at_click
from beatneat.ui.integrity_check_page import SELECTED
from beatneat.ui.navigation_map import Workspace

# What the question of a tool page's visible switch names.
_SWITCH = "make changes with this tool"


@pytest.mark.parametrize("key", ["integrity", "integrity_recheck"])
def test_the_integrity_check_opens_and_its_check_asks(qtbot: Any, tmp_path: Path, key: str) -> None:
    window, _writer, _lease, _threads, transport, questions = _read_only(qtbot, tmp_path, HELPER)
    window.show()

    window.tools_wiring.open_tool_window(key)
    _flush(qtbot)

    assert questions.asked == [], "opening reads only: nothing to ask"
    assert window.navigation.currentRow() == Workspace.TOOLS
    page = window._integrity_check_page
    assert page is not None and page.isVisible()
    page.set_scope(SELECTED, (tmp_path / "Synthetic.mp3",), 1)
    page.press_check()  # it saves verdicts, so it waits for the visible switch (0.9.10)
    assert not page.start_button.isEnabled() and questions.asked == []
    page.notice.switch_button.click()
    assert [ask.action for ask in questions.asked] == [_SWITCH]
    assert "AI app's helper" in questions.asked[0].text
    assert not page.running, "nothing runs before this window writes"
    assert transport.requests == []


@pytest.mark.parametrize("key", ["repair_files", "duration_header"])
def test_repair_files_opens_and_only_its_apply_asks(qtbot: Any, tmp_path: Path, key: str) -> None:
    window, _writer, _lease, _threads, transport, questions = _read_only(qtbot, tmp_path, HELPER)
    window.show()

    window.tools_wiring.open_tool_window(key)
    _flush(qtbot)
    page = window.tools_workspace.run_page
    adapter = page.adapter
    assert adapter is not None and adapter.key == "repair_files"

    # 0.9.10: its check only reads, so it runs in a read-only window too.
    page.set_filter_values({"scope": "folder", "folder": ""})
    page.audit()
    _flush(qtbot)
    qtbot.waitUntil(lambda: not page.busy, timeout=20_000)
    assert questions.asked == []

    reason = adapter.write_blocker(())  # type: ignore[attr-defined]
    assert isinstance(reason, ReadOnlyReason)
    ask_at_click(reason)
    assert [ask.action for ask in questions.asked] == ["repair files"]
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
    assert not page.find_button.isEnabled() and questions.asked == []
    page.notice.switch_button.click()  # 0.9.10: the visible switch asks
    assert [ask.action for ask in questions.asked] == [_SWITCH]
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
    _flush(qtbot)
    assert questions.asked == [], "opening reads only: nothing to ask"
    workspace_pages = window.tools_workspace
    leveling = workspace_pages._sound_leveling_page
    tempo = workspace_pages._tempo_key_page
    assert leveling is not None and tempo is not None

    click_measure(leveling)
    click_measure(tempo)
    _flush(qtbot)
    wiring.open_format_conversion(origin)
    conversion = workspace_pages._sound_steps_page
    assert conversion is not None
    click_measure(conversion)
    assert questions.asked == [], "0.9.10: these wait for the visible switch"
    for page in (leveling, tempo, conversion):
        page.notice.switch_button.click()
        _flush(qtbot)  # each click is its own event (one click asks once)

    assert [ask.action for ask in questions.asked] == [_SWITCH] * 3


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
