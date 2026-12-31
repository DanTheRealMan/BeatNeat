"""One mutually exclusive outcome per selected song, shared by Activity and the desktop."""

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any


def song_result(item: Mapping[str, Any]) -> str:
    if (
        item.get("applied")
        or item.get("outcome") == "applied"
        or item.get("metadata_operation_id")
        or item.get("filename_operation_id")
        or item.get("artwork_operation_ids")
        or item.get("artwork_embedded_on_hold")
    ):
        return "written"
    if item.get("error"):
        return "failed"
    if str(item.get("outcome")).startswith("no_changes") and (
        item.get("approved") or not item.get("path_kept")
    ):
        return "unchanged"
    return "left_out"


def split_albums(paths: Sequence[Path], items: Sequence[Mapping[str, Any]]) -> list[str]:
    """Compare destinations with the original album folder, including unstarted siblings."""
    from beatneat.application.full_auto_albums import album_folder

    moved = {
        Path(item["path"]): Path(item["target_path"])
        for item in items
        if item.get("path") and item.get("target_path") and song_result(item) == "written"
    }
    destinations: dict[Path, set[Path]] = {}
    for path in paths:
        destinations.setdefault(album_folder(path), set()).add(album_folder(moved.get(path, path)))
    return [str(folder) for folder, targets in destinations.items() if len(targets) > 1]
