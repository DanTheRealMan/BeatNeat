"""Desktop: Library > Duplicates > Broken Albums counts an album by each track's latest removal
(0.7.68): an earlier removal a later one superseded is named, never counted. A fake service."""

from __future__ import annotations

from typing import Any

from tests.ui.test_v0766_duplicate_albums_dialog import ALBUM, ARCHIVE, AlbumsService
from tests.ui.test_v0767_broken_albums_view import _removal
from tests.ui.tool_pages import idle, log, open_page, run_menu_action

from beatneat.ui.tool_adapters_duplicates import DuplicateCopiesTool

POLICE = "C:/Music/Shared Archive/The Police - Studio Discography - 320 kbps/Synchronicity"


class SupersededService(AlbumsService):
    def audit_duplicate_album_breaks(self, **options: Any) -> dict[str, Any]:
        self._record("albums", **options)
        earlier = [
            _removal(
                POLICE,
                track,
                "C:/Music/Assorted",
                restored=True,
                restorable=False,
                superseded=True,
                kept_album=None,
            )
            for track in range(1, 4)
        ]
        latest = [_removal(POLICE, track, ALBUM) for track in range(1, 4)]
        return {
            "items": [
                {
                    "album": "Synchronicity",
                    "album_artist": "The Police",
                    "folder": POLICE,
                    "status": "removed_whole",
                    "removal_outcome": "removed_whole",
                    "removals": [*earlier, *latest],
                },
                {
                    "album": "A Farewell To Kings",
                    "album_artist": "Rush",
                    "folder": ARCHIVE,
                    "status": "broken",
                    "removal_outcome": "broken",
                    "removals": [
                        _removal(ARCHIVE, 4, ALBUM, superseded=True, restored=True),
                        _removal(ARCHIVE, 4, "C:/Music/Assorted"),
                    ],
                },
            ],
            "summary": {
                "albums_broken": 1,
                "removals_breaking": 1,
                "by_kept_kind": {"loose": 1, "album_same": 0},
                "albums_whole_again": 0,
                "albums_still_broken": 1,
                "albums_removed_whole": 1,
                "removals_superseded": 4,
            },
        }


def test_superseded_removals_are_named_and_not_counted(qtbot: Any) -> None:
    service = SupersededService()
    page, _specs = open_page(qtbot, service, DuplicateCopiesTool())

    run_menu_action(qtbot, page, "broken_albums")
    idle(qtbot, page, lambda: "whole album broken" in page.message_label.text())

    text = log(page)
    status = text.splitlines()[0]
    assert status.startswith("1 whole album broken by 1 past removal")
    assert "4 earlier removals superseded by a later removal of the same file" in status
    assert (
        f"3 tracks removed for the kept whole album in {ALBUM} (each restorable by its "
        "duplicates.restore operation); 3 earlier removals of these tracks superseded"
    ) in text
    assert f"track 4: {ARCHIVE}/04 Track.mp3 (superseded by a later removal; " in text
    assert f"track 4: {ARCHIVE}/04 Track.mp3 (restorable; " in text
