"""History at risk in the connected music libraries, from local settings and plans alone."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from beatneat.application.media_server_settings import MediaServerConnection, map_server_path
from beatneat.domain.lossless_conversion import WAV_SOURCE_SUFFIXES, is_lossless_conversion_source

if TYPE_CHECKING:
    from beatneat.audio.id3_reader import ID3Metadata
    from beatneat.audio.id3_writer import ManagedID3Values
    from beatneat.config import UserSettings
    from beatneat.db.repositories import InventoryRecord
    from beatneat.domain.naming import NamingMetadata

type Move = tuple[Path | str, Path | str]
type Change = tuple[Path | str, Path | str, bool]
type Connections = tuple[tuple[str, MediaServerConnection], ...]
SONG_FIELDS = frozenset(("title", "album", "album_artist", "track_number", "disc_number"))


def song_tags_changed(
    before: InventoryRecord | ID3Metadata, after: ManagedID3Values | NamingMetadata
) -> bool:
    """Compare the final values, including clears, after locks and write policies."""
    return any(getattr(before, key) != getattr(after, key) for key in SONG_FIELDS)


def connections(settings: UserSettings) -> Connections:
    """Snapshot the two local mappings once. Never probe the server or its credentials."""
    return tuple(
        (label, server)
        for label, server in (
            ("Jellyfin", settings.media_server_jellyfin),
            ("Emby", settings.media_server_emby),
        )
        if server.enabled and server.url
    )


def _groups(songs: dict[str, set[str]]) -> Iterable[tuple[str, int]]:
    # Name the servers together only when the very same songs are affected.
    if len(songs) == 2 and songs["Jellyfin"] == songs["Emby"]:
        yield "Jellyfin and Emby", len(songs["Jellyfin"])
    else:
        for name, sources in songs.items():
            yield name, len(sources)


def preview_changes(settings: UserSettings, changes: Iterable[Change]) -> dict[str, Any]:
    return history_risks(connections(settings), changes)


def history_risks(
    servers: Connections, changes: Iterable[Change], *, fallback: bool = False
) -> dict[str, Any]:
    # Comparing Path objects would miss changed capital letters on Windows.
    return _risks(
        servers,
        ((str(source), str(source) != str(target), tagged) for source, target, tagged in changes),
        fallback=fallback,
    )


def split_lossless_conversion_sources(
    paths: Sequence[Path], settings: UserSettings
) -> tuple[list[Path], list[Path]]:
    """(WAV/SHN conversion sources, every other path), each in request order (0.7.42).

    0.8.61: under ``wav_processing`` = ``tag_in_place`` a WAV is an ordinary Library path,
    researched and tagged in place; SHN is always a conversion source."""

    in_place = settings.wav_processing == "tag_in_place"

    def converts(path: Path) -> bool:
        return is_lossless_conversion_source(path) and not (
            in_place and path.suffix.casefold() in WAV_SOURCE_SUFFIXES
        )

    sources = [path for path in paths if converts(path)]
    others = [path for path in paths if not converts(path)]
    return sources, others


def replacement_preview(
    servers: Connections, settings: UserSettings, paths: Iterable[Path]
) -> dict[str, Any]:
    if not servers or not (
        settings.lossless_conversion_enabled and settings.lossless_conversion_replace_originals
    ):
        return {}
    sources = list(paths)
    return full_auto_preview(
        servers, sources, set(sources), settings.full_auto_media_server_history, conversion=True
    )


def selection_preview(settings: UserSettings, paths: Sequence[Path]) -> dict[str, Any]:
    """Before the desktop starts its worker, use only the selection and saved settings."""
    servers = connections(settings)
    if not servers:
        return {}
    converting, other = split_lossless_conversion_sources(paths, settings)
    possible = set(other) if settings.path_update_mode == "standardized" else set()
    return combined_preview(
        (
            full_auto_preview(servers, other, possible, settings.full_auto_media_server_history),
            replacement_preview(servers, settings, converting),
        )
    )


def full_auto_preview(
    servers: Connections,
    paths: Iterable[Path],
    may_move: set[Path],
    policy: str,
    *,
    conversion: bool = False,
    rename_only: set[str] | None = None,
) -> dict[str, Any]:
    """Bind possible moves now. A tag-only change needs the exact proposal after research."""
    return _risks(
        servers,
        (
            (
                str(path),
                path in may_move,
                not conversion and (not rename_only or str(path) not in rename_only),
            )
            for path in paths
        ),
        policy=policy,
    )


def _risks(
    servers: Connections,
    changes: Iterable[tuple[str, bool, bool]],
    *,
    policy: str | None = None,
    fallback: bool = False,
) -> dict[str, Any]:
    """Count distinct audio sources per fact. Never count a sidecar, cover or retained copy."""
    if not servers:
        return {}
    playlists: dict[str, set[str]] = {}
    plays: dict[str, set[str]] = {}
    possible = policy is not None
    holds = []
    check_tags = []
    for path, moved, tagged in changes:
        names = []
        for name, server in servers:
            loses_plays = tagged and (moved or name == "Emby")
            if not (moved or loses_plays):
                continue
            # No mappings means unknown scope. Warn about every affected song on
            # this server, without broadening any refresh request.
            if server.mappings and map_server_path(path, server.mappings) is None:
                continue
            names.append(name)
            if moved:
                playlists.setdefault(name, set()).add(path)
            if loses_plays:
                plays.setdefault(name, set()).add(path)
        if names and policy == "review":
            if moved:
                holds.append({"path": path, "servers": names})
            else:
                check_tags.append(path)
    if not playlists and not plays:
        return {}
    return {
        **({"full_auto_media_server_history": policy} if possible else {}),
        **({"media_server_review_holds": holds} if holds else {}),
        **({"media_server_tag_checks": check_tags} if check_tags else {}),
        "media_server_warning": _warning(
            _groups(playlists), _groups(plays), policy, fallback=fallback
        ),
        **({"media_server_move_if_conversion_fails": True} if fallback else {}),
        "media_server_risks": [
            {
                "server": name,
                "playlists": len(playlists.get(name, ())),
                "play_history": len(plays.get(name, ())),
            }
            for name, _ in servers
            if name in playlists or name in plays
        ],
    }


def _warning(
    playlists: Iterable[tuple[str, int]],
    plays: Iterable[tuple[str, int]],
    policy: str | None,
    *,
    fallback: bool = False,
) -> str:
    possible = policy is not None
    lines = []
    for label, count in playlists:
        verb = "may move" if possible or fallback else "moves" if count == 1 else "move"
        lead = "If conversion fails, " if fallback else ""
        lines.append(
            f"{lead}{count:,} of these songs {verb} and can drop out of playlists in {label}."
        )
    for label, count in plays:
        songs = "1 song" if count == 1 else f"{count:,} songs"
        condition = (
            " if the title, album, album artist, track number or disc number changes"
            if possible
            else ""
        )
        lines.append(f"Play counts and favourites of {songs} can be lost in {label}{condition}.")
    if policy == "review":
        lines.append("Full Auto leaves affected songs in Review.")
    return " ".join(lines)


def warning_lines(document: Mapping[str, Any]) -> tuple[str, ...]:
    warning = document.get("media_server_warning")
    return (warning,) if isinstance(warning, str) and warning else ()


def combined_preview(entries: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Combine disjoint batches without sending file paths or private hold details."""
    playlists: dict[str, int] = {}
    history: dict[str, int] = {}
    policy = None
    for entry in entries:
        for row in entry.get("media_server_risks", []):
            policy = entry["full_auto_media_server_history"]
            name = row["server"]
            playlists[name] = playlists.get(name, 0) + row["playlists"]
            history[name] = history.get(name, 0) + row["play_history"]
    if not playlists:
        return {}
    return {
        "full_auto_media_server_history": policy,
        "media_server_warning": _warning(
            ((name, n) for name, n in playlists.items() if n),
            ((name, n) for name, n in history.items() if n),
            policy,
        ),
        "media_server_risks": [
            {"server": name, "playlists": n, "play_history": history[name]}
            for name, n in playlists.items()
        ],
    }


def preview_moves(
    settings: UserSettings, moves: Iterable[Move], *, fallback: bool = False
) -> dict[str, Any]:
    return history_risks(
        connections(settings),
        ((source, target, False) for source, target in moves),
        fallback=fallback,
    )


def emby(settings: UserSettings) -> Connections:
    """An edit at the same location can cost plays only in Emby."""
    return tuple(row for row in connections(settings) if row[0] == "Emby")


def edited_songs(rows: Iterable[Mapping[str, Any]]) -> Iterable[str]:
    """Only actual edits come through the tag editor's final diff."""
    return (
        row["path"]
        for row in rows
        if any(change["field"] in SONG_FIELDS for change in row["changes"])
    )


def preview_tags(servers: Connections, paths: Iterable[str]) -> dict[str, Any]:
    return history_risks(servers, ((path, path, True) for path in paths))


def preview_rewrites(settings: UserSettings, rows: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    return preview_tags(
        emby(settings), (row["path"] for row in rows if not SONG_FIELDS.isdisjoint(row["proposed"]))
    )


def hold(servers: list[str], *, tags: bool = False) -> dict[str, Any]:
    risk = (
        "changing tags could lose plays and favourites"
        if tags
        else "moving this song could remove it from playlists"
    )
    return {
        "outcome": "media_server_review_required",
        "requires_attention": True,
        "message": f"Check this song in Review because {risk} in {' and '.join(servers)}.",
        "classification": {"media_servers": servers},
    }


def summary(
    items: Iterable[Mapping[str, Any]], conversions: Iterable[Mapping[str, Any]] = ()
) -> dict[str, Any]:
    held = [
        item["recovery_classification"]["media_servers"]
        for item in items
        if item.get("outcome") == "media_server_review_required"
    ]
    held.extend(row["servers"] for row in conversions)
    if not held:
        return {}
    return summary_counts(len(held), (name for group in held for name in group))


def summary_counts(count: int, names: Iterable[str]) -> dict[str, Any]:
    if not count:
        return {}
    servers = sorted(set(names), reverse=True)
    label = " and ".join(servers)
    subject = "1 song waits" if count == 1 else f"{count:,} songs wait"
    return {
        "media_server_review_count": count,
        "media_server_review_servers": servers,
        "media_server_summary": f"{subject} in Review to protect history in {label}.",
    }
