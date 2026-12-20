"""Desktop: Library > Duplicates > Broken Albums lists the real breaks first and an album removed
whole for a kept whole album as intended, never counted as broken (0.7.67). A fake service."""

from __future__ import annotations

from typing import Any

from tests.ui.test_v0766_duplicate_albums_dialog import ALBUM, ARCHIVE, AlbumsService
from tests.ui.tool_pages import idle, log, open_page, run_menu_action

from beatneat.ui.tool_adapters_duplicates import DuplicateCopiesTool

LOST = "C:/Music/Device Copies/Rush/A Farewell To Kings"
BACK = "C:/Music/Assorted/Rush/Moving Pictures"


def _removal(folder: str, track: int, kept_folder: str, **extra: Any) -> dict[str, Any]:
    return {
        "path": f"{folder}/{track:02d} Track.mp3",
        "position": {"disc": 1, "track": track},
        "operation_id": f"{track:x}" * 32,
        "restorable": True,
        "kept_path": f"{kept_folder}/{track:02d} Track.mp3",
        "kept_album": {"folder": kept_folder, "whole": True},
        "kept_kind_label": "a copy in another whole copy of the same album",
        **extra,
    }


class ThreeStatusService(AlbumsService):
    def audit_duplicate_album_breaks(self, **options: Any) -> dict[str, Any]:
        self._record("albums", **options)
        album = {"album": "A Farewell To Kings", "album_artist": "Rush"}
        return {
            "items": [
                # Listed by folder; the view puts the real break first.
                {
                    **album,
                    "folder": LOST,
                    "status": "removed_whole",
                    "removal_outcome": "removed_whole",
                    "removals": [_removal(LOST, track, ALBUM) for track in range(1, 7)],
                },
                {
                    "album": "Moving Pictures",
                    "album_artist": "Rush",
                    "folder": BACK,
                    "status": "whole_again",
                    "removal_outcome": "broken",
                    "removals": [_removal(BACK, 2, ALBUM, restored=True, present_now=True)],
                },
                {
                    **album,
                    "folder": ARCHIVE,
                    "status": "broken",
                    "removal_outcome": "broken",
                    "removals": [_removal(ARCHIVE, 4, ALBUM)],
                },
            ],
            "summary": {
                "albums_listed": 3,
                "albums_broken": 2,
                "removals_breaking": 2,
                "by_kept_kind": {"loose": 0, "album_same": 2},
                "albums_whole_again": 1,
                "albums_still_broken": 1,
                "albums_removed_whole": 1,
                "removals_removing_whole": 6,
            },
        }


def test_broken_albums_counts_an_album_removed_whole_apart_from_the_breaks(qtbot: Any) -> None:
    service = ThreeStatusService()
    page, _specs = open_page(qtbot, service, DuplicateCopiesTool())
    action = next(
        a for a in page.more_menu.actions() if a.objectName() == "toolRunAction_broken_albums"
    )
    assert "removed whole" in action.toolTip()

    run_menu_action(qtbot, page, "broken_albums")
    idle(qtbot, page, lambda: "whole albums broken" in page.message_label.text())

    lines = log(page).splitlines()
    status = lines[0]
    assert status.startswith("2 whole albums broken by 2 past removals")
    assert "1 whole again, 1 still broken" in status
    assert "1 removed whole as intended (not broken)" in status
    headings = [line[2:] for line in lines if line.startswith("  ") and line[2] != " "]
    assert headings == [
        f"broken: A Farewell To Kings (Rush) in {ARCHIVE}",
        f"whole again: Moving Pictures (Rush) in {BACK}",
        f"removed whole (intended, not broken): A Farewell To Kings (Rush) in {LOST}",
    ]
    text = "\n".join(lines)
    # A real break lists each removal with its restore; an album removed whole is one line.
    assert f"track 4: {ARCHIVE}/04 Track.mp3 (restorable; duplicates.restore " in text
    assert f"6 tracks removed for the kept whole album in {ALBUM}" in text
    assert f"{LOST}/01 Track.mp3" not in text
