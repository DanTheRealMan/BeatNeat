"""Local suggestions. Read inventory once off the UI thread, never as the person types."""

from __future__ import annotations

import os
from collections import Counter, defaultdict
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import QEvent, QModelIndex, QObject, QPersistentModelIndex, Qt
from PySide6.QtGui import QStandardItem, QStandardItemModel
from PySide6.QtWidgets import QLineEdit
from sqlalchemy import func, select

from beatneat.application.gui_yield import release_pausing
from beatneat.db.inventory_scope import library_files
from beatneat.db.models import InventoryRecordModel
from beatneat.domain.curation_rules import preferred_spellings
from beatneat.ui import local_choices
from beatneat.ui.local_choices import (
    CountedNames,
    Listed,
    Names,
    best_rows,
    counted_names,
    in_order,
    part_at_cursor,
    units,
)
from beatneat.ui.service_task import TaskRunner

TEXT_FIELDS = frozenset(
    ("artist", "album", "album_artist", "title", "composer", "producer", "publisher")
)


def folded(value: str) -> str:
    return local_choices.folded(value, compatibility=True)


@dataclass(frozen=True, slots=True)
class Match:
    value: str
    count: int
    artist: str = ""
    year: int | None = None
    paths: tuple[str, ...] = ()
    alias: str = ""

    @property
    def label(self) -> str:
        name = self.value
        if self.alias:
            name = self.alias + " → " + name
        if self.paths:
            name += " · " + (self.artist or "—") + " · " + str(self.year or "—")
            name += " · " + os.path.dirname(self.paths[0])
        return name + " · " + f"{self.count:,}"


# A folded name with the folded name in the field beside it and what the list shows, or, in the
# long lists, with only the name and its count.
type Row = tuple[str, str, Match | int]


def _match(row: Row) -> Match:
    return Match(row[1], row[2]) if isinstance(row[2], int) else row[2]


class LibraryIndex:
    def __init__(self) -> None:
        self.albums: dict[tuple[str, str, int | None, str], list[str]] = defaultdict(list)
        self.names: Counter[str] = Counter()
        self.folders: Counter[str] = Counter()
        self.aliases: dict[str, str] = {}
        self.fields: dict[str, Names[Row] | CountedNames] = {}

    def add(self, path: str, artist: str, album: str, album_artist: str, year: int | None) -> None:
        folder = os.path.dirname(path)
        if folder:
            self.folders[folder] += 1
        if album:
            self.albums[album, album_artist, year, folder].append(path)
        for name in {
            piece.strip() for credit in (artist, album_artist) for piece in credit.split(";")
        }:
            if name:
                self.names[name] += 1

    def alias(self, name: str, preferred: str) -> None:
        self.aliases[name] = preferred

    def finish(self) -> None:
        self.counts("folder", self.folders)
        # A spelling with a preferred one leads there. It does not stand in the list for itself.
        named = {name: preferred for name, preferred in self.aliases.items() if name != preferred}
        shown = Counter({name: n for name, n in self.names.items() if name not in named})
        for name, preferred in named.items():
            if name in self.names and preferred not in self.names:
                shown[preferred] += self.names[name]
        self.counts("artist", shown)
        aliases: list[Row] = [
            (folded(name), "", Match(preferred, self.names[name], alias=name))
            for name, preferred in named.items()
            if name in self.names or preferred in self.names
        ]
        if aliases:
            artists = [*self.fields["artist"], *aliases]
            self.fields["artist"] = Names(sorted(artists, key=lambda row: -_match(row).count))
        albums = in_order(
            [
                (
                    folded(album),
                    folded(artist),
                    Match(album, len(paths), artist, year, tuple(paths)),
                )
                for (album, artist, year, _), paths in self.albums.items()
            ],
            lambda row: (-row[2].count, row[0], row[1], row[2].year or 0, row[2].paths[0]),
        )
        self.fields["album"] = Names(albums)
        self.fields["album_artist"] = Names(
            [(artist, album, item) for album, artist, item in albums if item.artist]
        )
        self.albums.clear()
        self.names.clear()
        self.folders.clear()

    def counts(self, field: str, values: Mapping[str, int]) -> None:
        named = {name: count for name, count in values.items() if name}
        self.fields[field] = counted_names(named, fold=folded)
        release_pausing(named)

    def matches(self, field: str, text: str, other: str = "") -> list[Match]:
        names = self.fields.get(field)
        if names is None:
            return []
        if linked := folded(other.strip()):
            # Counted names know nothing of the field beside them.
            rows = () if isinstance(names, CountedNames) else names
            names = Names([row for row in rows if linked in row[1] and isinstance(row[2], Match)])

        def spelling(row: Row) -> str:
            match = _match(row)
            return match.artist if field == "album_artist" else match.alias or match.value

        found = best_rows(names, text.strip(), 80, spelling, fold=folded)
        return [_match(row) for _place, row in found]


def read_index(factory: Any, kind: str, pairs: str, root: str = "") -> LibraryIndex:
    from pathlib import Path

    from beatneat.db.inventory_scope import normalize_path

    index = LibraryIndex()
    r = InventoryRecordModel
    with factory() as session:
        scope = [
            r.status.in_(("ok", "no_id3")),
            ~r.filename.startswith(".", autoescape=True),
            *library_files(session),
        ]
        if root:
            prefix = normalize_path(Path(root)).rstrip("\\/") + os.sep
            scope.append(r.normalized_path.startswith(prefix, autoescape=True))
        if kind.startswith("rule:"):
            field = kind[5:]
            if field in TEXT_FIELDS:
                column = getattr(r, field)
                found = session.execute(
                    select(column, func.count())
                    .where(*scope, column.is_not(None))
                    .group_by(column)
                    .execution_options(yield_per=2000)
                )
                names = {name: count for name, count in found}
                index.counts(field, names)
                release_pausing(names)
            return index
        if kind == "folder":
            for path in session.scalars(
                select(r.path).where(*scope).execution_options(yield_per=2000)
            ):
                index.folders[os.path.dirname(path)] += 1
        elif kind == "artist":
            for artist, album_artist in session.execute(
                select(r.artist, r.album_artist).where(*scope).execution_options(yield_per=2000)
            ):
                index.add("", artist or "", "", album_artist or "", None)
            for name, preferred in preferred_spellings(pairs):
                index.alias(name, preferred)
        else:
            for path, album, artist, year in session.execute(
                select(r.path, r.album, r.album_artist, r.year)
                .where(*scope, r.album.is_not(None))
                .execution_options(yield_per=2000)
            ):
                if album:
                    index.albums[album, artist or "", year, os.path.dirname(path)].append(path)
    index.finish()
    return index


class Suggestions(local_choices.ChoiceCompleter):
    def __init__(
        self,
        edit: QLineEdit,
        field: str,
        *,
        other: QLineEdit | None = None,
        accept: Callable[[Match], None] | None = None,
        multiple: bool = False,
        existing: bool = False,
    ) -> None:
        super().__init__(edit, self._listed if existing else None)
        self.field = field
        self.other = other
        self.accept = accept
        self.multiple = multiple
        self.index_data = LibraryIndex()
        self.items = QStandardItemModel(self)
        self.setModel(self.items)
        self.hits: list[Match] = []
        # The text around the part that a choice replaces.
        self.around = ("", "")
        edit.setCompleter(self)
        edit.textEdited.connect(self._typing)
        self.activated[QModelIndex].connect(self._chosen)  # type: ignore[index]

    def _typing(self, text: str) -> None:
        self.settled = False
        self.refresh(text)

    def _listed(self) -> list[Listed]:
        """Each hit's name for Enter. With the other field filled in, its exact name decides
        between equal ones."""

        artists = self.field == "album_artist"
        other = folded(self.other.text().strip()) if self.other else ""
        partners = [folded(hit.value if artists else hit.artist) for hit in self.hits]
        decided = bool(other) and other in partners
        rows: list[Listed] = []
        for hit, partner in zip(self.hits, partners, strict=True):
            name = hit.artist if artists else hit.alias or hit.value
            names = () if decided and partner != other else (name,)
            rows.append((names, (hit.value, hit.artist, hit.paths)))
        return rows

    def commit_row(self, index: QModelIndex) -> None:
        text, after = self.pathFromIndex(index), units(self.around[1])
        self.edit.setText(text)
        self.edit.setCursorPosition(units(text) - after)
        self._chosen(index)

    def use(self, index: LibraryIndex) -> None:
        self.index_data = index
        waits = self.edit.hasFocus() and self.edit.isModified() and not self.settled
        self.refresh(self.edit.text(), popup=waits)

    def refresh(self, text: str, *, popup: bool = True) -> None:
        self.around, term = ("", ""), text
        if self.multiple:
            start, end = part_at_cursor(self.edit)
            head, text = self.edit.text()[:start], self.edit.text()
            self.around = (head + " " if head.endswith(";") else head, text[end:])
            term = text[start:end]
        self.hits = self.index_data.matches(
            self.field, term, self.other.text() if self.other else ""
        )
        self.items.clear()
        for i, hit in enumerate(self.hits):
            row = QStandardItem(hit.label)
            row.setData(i, Qt.ItemDataRole.UserRole)
            row.setToolTip(hit.label)
            self.items.appendRow(row)
        if popup and self.edit.hasFocus() and text:
            self.offer()

    def _chosen(self, index: QModelIndex) -> None:
        if self.accept and index.isValid():
            self.accept(self.hits[int(index.data(Qt.ItemDataRole.UserRole))])

    def pathFromIndex(self, index: QModelIndex | QPersistentModelIndex) -> str:
        if not index.isValid():
            return self.edit.text()
        hit = self.hits[int(index.data(Qt.ItemDataRole.UserRole))]
        name = hit.artist if self.field == "album_artist" and hit.paths else hit.value
        return self.around[0] + name + self.around[1]


class LoadOnFocus(QObject):
    """Tie each read to the active window, filter and library, and drop stale results."""

    def __init__(
        self,
        edit: QLineEdit,
        kind: str,
        accept: Callable[[LibraryIndex], None],
        root: Callable[[], str] = lambda: "",
    ) -> None:
        super().__init__(edit)
        self.edit = edit
        self.kind = kind
        self.accept = accept
        self.root = root
        self.runner = TaskRunner(self, asked=False)
        self.runner.succeeded.connect(self._loaded)
        self.identity: tuple[Any, ...] | None = None
        edit.installEventFilter(self)
        if edit.hasFocus():
            self.load()

    def load(self) -> None:
        window = self.edit.window()
        factory = getattr(window, "_session_factory", None)
        if factory is None:
            return
        settings = getattr(window, "_user_settings", None)
        pairs = getattr(settings, "artist_name_preferred_spellings", "")
        root = self.root()
        key = (factory, pairs, root, getattr(settings, "plex_library_key", None))
        if key == self.identity:
            return
        self.identity = key
        self.accept(LibraryIndex())
        kind = self.kind

        def start() -> None:
            self.runner.start(kind, lambda _progress: read_index(factory, kind, pairs, root))

        self.runner.replace_when_idle(start)

    def _loaded(self, _phase: str, result: object) -> None:
        if isinstance(result, LibraryIndex) and self.identity is not None:
            self.accept(result)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.FocusIn:
            self.load()
        elif event.type() == QEvent.Type.Hide:
            self.runner.leave_read()
            self.identity = None
        return False


def suggest(edit: QLineEdit, kind: str) -> None:
    if isinstance(edit.completer(), Suggestions):
        return
    picker = Suggestions(edit, kind, multiple=kind == "artist")
    LoadOnFocus(edit, kind, picker.use)
