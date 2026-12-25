"""What Sync to Plex lists: each change a comparison found, and each file that needs you (0.9.9).

``sync_review`` turns the service's comparison into rows for people: the track, the field, the
value in the file, the value in Plex now and the value after the sync. It lists everything the
sync does, so the page can say "Plex already matches" only when it would do nothing:

* a tag or a cover that differs, and a track Plex does not list yet;
* 0.9.8: an album Plex splits that the sync merges, and an artist it checks;
* a value that stays (``left_out`` says why): a blank tag, or tag updates that are off;
* what could not be compared, with the reason: a file, a cover, a Plex artist, a folder.

A sync always sends all differences of a track, so the tracks are what a person ticks
(``SyncRow.tracks``), never a single field. Some tracks are ticked together: those of a split album,
and those whose cover changes in one album, because Plex has one cover for an album.
``needs_review`` lists what an update left for you.

No Qt here: the controller builds the rows on its worker, in the viewer's language.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import PureWindowsPath
from typing import Any, Final, Literal

from beatneat.messages import Message
from beatneat.ui import review_messages as msg

RowKind = Literal["field", "new", "split", "artist", "needs", "unread"]

# The chips above the list. ALL is every change; what stays in Plex has a chip of its own.
ALL: Final = ""
NEW: Final = "new"
SPLIT: Final = "split"
ARTIST_ITEM: Final = "plex_artist"
KEPT: Final = "kept"
UNREAD: Final = "unread"
NEEDS: Final = "needs"
_FIELDS: Final = {
    "title": msg.FIELD_TITLE,
    "artist": msg.FIELD_ARTIST,
    "album_artist": msg.PLEX_SYNC_ALBUM_ARTIST,
    "album": msg.FIELD_ALBUM,
    "date": msg.PLEX_SYNC_DATE,
    "artwork": msg.PLEX_SYNC_COVER,
}
CHIPS: Final = {
    ALL: msg.PLEX_SYNC_ALL,
    **_FIELDS,
    NEW: msg.PLEX_SYNC_NEW,
    SPLIT: msg.PLEX_SYNC_SPLIT,
    ARTIST_ITEM: msg.PLEX_SYNC_ARTIST_ITEM,
    UNREAD: msg.PLEX_SYNC_UNREAD,
    KEPT: msg.PLEX_SYNC_KEPT,
    NEEDS: msg.PLEX_SYNC_NEEDS,
}
_ORDER: Final = {key: place for place, key in enumerate(_FIELDS)}
_FILE_COVERS: Final = {
    "present": msg.PLEX_SYNC_COVER_FILE,
    "present · media image": msg.PLEX_SYNC_COVER_FILE,
    "missing": msg.PLEX_SYNC_COVER_NONE,
}
_PLEX_COVERS: Final = {
    "present": msg.PLEX_SYNC_COVER_PLEX,
    "present · different Plex image": msg.PLEX_SYNC_COVER_OTHER,
    "missing": msg.PLEX_SYNC_COVER_NONE,
    "missing · Plex poster cannot be fetched": msg.PLEX_SYNC_COVER_LOST,
}
# {(check, reason) of ``not_compared``: the field, the reason in a few words, and in full}
_UNREAD: Final[Mapping[tuple[str, str], tuple[Message, Message, Message]]] = {
    ("tags", "unreadable"): (
        msg.PLEX_SYNC_TAGS,
        msg.PLEX_SYNC_UNREADABLE,
        msg.PLEX_SYNC_WHY_UNREADABLE,
    ),
    ("tags", "not_scanned"): (
        msg.PLEX_SYNC_TAGS,
        msg.PLEX_SYNC_UNSCANNED_FILE,
        msg.PLEX_SYNC_WHY_UNSCANNED_FILE,
    ),
    ("tags", "not_found"): (
        msg.PLEX_SYNC_TAGS,
        msg.PLEX_SYNC_NOT_FOUND,
        msg.PLEX_SYNC_WHY_NOT_FOUND,
    ),
    ("artwork", "no_answer"): (
        msg.PLEX_SYNC_COVER,
        msg.PLEX_SYNC_COVER_UNREAD,
        msg.PLEX_SYNC_WHY_COVER_UNREAD,
    ),
    ("artist", "no_answer"): (
        msg.PLEX_SYNC_ARTIST_ITEM,
        msg.PLEX_SYNC_NO_ANSWER,
        msg.PLEX_SYNC_WHY_NO_ANSWER,
    ),
    ("folder", "not_scanned"): (
        msg.PLEX_SYNC_FOLDER,
        msg.PLEX_SYNC_UNSCANNED_FOLDER,
        msg.PLEX_SYNC_WHY_UNSCANNED_FOLDER,
    ),
    ("track", "not_read_back"): (
        msg.PLEX_SYNC_TAGS,
        msg.PLEX_SYNC_NOT_READ_BACK,
        msg.PLEX_SYNC_WHY_NOT_READ_BACK,
    ),
}
_NEW_IN_PLEX: Final = {
    "several": msg.PLEX_SYNC_NEW_SEVERAL,
    "other_path": msg.PLEX_SYNC_NEW_OTHER,
}


@dataclass(frozen=True, slots=True)
class SyncTrack:
    """A compared file: its words, and the comparison the detail pane explains."""

    path: str
    title: str
    where: str = ""
    item: Mapping[str, Any] = field(default_factory=dict, compare=False, repr=False)
    # False: a request to Plex that failed for a folder or an album, not a file of yours.
    is_file: bool = True


@dataclass(frozen=True, slots=True)
class SyncRow:
    """One change: what it is, for which tracks, and its three values."""

    kind: RowKind
    chip: str
    tracks: tuple[int, ...]
    title: str
    where: str
    label: str
    file_value: str = ""
    plex_value: str = ""
    after: str = ""
    # Why the sync leaves this value as it is: the row is dimmed and has no tick.
    left_out: str = ""
    why: str = ""
    # The album already in Plex that the track joins with this change, in words.
    joins: str = ""

    @property
    def result(self) -> str:
        """The value after the sync, and the album that the track joins with it."""

        return f"{self.after} · {self.joins}" if self.joins else self.after


@dataclass(frozen=True, slots=True)
class Recheck:
    """What a second comparison says about the ticked tracks."""

    # The new comparison: what to ask the person about.
    review: SyncReview
    # The ticked tracks with changes that the page did not show, and those that match by now.
    changed: frozenset[int] = frozenset()
    matched: frozenset[int] = frozenset()
    # The ticked tracks whose changes the new comparison could not look at again.
    unread: frozenset[int] = frozenset()
    # Other files that the new comparison would change too: never ticked, so never sent.
    unlisted: int = 0


@dataclass(frozen=True, slots=True)
class SyncReview:
    """A comparison as the page lists it."""

    tracks: tuple[SyncTrack, ...] = ()
    rows: tuple[SyncRow, ...] = ()
    # {chip: indexes of its rows}, only chips that hold any (and ALL).
    chips: Mapping[str, tuple[int, ...]] = field(default_factory=dict)
    # The rows that a sync sends (all but the ones left out).
    sent: tuple[SyncRow, ...] = ()
    # The tracks that a sync changes: what can be ticked.
    changing: frozenset[int] = frozenset()
    # {track: every track of its split album}. A sync that has these tracks merges the album.
    merging: Mapping[int, frozenset[int]] = field(default_factory=dict)
    # {track: every track that is ticked with it}: a split album, one album's cover changes.
    linked: Mapping[int, frozenset[int]] = field(default_factory=dict)
    # {track: the tracks of the album already in Plex that it joins}
    joining: Mapping[int, tuple[int, ...]] = field(default_factory=dict)
    # The albums of Plex that tracks leave: how many tracks each has, and which go where.
    parts: tuple[tuple[int, Mapping[int, tuple[str, str]]], ...] = ()
    compared: int = 0
    # The compared tracks of which a part had no answer, and files of the folders that are gone.
    unread: frozenset[int] = frozenset()
    gone: frozenset[int] = frozenset()
    # The compared folders that no scan has read whole: songs can be missing here.
    unscanned: int = 0
    # The tracks for which Plex keeps a value of its own.
    kept: frozenset[int] = frozenset()
    # The folders Plex scans first, for tracks it does not list.
    folders: int = 0
    # Whether tag updates are on, and what a blank tag does.
    sends: bool = True
    merges: bool = True
    blanks: str = "preserve_plex"
    # False: rows were taken out since, so the comparison can't be confirmed as it is.
    as_compared: bool = True

    @property
    def read(self) -> int:
        """How many tracks were compared in full."""

        return max(0, self.compared - len(self.unread))

    @property
    def unanswered(self) -> int:
        """How many tracks, files and folders could not be compared in full."""

        return len(self.unread) + len(self.gone) + self.unscanned

    @property
    def proven(self) -> bool:
        """Whether everything was compared, and Plex keeps no other value: only then can a
        comparison without changes say that Plex matches."""

        return not (self.unanswered or self.kept)

    @property
    def changes_plex(self) -> bool:
        """Whether a sync would do anything: only then can Plex not match already."""

        return bool(self.changing) or self.folders > 0

    @property
    def starts(self) -> frozenset[int]:
        """The tracks that start ticked. A merge has no Undo, so a split album's never do."""

        return self.changing.difference(self.together(self.merging))

    def together(self, tracks: Iterable[int]) -> frozenset[int]:
        """``tracks`` with every track that is ticked together with one of them."""

        found = frozenset(tracks)
        return found.union(*{self.linked[track] for track in found if track in self.linked})

    def albums(self, tracks: Collection[int]) -> int:
        """How many split albums ``tracks`` are of."""

        return len({self.merging[track] for track in tracks if track in self.merging})

    def parted(self, chosen: Collection[int]) -> int:
        """How many albums of Plex a sync of ``chosen`` takes apart: only some of their tracks
        move to another album."""

        apart = 0
        for size, tracks in self.parts:
            moving = [album for track, album in tracks.items() if track in chosen]
            apart += 0 < len(moving) < size or len(set(moving)) > 1
        return apart

    def joined(self, chosen: Collection[int]) -> frozenset[int]:
        """The unchanged tracks of the albums that ``chosen`` tracks join: compared with them, so
        that the sync sees the whole album. Nothing is sent for them."""

        found = (self.joining[track] for track in chosen if track in self.joining)
        return frozenset(track for tracks in set(found) for track in tracks) - self.changing

    def without(self, tracks: Collection[int]) -> SyncReview:
        """This review without the rows of ``tracks``: Plex matches them by now."""

        gone = frozenset(tracks)
        rows = tuple(row for row in self.rows if not gone.issuperset(row.tracks))
        return replace(
            self,
            rows=rows,
            chips=_by_chip(rows),
            sent=tuple(row for row in rows if not row.left_out),
            changing=self.changing - gone,
            unread=self.unread - gone,
            kept=self.kept - gone,
            merging={track: held for track, held in self.merging.items() if track not in gone},
            linked=_linked({held - gone for held in self.linked.values() if len(held - gone) > 1}),
            parts=tuple(
                (
                    size - len(gone.intersection(tracks)),
                    {track: album for track, album in tracks.items() if track not in gone},
                )
                for size, tracks in self.parts
            ),
            as_compared=False,
        )

    def recheck(self, chosen: Collection[int], fresh: SyncReview) -> Recheck:
        """``fresh`` is a new comparison with the ``chosen`` tracks: what to ask the person
        about, and which of the tracks have changes that this review did not show.

        Two differences are no change. Plex may give no answer about an artist, which reads like
        an artist that is right: its check stays listed. And a track that was not found in Plex
        may be found now; its own values were always going to be sent. A change that is gone only
        because its cover or its file could not be read again says nothing: the track is unread."""

        was, now = _said(self, chosen), _said(fresh)
        changed: set[int] = set()
        matched: set[int] = set()
        unread: set[int] = set()
        unanswered: list[SyncRow] = []
        at = {track.path: index for index, track in enumerate(fresh.tracks)}
        for index in chosen:
            path = self.tracks[index].path
            before, after = was.get(path, {}), now.pop(path, {})
            gone = [row for key, row in before.items() if key not in after]
            if (
                path in at
                and at[path] in fresh.unread
                and after.keys() <= before.keys()
                and any(row.kind != "artist" for row in gone)
            ):
                unread.add(index)
                continue
            if (
                not after
                and path in at
                and at[path] not in fresh.kept
                and before
                and all(row.kind != "artist" for row in before.values())
            ):
                matched.add(index)
                continue
            found = any(row.kind == "new" for row in before.values()) and not any(
                row.kind == "new" for row in after.values()
            )
            if any(
                row.joins not in {"", before[key].joins}
                if key in before
                else not (found and row.kind == "field")
                for key, row in after.items()
            ) or any(
                key not in after and not found and row.kind != "artist"
                for key, row in before.items()
            ):
                changed.add(index)
            elif path in at:
                unanswered += (
                    replace(row, tracks=(at[path],))
                    for key, row in before.items()
                    if row.kind == "artist" and key not in after
                )
        asked = fresh
        if unanswered:
            asked = replace(
                fresh,
                rows=(*fresh.rows, *unanswered),
                sent=(*fresh.sent, *unanswered),
                changing=fresh.changing.union(*(row.tracks for row in unanswered)),
            )
        left = self.together(changed).intersection(chosen)
        silent = self.together(unread).intersection(chosen) - left
        return Recheck(asked, left, frozenset(matched) - left - silent, silent, len(now))

    def changes(self, chosen: Collection[int]) -> tuple[SyncRow, ...]:
        """The changes that a sync of the ``chosen`` tracks sends."""

        if len(chosen) >= len(self.changing):  # only a changing track can be ticked
            return self.sent
        return tuple(row for row in self.sent if any(track in chosen for track in row.tracks))


def _said(
    review: SyncReview, tracks: Collection[int] | None = None
) -> dict[str, dict[tuple[object, ...], SyncRow]]:
    """{file: what is sent for it}, in a form that two comparisons share."""

    said: dict[str, dict[tuple[object, ...], SyncRow]] = {}
    for row in review.sent:
        if tracks is not None and not any(track in tracks for track in row.tracks):
            continue
        key: tuple[object, ...]
        if row.kind == "split":  # its tracks, and the album of Plex that each of them is in
            held = (review.tracks[track] for track in row.tracks)
            parts = sorted((one.path, _text(one.item.get("artwork_rating_key"))) for one in held)
            key = (row.kind, row.title, row.plex_value, *parts)
        elif row.kind == "artist":
            key = (row.kind, row.plex_value)
        else:
            key = (row.kind, row.label, row.file_value, row.plex_value, row.after)
        for track in row.tracks:
            said.setdefault(review.tracks[track].path, {})[key] = row
    return said


def _text(value: object) -> str:
    return value.strip() if type(value) is str else "" if value is None else str(value).strip()


def _shown(value: object) -> str:
    return _text(value) or msg.TOOL_PAGE_EMPTY_VALUE()


def _place(field_name: object) -> int:
    """Where a field stands in a track's rows: the known ones first."""

    return _ORDER.get(str(field_name), len(_ORDER))


def _name(path: str) -> str:
    return PureWindowsPath(path).name or path


def _words(item: Mapping[str, Any]) -> tuple[str, str]:
    """A track's title and "artist · album"; its file name while it has no title."""

    path = _text(item.get("source_path"))
    tags = item.get("expected")
    if not isinstance(tags, dict):
        return _name(path) or msg.SYNC_DIALOG_UNKNOWN(), ""
    title = _text(tags.get("title")) or _name(path) or msg.SYNC_DIALOG_UNKNOWN()
    artist, album = _text(tags.get("artist")), _text(tags.get("album"))
    return title, f"{artist} · {album}" if artist and album else artist or album


class _Rows:
    """Collects the rows of one comparison."""

    def __init__(self, scope: Mapping[str, Any]) -> None:
        self.sends = scope.get("refresh_metadata") is not False
        self.blanks = _text(scope.get("empty_field_policy")) or "preserve_plex"
        self.tracks: list[SyncTrack] = []
        self.rows: list[SyncRow] = []
        self.at: dict[str, int] = {}
        # Said once: a comparison can have 100,000 rows with the same words.
        self._labels = {key: message() for key, message in _FIELDS.items()}
        self._why_field = msg.PLEX_SYNC_WHY_FIELD() if self.sends else msg.PLEX_SYNC_WHY_OFF()
        self._why_album = msg.PLEX_SYNC_WHY_ALBUM()
        self._cover_after = msg.PLEX_SYNC_COVER_AFTER()
        self._left_out = "" if self.sends else msg.PLEX_SYNC_KEPT_OFF()

    def track(self, path: str, item: Mapping[str, Any] | None = None) -> int:
        """The index of the track at ``path`` (added when the comparison did not name it)."""

        if (known := self.at.get(path)) is not None:
            return known
        title, where = _words(item or {"source_path": path})
        self.tracks.append(SyncTrack(path, title, where, item or {}))
        self.at[path] = len(self.tracks) - 1
        return self.at[path]

    def compared(self, item: Mapping[str, Any]) -> None:
        """The rows of one compared track."""

        index = self.track(_text(item.get("source_path")), item)
        track = self.tracks[index]
        if item.get("status") == "not_in_plex":
            found = _text(item.get("plex_match"))
            why = {"several": msg.PLEX_SYNC_WHY_SEVERAL, "other_path": msg.PLEX_SYNC_WHY_OTHER}
            self.rows.append(
                SyncRow(
                    "new",
                    NEW,
                    (index,),
                    track.title,
                    track.where,
                    msg.PLEX_SYNC_NEW(),
                    "",
                    _NEW_IN_PLEX.get(found, msg.PLEX_SYNC_NEW_PLEX)(),
                    msg.PLEX_SYNC_NEW_AFTER() if self.sends else msg.PLEX_SYNC_NEW_AFTER_SCAN(),
                    why=why.get(found, msg.PLEX_SYNC_WHY_NEW)(),
                )
            )
            return
        differences = item.get("differences")
        differences = differences if isinstance(differences, dict) else {}
        for key in sorted(differences, key=_place) if len(differences) > 1 else differences:
            values = differences[key]
            if isinstance(values, (list, tuple)) and len(values) == 2:
                self.rows.append(self._field(index, str(key), values[0], values[1], item))
        kept = item.get("preserved_plex_fields")
        if _gaps(item).get("tags") in {"unreadable", "not_scanned"}:
            kept = None  # nobody knows yet whether the file's tags are blank
        for key, value in kept.items() if isinstance(kept, Mapping) else ():
            if key not in differences:
                self.rows.append(self._kept(index, str(key), value, msg.PLEX_SYNC_KEPT_BLANK()))
        for key, values in _pairs(item.get("left_in_plex")):
            self.rows.append(
                replace(
                    self._kept(index, key, values[1], msg.PLEX_SYNC_KEPT_UNDECIDED()),
                    file_value=_shown(values[0]),
                    why=msg.PLEX_SYNC_WHY_UNDECIDED(),
                )
            )

    def _label(self, key: str) -> str:
        return self._labels.get(key) or key.replace("_", " ").capitalize()

    def _field(
        self, index: int, key: str, file_value: object, plex_value: object, item: Mapping[str, Any]
    ) -> SyncRow:
        """A field whose value in the file is not the one in Plex."""

        suggested = item.get("plex_import_suggestions")
        cover = key == "artwork"
        in_file = _text(file_value)
        blank = not in_file or (cover and in_file == "missing")
        clears = blank and self.blanks == "clear_plex" and key in {"album", "date"}
        if (isinstance(suggested, dict) and key in suggested) or (blank and not clears):
            return self._kept(index, key, plex_value, msg.PLEX_SYNC_KEPT_BLANK())
        track = self.tracks[index]
        shown = _cover(file_value, _FILE_COVERS) if cover else _shown(file_value)
        return SyncRow(
            "field",
            key if self.sends else KEPT,
            (index,),
            track.title,
            track.where,
            self._label(key),
            shown,
            _cover(plex_value, _PLEX_COVERS) if cover else _shown(plex_value),
            self._cover_after if cover else shown,
            left_out=self._left_out,
            why=(
                msg.PLEX_SYNC_WHY_COVER()
                if cover and self.sends
                else msg.PLEX_SYNC_WHY_CLEAR()
                if clears and self.sends
                else self._why_album
                if key in {"album", "album_artist"} and self.sends
                else self._why_field
            ),
        )

    def _kept(self, index: int, key: str, plex_value: object, reason: str) -> SyncRow:
        """A blank tag: Plex keeps its value."""

        track = self.tracks[index]
        cover = key == "artwork"
        return SyncRow(
            "field",
            KEPT,
            (index,),
            track.title,
            track.where,
            self._label(key),
            msg.PLEX_SYNC_COVER_NONE() if cover else msg.TOOL_PAGE_EMPTY_VALUE(),
            _cover(plex_value, _PLEX_COVERS) if cover else _shown(plex_value),
            left_out=reason,
            why=msg.PLEX_SYNC_WHY_KEPT(),
        )

    def join_albums(self, joining: Mapping[int, tuple[int, ...]]) -> None:
        """Say which album already in Plex the moving tracks join."""

        if not joining:
            return
        words: dict[tuple[int, ...], str] = {}
        for place, row in enumerate(self.rows):
            if row.chip in {"album", "album_artist"} and (there := joining.get(row.tracks[0])):
                if there not in words:
                    item = self.tracks[there[0]].item
                    tags = item.get("effective_expected") or item.get("expected") or {}
                    words[there] = msg.PLEX_SYNC_JOINS(album=_text(tags.get("album")))
                self.rows[place] = replace(row, joins=words[there])

    def split_album(self, merge: Mapping[str, Any]) -> None:
        """An album that Plex shows several times and the sync merges."""

        paths = merge.get("paths")
        tracks = tuple(self.track(_text(path)) for path in paths or ())
        count = merge.get("plex_album_count")
        count = count if isinstance(count, int) else 0
        self.rows.append(
            SyncRow(
                "split",
                SPLIT,
                tracks,
                _shown(merge.get("album")),
                " · ".join(
                    part
                    for part in (
                        _text(merge.get("album_artist")),
                        msg.PLEX_SYNC_TRACKS(n=len(tracks)),
                    )
                    if part
                ),
                msg.PLEX_SYNC_SPLIT(),
                msg.PLEX_SYNC_SPLIT_ONE(),
                msg.PLEX_SYNC_SPLIT_MANY(n=count),
                msg.PLEX_SYNC_SPLIT_ONE(),
                why=msg.PLEX_SYNC_WHY_SPLIT(n=count),
            )
        )

    def artist_check(self, check: Mapping[str, Any]) -> None:
        """Tracks that Plex lists under another artist, which the sync checks."""

        for path in check.get("paths") or ():
            index = self.track(_text(path))
            track = self.tracks[index]
            self.rows.append(
                SyncRow(
                    "artist",
                    ARTIST_ITEM,
                    (index,),
                    track.title,
                    track.where,
                    msg.PLEX_SYNC_ARTIST_ITEM(),
                    _shown(check.get("expected_album_artist")),
                    _shown(check.get("plex_artist")),
                    msg.PLEX_SYNC_ARTIST_AFTER(),
                    why=msg.PLEX_SYNC_WHY_ARTIST(),
                )
            )

    def unread(self, gap: Mapping[str, Any]) -> None:
        """The tracks (or folders) that could not be compared, for one reason."""

        label, short, why = _unread_words(gap)
        for path in gap.get("paths") or ():
            index = self.track(_text(path))
            track = self.tracks[index]
            if gap.get("check") == "folder":
                self.tracks[index] = track = replace(track, where=track.path, is_file=False)
            self.rows.append(
                SyncRow(
                    "unread",
                    UNREAD,
                    (index,),
                    track.title,
                    track.where,
                    label,
                    left_out=short,
                    why=why,
                )
            )


def _unread_words(gap: Mapping[str, Any]) -> tuple[str, str, str]:
    """The field, the reason in a few words, and in full. A reason that this version has no words
    for keeps the service's own."""

    words = _UNREAD.get((_text(gap.get("check")), _text(gap.get("reason"))))
    if words is None:
        return msg.PLEX_SYNC_TAGS(), msg.PLEX_SYNC_UNREAD(), _text(gap.get("message"))
    label, short, why = words
    return label(), short(), why()


def _gaps(item: Mapping[str, Any]) -> Mapping[str, Any]:
    gaps = item.get("not_compared")
    return gaps if isinstance(gaps, Mapping) else {}


def _pairs(value: object) -> Iterable[tuple[str, tuple[object, object]]]:
    for key, pair in value.items() if isinstance(value, Mapping) else ():
        if isinstance(pair, (list, tuple)) and len(pair) == 2:
            yield str(key), (pair[0], pair[1])


def _cover(value: object, words: Mapping[str, Any]) -> str:
    message = words.get(_text(value))
    return str(message()) if message is not None else _shown(value)


def _mappings(value: object) -> Iterable[Mapping[str, Any]]:
    items = value if isinstance(value, list | tuple) else ()
    return (item for item in items if isinstance(item, Mapping))


def _by_chip(rows: Sequence[SyncRow]) -> dict[str, tuple[int, ...]]:
    held: dict[str, list[int]] = {}
    for index, row in enumerate(rows):
        held.setdefault(row.chip, []).append(index)
    chips = {ALL: tuple(index for index, row in enumerate(rows) if row.chip not in {KEPT, UNREAD})}
    order = [key for key in CHIPS if key in held]
    order += [key for key in held if key not in CHIPS]
    return chips | {key: tuple(held[key]) for key in order}


def _album_of(item: Mapping[str, Any]) -> tuple[str, str]:
    """The album a file says it is of: its album artist and its album."""

    tags = item.get("effective_expected") or item.get("expected")
    if not isinstance(tags, Mapping):
        return "", ""
    return _text(tags.get("album_artist")).casefold(), _text(tags.get("album")).casefold()


def _date_of(item: Mapping[str, Any]) -> str:
    tags = item.get("effective_expected") or item.get("expected")
    return _text(tags.get("date")) if isinstance(tags, Mapping) else ""


def _folder(item: Mapping[str, Any]) -> str:
    return str(PureWindowsPath(_text(item.get("source_path"))).parent).casefold()


def _in_plex(item: Mapping[str, Any]) -> str:
    """The album of Plex that holds the track now ("": none)."""

    return _text(item.get("artwork_rating_key"))


class _Albums:
    """What a sync does to whole albums in Plex: a new album or album artist moves the track to
    another album there, and a cover is one for the whole album."""

    def __init__(self, tracks: Sequence[SyncTrack], rows: Sequence[SyncRow], merges: bool) -> None:
        self._items = [track.item for track in tracks]
        # {track: the album it moves to}
        self.moving = {
            row.tracks[0]: _album_of(self._items[row.tracks[0]])
            for row in rows
            if row.chip in {"album", "album_artist"}
        }
        # {track: the tracks of the album already in Plex that it joins}
        self.joins: dict[int, tuple[int, ...]] = self._joins() if merges and self.moving else {}

    def _joins(self) -> dict[int, tuple[int, ...]]:
        wanted = set(self.moving.values()) - {("", "")}
        there: dict[tuple[str, str], dict[str, list[int]]] = {}
        for index, item in enumerate(self._items):
            if index in self.moving or (album := _album_of(item)) not in wanted:
                continue
            if held := _in_plex(item):
                there.setdefault(album, {}).setdefault(held, []).append(index)
        # Read once for each album: its folders and its dates.
        about = {
            held: (
                tuple(tracks),
                {said(self._items[one]) for one in tracks for said in (_folder, _date_of)},
            )
            for albums in there.values()
            for held, tracks in albums.items()
        }
        found: dict[int, tuple[int, ...]] = {}
        for index, album in self.moving.items():
            item = self._items[index]
            shared = {_folder(item), _date_of(item)} - {""}
            for held in there.get(album, ()):
                tracks, places = about[held]
                if held != _in_plex(item) and not places.isdisjoint(shared):
                    # A sync joins an album that shares the folder or the date.
                    found[index] = tracks
                    break
        return found

    def covers(self, rows: Sequence[SyncRow]) -> list[frozenset[int]]:
        """The tracks whose cover changes, for each album: the one they are in after the sync."""

        groups: dict[tuple[str, ...], set[int]] = {}
        for row in rows:
            if row.chip == "artwork":
                index = row.tracks[0]
                album = self.moving.get(index) or (_in_plex(self._items[index]),)
                if any(album):
                    groups.setdefault(album, set()).add(index)
        return [frozenset(group) for group in groups.values() if len(group) > 1]

    def parts(self) -> tuple[tuple[int, Mapping[int, tuple[str, str]]], ...]:
        """For each album of Plex that tracks leave: how many tracks it has, and which go where."""

        leaving: dict[str, dict[int, tuple[str, str]]] = {}
        for index, album in self.moving.items():
            if held := _in_plex(self._items[index]):
                leaving.setdefault(held, {})[index] = album
        if not leaving:
            return ()
        sizes = Counter(held for item in self._items if (held := _in_plex(item)) in leaving)
        return tuple((sizes[held], tracks) for held, tracks in leaving.items())


def _linked(groups: Iterable[frozenset[int]]) -> dict[int, frozenset[int]]:
    """{track: every track that is ticked with it}: groups that share a track are one."""

    held: dict[int, frozenset[int]] = {}
    for group in groups:
        joined = group.union(*(held[track] for track in group if track in held))
        held.update(dict.fromkeys(joined, joined))
    return held


def sync_review(result: Mapping[str, Any]) -> SyncReview:
    """Every row of a comparison (``plex.sync.preview`` or ``plex.folder_sync.preview``)."""

    scope = result.get("preview")
    scope = scope if isinstance(scope, Mapping) else {}
    found = _Rows(scope)
    for item in _mappings(scope.get("comparisons")):
        found.compared(item)
    # An omitted flag is the service's default; only an explicit False forbids merges.
    merges = scope.get("merge_album_splits") is not False
    albums = _Albums(found.tracks, found.rows, merges)
    found.join_albums(albums.joins)
    for merge in _mappings(result.get("album_split_merges")):
        found.split_album(merge)
    for check in _mappings(result.get("artist_container_checks")):
        found.artist_check(check)
    in_scope = len(found.tracks)
    for gap in _mappings(result.get("not_compared")):
        found.unread(gap)
    unread = {row.tracks[0] for row in found.rows if row.kind == "unread"}
    folders_unread = {
        found.at[_text(path)]
        for gap in _mappings(result.get("not_compared"))
        if gap.get("check") == "folder"
        for path in gap.get("paths") or ()
    }
    sent = tuple(row for row in found.rows if not row.left_out)
    merging = {
        track: album
        for row in sent
        if row.kind == "split"
        for album in (frozenset(row.tracks),)
        for track in album
    }
    sources, folders = scope.get("sources"), scope.get("target_directories")
    return SyncReview(
        tracks=tuple(found.tracks),
        rows=tuple(found.rows),
        chips=_by_chip(found.rows),
        sent=sent,
        changing=frozenset(track for row in sent for track in row.tracks),
        merging=merging,
        linked=_linked([*set(merging.values()), *albums.covers(sent)]),
        joining=albums.joins,
        parts=albums.parts(),
        compared=len(sources) if isinstance(sources, list) else in_scope,
        unread=frozenset(track for track in unread if track < in_scope),
        gone=frozenset(track for track in unread if track >= in_scope) - folders_unread,
        unscanned=len(folders_unread),
        kept=frozenset(track for row in found.rows if row.chip == KEPT for track in row.tracks),
        folders=len(folders) if isinstance(folders, list) else 0,
        sends=found.sends,
        merges=merges,
        blanks=found.blanks,
    )


def found_text(review: SyncReview) -> str:
    """The headline: what a sync would change, and how much was not compared. "Plex already
    matches" only when it would do nothing at all and everything was compared."""

    if review.changing:
        found = msg.PLEX_SYNC_FOUND(n=len(review.changing))
        return f"{found}. {unread_text(review)}" if review.unanswered else found
    if review.folders:
        scans = msg.PLEX_SYNC_SCANS_ONLY if review.proven else msg.PLEX_SYNC_SCANS_PART
        found = scans(n=review.folders)
    elif not review.sends and review.kept:
        found = msg.PLEX_SYNC_NOTHING_SENT()
    elif review.proven:
        found = msg.PLEX_SYNC_MATCHES(n=review.compared)
    elif review.kept:
        found = msg.PLEX_SYNC_NOTHING_KEPT(n=len(review.kept))
    else:
        found = msg.PLEX_SYNC_MATCHES_PART(n=review.read) if review.read else ""
    if review.kept and review.sends and review.folders:
        found += " " + msg.PLEX_SYNC_KEEPS(n=len(review.kept))
    return f"{found} {unread_text(review)}".strip()


def unread_text(review: SyncReview) -> str:
    """How many tracks, files and folders could not be compared ("": none)."""

    return _unread_counts(len(review.unread), len(review.gone), review.unscanned)


def _unread_counts(tracks: int, gone: int, folders: int) -> str:
    counts = (
        (tracks, msg.PLEX_SYNC_NOT_COMPARED_N),
        (gone, msg.PLEX_SYNC_GONE_N),
        (folders, msg.PLEX_SYNC_UNSCANNED_N),
    )
    return " ".join(message(n=count) for count, message in counts if count)


def left_out_text(review: SyncReview, left: Collection[int], unread: Collection[int] = ()) -> str:
    """How many tracks and split albums an update leaves out, and why ("": none). ``unread``:
    those of ``left`` that could not be compared again."""

    silent = frozenset(unread)
    albums = review.albums(frozenset(left) - silent)
    others = sum(track not in review.merging for track in left if track not in silent)
    parts = [msg.PLEX_SYNC_LEFT_TRACKS(n=others)] if others else []
    if silent:
        parts.append(msg.PLEX_SYNC_LEFT_UNREAD(n=len(silent)))
    if albums:
        parts.append(msg.PLEX_SYNC_LEFT_ALBUMS(n=albums))
    return " ".join(parts)


def still_split(
    result: Mapping[str, Any], before: SyncReview | None
) -> tuple[Mapping[str, Any], ...]:
    """The albums that Plex still shows more than once after the update. (With merges off that
    is no news: nothing was to be merged.)"""

    if before is None or not before.merges:
        return ()
    return tuple(_mappings(result.get("album_consolidation_skipped_items")))


def _asked(result: Mapping[str, Any]) -> frozenset[str]:
    """The files that an update read back, in full or in part."""

    read = result.get("verification")
    items = read.get("items") if isinstance(read, Mapping) else ()
    return frozenset(_text(item.get("source_path")) for item in _mappings(items))


def _update_gaps(
    result: Mapping[str, Any],
) -> tuple[frozenset[str], frozenset[str], frozenset[str]]:
    """What an update has no answer about: tracks of its own, files of its folders that are gone,
    and folders that need a scan first."""

    asked = _asked(result)
    tracks: set[str] = set()
    gone: set[str] = set()
    folders: set[str] = set()
    for gap in _mappings(result.get("not_compared")):
        paths = frozenset(map(_text, gap.get("paths") or ()))
        if gap.get("check") == "folder":
            folders |= paths
        elif gap.get("reason") == "not_found":
            gone |= paths - asked
            tracks |= paths & asked
        else:
            tracks |= paths
    return frozenset(tracks), frozenset(gone), frozenset(folders)


def not_read_back(result: Mapping[str, Any]) -> frozenset[str]:
    """The files that an update could not read back in full."""

    return _update_gaps(result)[0]


def folder_gaps_text(result: Mapping[str, Any]) -> str:
    """The files of an update's folders that are gone, and the folders that need a scan first."""

    _tracks, gone, folders = _update_gaps(result)
    return _unread_counts(0, len(gone), len(folders))


def left_of_comparison(
    result: Mapping[str, Any], before: SyncReview | None, sent: Collection[int]
) -> tuple[str, bool]:
    """What an update leaves of its comparison, in words: the changes that were not ``sent``, and
    the tracks, files and folders that nobody compared. And whether that takes the all-clear away:
    a file that is gone does not."""

    if before is None:
        return "", False
    asked = _asked(result) | not_read_back(result)
    done = {index for index, track in enumerate(before.tracks) if track.path in asked}
    rest = before.without(done.union(sent))
    text = unread_text(rest)
    if rest.changing:
        text = f"{msg.PLEX_SYNC_FOUND(n=len(rest.changing))}. {text}".strip()
    return text, bool(rest.changing or rest.unread or rest.unscanned)


def kept_in_plex(result: Mapping[str, Any]) -> frozenset[str]:
    """The files for which Plex still has a value of its own after an update."""

    read = result.get("verification")
    items = read.get("items") if isinstance(read, Mapping) else ()
    return frozenset(
        _text(item.get("source_path"))
        for item in _mappings(items)
        if item.get("preserved_plex_fields") or item.get("left_in_plex")
    )


def read_back(result: Mapping[str, Any]) -> tuple[int, int]:
    """How many tracks an update could not read back in full, and for how many Plex keeps a
    value of its own. A track that needs you anyway is neither."""

    read = result.get("verification")
    items = read.get("items") if isinstance(read, Mapping) else ()
    needing = {
        _text(item.get("source_path"))
        for item in _mappings(items)
        if item.get("status") != "synchronized"
    }
    silent = not_read_back(result) - needing
    return len(silent), len(kept_in_plex(result) - needing - silent)


def needs_review(
    result: Mapping[str, Any],
    before: SyncReview | None,
    left: Collection[int] = (),
    unread: Collection[int] = (),
) -> SyncReview:
    """The files that an update left for you, each with the reason in the service's words, the
    albums it did not merge, what could not be read back, and what it left out (``left``)
    because it changed meanwhile or could not be compared again (``unread``)."""

    known = {track.path: track for track in before.tracks} if before is not None else {}
    tracks: list[SyncTrack] = []
    rows: list[SyncRow] = []
    listed = [(item, True) for item in _mappings(result.get("attention_items"))]
    listed += [(item, False) for item in _mappings(result.get("failed_items"))]
    for item, compared in listed:
        path, message = _text(item.get("path")), _text(item.get("message"))
        track = known.get(path)
        title, where = (track.title, track.where) if track else (_name(path), "")
        rows.append(
            SyncRow(
                "needs",
                NEEDS,
                (len(tracks),),
                title or msg.SYNC_DIALOG_UNKNOWN(),
                where,
                msg.PLEX_SYNC_NEEDS(),
                after=message,
                why=message or msg.PLEX_SYNC_WHY_NEEDS(),
            )
        )
        tracks.append(SyncTrack(path, title, where, item, is_file=compared or path in known))

    def add(
        track: SyncTrack, words: Mapping[str, str], label: Message, reason: Message, why: Message
    ) -> None:
        rows.append(
            SyncRow(
                "needs", NEEDS, (len(tracks),), **words, label=label(), after=reason(), why=why()
            )
        )
        tracks.append(track)

    needing = {track.path for track in tracks}
    unanswered = not_read_back(result) - needing
    for gap in _mappings(result.get("not_compared")):
        _label, short, why = _unread_words(gap)
        for path in map(_text, gap.get("paths") or ()):
            if path not in unanswered:
                continue
            track = known.get(path) or SyncTrack(path, _name(path))
            rows.append(
                SyncRow(
                    "needs",
                    NEEDS,
                    (len(tracks),),
                    track.title,
                    track.where,
                    msg.PLEX_SYNC_UNREAD(),
                    after=short,
                    why=why,
                )
            )
            tracks.append(track)
    for item in still_split(result, before):
        release = item.get("release")
        release = release if isinstance(release, Mapping) else {}
        words = {"title": _shown(release.get("album")), "where": _text(release.get("album_artist"))}
        add(
            SyncTrack("", words["title"], words["where"], is_file=False),
            words,
            msg.PLEX_SYNC_STILL_SPLIT,
            msg.PLEX_SYNC_STILL_SPLIT_REASON,
            msg.PLEX_SYNC_WHY_STILL_SPLIT,
        )
    if before is not None and left:
        reasons = (msg.PLEX_SYNC_LEFT, msg.PLEX_SYNC_LEFT_REASON, msg.PLEX_SYNC_WHY_LEFT)
        silent = (
            msg.PLEX_SYNC_LEFT,
            msg.PLEX_SYNC_UNREAD_AGAIN,
            msg.PLEX_SYNC_WHY_UNREAD_AGAIN,
        )
        for row in before.sent:
            if row.kind == "split" and row.tracks[0] in left:
                album = SyncTrack("", row.title, row.where, is_file=False)
                add(album, {"title": row.title, "where": row.where}, *reasons)
        for index in sorted(track for track in left if track not in before.merging):
            track = before.tracks[index]
            why_left = silent if index in unread else reasons
            add(track, {"title": track.title, "where": track.where}, *why_left)
    return SyncReview(tracks=tuple(tracks), rows=tuple(rows), chips={ALL: tuple(range(len(rows)))})


def chip_text(key: str) -> str:
    """A chip's words; a field BeatNeat has no name for keeps its own."""

    message = CHIPS.get(key)
    return message() if message is not None else key.replace("_", " ").capitalize()


__all__ = [
    "ALL",
    "ARTIST_ITEM",
    "CHIPS",
    "KEPT",
    "NEEDS",
    "NEW",
    "SPLIT",
    "UNREAD",
    "Recheck",
    "SyncReview",
    "SyncRow",
    "SyncTrack",
    "chip_text",
    "folder_gaps_text",
    "found_text",
    "kept_in_plex",
    "left_of_comparison",
    "left_out_text",
    "needs_review",
    "not_read_back",
    "read_back",
    "still_split",
    "sync_review",
    "unread_text",
]
