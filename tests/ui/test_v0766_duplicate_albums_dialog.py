"""Desktop: the duplicate-copies tool shows the whole-album decisions in words, plans an album's
groups together, and lists the whole albums past removals broke (0.7.66). A fake automation
service. 0.8.37 (part RD2, 6A stage 2): the tool's window retired onto the five-step page."""

from __future__ import annotations

import threading
from typing import Any

from tests.ui.test_v0761_duplicate_copies_dialog import FakeDuplicatesService
from tests.ui.tool_pages import audit, cell, idle, log, open_page, run_menu_action

from beatneat.ui.duplicate_details import by_album_cluster, group_details_text
from beatneat.ui.tool_adapters_duplicates import DuplicateCopiesTool

ALBUM = "C:/Music/Main Library/Rush/A Farewell To Kings"
ARCHIVE = "C:/Music/Shared Archive/Rush/A Farewell To Kings"
LOOSE = "C:/Music/Assorted/Rush - Xanadu.mp3"


def _unit(folder: str, decision: str, because: str) -> dict[str, Any]:
    return {
        "unit_id": "alb-" + ("a" if folder == ALBUM else "b") * 16,
        "folder": folder,
        "album": "A Farewell To Kings",
        "album_artist": "Rush",
        "discs": [{"disc": 1, "tracks": 6}],
        "track_count": 6,
        "whole": True,
        "decision": decision,
        "because": because,
    }


def _album_group() -> dict[str, Any]:
    kept_unit = _unit(ALBUM, "kept_best", "The whole album is the best of 2 whole copies.")
    lost_unit = _unit(ARCHIVE, "removed_whole", "The whole album loses and is removed whole.")
    return {
        "group_id": "dup-dddddddddddddddddddd",
        "status": "copies",
        "status_message": "Proven copies of one recording.",
        "proof_kind": "identical_file",
        "folder_relation": "cross_folder",
        "album_relation": "same_album",
        "album_rule": "album_vs_album",
        "album_cluster_id": "albums-1",
        "album_units": [kept_unit, lost_unit],
        "members": [
            {
                "path": f"{ALBUM}/02 Xanadu.mp3",
                "kept": True,
                "rank": 1,
                "album_role": "album_copy",
                "album_unit": {**kept_unit, "position": {"disc": 1, "track": 2}},
                "kept_because": "This copy is part of the whole album.",
            },
            {
                "path": f"{ARCHIVE}/02 Xanadu.mp3",
                "kept": False,
                "rank": 2,
                "album_role": "album_copy",
                "album_unit": {**lost_unit, "position": {"disc": 1, "track": 2}},
                "removed_because": "This copy is part of a whole album which is removed whole.",
            },
            {
                "path": LOOSE,
                "kept": True,
                "rank": 3,
                "album_role": "loose_copy",
                "kept_because": "This loose copy has better audio; both are kept.",
            },
        ],
        "kept_path": f"{ALBUM}/02 Xanadu.mp3",
        "kept_paths": [f"{ALBUM}/02 Xanadu.mp3", LOOSE],
        "kept_because": "The whole album is kept whole.",
        "remove_paths": [f"{ARCHIVE}/02 Xanadu.mp3"],
        "bytes_freed": 8_000_000,
        "carry": None,
        "removable": True,
        "not_removable": [],
        "reasons": [],
    }


class AlbumsService(FakeDuplicatesService):
    def audit_duplicate_copies(self, **options: Any) -> dict[str, Any]:
        result = super().audit_duplicate_copies(**options)
        result["items"] = [_album_group(), *result["items"]]
        return result

    def audit_duplicate_album_breaks(self, **options: Any) -> dict[str, Any]:
        self._record("albums", **options)
        return {
            "items": [
                {
                    "folder": ARCHIVE,
                    "album": "A Farewell To Kings",
                    "album_artist": "Rush",
                    "status": "broken",
                    "removals": [
                        {
                            "path": f"{ARCHIVE}/04 Cinderella Man.mp3",
                            "position": {"disc": 1, "track": 4},
                            "operation_id": "3" * 32,
                            "restorable": True,
                            "kept_path": f"{ALBUM}/04 Cinderella Man.mp3",
                            "kept_kind_label": "a copy in another whole copy of the same album",
                        }
                    ],
                }
            ],
            "summary": {
                "albums_broken": 1,
                "removals_breaking": 1,
                "by_kept_kind": {"loose": 0, "album_same": 1},
                "albums_whole_again": 0,
                "albums_still_broken": 1,
            },
        }


def test_the_details_name_whole_albums_loose_copies_and_why(qtbot: Any) -> None:
    text = group_details_text(_album_group())

    assert "Album rule: copies in two or more whole albums" in text
    assert "removed whole: A Farewell To Kings (Rush, 6 tracks) in " + ARCHIVE in text
    assert "kept whole (the best whole copy)" in text
    assert "in the whole album A Farewell To Kings (6 tracks), disc 1 track 2" in text
    assert "a loose copy (not in a whole album)" in text
    assert "removed because: This copy is part of a whole album which is removed whole." in text
    assert "kept because: This loose copy has better audio; both are kept." in text

    service = AlbumsService()
    page, _specs = open_page(qtbot, service, DuplicateCopiesTool(), confirm=lambda _spec: False)
    audit(qtbot, page, 3)
    assert cell(page, 0, 1) == "02 Xanadu.mp3 (+1 kept)"
    assert "whole albums stay together" in page.description_label.text()


def test_broken_albums_lists_past_removals_with_their_restore(qtbot: Any) -> None:
    service = AlbumsService()
    page, _specs = open_page(qtbot, service, DuplicateCopiesTool())
    action = next(
        a for a in page.more_menu.actions() if a.objectName() == "toolRunAction_broken_albums"
    )
    assert action.text() == "Show broken albums" and action.toolTip()

    run_menu_action(qtbot, page, "broken_albums")
    idle(qtbot, page, lambda: "whole album broken" in page.message_label.text())
    assert threading.get_ident() not in service.threads
    assert service.calls[-1] == ("albums", {"limit": 1_000})
    results = log(page)
    assert "broken: A Farewell To Kings (Rush) in " + ARCHIVE in results
    assert "duplicates.restore " + "3" * 32 in results and "restorable" in results


def test_a_removal_batch_never_cuts_an_album_decision_apart() -> None:
    groups = [
        {"group_id": "a", "album_cluster_id": None},
        *({"group_id": f"r{index}", "album_cluster_id": "albums-1"} for index in range(3)),
        {"group_id": "b", "album_cluster_id": None},
    ]

    assert [item["group_id"] for item in by_album_cluster(groups, 3)] == ["a"]
    assert [item["group_id"] for item in by_album_cluster(groups, 4)] == ["a", "r0", "r1", "r2"]
    assert len(by_album_cluster(groups, 256)) == 5
