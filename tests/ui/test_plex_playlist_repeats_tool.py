"""The shared tool page keeps repeat removal and scratch verification separately confirmed."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from PySide6.QtWidgets import QWidget

from beatneat.automation.plex_playlist_repeats import UNVERIFIED
from beatneat.ui.plex_playlist_repeats_tool import PlexPlaylistRepeatsTool
from beatneat.ui.tool_run import ToolRunPage
from beatneat.ui.write_confirmation import WriteConfirmationSpec

if TYPE_CHECKING:
    from pytestqt.qtbot import QtBot


class FakeRepeatService:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def invoke(self, operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(operation)
        playlist = {"title": "Same name", "rating_key": "10", "leaf_count": 3}
        if operation == "plex.playlists.repeats.audit":
            return {"playlists": [playlist, {**playlist, "rating_key": "20"}]}
        if operation == "plex.playlists.repeats.history":
            return {"changes": []}
        if operation == "plex.playlists.repeats.preview" and arguments["playlist_key"] == "20":
            return {"before": [], "after": [], "decisions": [], "remove_count": 0}
        assert arguments["playlist_key"] == "10"
        if operation == "plex.playlists.repeats.preview":
            items = [
                {
                    "playlist_item_id": entry,
                    "position": position,
                    "rating_key": "41" if entry == 7 else "40",
                    "title": "First song" if entry != 7 else "Second song",
                    "artist": "Sample artist",
                }
                for position, entry in enumerate((5, 7, 6), start=1)
            ]
            return {
                "playlist": playlist,
                "before": items,
                "after": items[:2],
                "remove_count": 1,
                "removal_available": False,
                "reason": UNVERIFIED,
                "decisions": [{"rating_key": "40", "kept": items[0], "removed": [items[2]]}],
            }
        if operation == "plex.playlists.repeats.verify.preview":
            return {
                "scratch_title": "Exact scratch playlist",
                "track_rating_keys": ("40", "41"),
                "source_entry_count": 3,
                "tracks": (
                    {
                        "position": 1,
                        "playlist_item_id": 5,
                        "rating_key": "40",
                        "title": "First song",
                        "artist": "Sample artist",
                    },
                    {
                        "position": 2,
                        "playlist_item_id": 7,
                        "rating_key": "41",
                        "title": "Second song",
                        "artist": "Sample artist",
                    },
                ),
                "actions": [
                    "Create the scratch playlist.",
                    "Re-add and compare the exact order.",
                    "Delete the scratch playlist.",
                ],
                "confirmation_id": "synthetic-confirmation",
            }
        raise AssertionError(f"Unexpected operation in rejected confirmation test: {operation}")


def test_unverified_preview_names_songs_and_verification_asks_separately(qtbot: QtBot) -> None:
    service = FakeRepeatService()
    asked: list[WriteConfirmationSpec] = []

    def confirm(_parent: QWidget, spec: WriteConfirmationSpec) -> bool:
        asked.append(spec)
        return False

    page = ToolRunPage(lambda: service, confirm=confirm)
    qtbot.addWidget(page)
    # The audit remembers this synthetic server's verification state on the adapter.
    page.open_tool(PlexPlaylistRepeatsTool(), last_audit=None)
    page.audit()
    qtbot.waitUntil(lambda: not page.busy)
    assert not page.checked_rows()
    page.set_checked(["10"])
    page.apply_checked()
    qtbot.waitUntil(lambda: not page.busy)
    assert len(asked) == 1 and "test playlist" in asked.pop().plain_text()
    assert page.adapter is not None
    lines = page.adapter.preview(service, page.checked_rows()).lines
    assert "Sample artist · First song · Keep Position 1 of 3" in lines
    assert "Sample artist · First song · Remove Position 3 of 3" in lines
    assert "Plex entry" not in "".join(lines)
    assert not asked

    assert page.select_key("10")
    page.run_action("verify")
    qtbot.waitUntil(lambda: bool(asked))
    spec = asked[0].plain_text()
    assert "small test playlist" in spec and "Absent" not in spec
    from beatneat.ui import review_messages

    assert not review_messages.UNCHANGED(items=asked[0].unchanged[0]).endswith("..")
    assert "your own playlists" in asked[0].unchanged[0]  # 0.9.10: what stays, and no Undo
    assert "Sample artist · First song" in spec
    assert "Sample artist · Second song" in spec
    assert "40, 41" not in spec
    assert "deletes" in spec
    assert "plex.playlists.repeats.verify.execute" not in service.calls
