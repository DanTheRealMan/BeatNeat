"""Labels from the saved run, shared by Inbox and Activity."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from beatneat.ui import messages_inbox as m

type Row = Mapping[str, Any]


def place_of(item: Row) -> str:
    if item.get("state") == "removed_as_copy":
        return ""
    return str(item.get("current_path") or item.get("library_path") or item["path"])


def title_of(item: Row) -> str:
    return str(item.get("title") or Path(place_of(item) or item["path"]).name)


def about_of(item: Row) -> str:
    if item.get("note"):
        return str(item["note"])
    if item.get("untagged") and not item.get("songs"):
        return m.INBOX_UNTAGGED()
    parts = [str(item["artist"])] if item.get("artist") else []
    songs, tracks = item.get("songs"), item.get("tracks") or ()
    filed = item.get("album_filed", sum(1 for song in tracks if song.get("state") == "filed"))
    total = item.get("album_total", len(tracks))
    if item.get("album") and songs is None:
        parts.append(str(item["album"]))
    if 0 < filed < total:
        parts.append(m.INBOX_FILED_OF(n=str(filed), total=str(total)))
    elif isinstance(songs, int):
        count = item.get("of")
        parts.append(
            m.INBOX_SONGS_OF(n=str(songs), total=str(count))
            if isinstance(count, int) and count != songs
            else m.INBOX_SONGS(n=songs)
        )
    return " · ".join(parts)


def grouped(items: Iterable[Row], inbox: Path | None) -> list[list[Row]]:
    """Keep different releases and deliveries apart, including loose untagged songs."""
    groups: dict[tuple[object, ...], list[Row]] = {}
    for i, item in enumerate(items):
        parent = Path(item["path"]).parent
        album = item.get("album")
        key: tuple[object, ...] = (i,)
        if "songs" not in item:
            if album:
                key = (
                    item.get("run_id"),
                    parent,
                    album,
                    item.get("album_artist") or item.get("artist"),
                )
            elif inbox and inbox in parent.parents and not item.get("untagged"):
                key = (item.get("run_id"), parent)
        groups.setdefault(key, []).append(item)
    return list(groups.values())


def albums(items: Iterable[Row], inbox: Path | None) -> list[Row]:
    lines: list[Row] = []
    for group in grouped(items, inbox):
        first = group[0]
        if len(group) == 1:
            lines.append(first)
            continue
        latest = max(group, key=lambda row: str(row.get("changed_at") or ""))
        messages = dict.fromkeys(str(row.get("message") or "") for row in group)
        lines.append(
            dict(
                latest,
                title=first.get("album") or Path(first["path"]).parent.name,
                artist=first.get("album_artist") or first.get("artist"),
                songs=len(group),
                message=" · ".join(filter(None, messages)),
            )
        )
    return lines
