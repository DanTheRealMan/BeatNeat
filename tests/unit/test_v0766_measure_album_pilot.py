"""0.7.66: the duplicate-copies measurement's pilot holds an album decision's groups together
(scripts/measure_duplicate_copies.py): a losing whole album is removed whole, so a preview of a
pilot that named only some of its groups would refuse them (album_split_selection)."""

from __future__ import annotations

from typing import Any

from scripts import measure_duplicate_copies as measure


def _group(group_id: str, cluster: str | None, rule: str | None) -> dict[str, Any]:
    return {
        "group_id": group_id,
        "status": "copies",
        "removable": True,
        "proof_kind": "identical_file",
        "folder_relation": "cross_folder",
        "album_rule": rule,
        "album_cluster_id": cluster,
        "kept_path": f"C:\\Kept\\{group_id}.mp3",
        "remove_paths": [f"C:\\Copy\\{group_id}.mp3"],
        "bytes_freed": 1,
        "carry": None,
        "kept_because": "The best copy.",
        "members": [
            {"path": f"C:\\Kept\\{group_id}.mp3", "standard_name": 4},
            {"path": f"C:\\Copy\\{group_id}.mp3", "standard_name": 4},
        ],
    }


def test_a_pilot_takes_every_group_of_an_album_decision() -> None:
    album = [_group(f"dup-album-{index}", "albums-1", "album_vs_album") for index in range(6)]
    loose = [_group(f"dup-loose-{index}", None, "per_track") for index in range(20)]

    pilot = measure.pilot_set([*loose, *album], 4)

    chosen = {group["group_id"] for group in pilot}
    taken = chosen & {group["group_id"] for group in album}
    assert taken in (set(), {group["group_id"] for group in album})
    assert all("album_cluster_id" in group and "album_rule" in group for group in pilot)
    whole = measure.pilot_set(album, 1)
    assert len(whole) == 6
