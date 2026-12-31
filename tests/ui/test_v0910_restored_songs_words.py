"""0.9.10: what a window says of restored songs in Plex, and of values that stay on a kept copy."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

import pytest
from tests.ui.test_t1090_duplicates import Comparison, _open
from tests.ui.test_v08xl_duplicates_refresh import KEPT, RUN_ID
from tests.ui.test_v08xl_duplicates_refresh import window as window

from beatneat.application.home_overview import RecentChange
from beatneat.ui.main_window import MainWindow
from beatneat.ui.restored_songs_words import restored_songs_words

STAYS = "The ratings and plays given to the copies you kept could not be taken back."
STEP = "Give the songs their own stars, plays and playlist places again once Plex shows them."


def _songs(status: str, **counts: int) -> dict[str, Any]:
    return {"plex_songs": {"status": status, "song_count": 2, **counts}}


@pytest.mark.parametrize(
    ("result", "words"),
    [
        (
            _songs("shown", with_values_count=2),
            "Plex shows the 2 songs again with their stars and plays.",
        ),
        (_songs("shown", with_values_count=0), "Plex shows the 2 songs again."),
        (
            _songs("waiting", waiting_count=1, follows_count=1),
            "1 song still waits for Plex. Its stars, plays and playlist places follow by "
            "themselves; Activity says when.",
        ),
        (_songs("waiting", waiting_count=2, follows_count=0), "2 songs still wait for Plex."),
        (
            _songs("incomplete", not_all_count=1),
            "Plex did not take all stars, plays and tags of 1 song. Activity says why.",
        ),
        (_songs("unknown"), ""),
        ({}, ""),
    ],
)
def test_the_words(result: dict[str, Any], words: str) -> None:
    assert restored_songs_words(result) == words


@pytest.mark.parametrize("plex", [True, False])
@pytest.mark.parametrize("way", ["page", "activity"])
def test_both_ways_ask_and_answer_the_same(
    window: MainWindow, qtbot: Any, monkeypatch: pytest.MonkeyPatch, way: str, plex: bool
) -> None:
    service = Comparison(0)
    _open(window, qtbot, service)
    monkeypatch.setattr(
        window, "_user_settings", window._user_settings.model_copy(update={"plex_enabled": plex})
    )
    result = {
        "restored_count": 2,
        "restored": [{"operation_id": "a" * 32, "path": KEPT}],
        "failed": [],
        "user_data_carry_undo": [{"result": "undo_failed"}],
        **(_songs("shown", with_values_count=2) if plex else {}),
    }
    said: list[str] = []
    asked: list[Any] = []

    def announce(_title: str, detail: str = "", **_more: Any) -> None:
        said.append(detail)

    def confirm(*spec: Any) -> bool:
        asked.append(spec[-1])
        return True

    if way == "page":
        controller = window.duplicates_controller
        controller._hooks = replace(controller._hooks, announce=announce, confirm=confirm)
        monkeypatch.setattr(service, "restore_duplicate_copies", lambda _run_id: result)
        controller.restore(RUN_ID)
    else:
        monkeypatch.setattr(window.shell, "announce", announce)
        monkeypatch.setattr("beatneat.ui.library_delete_controller.confirm_write", confirm)
        window.library_delete_controller.remember_restorable(["a" * 32], {"a" * 32: KEPT})
        row = {"operation_id": "a" * 32, "path": KEPT, "size_bytes": 10}

        class Restore:
            def preview_recovery_restore(self, **_options: Any) -> dict[str, Any]:
                return {"confirmation_id": "preview", "restorable": [row]}

            def execute_recovery_restore(self, **_options: Any) -> dict[str, Any]:
                return result

        monkeypatch.setattr(window, "_automation_service_for_window", Restore)
        now = datetime.now(UTC)
        route = window.shell.undo_route(
            RecentChange("duplicate_removal", False, "recovery", ("a" * 32,), 1, 0, now, now)
        )
        assert route is not None
        route()
    qtbot.waitUntil(lambda: bool(said))

    assert (STEP in asked[0].steps) is plex
    assert STAYS in said[0]
    assert ("Plex shows the 2 songs again with their stars and plays." in said[0]) is plex
    qtbot.waitUntil(lambda: not window.duplicates_controller.busy())
