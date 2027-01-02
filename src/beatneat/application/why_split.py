"""Why a player shows one album more than once. Reads songs, never writes and asks no player.

The Library finds the songs by their saved album title. What the players look at is then read from
the songs themselves, so that a new scan isn't needed and several album artists stay several. The
rules are measured (``domain/player_albums``): a difference for which no player splits an album is
listed as such, never as a reason.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from functools import lru_cache
from pathlib import Path
from threading import Event
from typing import Any

from sqlalchemy import select

from beatneat.application.album_index import library_scope
from beatneat.application.album_spelling import owner_spelling_order
from beatneat.application.gui_yield import pause_for_gui
from beatneat.application.volume_reachability import volume_answers_cached, volume_root
from beatneat.application.worker_reads import inventory_rows_estimate
from beatneat.audio.album_tags import AlbumTags, read_album_tags
from beatneat.audio.id3_writer import ID3WriteError
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import (
    InventoryRecord,
    InventoryRepository,
    _inventory_filter_expression,
)
from beatneat.domain.album_details import MAX_ALBUM_DETAIL_SONGS
from beatneat.domain.artist_names import PreferredSpellings, is_multi_valued
from beatneat.domain.curation_rules import preferred_spellings
from beatneat.domain.pipeline import ReviewState
from beatneat.domain.player_albums import (
    FACTS,
    PLAYERS,
    Albums,
    AlbumSong,
    Split,
    disc_folder,
    splits,
    usual_value,
    value_of,
)
from beatneat.domain.plex_album_duplicates import album_title_identity, artist_identity_key

type Progress = Callable[[int, int, str], None]
type Observation = Callable[[Sequence[InventoryRecord]], Mapping[int, str]]
type Document = dict[str, Any]
# Differences for which no player splits an album.
OTHERS = ("disc", "date", "format", "release_type", "artist_id", "album_sort", "album_artist_sort")


def _visible(text: str) -> str:
    return "".join(c for c in text if unicodedata.category(c) not in {"Cc", "Cf"})


def _stop(cancel: Event | None) -> None:
    if cancel and cancel.is_set():
        raise InterruptedError


def _saved(row: InventoryRecord) -> AlbumTags:
    return AlbumTags(
        title=row.title or "",
        album=row.album or "",
        owners=(row.album_artist,) if row.album_artist else (),
        singers=(row.artist,) if row.artist else (),
        number=row.track_number or None,
        disc=row.disc_number or None,
    )


def _read(
    rows: Sequence[InventoryRecord], progress: Progress | None, cancel: Event | None
) -> tuple[dict[int, AlbumTags], list[int], list[str]]:
    """The tags of every song, the songs known only from the last scan, and the drives that are
    off."""

    tags: dict[int, AlbumTags] = {}
    saved: list[int] = []
    away: dict[Path, bool] = {}
    for done, row in enumerate(rows):
        _stop(cancel)
        if progress:
            progress(done, len(rows), "songs")
        pause_for_gui()
        root = volume_root(row.path)
        if root not in away:
            away[root] = not volume_answers_cached(root)
        try:
            if away[root]:
                raise OSError(root)
            tags[row.id] = read_album_tags(row.path)
        except (ID3WriteError, OSError, ValueError):
            tags[row.id] = _saved(row)
            saved.append(row.id)
    if progress:
        progress(len(rows), len(rows), "songs")
    return tags, saved, [str(root) for root, off in away.items() if off]


def _songs(
    rows: Sequence[InventoryRecord], tags: Mapping[int, AlbumTags], saved: Sequence[int]
) -> list[AlbumSong]:
    songs = [
        AlbumSong(
            row.id,
            row.path.parent.as_posix(),
            item.album,
            item.owners,
            item.singers,
            item.number,
            item.disc,
            item.release_id,
            item.version,
            item.compilation,
            item.title or row.title or row.filename,
            row.filename,
        )
        for row in rows
        for item in (tags[row.id],)
    ]
    known = [song for song in songs if song.key not in saved]
    if not known:
        return songs
    # The Library doesn't keep these three. What it can't know is no difference.
    unknown = {
        "release_id": usual_value(known, "release_id"),
        "version": usual_value(known, "version"),
        "compilation": usual_value(known, "compilation"),
    }
    return [
        replace(song, **unknown) if song.key in saved else song  # type: ignore[arg-type]
        for song in songs
    ]


def _text(song: AlbumSong, fact: str, folders: Mapping[int, str]) -> str | None:
    if fact == "folder":
        return folders[song.key]
    if fact == "number":
        return None if not song.number else f"{song.disc or 1}-{song.number}"
    value = value_of(song, fact)
    if isinstance(value, tuple):
        # A literal separator belongs to one name. Without quoting it, two
        # different credits can collapse to one group and lose their reason.
        return (
            " · ".join(
                '"' + name.replace('"', '""') + '"' if " · " in name or '"' in name else name
                for name in value
            )
            or None
        )
    return ("1" if value is True else str(value)) if value else None


def _differences(
    songs: Sequence[AlbumSong],
    tags: Mapping[int, AlbumTags],
    saved: Sequence[int],
    folders: Mapping[int, str],
    reasons: set[str],
) -> list[Document]:
    found = []
    for field in (*FACTS, *OTHERS):
        values: dict[int, str | None] = {}
        for song in songs:
            if song.key in saved and field in {"release_id", "version", "compilation"}:
                continue
            if field in FACTS:
                values[song.key] = _text(song, field, folders)
            elif field == "disc":
                values[song.key] = str(song.disc) if song.disc else None
            elif song.key not in saved:
                values[song.key] = dict(tags[song.key].others).get(field)
        groups: dict[str | None, list[int]] = {}
        for key, value in values.items():
            groups.setdefault(value, []).append(key)
        if field == "number":
            groups = {
                value: ids
                for value, ids in groups.items()
                if len(ids) > 1 and (value or field in reasons)
            }
        if len(groups) > (field != "number"):
            found.append(
                {
                    "field": field,
                    "splits": field in reasons,
                    "groups": [{"value": value, "ids": ids} for value, ids in groups.items()],
                }
            )
    return found


def _blocks(found: Sequence[Split], songs: Sequence[AlbumSong]) -> list[Document]:
    """One entry for the same songs apart from the same others, whichever player shows it."""

    folder = {song.key: song.folder for song in songs}
    release = {song.key: song.release_id for song in songs}
    blocks: dict[tuple[tuple[int, ...], tuple[int, ...]], Document] = {}
    for split in found:
        for apart in split.apart:
            block = blocks.setdefault(
                (apart.songs, split.main),
                {
                    "songs": list(apart.songs),
                    "beside": list(split.main),
                    "leave": apart.leave,
                    "shown": [],
                    "cures": [],
                },
            )
            block["shown"].append(
                {
                    "players": list(split.players),
                    "albums": split.albums,
                    "reasons": list(apart.reasons),
                }
            )
            releases = {release[key] for key in (*apart.songs, *split.main) if release[key]}
            if apart.leave or len(releases) > 1:
                continue
            cures = apart.cures
            if all(disc_folder(folder[key]) for key in apart.songs):
                # A folder for each disc is right. Only without another way it is the folder.
                cures = tuple(cure for cure in cures if "folder" not in cure) or cures
            for cure in cures:
                for known in block["cures"]:
                    if known["same"] == list(cure):
                        known["players"] += split.players
                        break
                else:
                    block["cures"].append({"same": list(cure), "players": list(split.players)})
    order = list(PLAYERS)
    for block in blocks.values():
        for cure in block["cures"]:
            cure["players"].sort(key=order.index)
    return list(blocks.values())


def _compatible(songs: Sequence[AlbumSong], tags: Mapping[int, AlbumTags]) -> bool:
    """A shared search key can hide a disc number, year, article or edition name."""
    titles = {
        tuple(re.findall(r"\w+", unicodedata.normalize("NFC", _visible(song.album)).casefold()))
        for song in songs
    }
    if len(titles) != 1 or () in titles:
        return False
    if len({(s.disc, s.release_id, s.version, s.compilation) for s in songs}) != 1:
        return False
    numbers = [song.number for song in songs if song.number]
    if len(numbers) != len(set(numbers)):
        return False
    evidence = [dict(tags[song.key].others) for song in songs]
    return all(
        len({row[field] for row in evidence if field in row}) <= 1
        for field in ("date", "artist_id", "release_type")
    )


def _suggestion(
    factory: SessionFactory,
    settings: UserSettings,
    rows: Mapping[int, InventoryRecord],
    songs: Sequence[AlbumSong],
    tags: Mapping[int, AlbumTags],
) -> Document | None:
    """The value that most songs of one folder have, for the few that say something else, if that
    makes one album of the folder in a player and more albums in none. Never across two editions,
    releases or discs."""

    if settings.backup_strategy != "full_file":
        return None
    now = {player: rule(songs) for player, rule in PLAYERS.items()}
    groups: dict[str, list[int]] = {}
    for place, song in enumerate(songs):
        groups.setdefault(song.folder, []).append(place)
    candidates = [
        places
        for places in groups.values()
        if len(places) >= 3 and _compatible([songs[i] for i in places], tags)
    ]
    choose = owner_spelling_order(
        factory,
        preferred=PreferredSpellings.of(
            preferred_spellings(settings.artist_name_preferred_spellings)
        ),
        release_credit=None,
        keep_billing=True,
    )
    for field in ("album_artist", "album"):
        if field == "album_artist" and any(
            len(song.owners) > 1 or any(map(is_multi_valued, song.owners)) for song in songs
        ):
            continue
        for places in candidates:
            values = {
                song.key: song.album if field == "album" else next(iter(song.owners), None)
                for song in (songs[place] for place in places)
            }
            counted = Counter(values.values())
            value, most = counted.most_common(1)[0]
            if (
                not value
                or most < 2
                or 2 * most <= len(places)
                or not value.isprintable()
                or value != " ".join(value.split())
                or len(value) > 512
            ):
                continue
            choice = choose(value, [value]) if field == "album_artist" else None
            if choice and choice[0] != value:
                continue
            # A different, nonempty album credit needs support from the song itself.
            if field == "album_artist":
                owner = artist_identity_key(value)
                if not owner or any(
                    s.owners
                    and artist_identity_key(s.owners[0]) != owner
                    and owner not in map(artist_identity_key, s.singers)
                    for s in (songs[i] for i in places)
                ):
                    continue
            wrong = [text for text, _ in counted.most_common() if text != value]
            # One wrong value at a time. If that is not enough, all of them together.
            for was in [[text] for text in wrong] + ([wrong] if len(wrong) > 1 else []):
                some = {key for key, text in values.items() if text != value and text in was}
                if any(
                    rows[key].review_state != ReviewState.NOT_READY or rows[key].candidate_count
                    for key in some
                ):
                    continue
                change = {"owners": (value,)} if field == "album_artist" else {"album": value}
                then = [replace(song, **change) if song.key in some else song for song in songs]
                after = {player: rule(then) for player, rule in PLAYERS.items()}

                def one_album(albums: Albums, places: Sequence[int] = places) -> bool:
                    return len({albums[place] for place in places}) == 1

                better = [
                    player
                    for player in PLAYERS
                    if one_album(after[player]) and not one_album(now[player])
                ]
                if not better or any(
                    len(set(after[player])) > len(set(now[player])) for player in PLAYERS
                ):
                    continue
                proposal: Document = {
                    "field": field,
                    "value": value,
                    "was": was,
                    "players": better,
                    "tracks": [
                        {
                            "inventory_id": song.key,
                            "path": str(rows[song.key].path),
                            "actions": [{"action": "set", "field": field, "value": value}],
                        }
                        for song in songs
                        if song.key in some
                    ],
                }
                if len(was) > 1:
                    proposal["previous"] = [
                        values[track["inventory_id"]] for track in proposal["tracks"]
                    ]
                return proposal
    return None


def explain(
    factory: SessionFactory,
    title: str,
    *,
    settings: UserSettings | None = None,
    observed: Observation | None = None,
    progress: Progress | None = None,
    cancel: Event | None = None,
) -> Document:
    """Find the songs of this album title, whoever the artist is, and say who splits them and why.
    Memory and result are bounded by ``MAX_ALBUM_DETAIL_SONGS``."""

    if not isinstance(title, str) or len(title) > 512 or not _visible(title).strip():
        raise ValueError("Enter an album title of up to 512 characters.")

    @lru_cache(maxsize=2048)
    def identity(text: str) -> str:
        return album_title_identity(_visible(text)).key

    wanted = identity(title)
    result: Document = {
        "title": title,
        "songs": [],
        "splits": [],
        "differences": [],
        "saved": [],
        "away": [],
        "changed": [],
        "ambiguous": [],
        "hidden": False,
        "suggestion": None,
        "plex": [],
        "limited": False,
    }
    ids: list[int] = []
    total = inventory_rows_estimate(factory)
    model = InventoryRecordModel
    with factory() as session:
        where = _inventory_filter_expression(library_scope(session))
        query = select(model.id, model.album).where(model.album.is_not(None)).order_by(model.id)
        if where is not None:
            query = query.where(where)
        for chunk in session.execute(query.execution_options(yield_per=512)).partitions():
            _stop(cancel)
            pause_for_gui()
            for key, album in chunk:
                if album and identity(album) == wanted:
                    ids.append(key)
                    if len(ids) > MAX_ALBUM_DETAIL_SONGS:
                        result["limited"] = True
                        return result
            if progress:
                progress(min(chunk[-1][0], total), total, "titles")
        records = InventoryRepository(session).get_by_ids(ids)
    if len(records) != len(ids) or any(
        identity(row.album or "") != wanted for row in records.values()
    ):
        raise ValueError("The album changed. Check it again.")
    tags, saved, result["away"] = _read(list(records.values()), progress, cancel)
    _stop(cancel)
    changed = [key for key in records if identity(tags[key].album) != wanted]
    rows = {key: row for key, row in records.items() if key not in changed}
    result["saved"] = [key for key in saved if key in rows]
    result["ambiguous"] = [key for key in rows if tags[key].ambiguous]
    result["changed"] = [
        {"id": key, "file": records[key].filename, "album": tags[key].album or None}
        for key in changed
    ]
    result["songs"] = [
        {
            "id": key,
            "title": tags[key].title or row.title or row.filename,
            "file": row.filename,
            "folder": str(row.path.parent),
            "artist": " · ".join(tags[key].singers) or None,
            "track": tags[key].number,
            "disc": tags[key].disc,
        }
        for key, row in rows.items()
    ]
    if len(rows) < 2:
        return result
    songs = _songs(list(rows.values()), tags, saved)
    found = splits(songs)
    _stop(cancel)
    result["splits"] = _blocks(found, songs)
    incomplete = saved or changed or result["ambiguous"]
    if incomplete:
        for block in result["splits"]:
            block["cures"] = []
    reasons = {reason for split in found for apart in split.apart for reason in apart.reasons}
    folders = {key: str(row.path.parent) for key, row in rows.items()}
    result["differences"] = _differences(songs, tags, saved, folders, reasons)
    result["hidden"] = any(
        text and (_visible(text) != text or " ".join(text.split()) != text or "\u00a0" in text)
        for item in result["differences"]
        for group in item["groups"]
        for text in (group["value"],)
    )
    if observed and (seen := observed(list(rows.values()))):
        groups: dict[str, list[int]] = {}
        for key, album in seen.items():
            groups.setdefault(album, []).append(key)
        result["plex"] = list(groups.values())
    _stop(cancel)
    if found and not incomplete:
        result["suggestion"] = _suggestion(factory, settings or UserSettings(), rows, songs, tags)
    return result
