"""Credits Index: the people and labels behind the music, as a report.

For each composer, producer and label it counts the tracks and the albums that name them, the
artists they worked with and the first and last year; it also lists the tracks that name none
of them. It proposes nothing.

**Totals across batches.** A run's batches can be served by more than one plugin instance (the
app pauses a run, or starts a fresh plugin host after a failed batch), so nothing is kept in
memory between batches: the totals live in the plugin's store, under keys of their own, with the
run they belong to and the last batch they counted. A batch the store has already counted is not
counted again, and a new run starts from nothing. When the store is full (it holds at most
1 MiB) the index stops growing and says so in its summary.

**The report.** After the last batch the app calls ``finish``; the plugin answers with the table
a page at a time (``PAGE_ROWS`` rows), and the app writes the CSV and JSON files.

Options: ``include-none`` (list the tracks that name none), ``max-rows`` (rows of names at
most) and ``min-tracks`` (the fewest tracks a name needs to be listed).
"""

from __future__ import annotations

import re
from typing import Any

from beatneat_plugin import Batch, Finish, Host, Plugin, Report, Results

PLUGIN = Plugin()
CONTRIBUTION = "credits"
ROLES = (("composer", "Composer"), ("producer", "Producer"), ("publisher", "Label"))
PAGE_ROWS = 1_000
MAX_NONE_LISTED = 2_000
WORKED_WITH_SHOWN = 5
COLUMNS = [
    "Role",
    "Name",
    "Tracks",
    "Albums",
    "Artists",
    "First year",
    "Last year",
    "Worked with",
]
_KEYS = {
    "meta": "credits:meta",
    "albums": "credits:albums",
    "artists": "credits:artists",
    "none": "credits:none",
    **{role: f"credits:{role}" for role, _label in ROLES},
}
_YEAR = re.compile(r"^(\d{4})")
_SPLIT = re.compile(r"\s*[;/]\s*")


def _names(role: str, value: str) -> list[str]:
    """The names a credit field holds (composers and producers may be several)."""

    if not value:
        return []
    parts = [value] if role == "publisher" else _SPLIT.split(value)
    seen: list[str] = []
    for part in parts:
        name = " ".join(part.split())
        if name and name not in seen:
            seen.append(name)
    return seen


def _empty() -> dict[str, Any]:
    return {
        "meta": {"run": None, "last_batch": 0, "full": False, "tracks": 0},
        "albums": [],
        "artists": [],
        "none": {"count": 0, "tracks": []},
        **{role: {} for role, _label in ROLES},
    }


def load(host: Host, run: str) -> dict[str, Any]:
    """The run's totals from the store (empty for a new run)."""

    state = {part: host.get(key) for part, key in _KEYS.items()}
    meta = state.get("meta")
    if not isinstance(meta, dict) or meta.get("run") != run:
        fresh = _empty()
        fresh["meta"]["run"] = run
        return fresh
    empty = _empty()
    return {part: state[part] if state[part] is not None else empty[part] for part in _KEYS}


def save(host: Host, state: dict[str, Any]) -> bool:
    """Keep the totals; the meta entry last, so a batch counts only once every part is kept."""

    for part, key in _KEYS.items():
        if part != "meta" and not host.set(key, state[part]):
            return False
    return host.set(_KEYS["meta"], state["meta"])


def _index(table: list[str], positions: dict[str, int], value: str) -> int:
    position = positions.get(value)
    if position is None:
        position = positions[value] = len(table)
        table.append(value)
    return position


def count(state: dict[str, Any], tracks: Any) -> None:
    """Add a batch's tracks to the totals."""

    meta = state["meta"]
    albums = {value: index for index, value in enumerate(state["albums"])}
    artists = {value: index for index, value in enumerate(state["artists"])}
    for track in tracks:
        meta["tracks"] += 1
        artist = track.text("artist")
        album = track.text("album")
        album_key = f"{track.text('album_artist') or artist}\u0000{album}" if album else ""
        match = _YEAR.match(track.text("date"))
        year = int(match.group(1)) if match else None
        named = False
        for role, _label in ROLES:
            for name in _names(role, track.text(role)):
                named = True
                entry = state[role].setdefault(name, [0, [], [], None, None])
                entry[0] += 1
                if album_key:
                    album_index = _index(state["albums"], albums, album_key)
                    if album_index not in entry[1]:
                        entry[1].append(album_index)
                if artist:
                    artist_index = _index(state["artists"], artists, artist)
                    if artist_index not in entry[2]:
                        entry[2].append(artist_index)
                if year is not None:
                    entry[3] = year if entry[3] is None else min(entry[3], year)
                    entry[4] = year if entry[4] is None else max(entry[4], year)
        if not named:
            none = state["none"]
            none["count"] += 1
            if len(none["tracks"]) < MAX_NONE_LISTED:
                none["tracks"].append([track.text("title"), artist, album, year])


@PLUGIN.report(CONTRIBUTION)
def credits(batch: Batch, results: Results, host: Host) -> None:
    state = load(host, batch.run)
    meta = state["meta"]
    if batch.index <= int(meta.get("last_batch", 0)) or meta.get("full"):
        return  # counted already (a continued run), or the store is full
    count(state, batch.tracks)
    meta["last_batch"] = batch.index
    if not save(host, state):
        host.set(_KEYS["meta"], {**meta, "full": True, "last_batch": batch.index})
        host.log("The credits index outgrew the plugin's store; it stops growing here.", "warning")
    host.progress(batch.index, batch.count)


def rows(state: dict[str, Any], options: dict[str, Any]) -> tuple[list[list[Any]], list[str]]:
    """The table's rows and its summary lines, in a fixed order."""

    max_rows = int(options.get("max-rows", 5_000))
    min_tracks = int(options.get("min-tracks", 1))
    named: list[list[Any]] = []
    counts: list[str] = []
    for role, label in ROLES:
        entries = state[role]
        counts.append(f"{len(entries)} {label.lower()}{'s' if len(entries) != 1 else ''}")
        ordered = sorted(entries.items(), key=lambda item: (-item[1][0], item[0].casefold()))
        for name, (tracks, albums, artists, first, last) in ordered:
            if tracks < min_tracks:
                continue
            with_names = [state["artists"][index] for index in artists]
            shown = "; ".join(sorted(with_names, key=str.casefold)[:WORKED_WITH_SHOWN])
            if len(with_names) > WORKED_WITH_SHOWN:
                shown += f" and {len(with_names) - WORKED_WITH_SHOWN} more"
            named.append([label, name, tracks, len(albums), len(artists), first, last, shown])
    summary = [f"{state['meta']['tracks']} tracks: {', '.join(counts)}."]
    if len(named) > max_rows:
        summary.append(f"The {max_rows} names with the most tracks are listed of {len(named)}.")
        named = named[:max_rows]
    none = state["none"]
    if none["count"]:
        summary.append(f"{none['count']} tracks name no composer, producer or label.")
    table = list(named)
    if options.get("include-none", True):
        for title, artist, album, year in none["tracks"]:
            table.append(
                ["No credits", title, 1, 1 if album else 0, 1 if artist else 0, year, year, artist]
            )
        if none["count"] > len(none["tracks"]):
            summary.append(f"The first {len(none['tracks'])} of them are listed.")
    if state["meta"].get("full"):
        summary.append("The index outgrew the plugin's store, so its counts are partial.")
    return table, summary


@PLUGIN.finish(CONTRIBUTION)
def report(done: Finish, host: Host) -> Report:
    state = load(host, done.run)
    table, summary = rows(state, dict(done.options))
    start = (done.page - 1) * PAGE_ROWS
    page = table[start : start + PAGE_ROWS]
    return Report(
        title="Credits index",
        columns=list(COLUMNS),
        rows=page,
        summary=summary,
        more=start + PAGE_ROWS < len(table),
    )


__all__ = ["COLUMNS", "CONTRIBUTION", "PAGE_ROWS", "PLUGIN", "count", "load", "rows", "save"]
