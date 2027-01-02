"""Read-only local metadata indexes. No providers, media opens or per-key database walks."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import partial
from heapq import nsmallest
from operator import itemgetter
from pathlib import PureWindowsPath
from threading import Event, Lock
from typing import Any

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QLineEdit
from sqlalchemy import select

from beatneat.application.gui_yield import release_pausing
from beatneat.db.engine import SessionFactory
from beatneat.db.models import IdentificationCandidateModel as Release
from beatneat.db.models import InventoryRecordModel as Track
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.genre_policy import is_junk_genre
from beatneat.domain.genre_values import genres_from_document
from beatneat.domain.identification import ReviewQueueItem
from beatneat.domain.library import InventoryFilter
from beatneat.domain.tag_editor import MULTI_VALUE_FIELDS
from beatneat.ui import review_messages as words
from beatneat.ui.local_choices import (
    BEGINS,
    HOLDS,
    SAME_NAME,
    SAME_SPELLING,
    Choice,
    CountedNames,
    Names,
    Read,
    Suggestions,
    best_rows,
    counted_names,
    folded,
    in_order,
    part_at_cursor,
    rank,
    replace_text,
)

_PAGE = 256
_LIMIT = 10
_LONG_LIMIT = 40
_RELEASE_BATCH = 4096
type Ranked = Names[tuple[str, str, int]]


class Group:
    """Each name as it was written first, and how often it is there.

    Two dictionaries of plain values: Python's garbage collection leaves such ones out. With a
    pair for each name it walked through all of them, again and again while the library was read."""

    __slots__ = ("counts", "names")

    def __init__(self) -> None:
        self.names: dict[str, str] = {}
        self.counts: dict[str, int] = {}


@dataclass(slots=True)
class Album:
    name: str
    key: str
    artists: set[str]
    tracks: int = 0


@dataclass(slots=True)
class Index:
    groups: list[Ranked]
    tracks: list[tuple[str, str, str]]
    albums: dict[str, Album]

    def release(self) -> None:
        """Drop a detached index in small batches so changing pages stays responsive."""
        for names in self.groups:
            if len(names) > _RELEASE_BATCH and names.let_go(_RELEASE_BATCH):
                QTimer.singleShot(0, self.release)
                return
        if len(self.tracks) > _RELEASE_BATCH:
            del self.tracks[-_RELEASE_BATCH:]
            QTimer.singleShot(0, self.release)
            return
        if len(self.albums) > _RELEASE_BATCH:
            for _ in range(_RELEASE_BATCH):
                self.albums.popitem()
            QTimer.singleShot(0, self.release)


def _rank(group: Group) -> CountedNames:
    """The group's names in their order. The group is empty afterwards: freed in one go, the names
    of a large library would keep Python's lock, and the window would wait."""
    ranked = counted_names(group.counts, group.names)
    release_pausing(group.names, group.counts)
    return ranked


def _add(group: Group, value: str, *, spellings: bool = False) -> None:
    """Count a name. ``spellings``: apart from the same name in other capitals."""
    if value:
        key = value if spellings else value.lower()
        group.names.setdefault(key, value)
        group.counts[key] = group.counts.get(key, 0) + 1


def _song_key(label: str) -> str:
    """Folded, with each of the song's names between two dots."""
    return f" · {folded(label)} · "


def _read_index(
    factory: SessionFactory,
    filters: InventoryFilter,
    field: str,
    stop: Event,
    spellings: bool = False,
) -> Index:
    """Keyset pagination bounds both DB materialization and cancellation latency."""
    groups = [Group() for _ in range(4)]
    index = Index([], [], {})
    columns: tuple[Any, ...]
    if field == "genre":
        columns = (Track.genre, Track.genres)
    elif field == "album":
        edition = (
            select(Release.edition)
            .where(
                Release.inventory_record_id == Track.id,
                Release.status == "applied",
                Release.album == Track.album,
                Release.edition.is_not(None),
            )
            .order_by(Release.rank)
            .limit(1)
            .scalar_subquery()
        )
        columns = (Track.album, Track.artist, Track.album_artist, Track.year, edition)
    elif field in ("search", "path"):
        columns = (Track.artist, Track.album, Track.title, Track.path)
    else:
        columns = (
            {
                "artist": Track.artist,
                "album_artist": Track.album_artist,
                "composer": Track.composer,
            }[field],
        )
    junk = frozenset(filters.browse.junk_genres)
    with factory() as session:
        where = InventoryRepository(session).filter_expression(filters)
        statement = select(Track.id, *columns).order_by(Track.id).limit(_PAGE)
        if where is not None:
            statement = statement.where(where)
        # Read scalar columns through the existing transaction. Keep each batch small
        # enough that the UI can run between reads, even with a large metadata index.
        connection = session.connection()
        last = 0
        while not stop.is_set():
            page = connection.execute(statement.where(Track.id > last)).all()
            if not page:
                break
            for row in page:
                last = row[0]
                if field == "genre":
                    names = genres_from_document(row[2]) or (row[1] or "",)
                    for name in {name.strip().lower(): name.strip() for name in names}.values():
                        if name and not is_junk_genre(name, junk):
                            _add(groups[0], name, spellings=spellings)
                elif field == "search":
                    for group, value in zip(groups, row[1:], strict=True):
                        _add(group, value or "")
                elif field == "path":
                    path = row[4]
                    if len(path.splitlines()) == 1 and path == path.strip():
                        label = " · ".join(v for v in (row[3], row[1], row[2], path) if v)
                        index.tracks.append((_song_key(label), label, path))
                elif field == "album":
                    if row[1]:
                        by = row[3] or row[2] or ""
                        label = " · ".join(str(v) for v in (row[1], by, row[4], row[5]) if v)
                        album = index.albums.get(label)
                        if album is None:
                            album = Album(row[1], folded(label), set())
                            index.albums[label] = album
                        album.tracks += 1
                        artists = album.artists
                        if by:
                            artists.add(folded(by))
                        for name in (row[2] or "").split(";"):
                            if name.strip():
                                artists.add(folded(name.strip()))
                else:
                    for value in (
                        (row[1] or "").split(";")
                        if field in MULTI_VALUE_FIELDS
                        else (row[1] or "",)
                    ):
                        _add(groups[0], value.strip(), spellings=spellings)
            if len(page) < _PAGE:
                break
            del page
    # Rank once. Subsequent queries can stop after a handful of matching labels.
    if not stop.is_set():
        index.groups = [_rank(group) for group in groups]
        index.tracks = in_order(index.tracks, lambda track: (track[0], track[2]))
    return index


def _labels() -> tuple[str, ...]:
    return words.FIELD_ARTIST(), words.FIELD_ALBUM(), words.FIELD_TITLE(), words.LIBRARY_FILE()


def _found_text(value: str, *, path: bool) -> str:
    """What the Library's search takes for this name. A full path may exceed its limit."""
    for text in (value, PureWindowsPath(value).name) if path else (value,):
        try:
            InventoryFilter(text=text)
        except ValueError:
            continue
        return text
    return ""


def _usable(words: Callable[[str], str], row: tuple[str, str, int]) -> bool:
    return bool(words(row[1]))


def _songs(tracks: Sequence[tuple[str, str, str]], typed: str) -> list[Choice]:
    needle = folded(typed)
    found: dict[int, list[Choice]] = {SAME_SPELLING: [], SAME_NAME: [], BEGINS: [], HOLDS: []}
    files = (f"\\{needle} · ", f"/{needle} · ")
    for key, label, path in tracks:
        if needle not in key:
            continue
        if f" · {needle} · " in key or key.endswith(files):
            same = typed in label.split(" · ") or path.endswith(typed)
            place = SAME_SPELLING if same else SAME_NAME
        else:
            place = BEGINS if f" · {needle}" in key else HOLDS
        if len(found[place]) < _LONG_LIMIT:
            found[place].append(Choice(label, path))
        if len(found[SAME_SPELLING]) == _LONG_LIMIT:
            break
    return [choice for choices in found.values() for choice in choices][:_LONG_LIMIT]


def _albums(albums: Mapping[str, Album], typed: str, artist: str) -> list[Choice]:
    """The albums of the typed artist stand before others of the same rank."""
    needle = folded(typed)
    preferred = {folded(v.strip()) for v in artist.split(";") if v.strip()}
    found = (
        (rank(typed, (album.name,)), album.artists.isdisjoint(preferred), -album.tracks, label)
        for label, album in albums.items()
        if needle in album.key
    )
    return [Choice(row[-1], albums[row[-1]].name) for row in nsmallest(_LONG_LIMIT, found)]


def results(
    index: Index, field: str, query: str, artist: str, labels: Sequence[str]
) -> list[Choice]:
    if field == "path":
        return _songs(index.tracks, query)
    if field == "album":
        return _albums(index.albums, query, artist)
    if field != "search":
        rows = best_rows(index.groups[0], query, _LIMIT, lambda row: row[1])
        return [Choice(f"{value} ({count})", value) for _place, (_name, value, count) in rows]
    found = []
    for kind, (label, group) in enumerate(zip(labels, index.groups, strict=True)):
        words = partial(_found_text, path=kind == 3)
        # The names that the Library's search can't take are left out before the limit counts.
        rows = best_rows(group, query, _LIMIT, itemgetter(1), usable=partial(_usable, words))
        for place, (name, value, count) in rows:
            choice = Choice(f"{label} · {value} ({count})", words(value))
            found.append(((place, -count, name, kind), choice))
    found.sort(key=lambda entry: entry[0])
    return [choice for _place, choice in found]


def review_results(
    items: Sequence[ReviewQueueItem],
    rows: Sequence[int],
    query: str,
    labels: Sequence[str],
    stop: Event,
) -> list[Choice]:
    groups = [Group() for _ in range(4)]
    needle = folded(query)
    for row in rows:
        if stop.is_set():
            return []
        if not 0 <= row < len(items):
            return []
        item = items[row]
        for group, current, proposed in (
            (groups[0], item.current_artist, item.proposed_artist),
            (groups[1], item.current_album, item.proposed_album),
            (groups[2], item.current_title, item.proposed_title),
            (groups[3], item.path, None),
        ):
            if current and needle in folded(current):
                _add(group, current)
            if (
                proposed
                and (not current or current.lower() != proposed.lower())
                and needle in folded(proposed)
            ):
                _add(group, proposed)
    return results(Index([_rank(g) for g in groups], [], {}), "search", query, "", labels)


def review_picker(edit: QLineEdit, model: Any) -> None:
    def find(query: str) -> Read:
        items = getattr(edit.window(), "_review_items", ())
        rows, labels = model.rows, _labels()
        return lambda stop: review_results(items, rows, query, labels, stop)

    picker = Suggestions(edit, find, delay=65)

    def updated() -> None:
        # Only refresh a live request. Escape and acceptance are final for this edit.
        active = picker.active
        picker.dismiss()
        if active and edit.hasFocus() and edit.text():
            picker.timer.start()

    model.modelReset.connect(updated)


def inventory_picker(
    edit: QLineEdit,
    field: str,
    *,
    artist: Callable[[], str] = lambda: "",
    choose: Callable[[Choice], None] | None = None,
    multi: bool = False,
    spellings: bool = False,
    sessions: Callable[[], SessionFactory] | None = None,
) -> Suggestions:
    cache: dict[tuple[int, InventoryFilter], Index] = {}
    lock = Lock()

    def hidden() -> None:
        # A full path and title index can retain hundreds of thousands of strings. Swap
        # generations without waiting for the worker. A late read can only fill the old one.
        nonlocal cache
        old, cache = cache, {}
        if old and lock.acquire(blocking=False):
            try:
                _, index = old.popitem()
            finally:
                lock.release()
            index.release()

    def bounds() -> tuple[int, int]:
        return part_at_cursor(edit) if multi else (0, len(edit.text()))

    def scope() -> tuple[int, InventoryFilter]:
        model = getattr(edit.window(), "inventory_model", None)
        filters = InventoryFilter(include_unavailable=False)
        if model is not None and field == "search":
            filters = replace(model.inventory_filter, text="")
        return getattr(model, "inventory_revision", 0), filters

    def find(query: str) -> Read:
        owner = edit.window()
        factory = getattr(owner, "_session_factory", None)
        key = scope()
        by = artist()
        labels = _labels()
        visible = cache

        def read(stop: Event) -> list[Choice]:
            with lock:
                data = visible.get(key)
                if data is None:
                    db = factory if factory is not None else sessions() if sessions else None
                    if db is None:
                        return []
                    data = _read_index(db, key[1], field, stop, spellings)
                    if stop.is_set():
                        return []
                    visible.clear()
                    visible[key] = data
                return results(data, field, query, by, labels)

        return read

    return Suggestions(
        edit,
        find,
        choose or (lambda option: replace_text(edit, option.value, *bounds())),
        query=lambda: edit.text()[slice(*bounds())],
        scope=scope,
        delay=75,
        reuse_read=True,
        on_hide=hidden,
    )


def tag_pickers(entries: Mapping[str, QLineEdit]) -> None:
    def artist() -> str:
        return next(
            (
                entries[key].text()
                for key in ("artist", "album_artist")
                if key in entries and entries[key].text()
            ),
            "",
        )

    for name, edit in entries.items():
        if name in {"artist", "album_artist", "album", "genre", "composer"}:
            inventory_picker(
                edit, name, artist=artist, multi=name in MULTI_VALUE_FIELDS, spellings=True
            )
