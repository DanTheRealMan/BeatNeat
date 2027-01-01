"""Tools > Plex > Plex artist items: the adapter of its page.

Plex can show an artist under another spelling, file another act's tracks under it, or list one
artist more than once.

* **Check** compares every Plex artist item, or those of the artists named, with the tags of its
  tracks (``plex.artists.audit``). Plex is read once; a stopped read keeps nothing, so there is
  Cancel and no Pause.
* The chosen chip says what **Apply** does. **Merge duplicates** lists an artist's items as one
  result and folds them into one item (``plex.artists.merge.*``, no Undo). Every other chip lists
  repairs: the title, the online match, tracks of other acts (``plex.artists.repair.*``, with
  Undo). Repairs start ticked; a merge is ticked by a person.
* Whoever types names gets an answer for each (0.9.10): the artist with what it needs, with a
  green check mark when all is right, or the name with "Not in Plex" and what else is known of it:
  artists of Plex that look like it, and your own tracks by that name. The whole library lists
  repairs first.
* After Apply and Undo only the items it was about are read again (``recheck``). A result that
  comes back after an Apply is never ticked and says why (``LookAgain``).

Only Plex changes. ``ui/plex_details.py`` writes the full account that the detail pane folds.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import PureWindowsPath
from typing import Any, ClassVar, Final

from beatneat.domain.plex_artist_merge import MAX_MERGE_ITEMS, MERGE_UNDO_NOTE
from beatneat.domain.plex_artist_repair import CLASSES, MAX_REPAIR_ITEMS
from beatneat.messages import Message, display_number
from beatneat.ui import review_messages as words
from beatneat.ui.absent_names import absent_row, instead, why_absent
from beatneat.ui.audit_controls import AuditInterrupted
from beatneat.ui.change_undo import artist_difference, artists_back, artists_question
from beatneat.ui.gui_thread_priority import long_lived_build
from beatneat.ui.plex_details import (
    LookAgain,
    artist_names,
    artist_scope,
    forget_plex_lists,
    item_details_text,
    plan_as_shown,
    plan_text,
    unchanged,
    undo_note,
)
from beatneat.ui.service_task import Progress
from beatneat.ui.tool_common import entries, mapping, plural, short_id, status_note
from beatneat.ui.tool_model import (
    ActionOutcome,
    ApplyOutcome,
    AuditOutcome,
    Change,
    NextStep,
    PreviewOutcome,
    ToolFilter,
    ToolRow,
    Why,
)
from beatneat.ui.tool_status_line import ago
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec

# The column that says what is wrong with an artist, and why it came back after a change.
_WHY: Final = 1
# The chips above the results. The first holds every answer after a check of typed names.
_NAMED: Final = "named"
_ALL: Final = "repairs"
_MERGE: Final = "merge"
# Repairs and merges ticked together.
_BOTH: Final = "both"
_LEFT: Final = "left"
_AGREE: Final = "agree"
# A typed name that no artist has: it stands in the first chip only.
_ABSENT: Final = "absent"
_CHIPS: Final[tuple[tuple[str, Message], ...]] = (
    (_NAMED, words.TOOL_ANSWERS_ALL),
    (_ALL, words.PLEX_ARTISTS_ALL),
    (_MERGE, words.PLEX_ARTISTS_MERGES),
    ("title", words.PLEX_ARTISTS_TITLE),
    ("other", words.PLEX_ARTISTS_OTHER),
    ("several", words.PLEX_ARTISTS_SEVERAL),
    (_LEFT, words.PLEX_ARTISTS_LEFT),
    (_AGREE, words.PLEX_ARTISTS_AGREE),
)
# The chip of a repair, by the class of its item. An item that agrees can still sort under the
# name it had before an earlier repair.
_REPAIRS: Final = {
    "title_differs": "title",
    "ok": "title",
    "unrelated": "other",
    "mixed": "several",
}
_WRONG: Final[dict[str, Message]] = {
    "title_differs": words.PLEX_ARTISTS_TITLE,
    "unrelated": words.PLEX_ARTISTS_OTHER,
    "mixed": words.PLEX_ARTISTS_SEVERAL,
    "duplicate_items": words.PLEX_ARTISTS_AGAIN,
    "unknown_tracks": words.PLEX_ARTISTS_UNKNOWN,
    "empty": words.PLEX_ARTISTS_EMPTY,
    "ok": words.PLEX_ARTISTS_RIGHT,
}
# Why an item is not repaired, or an artist's items are not merged, in plain words.
_REASONS: Final[dict[str, Message]] = {
    "no_inventory_tracks": words.PLEX_ARTISTS_NOT_SCAN,
    "unknown_tracks_present": words.PLEX_ARTISTS_NOT_SCAN,
    "various_artists_container": words.PLEX_ARTISTS_NOT_VARIOUS,
    "generic_tags": words.PLEX_ARTISTS_NOT_GENERIC,
    "title_is_alias": words.PLEX_ARTISTS_NOT_ALIAS,
    "partial_name": words.PLEX_ARTISTS_NOT_PARTIAL,
    "tags_inverted_name": words.PLEX_ARTISTS_NOT_INVERTED,
    "title_is_musicbrainz_name": words.PLEX_ARTISTS_NOT_ACCENTS,
    "joint_credit": words.PLEX_ARTISTS_NOT_JOINT,
    "identity_needs_decision": words.PLEX_ARTISTS_NOT_DECIDED,
    "title_locked": words.PLEX_ARTISTS_NOT_LOCKED,
    "no_home_identity": words.PLEX_ARTISTS_NOT_HOME,
    "foreign_tracks_are_aliases": words.PLEX_ARTISTS_NOT_CREDITS,
    "refile_disabled": words.PLEX_ARTISTS_NOT_MOVING,
    "album_missing": words.PLEX_ARTISTS_NOT_ALBUM,
    "canonical_has_lookalike": words.PLEX_ARTISTS_NOT_LOOKALIKE,
    "not_found": words.PLEX_ARTISTS_NOT_GONE,
    "membership_unreadable": words.PLEX_ARTISTS_NOT_READ,
    "titles_name_other_artists": words.PLEX_ARTISTS_NOT_OTHERS,
    "distinct_agent_match": words.PLEX_ARTISTS_NOT_MATCH,
    "holds_other_artists": words.PLEX_ARTISTS_NOT_CLEAN,
    "tags_still_differ": words.PLEX_ARTISTS_NOT_TAGS,
    "new_item": words.PLEX_ARTISTS_NOT_NEW,
}
# With one of these the tracks of an item could not all be compared: nobody knows what it needs.
_UNKNOWN: Final = frozenset(
    {"no_inventory_tracks", "unknown_tracks_present", "membership_unreadable"}
)
# Why the check has no answer: artists with such tracks.
_PARTLY: Final = "tracks"
# One page of the audit, read from what BeatNeat keeps of Plex for ten minutes.
_PAGE: Final = 500
# A check counts every item that agrees and lists the first of them.
_AGREE_LISTED: Final = 1_000
# The detail pane names at most this many tracks and spellings.
_SHOWN: Final = 5


def _kind(row: ToolRow) -> str:
    return str(mapping(row.payload).get("kind") or "")


def _in_chip(row: ToolRow, value: str) -> bool:
    kind = _kind(row)
    if value == _NAMED:
        return True
    if kind == _MERGE and not row.selectable:
        return value == _LEFT
    return kind in _REPAIRS.values() if value == _ALL else kind == value


def _found_by(row: ToolRow, text: str) -> bool:
    needle = " ".join(text.split()).casefold()
    return not needle or needle in row.cells[0].casefold()


def _partly_agrees(row: ToolRow) -> bool:
    """Whether a row is an item that agrees as far as its tracks could be compared."""

    return row.unread and _item(row).get("class") == "ok"


def _item(row: ToolRow) -> Mapping[str, Any]:
    return mapping(mapping(row.payload).get("item"))


def _codes(values: object) -> list[str]:
    return [str(entry.get("code")) for entry in entries(values)]


def _reason(codes: Sequence[str]) -> str:
    """The first reason the page has words for."""

    known = next((_REASONS[code] for code in codes if code in _REASONS), None)
    return (known or words.PLEX_ARTISTS_NOT_HERE)()


def _count(value: object) -> int:
    return int(value) if isinstance(value, int) else 0


def _tracks(item: Mapping[str, Any]) -> str:
    return words.TOOL_PLEXPLAN_TRACKS(n=_count(item.get("track_count")))


def _match(item: Mapping[str, Any]) -> str:
    matched = item.get("agent_matched")
    return (words.PLEX_ARTISTS_MATCHED if matched else words.PLEX_ARTISTS_LOCAL)()


def _described(item: Mapping[str, Any]) -> str:
    return words.PLEX_ARTISTS_ITEM(
        title=str(item.get("title") or ""), tracks=_tracks(item), match=_match(item)
    )


def _merge_codes(merge: Mapping[str, Any]) -> list[str]:
    """Why an artist's items are not merged: the group's own reasons, then its items'."""

    return [*_codes(merge.get("blockers")), *_codes(merge.get("refused"))]


def _name_steps(name: str, codes: Sequence[str]) -> tuple[NextStep, ...]:
    if name and not {
        "title_is_alias",
        "partial_name",
        "title_is_musicbrainz_name",
        "identity_needs_decision",
        "foreign_tracks_are_aliases",
        "canonical_has_lookalike",
        "tags_still_differ",
    }.isdisjoint(codes):
        return (NextStep(words.PLEX_ARTISTS_OPEN_NAMES(), "artist_names", filters={"query": name}),)
    return ()


def _not_compared(item: Mapping[str, Any]) -> str:
    """Why some of an item's tracks could not be compared: a scan helps only those that the
    Library does not have yet."""

    new = set(mapping(item.get("unknown_reasons"))) <= {"not_in_inventory"}
    return (words.PLEX_ARTISTS_NOT_SCAN if new else words.PLEX_ARTISTS_NOT_COMPARED)()


def _planned(item: Mapping[str, Any]) -> tuple[Change | None, str]:
    """An item's repair: a new title alone as a change, else what happens in a few words."""

    title = str(item.get("title") or "")
    change: Change | None = None
    steps: list[str] = []
    planned = entries(mapping(item.get("plan")).get("steps"))
    for step in planned:
        kind = step.get("kind")
        if kind == "unmatch":
            steps.append(words.PLEX_ARTISTS_UNMATCH())
        elif kind == "retitle" and str(step.get("title") or title) != title:
            change = Change(title, str(step.get("title")))
            steps.append(change.text())
        elif kind == "retitle":
            name = str(step.get("title_sort") or title)
            steps.append(words.PLEX_ARTISTS_SORT_AS(name=name))
        elif kind == "refile":
            steps.append(_moves(step))
    if change is not None and len(planned) == 1:
        return change, change.text()
    text = steps[0] if steps else ""
    for following in steps[1:]:
        text = words.PLEX_ARTISTS_THEN(first=text, second=following)
    return None, text


def _moves(step: Mapping[str, Any]) -> str:
    artists = {str(track.get("album_artist") or "") for track in entries(step.get("tracks"))}
    count = _count(step.get("track_count"))
    if len(artists) == 1 and (artist := next(iter(artists))):
        return words.PLEX_ARTISTS_MOVE_TO(n=count, artist=artist)
    return words.PLEX_ARTISTS_MOVE(n=count)


class _Catalog:
    """What one check reads: the artist items by their key, how many agree, and how many of the
    others that seem to agree have tracks that could not be compared."""

    def __init__(
        self,
        service: Any,
        progress: Progress,
        is_cancelled: Callable[[], bool],
        *,
        refresh: bool,
    ) -> None:
        self._service, self._progress = service, progress
        self._is_cancelled, self._refresh = is_cancelled, refresh
        self.items: dict[str, Mapping[str, Any]] = {}
        self.agree = 0
        self.partly = 0
        self.total = 0
        # The most items that one listing had: a name can have more than a check lists.
        self.most = 0
        # The typed names that no item has, by how many items were read before each.
        self.missing: list[tuple[int, str]] = []

    def _report(self, done: int, total: int | None, _phase: str) -> None:
        if self._is_cancelled():
            raise AuditInterrupted
        self._progress(done, total or 0, words.PLEX_ARTISTS_READING())

    def _pages(self, *, limit: int | None = None, **scope: Any) -> Iterator[Mapping[str, Any]]:
        """The pages of one listing. Only the first call of a check reads Plex."""

        offset: int | None = 0
        while offset is not None and (limit is None or offset < limit):
            if self._is_cancelled():
                raise AuditInterrupted
            page = mapping(
                self._service.audit_plex_artists(
                    limit=_PAGE,
                    offset=offset,
                    refresh=self._refresh,
                    progress=self._report,
                    **scope,
                )
            )
            self._refresh = False
            yield page
            following = page.get("next_offset")
            offset = following if isinstance(following, int) else None

    def _add(self, page: Mapping[str, Any]) -> None:
        for item in entries(page.get("items")):
            self.items.setdefault(str(item.get("rating_key")), item)

    def exact(self, wanted: dict[str, str]) -> None:
        for page in self._pages(rating_keys=list(wanted)):
            self._add(page)
        if set(self.items) != set(wanted):
            raise ValueError(words.PICK_AGAIN())
        for key, item in self.items.items():
            if item.get("title") != wanted[key]:
                raise ValueError(words.PICK_AGAIN())
            members = mapping(item.get("merge")).get("member_rating_keys") or ()
            if any(str(member) not in wanted for member in members):
                raise ValueError(words.PICK_GROUP())
            if item.get("class") == "ok" and not item.get("repairable"):
                if item.get("unknown_track_count"):
                    self.partly += 1
                else:
                    self.agree += 1

    def read(self, name: str | None) -> None:
        """Every item that disagrees with its tracks, and the first of those that agree."""

        scope: dict[str, Any] = {"query": name} if name else {}
        disagree = [item_class for item_class in CLASSES if item_class != "ok"]
        wrong = 0
        for page in self._pages(classes=disagree, **scope):
            self._add(page)
            wrong = _count(page.get("total"))
        stale = stale_partly = 0
        for page in self._pages(classes=["ok"], repairable_only=True, **scope):
            self._add(page)
            stale = _count(page.get("total"))
            stale_partly = _count(page.get("partly_known_count"))
        listed = partly = 0
        # Those with tracks that could not be compared come first.
        for page in self._pages(classes=["ok"], limit=_AGREE_LISTED, **scope):
            self._add(page)
            listed = _count(page.get("total"))
            partly = _count(page.get("partly_known_count"))
            self.total = _count(mapping(page.get("summary")).get("items"))
        partly = max(0, partly - stale_partly)
        self.partly += partly
        self.agree += max(0, listed - stale - partly)
        self.most = max(self.most, wrong + listed)
        if name and not wrong + listed:
            self.missing.append((len(self.items), name))

    def members(self, keys: Sequence[str]) -> list[Mapping[str, Any]]:
        """The items of one artist. A typed name can match only some of them."""

        missing = [key for key in keys if key not in self.items]
        found = dict(self.items)
        if missing:
            for page in self._pages(rating_keys=missing):
                found |= {str(item.get("rating_key")): item for item in entries(page.get("items"))}
        return [found[key] for key in keys if key in found]


class PlexArtistsTool:
    """Plex artist items that disagree with their tracks' tags, their repair and merge."""

    key = "plex_artists"
    name = "Plex artist items"
    page_style = "scope"
    # A merge can't be undone at all (``undo_kind``), so the header says what is true of the chosen
    # chip.
    touches = ("plex", "can_undo")
    read_includes_partial = True
    apply_kind = "change"
    apply_style = "write"
    apply_progress = words.PLEX_ARTISTS_RUNNING.text
    undo_progress = words.PLEX_ARTISTS_UNDOING.text
    undo_text = words.PLEX_ARTISTS_UNDO.text
    subtitle = words.PLEX_ARTISTS_SUBTITLE.text
    description = words.PLEX_ARTISTS_START.text
    start_text = words.PLEX_ARTISTS_START.text
    help_topic = "plex"
    columns = (
        words.PLEX_ARTISTS_COL_ARTIST.text,
        words.PLEX_ARTISTS_COL_WRONG.text,
        words.PLEX_ARTISTS_COL_CHANGE.text,
        words.PLEX_ARTISTS_COL_TRACKS.text,
    )
    column_widths = (170, 175, 225, 60)
    change_column = words.PLEX_ARTISTS_COL_CHANGE.text
    right_column = words.PLEX_ARTISTS_COL_WRONG.text
    item_heading = words.PLEX_ARTISTS_COL_ARTIST.text
    why_column = ""  # the detail pane says why
    reason_words: ClassVar[Mapping[str, Message]] = {
        _PARTLY: words.PLEX_ARTISTS_PARTLY,
    }
    noun = "artist"
    # One plan holds at most this many items, or this many artists to merge.
    preview_limit = min(MAX_REPAIR_ITEMS, MAX_MERGE_ITEMS)
    cancellable = True
    preview_cancellable = True
    resumable = False
    has_full_tool = False
    takes_query = True
    rows_are_files = False
    filters = (
        ToolFilter(
            "artists",
            words.PLEX_ARTISTS_NAMES.text,
            placeholder=words.PLEX_ARTISTS_NAMES_HINT.text,
            tooltip=words.PLEX_ARTISTS_NAMES_TIP.text,
        ),
        ToolFilter(
            "show",
            words.PLEX_ARTISTS_SHOW.text,
            kind="chips",
            choices=tuple((label.text, value) for value, label in _CHIPS),
            notes=("", "", words.PLEX_ARTISTS_MERGES_TIP.text),
            named=_NAMED,
            match=_in_chip,
        ),
        ToolFilter(
            "title",
            words.PLEX_ARTISTS_FIND.text,
            placeholder=words.PLEX_ARTISTS_FIND.text,
            live=True,
            match=_found_by,
        ),
    )

    def __init__(self) -> None:
        # The last repair, for its Undo: a merge after it has none of its own to offer.
        self._repaired: ApplyOutcome | None = None
        # Its items, and the ones an Undo was about: they are read again whatever was written last.
        self._repaired_keys: tuple[str, ...] = ()
        self._undone_keys: tuple[str, ...] = ()
        # Its items that an Undo has put back: a second Undo finds nothing to do for them.
        self._back: set[str] = set()
        # The items of each artist to merge, under the row's key: they are read again alone.
        self._members: dict[str, list[str]] = {}
        # The artists of the last merge, and those whose new title Plex refused after it.
        self._merging: dict[str, ToolRow] = {}
        self._untitled: set[str] = set()
        # Whether the last check had an artist to look at, and when it was.
        self._any = True
        self._checked_at: datetime | None = None
        self._again = LookAgain()

    # Scope and check ---------------------------------------------------------------------------

    def scope_text(self, query: Mapping[str, Any]) -> str:
        named = artist_names(mapping(query).get("artists"))
        return "; ".join(named or ()) or words.PLEX_ARTISTS_EVERY()

    def audit(
        self,
        service: Any,
        progress: Progress,
        is_cancelled: Callable[[], bool],
        *,
        offset: int = 0,
        query: Mapping[str, Any] | None = None,
    ) -> AuditOutcome:
        del offset
        self._again.new_check()
        values = mapping(query)
        names = artist_names(values.get("artists"))
        refresh = bool(values.get("refresh", True))
        catalog = _Catalog(service, progress, is_cancelled, refresh=refresh)
        try:
            with long_lived_build():
                chosen = artist_scope(service, values)
                if chosen:
                    catalog.exact({a.key: a.name for a in chosen})
                    positions = {a.position for a in chosen}
                    for i, part in enumerate(str(values["artists"]).split(";")):
                        if i not in positions and part.strip():
                            catalog.read(part.strip())
                else:
                    for name in names or (None,):
                        catalog.read(name)
                rows = self._rows(catalog)
                if catalog.missing:
                    rows = self._with_absent(service, rows, catalog, names or (), is_cancelled)
        except AuditInterrupted:
            return AuditOutcome(rows=(), headline="", read_note="", found=0, cancelled=True)
        counts = {value: sum(_in_chip(row, value) for row in rows) for value, _label in _CHIPS}
        partly = sum(row.unread for row in rows)
        # An artist can match two of the names: its items are listed and counted once.
        if len(names or ()) <= 1:
            counts[_AGREE] = catalog.agree
            unlisted = max(0, catalog.partly - sum(map(_partly_agrees, rows)))
            counts[_LEFT] += unlisted
            partly += unlisted
        read = max(len(catalog.items), catalog.most) if names else catalog.total
        self._any = bool(read or names)
        self._checked_at = datetime.now(UTC)
        found = self.found_in(rows)
        note = words.PLEX_ARTISTS_READ(n=read) if read or not names else ""
        if names:
            counts[_NAMED] = len(rows) + max(0, counts[_AGREE] - _listed(rows, _AGREE))
            counts[_NAMED] += max(0, counts[_LEFT] - _listed(rows, _LEFT))
            looked_up = words.TOOL_ANSWERS_NAMES(n=len(names))
            note = " · ".join(part for part in (looked_up, note) if part)
        return AuditOutcome(
            rows=rows,
            # The saved record of the last check stays in English.
            headline=(
                f"{plural(found, 'artist')} to repair or merge"
                if found
                else "Every artist agrees with its tags"
                if self._any
                else "Plex has no artist to check"
            ),
            read_note=note,
            found=found,
            read=read,
            total=read,
            counts=counts,
            unread_reasons={_PARTLY: partly},
            unsolved=sum(row.unsolved for row in rows),
            recent_undo=self._repaired,
            named=bool(names),
            names=len(names or ()),
        )

    def _with_absent(
        self,
        service: Any,
        rows: Sequence[ToolRow],
        catalog: _Catalog,
        names: Sequence[str],
        is_cancelled: Callable[[], bool],
    ) -> tuple[ToolRow, ...]:
        """The results with a line for each typed name that no artist has, where it was typed."""

        asked = [name for _before, name in catalog.missing]
        known = service._plex_artists().names_not_found(asked, is_cancelled=is_cancelled)
        if is_cancelled() or len(known) < len(asked):
            raise AuditInterrupted
        order = {key: at for at, key in enumerate(catalog.items)}
        placed = [(min(map(order.__getitem__, self._keys_of(row, order))), 1, row) for row in rows]
        placed += [
            (before, 0, _absent_row(mapping(about), names))
            for (before, _name), about in zip(catalog.missing, known, strict=True)
        ]
        return tuple(row for _at, _kind, row in sorted(placed, key=lambda one: one[:2]))

    def _keys_of(self, row: ToolRow, known: Mapping[str, int]) -> list[str]:
        """The Plex items of a row that the check read by a typed name."""

        return [key for key in self._members.get(row.key, [row.key]) if key in known]

    @staticmethod
    def empty_undo_kind(query: Mapping[str, Any]) -> str | None:
        return "no_undo" if query.get("show") == _MERGE else None

    @staticmethod
    def undo_kind(row: ToolRow) -> str | None:
        if _kind(row) == _MERGE:
            return "no_undo"
        steps = entries(mapping(_item(row).get("plan")).get("steps"))
        kinds = {step.get("kind") for step in steps}
        if "refile" in kinds:
            return "some_undo" if kinds & {"retitle", "unmatch"} else "no_undo"
        return None

    def found_in(self, rows: Sequence[ToolRow]) -> int:
        return sum(row.selectable for row in rows)

    def found_text(self, found: int) -> str:
        if found:
            return words.PLEX_ARTISTS_FOUND(n=found)
        return (words.PLEX_ARTISTS_NONE if self._any else words.PLEX_ARTISTS_NO_ARTIST)()

    @staticmethod
    def answers_text(rows: Sequence[ToolRow], counts: Mapping[str, int]) -> str:
        """How the typed names came out: "3 artists checked: 1 to repair, 1 is right, 1 is not in
        Plex.", or one sentence about the only one."""

        every = max(len(rows), counts.get(_NAMED, 0))
        if every == len(rows) == 1 and rows[0].answer == "right":
            return words.TOOL_ANSWERS_ONE_RIGHT(name=rows[0].cells[0])
        if every == len(rows) == 1 and rows[0].answer == "absent":
            return words.PLEX_ARTISTS_ABSENT(name=rows[0].cells[0])
        merges = sum(row.selectable for row in rows if _kind(row) == _MERGE)
        repairs = sum(row.selectable for row in rows) - merges
        unread = sum(row.unread for row in rows) + max(
            0, counts.get(_LEFT, 0) - _listed(rows, _LEFT)
        )
        parts = (
            (repairs, words.TOOL_ANSWERS_N_REPAIR),
            (merges, words.PLEX_ARTISTS_N_MERGE),
            (max(_listed(rows, _AGREE), counts.get(_AGREE, 0)), words.TOOL_ANSWERS_N_RIGHT),
            (sum(row.unsolved for row in rows), words.TOOL_PAGE_UNSOLVED),
            (unread, words.PLEX_ARTISTS_N_PARTLY),
            (_listed(rows, _ABSENT), words.PLEX_ARTISTS_N_ABSENT),
        )
        return words.TOOL_ANSWERS_SUM(
            checked=words.PLEX_ARTISTS_CHECKED(n=every),
            parts=", ".join(message(n=n) for n, message in parts if n),
        )

    # Results -----------------------------------------------------------------------------------

    def _rows(self, catalog: _Catalog) -> tuple[ToolRow, ...]:
        rows: list[ToolRow] = []
        merged: set[str] = set()
        for item in list(catalog.items.values()):
            merge = mapping(item.get("merge"))
            if item.get("class") != "duplicate_items" or not merge:
                rows.append(self._row(item))
                continue
            identity = str(merge.get("identity_id"))
            if identity not in merged:
                merged.add(identity)
                keys = [str(key) for key in merge.get("member_rating_keys") or []]
                row = self._merge_row(merge, catalog.members(keys) or [item])
                self._members[row.key] = keys
                rows.append(row)
        return tuple(rows)

    def recheck(
        self,
        service: Any,
        keys: Sequence[str],
        progress: Progress,
        is_cancelled: Callable[[], bool],
        *,
        query: Mapping[str, Any] | None = None,
    ) -> list[ToolRow]:
        """These items as Plex lists them now, from their own tracks, never the whole library.
        After an Undo of repairs also its items: a merge can have come after them.

        What comes back after an Apply is not ticked: its second column says why. A merged artist
        gives way to the item that is left, when a check would list that one: always when the
        person typed names, for then an artist that is right stays listed."""

        named = bool(artist_names(mapping(query).get("artists")))
        keys = list(dict.fromkeys((*keys, *self._undone_keys)))
        self._undone_keys = ()
        progress(0, len(keys), words.PLEX_ARTISTS_READING())
        items = {
            str(item.get("rating_key")): item
            for item in service._plex_artists().items_now(
                list(
                    dict.fromkeys(
                        member for key in keys for member in self._members.get(key, [key])
                    )
                ),
                is_cancelled=is_cancelled,
            )
        }
        rows: dict[str, ToolRow] = {}
        for item in items.values():
            merge = mapping(item.get("merge"))
            if item.get("class") == "duplicate_items" and merge:
                members = [str(key) for key in merge.get("member_rating_keys") or []]
                row = self._merge_row(merge, [items[key] for key in members if key in items])
                self._members[row.key] = members
            else:
                row = self._row(item)
                if _kind(row) == _AGREE and not named:
                    continue  # it agrees with its tracks now
            rows[row.key] = row
        found: dict[str, ToolRow] = {}
        for key in keys:
            if key in rows:
                found[key] = self._again.marked(rows[key], _WHY)
            elif key in self._untitled:
                left = self._untitled_row(key, rows)
                found[left.key] = left
            else:
                found |= {
                    member: rows[member] for member in self._members.get(key, ()) if member in rows
                }
        self._untitled.clear()
        return list(found.values())

    def _untitled_row(self, key: str, rows: Mapping[str, ToolRow]) -> ToolRow:
        """A merged artist whose new title Plex refused: the repair of the item that is left, else
        what it was, to be seen."""

        said = words.PLEX_ARTISTS_UNTITLED()
        for member in self._members.get(key, ()):
            row = rows.get(member)
            if row is not None and row.selectable:
                return replace(row, cells=(*row.cells[:_WHY], said, *row.cells[_WHY + 1 :]))
        return replace(self._merging[key], selectable=False, left_out=said, unsolved=True)

    @staticmethod
    def _row(item: Mapping[str, Any]) -> ToolRow:
        item_class = str(item.get("class") or "")
        repairable = bool(item.get("repairable"))
        change: Change | None = None
        text = ""
        unread = False
        wrong = _WRONG.get(item_class, words.PLEX_ARTISTS_RIGHT)
        if repairable:
            kind = _REPAIRS.get(item_class, "title")
            change, text = _planned(item)
            wrong = words.PLEX_ARTISTS_SORTS if item_class == "ok" else wrong
        elif item_class == "ok" and not _count(item.get("unknown_track_count")):
            kind = _AGREE
        elif item_class == "ok":
            # Its other tracks agree. Nobody knows about these.
            kind, unread = _LEFT, True
            wrong, text = words.PLEX_ARTISTS_SOME, _not_compared(item)
        elif item_class == "empty":
            kind, text = _LEFT, words.PLEX_ARTISTS_NOT_HERE()
        else:
            kind = _LEFT
            codes = _codes(mapping(item.get("plan")).get("blockers"))
            unread = item_class == "unknown_tracks" or not _UNKNOWN.isdisjoint(codes)
            text = _not_compared(item) if item_class == "unknown_tracks" else _reason(codes)
        title = str(item.get("title") or "")
        return ToolRow(
            key=str(item.get("rating_key")),
            cells=(
                title,
                wrong(),
                text,
                display_number(_count(item.get("track_count"))),
            ),
            why="",
            selectable=repairable,
            starts_unchecked=any(
                step.get("kind") == "refile"
                for step in entries(mapping(item.get("plan")).get("steps"))
            ),
            answer="right" if kind == _AGREE else "",
            tooltip=_described(item),
            change=change,
            payload={"kind": kind, "item": item},
            left_out=text if kind == _LEFT else "",
            unread=unread,
            unsolved=kind == _LEFT and not unread,
        )

    @staticmethod
    def _merge_row(merge: Mapping[str, Any], members: Sequence[Mapping[str, Any]]) -> ToolRow:
        """One artist with several items: which one keeps the tracks and which ones join it."""

        primary = str(merge.get("primary_rating_key") or "")
        joining = [str(key) for key in merge.get("duplicate_rating_keys") or []]
        keeper = next((item for item in members if str(item.get("rating_key")) == primary), None)
        name = str(
            merge.get("canonical")
            or mapping(merge.get("retitle")).get("title")
            or mapping(keeper or members[0]).get("title")
            or ""
        )
        mergeable = bool(merge.get("mergeable"))
        codes = _merge_codes(merge)
        reason = "" if mergeable else _reason(codes)
        unread = not mergeable and not _UNKNOWN.isdisjoint(codes)
        text = words.PLEX_ARTISTS_JOIN(n=len(joining), artist=name) if mergeable else reason
        return ToolRow(
            key=f"merge:{merge.get('identity_id')}",
            cells=(
                name,
                words.PLEX_ARTISTS_TWICE(n=len(members)),
                text,
                display_number(sum(_count(item.get("track_count")) for item in members)),
            ),
            why="",
            selectable=mergeable,
            starts_unchecked=True,  # a merge has no Undo: only a person ticks it
            tooltip="\n".join(_described(item) for item in members),
            payload={"kind": _MERGE, "merge": merge, "members": list(members)},
            left_out=reason,
            unread=unread,
            unsolved=not mergeable and not unread,
        )

    def why(self, row: ToolRow) -> Why:
        if _kind(row) == _ABSENT:
            return why_absent(row)
        return self._why_merge(row) if _kind(row) == _MERGE else self._why_item(row)

    def _why_item(self, row: ToolRow) -> Why:
        item = _item(row)
        steps = {
            str(step.get("kind")): step for step in entries(mapping(item.get("plan")).get("steps"))
        }
        retitle = mapping(steps.get("retitle"))
        title = row.cells[0]
        changes: list[tuple[str, Change]] = []
        if row.change is not None:
            changes.append((words.PLEX_ARTISTS_NAME(), row.change))
        elif (new := str(retitle.get("title") or title)) != title:
            changes.append((words.PLEX_ARTISTS_NAME(), Change(title, new)))
        facts: list[tuple[str, str]] = []
        identities = entries(item.get("identities"))
        if identities:
            facts.append((words.PLEX_ARTISTS_TAGS(), _spellings(identities)))
        if "unmatch" in steps:
            changes.append((words.PLEX_ARTISTS_MATCH(), Change(_match(item), None)))
        else:
            facts.append((words.PLEX_ARTISTS_MATCH(), _match(item)))
        if row.answer == "right":
            facts.append((words.PLEX_ARTISTS_COMPARED(), row.cells[3]))
            facts.append((words.PLEX_ARTISTS_CHECKED_AT(), ago(self._checked_at)))
        if sort := str(retitle.get("title_sort") or ""):
            facts.append((words.PLEX_ARTISTS_SORT_TITLE(), sort))
        facts.extend(_moved(mapping(steps.get("refile"))))
        return Why(
            title=title,
            text=_why_text(row, item, str(retitle.get("title") or "")),
            changes=tuple(changes),
            facts=tuple(facts),
            note=words.PLEX_ARTISTS_NOTE_LOCK() if retitle.get("lock") else "",
            steps=_name_steps(title, _codes(mapping(item.get("plan")).get("blockers"))),
            technical=((words.PLEX_ARTISTS_ACCOUNT(), item_details_text(item)),),
        )

    @staticmethod
    def _why_merge(row: ToolRow) -> Why:
        payload = mapping(row.payload)
        merge = mapping(payload.get("merge"))
        members = list(payload.get("members") or [])
        primary = str(merge.get("primary_rating_key") or "")
        joining = {str(key) for key in merge.get("duplicate_rating_keys") or []}
        refused = {
            str(entry.get("rating_key")): str(entry.get("code"))
            for entry in entries(merge.get("refused"))
        }
        keeps: list[tuple[str, str]] = []
        others: list[tuple[str, str]] = []
        for item in members:
            key = str(item.get("rating_key"))
            if row.selectable and key == primary:
                keeps.append((words.PLEX_ARTISTS_KEEPS(), _described(item)))
            elif row.selectable and key in joining:
                others.append((words.PLEX_ARTISTS_JOINS(), _described(item)))
            elif key in refused:
                stays = words.PLEX_ARTISTS_ITEM_REASON(
                    title=_described(item), reason=_reason([refused[key]])
                )
                others.append((words.PLEX_ARTISTS_STAYS(), stays))
            else:
                others.append((words.PLEX_ARTISTS_STAYS(), _described(item)))
        retitle = mapping(merge.get("retitle"))
        keeper = next((item for item in members if str(item.get("rating_key")) == primary), None)
        change = Change(
            str(mapping(keeper).get("title") or ""), str(retitle.get("title") or "") or None
        )
        text = words.PLEX_ARTISTS_WHY_TWICE()
        return Why(
            title=row.cells[0],
            text=f"{text} {row.left_out}" if row.left_out else text,
            changes=((words.PLEX_ARTISTS_NAME(), change),) if retitle else (),
            facts=(*keeps, *others),
            note=words.PLEX_ARTISTS_NOTE_MERGE() if row.selectable else "",
            steps=_name_steps(row.cells[0], _merge_codes(merge)) if not row.selectable else (),
            technical=(
                (
                    words.PLEX_ARTISTS_ACCOUNT(),
                    "\n\n".join(item_details_text(item) for item in members),
                ),
            ),
        )

    # Apply -------------------------------------------------------------------------------------

    def apply_label(self, count: int, query: Mapping[str, Any], rows: Sequence[ToolRow]) -> str:
        del query
        merges = sum(_kind(row) == _MERGE for row in rows[:count])
        if 0 < merges < count:
            return words.PLEX_ARTISTS_APPLY_BOTH(repairs=count - merges, merges=merges)
        label = words.PLEX_ARTISTS_APPLY_MERGE if merges else words.PLEX_ARTISTS_APPLY
        return label(n=count)

    def preview(
        self,
        service: Any,
        rows: Sequence[ToolRow],
        query: Mapping[str, Any] | None = None,
        is_cancelled: Callable[[], bool] = lambda: False,
    ) -> PreviewOutcome:
        del query
        chosen = [row for row in rows if row.selectable][: self.preview_limit]
        merges = [row for row in chosen if _kind(row) == _MERGE]
        keys = [row.key for row in chosen if _kind(row) != _MERGE]
        self._again.expect(row.key for row in chosen)
        if not chosen:
            return PreviewOutcome(None, 0, words.PLEX_ARTISTS_NOT_HERE())
        merging = self._plan_merges(service, merges, is_cancelled) if merges else None
        if not keys and merging is not None:
            return merging
        repair = repair_preview(mapping(service.preview_plex_artist_repair(keys)), keys)
        return repair if merging is None else _both(repair, merging)

    def _plan_merges(
        self, service: Any, rows: Sequence[ToolRow], is_cancelled: Callable[[], bool]
    ) -> PreviewOutcome:
        """Plex is read again for the plan. A merge can't be undone, so an artist whose items or
        tracks aren't as the check showed them is left out and named."""

        self._merging = {row.key: row for row in rows}
        # The plan is asked for by the item that stays.
        seen = {shown[0]: shown for row in rows if (shown := _seen(row))}
        named = {_seen(row)[0]: row.key for row in rows}
        asked: list[str] = []

        def plan(left: Mapping[str, _Merge]) -> Mapping[str, Any]:
            asked[:] = left
            return mapping(service.preview_plex_artist_merge(list(left)))

        def planned(found: Mapping[str, Any]) -> dict[str, _Merge]:
            return {
                str(key): _in_plan(group)
                for group in entries(found.get("groups"))
                for key in group.get("requested_rating_keys") or []
            }

        found, changed = plan_as_shown(seen, plan, planned, is_cancelled)
        self._again.changed(named[key] for key in changed)
        if found is not None:
            self._again.changed(
                named[str(key)]
                for entry in entries(found.get("refused"))
                if entry.get("reason") == "new_item"
                for key in entry.get("requested_rating_keys") or []
            )
            return merge_preview(found, asked, changed=len(changed))
        message = words.PLEX_ARTISTS_CHANGED(n=len(changed)) if changed else ""
        return PreviewOutcome(None, 0, message)

    def apply(self, service: Any, preview: PreviewOutcome, progress: Progress) -> ApplyOutcome:
        context = mapping(preview.context)
        if context.get("what") == _BOTH:
            return self._apply_both(
                service, mapping(context["repair"]), mapping(context["merge"]), progress
            )
        run = self._apply_merges if context.get("what") == _MERGE else self._apply_repairs
        return run(service, context, progress)

    def _apply_repairs(
        self, service: Any, plan: Mapping[str, Any], progress: Progress
    ) -> ApplyOutcome:
        keys = [str(key) for key in plan.get("rating_keys") or []]
        try:
            result = service.execute_plex_artist_repair(
                keys, confirmation_id=str(plan["confirmation_id"]), progress=progress
            )
        finally:
            forget_plex_lists(names=False)
        outcome = self._repairs(mapping(result))
        if outcome.undo_operation_id is not None:
            self._repaired = outcome
            self._repaired_keys = tuple(keys)
            self._back = set()
        self._again.forget(outcome.written or ())
        return replace(outcome, left_out=self._again.reasons())

    def _apply_merges(
        self, service: Any, plan: Mapping[str, Any], progress: Progress
    ) -> ApplyOutcome:
        keys = [str(key) for key in plan.get("rating_keys") or []]
        try:
            result = service.execute_plex_artist_merge(
                keys, confirmation_id=str(plan["confirmation_id"]), progress=progress
            )
            outcome = self._merged(mapping(result))
        finally:
            forget_plex_lists(names=True)
        # An artist that is merged and still listed has an item that wasn't there before.
        self._again.changed(outcome.written or ())
        self._again.changed(_merges_with(result, _left_out_now))
        self._untitled = set(_merges_with(result, _title_refused))
        return replace(outcome, left_out=self._again.reasons())

    def _apply_both(
        self,
        service: Any,
        repair: Mapping[str, Any],
        merge: Mapping[str, Any],
        progress: Progress,
    ) -> ApplyOutcome:
        """The repairs, which have an Undo, and then the merges, which have none: they only start
        when Plex shows every repair."""

        repairs, merges = _count(repair.get("count")), _count(merge.get("count"))
        waits = words.PLEX_ARTISTS_MERGE_WAITS()

        def part(before: int) -> Progress:
            return lambda done, _total, text: progress(before + done, repairs + merges, text)

        try:
            first = self._apply_repairs(service, repair, part(0))
        except Exception as error:
            raise RuntimeError(f"{error} {waits}") from error
        if first.problems or first.count < repairs:
            self._again.forget(self._merging)
            return replace(
                first,
                problems=(*first.problems, waits),
                left_out=self._again.reasons(),
                not_reached=tuple(self._merging),
            )
        try:
            second = self._apply_merges(service, merge, part(repairs))
        except Exception as error:  # the repairs are done and keep their Undo
            broke = words.PLEX_ARTISTS_MERGE_BROKE(reason=str(error) or type(error).__name__)
            return replace(first, problems=(broke,))
        return replace(
            second,
            message=f"{first.message} {second.message}",
            count=first.count + second.count,
            lines=(*first.lines, *second.lines),
            written=(*(first.written or ()), *(second.written or ())),
            next_step=first.next_step,
        )

    @staticmethod
    def _repairs(result: Mapping[str, Any]) -> ApplyOutcome:
        verified = _count(result.get("verified_count"))
        failed = _count(result.get("failed_count"))
        unseen = _count(result.get("unverified_count"))
        moved = len(result.get("refiled_paths") or [])
        batch = mapping(result.get("undo")).get("batch_id")
        said = [words.PLEX_ARTISTS_DONE(n=verified)] if verified else []
        if unseen:
            said.append(words.PLEX_ARTISTS_UNSEEN(n=unseen))
        if moved:
            said.append(words.PLEX_ARTISTS_DONE_MOVED(n=moved))
        lines = [
            f"Repaired {plural(verified, 'artist')} (verified) · {unseen:,} not verified · "
            f"{failed:,} failed{status_note(result.get('status'))}",
            *(
                f"  {outcome.get('title_before')} ({outcome.get('rating_key')}): "
                f"{outcome.get('outcome')} · {outcome.get('remedy')}"
                + (f" · {outcome.get('message')}" if outcome.get("message") else "")
                for outcome in entries(result.get("items"))
            ),
        ]
        return ApplyOutcome(
            " ".join(said) or words.PLEX_TOOLS_NONE_DONE(),
            str(batch) if batch else None,
            verified,
            (words.PLEX_ARTISTS_FAILED(n=failed),) if failed else (),
            lines=tuple(lines),
            context={"repairs": verified + unseen},
            written=_verified(result.get("items"), "rating_key"),
            next_step=NextStep(words.PLEX_ARTISTS_OPEN_SYNC(), "plex_sync") if moved else None,
        )

    def _merged(self, result: Mapping[str, Any]) -> ApplyOutcome:
        verified = _count(result.get("verified_count"))
        untitled = len(_merges_with(result, _title_refused))
        failed = _count(result.get("failed_count")) - untitled
        unseen = _count(result.get("unverified_count"))
        changed = [
            str(outcome.get("canonical"))
            for outcome in entries(result.get("groups"))
            if _left_out_now(outcome)
        ]
        said = [words.PLEX_ARTISTS_DONE_MERGE(n=verified)] if verified else []
        if untitled:
            said.append(words.PLEX_ARTISTS_DONE_UNTITLED(n=untitled))
        if unseen:
            said.append(words.PLEX_ARTISTS_UNSEEN(n=unseen))
        if not (verified or untitled or unseen):
            said.append(words.PLEX_TOOLS_NONE_DONE())
        problems = [words.PLEX_ARTISTS_UNTITLED_LEFT(n=untitled)] if untitled else []
        if changed:
            problems.append(words.PLEX_TOOLS_CHANGED_MEANWHILE(names=_short_list(changed)))
        if failed:
            problems.append(words.PLEX_ARTISTS_FAILED(n=failed))
        earlier = self._repaired
        if earlier is not None:
            said.append(words.PLEX_ARTISTS_DONE_KEPT())
        lines = [
            f"Merged {plural(verified, 'artist')} (verified) · {unseen:,} not verified · "
            + (f"{untitled:,} merged without the title · " if untitled else "")
            + (f"{len(changed):,} left out · " if changed else "")
            + f"{failed:,} failed · {plural(_count(result.get('merged_count')), 'item')} merged"
            f"{status_note(result.get('status'))}",
            *(
                f"  {outcome.get('canonical')} ({outcome.get('primary_rating_key')}): "
                f"{outcome.get('outcome')}"
                + (f" · {outcome.get('message')}" if outcome.get("message") else "")
                for outcome in entries(result.get("groups"))
            ),
            f"  {MERGE_UNDO_NOTE}",
        ]
        return ApplyOutcome(
            " ".join(said),
            # A merge has no Undo. The repairs before it keep theirs ("Undo repairs…").
            None if earlier is None else earlier.undo_operation_id,
            verified + untitled,
            tuple(problems),
            lines=tuple(lines),
            context=None if earlier is None else earlier.context,
            written=tuple(
                f"merge:{identity}" for identity in _verified(result.get("groups"), "identity_id")
            ),
        )

    # Undo --------------------------------------------------------------------------------------

    def undo(self, service: Any, operation_id: str) -> ActionOutcome:
        self._again.expect(())  # an item that is back is as it was
        try:
            result = mapping(service.undo_plex_artist_repair(operation_id))
        finally:
            forget_plex_lists()
            self._undone_keys = self._repaired_keys
        items = [
            outcome
            for outcome in entries(result.get("items"))
            if str(outcome.get("rating_key")) not in self._back
        ]
        self._back |= {
            str(item.get("rating_key")) for item in items if item.get("outcome") == "undone"
        }
        said, again = artists_back(items)
        if again:
            said.append(words.PLEX_ARTISTS_UNDO_AGAIN(n=again))
        if again and self._repaired is not None:
            # The next question counts what is left.
            self._repaired.context["repairs"] = again
        else:
            self._repaired = None
        return ActionOutcome(
            " ".join(said),
            tuple(
                artist_difference(outcome)
                or f"  {outcome.get('rating_key')}: {outcome.get('outcome')}"
                + (f" · {outcome.get('message')}" if outcome.get("message") else "")
                for outcome in entries(result.get("items"))
            ),
            keep_undo=bool(again),
        )

    def undo_spec(self, outcome: ApplyOutcome) -> WriteConfirmationSpec:
        return artists_question(_count(mapping(outcome.context).get("repairs")) or outcome.count)

    def choose(self, service: Any, row: ToolRow, value: str) -> str:
        del service, row, value
        return ""  # nothing here is chosen by hand


def _listed(rows: Sequence[ToolRow], kind: str) -> int:
    return sum(_in_chip(row, kind) for row in rows)


def _absent_row(about: Mapping[str, Any], names: Sequence[str]) -> ToolRow:
    """A typed name that Plex doesn't have, with what else is known of it in a few words."""

    cells = (str(about.get("name") or ""), words.PLEX_ARTISTS_ABSENT_SHORT(), instead(about), "")
    return absent_row(about, names, cells, kind=_ABSENT)


def _verified(outcomes: Any, key: str) -> tuple[str, ...]:
    """The items a change finished: Plex showed each one as planned."""

    return tuple(
        str(outcome.get(key))
        for outcome in entries(outcomes)
        if outcome.get("outcome") == "verified"
    )


def _title_refused(outcome: Mapping[str, Any]) -> bool:
    """The items are one now; only the new title failed after that."""

    return outcome.get("outcome") == "failed" and any(
        step.get("kind") == "merge" for step in entries(outcome.get("steps_done"))
    )


def _left_out_now(outcome: Mapping[str, Any]) -> bool:
    return outcome.get("outcome") == "changed"


def _merges_with(result: Any, state: Callable[[Mapping[str, Any]], bool]) -> list[str]:
    """The row keys of the merges whose outcome is so."""

    return [
        f"merge:{outcome.get('identity_id')}"
        for outcome in entries(mapping(result).get("groups"))
        if state(outcome)
    ]


def _short_list(values: Sequence[str]) -> str:
    named = list(values[:_SHOWN])
    if (more := len(values) - len(named)) > 0:
        named.append(words.PLEX_ARTISTS_MORE(n=more))
    return ", ".join(named)


# One artist's merge: the item that stays, the ones that join it, and the tracks of each.
_Merge = tuple[str, frozenset[str], dict[str, int]]


def _seen(row: ToolRow) -> _Merge:
    """The merge as the row shows it."""

    payload = mapping(row.payload)
    merge = mapping(payload.get("merge"))
    stays = str(merge.get("primary_rating_key") or "")
    joins = frozenset(str(key) for key in merge.get("duplicate_rating_keys") or [])
    return (
        stays,
        joins,
        {
            key: _count(item.get("track_count"))
            for item in payload.get("members") or []
            if (key := str(item.get("rating_key"))) == stays or key in joins
        },
    )


def _in_plan(group: Mapping[str, Any]) -> _Merge:
    """The merge as the plan holds it, read from Plex a moment ago."""

    items = [mapping(group.get("primary")), *entries(group.get("duplicates"))]
    tracks = {str(item.get("rating_key")): _count(item.get("track_count")) for item in items}
    stays, *joins = tracks
    return stays, frozenset(joins), tracks


def _spellings(identities: Sequence[Mapping[str, Any]]) -> str:
    """The artists the tags name, those with the most tracks first."""

    counted: Counter[str] = Counter()
    for identity in identities:
        tags = entries(identity.get("tag_spellings"))
        for tag in tags:
            counted[str(tag.get("value"))] += _count(tag.get("tracks"))
        if not tags:
            counted[str(identity.get("canonical") or "")] += _count(identity.get("track_count"))
    return _short_list(
        [words.PLEX_ARTISTS_TAG(name=name, n=n) for name, n in counted.most_common()]
    )


def _moved(step: Mapping[str, Any]) -> list[tuple[str, str]]:
    """The tracks that go to their own artist, by file name."""

    tracks = entries(step.get("tracks"))[:_SHOWN]
    more = _count(step.get("track_count")) - len(tracks) if tracks else 0
    facts = [
        (
            words.PLEX_ARTISTS_MOVES(),
            words.PLEX_ARTISTS_MOVES_TO(
                track=PureWindowsPath(str(track.get("path") or "")).name,
                artist=str(track.get("album_artist") or ""),
            ),
        )
        for track in tracks
    ]
    if more > 0:
        facts.append((words.PLEX_ARTISTS_MOVES(), words.PLEX_ARTISTS_MORE(n=more)))
    return facts


def _why_text(row: ToolRow, item: Mapping[str, Any], new_title: str) -> str:
    item_class = str(item.get("class") or "")
    identities = entries(item.get("identities"))
    name = str(mapping(identities[0] if identities else None).get("canonical") or new_title)
    count = _count(item.get("track_count")) - _count(item.get("unknown_track_count"))
    if item_class == "title_differs" and name:
        text = words.PLEX_ARTISTS_WHY_TITLE(n=count, name=name)
    elif item_class == "unrelated" and name:
        text = words.PLEX_ARTISTS_WHY_OTHER(n=count, name=name)
    elif item_class == "ok":
        right = "" if row.unread else words.PLEX_ARTISTS_WHY_RIGHT()
        text = words.PLEX_ARTISTS_WHY_SORT() if row.selectable else right
    elif item_class == "mixed":
        text = words.PLEX_ARTISTS_WHY_SEVERAL()
    else:
        text = ""
    left = row.cells[2] if _kind(row) == _LEFT else ""
    return " ".join(part for part in (text, left) if part)


def _left_out(refused: Sequence[Mapping[str, Any]]) -> tuple[str, ...]:
    """The items a plan leaves out, counted by reason."""

    reasons = Counter(
        _reason(
            [
                *_codes(entry.get("blockers")),
                *_codes(entry.get("refused_items")),
                str(entry.get("reason")),
            ]
        )
        for entry in refused
    )
    return tuple(words.PLEX_ARTISTS_LEFT_OUT(n=n, reason=reason) for reason, n in reasons.items())


def _refused_lines(refused: Sequence[Mapping[str, Any]], what: str) -> list[str]:
    return [
        f"  not {what}: {entry.get('canonical') or entry.get('title') or entry.get('rating_key')}"
        f" · {entry.get('message') or ', '.join(_codes(entry.get('blockers')))}"
        for entry in refused
    ]


def _group_name(group: Mapping[str, Any]) -> str:
    return str(group.get("canonical") or mapping(group.get("primary")).get("title") or "")


def _item_name(item: Mapping[str, Any]) -> str:
    return f"{item.get('title')} ({item.get('rating_key')})"


def _title_rows(now: Mapping[str, Any], step: Mapping[str, Any], whole: str) -> list[ChangeRow]:
    """Mirror the fields and locks sent together by the artist edit request."""
    name = str(now.get("title") or now.get("rating_key") or "")

    def lock(value: object) -> str:
        return words.PLEX_ARTISTS_LOCKED() if value else words.PLEX_ARTISTS_UNLOCKED()

    after = lock(step.get("lock"))
    rows = [
        ChangeRow(name, words.PLEX_ARTISTS_NAME(), name, str(step["title"]), whole),
        ChangeRow(
            name, words.PLEX_ARTISTS_TITLE_LOCK(), lock(now.get("title_locked")), after, whole
        ),
    ]
    if step.get("title_sort") is not None:
        old = str(now.get("title_sort") or "") or None
        rows.extend(
            (
                ChangeRow(
                    name, words.PLEX_ARTISTS_SORT_TITLE(), old, str(step["title_sort"]), whole
                ),
                ChangeRow(
                    name,
                    words.PLEX_ARTISTS_SORT_LOCK(),
                    lock(now.get("title_sort_locked")),
                    after,
                    whole,
                ),
            )
        )
    return rows


def _repair_rows(item: Mapping[str, Any]) -> list[ChangeRow]:
    """One line of the question for each step of an item's repair."""

    name = str(item.get("title") or item.get("rating_key"))
    whole = _planned(item)[1]
    rows: list[ChangeRow] = []
    # 0.9.9: a plan names the item as Plex has it now under "before".
    now = mapping(item.get("before")) or item
    for step in entries(mapping(item.get("plan")).get("steps")):
        kind = step.get("kind")
        if kind == "unmatch":
            rows.append(ChangeRow(name, words.PLEX_ARTISTS_MATCH(), _match(now), None, whole))
        elif kind == "retitle":
            rows.extend(_title_rows(now, step, whole))
        elif kind == "refile":
            field = words.PLEX_ARTISTS_COL_TRACKS()
            rows.append(ChangeRow(name, field, None, _moves(step), whole))
    # Every item of the plan is named, also one whose step this page has no words for.
    return rows or [ChangeRow(name, words.TOOL_PLEXPLAN_FIELD(), None, whole or None, whole)]


def repair_preview(preview: Mapping[str, Any], keys: Sequence[str]) -> PreviewOutcome:
    """A repair plan's one confirmation: each item's title now and after, or what moves."""

    items = entries(preview.get("items"))
    refused = entries(preview.get("refused"))
    left_out = _left_out(refused)
    lines = _refused_lines(refused, "repaired")
    if not items or not preview.get("confirmation_id"):
        return PreviewOutcome(
            None, 0, " ".join(left_out) or words.PLEX_ARTISTS_NOT_HERE(), lines=tuple(lines)
        )
    steps = mapping(preview.get("step_counts"))
    count = len(items)
    title = words.TOOL_PLEXPLAN_REPAIR(n=count)
    spec = WriteConfirmationSpec(
        title=title,
        kind="change",
        eyebrow=words.TOOL_PLEXPLAN_CHANGES(),
        summary=words.PLEX_ARTISTS_REPAIRS(
            titles=_count(steps.get("retitle")),
            matches=_count(steps.get("unmatch")),
            tracks=_count(preview.get("refile_track_count")),
        ),
        rows=tuple(row for item in items for row in _repair_rows(item)),
        steps=(
            words.TOOL_PLEXPLAN_VERIFY(),
            words.TOOL_PLEXPLAN_UNLOCK(),
            words.TOOL_PLEXPLAN_REFILE(),
            words.TOOL_PLEXPLAN_JOURNAL(),
        ),
        problems=left_out,
        unchanged=unchanged(),
        reversibility=undo_note(preview),
        no_undo=mapping(preview.get("undo")).get("available") is False,
        confirm_label=title,
    )
    return PreviewOutcome(
        spec,
        count,
        words.TOOL_PLEXPLAN_READY(n=count),
        context={
            "what": "repair",
            "confirmation_id": str(preview["confirmation_id"]),
            "rating_keys": list(keys),
            "count": count,
            "names": [str(item.get("title") or "") for item in items],
        },
        lines=(
            f"Repair plan: {plural(count, 'item')}; confirmation "
            f"{short_id(preview.get('confirmation_id'))}…",
            *(f"  {item.get('title')}: {plan_text(item)}" for item in items),
            *lines,
        ),
    )


def _both(repair: PreviewOutcome, merge: PreviewOutcome) -> PreviewOutcome:
    """One question for repairs and merges: which of them can be undone stands in it by name.
    When nothing is left of one plan, the question is the other's and says why."""

    lines = (*repair.lines, *merge.lines)
    if repair.spec is None or merge.spec is None:
        left, gone = (merge, repair) if repair.spec is None else (repair, merge)
        if left.spec is None:
            return replace(left, message=f"{gone.message} {left.message}".strip(), lines=lines)
        problems = (*filter(None, (gone.message,)), *left.spec.problems)
        return replace(left, spec=replace(left.spec, problems=problems), lines=lines)
    title = words.PLEX_ARTISTS_BOTH_TITLE(repairs=repair.count, merges=merge.count)
    undo = words.PLEX_ARTISTS_BOTH_UNDO(
        repairs=_short_list(mapping(repair.context)["names"]),
        merges=_short_list(mapping(merge.context)["names"]),
    )
    spec = replace(
        merge.spec,  # its acknowledgement and "No Undo" stay
        title=title,
        confirm_label=title,
        summary=f"{repair.spec.summary} {merge.spec.summary}",
        rows=(*repair.spec.rows, *merge.spec.rows),
        steps=(*repair.spec.steps, *merge.spec.steps),
        problems=(*repair.spec.problems, *merge.spec.problems),
        reversibility=f"{undo} {merge.spec.reversibility}",
    )
    return PreviewOutcome(
        spec,
        repair.count + merge.count,
        f"{repair.message} {merge.message}",
        context={"what": _BOTH, "repair": repair.context, "merge": merge.context},
        lines=lines,
    )


def merge_preview(
    preview: Mapping[str, Any], keys: Sequence[str], *, changed: int = 0
) -> PreviewOutcome:
    """A merge plan's one confirmation. A merge has no Undo: the confirmation says so first, and
    it names every merge. ``changed``: the artists left out because Plex lists them differently
    than the check."""

    groups = entries(preview.get("groups"))
    refused = entries(preview.get("refused"))
    left_out = _left_out(refused)
    if changed:
        left_out = (words.PLEX_ARTISTS_CHANGED(n=changed), *left_out)
    lines = _refused_lines(refused, "merged")
    if not groups or not preview.get("confirmation_id"):
        return PreviewOutcome(
            None,
            0,
            " ".join(left_out) or words.TOOL_PLEXPLAN_MERGE_BLOCKED(),
            lines=tuple(lines),
        )
    rows: list[ChangeRow] = []
    for group in groups:
        primary = mapping(group.get("primary"))
        target = str(primary.get("title") or "")
        if new_title := str(mapping(group.get("retitle")).get("title") or ""):
            target = words.TOOL_PLEXPLAN_TITLED(primary=target, title=new_title)
        for duplicate in entries(group.get("duplicates")):
            rows.append(
                ChangeRow(
                    str(group.get("canonical") or primary.get("title") or ""),
                    words.TOOL_PLEXPLAN_MERGED(),
                    words.PLEX_ARTISTS_TAG(
                        name=str(duplicate.get("title") or ""),
                        n=_count(duplicate.get("track_count")),
                    ),
                    target,
                    tooltip=f"{duplicate.get('rating_key')} → {primary.get('rating_key')}",
                )
            )
        if new_title:
            rows.extend(_title_rows(primary, mapping(group.get("retitle")), target))
    title = words.TOOL_PLEXPLAN_MERGE_TITLE(n=len(groups))
    spec = WriteConfirmationSpec(
        title=title,
        kind="change",
        eyebrow=words.TOOL_PLEXPLAN_CHANGES(),
        summary=words.TOOL_PLEXPLAN_MERGE_SUMMARY(
            items=_count(preview.get("duplicate_count")),
            tracks=_count(preview.get("track_count")),
            titles=_count(preview.get("retitle_count")),
        ),
        rows=tuple(rows),
        steps=(
            words.TOOL_PLEXPLAN_MERGE_READ(),
            words.TOOL_PLEXPLAN_MERGE(),
            words.TOOL_PLEXPLAN_MERGE_CHECK(),
        ),
        problems=left_out,
        unchanged=unchanged(),
        reversibility=undo_note(preview, MERGE_UNDO_NOTE),
        no_undo=True,
        required_acknowledgement=words.PLEX_ARTISTS_ACCEPT(),
        confirm_label=title,
    )
    return PreviewOutcome(
        spec,
        len(groups),
        words.TOOL_PLEXPLAN_MERGE_READY(n=len(groups)),
        context={
            "what": _MERGE,
            "confirmation_id": str(preview["confirmation_id"]),
            "rating_keys": list(keys),
            "count": len(groups),
            "names": [_group_name(group) for group in groups],
        },
        lines=(
            f"Merge plan: {plural(len(groups), 'artist')}; confirmation "
            f"{short_id(preview.get('confirmation_id'))}…",
            # Every merge by name, before Plex gets the first one: there is no Undo.
            *(
                f"  {_group_name(group)}: "
                f"{', '.join(_item_name(item) for item in entries(group.get('duplicates')))} "
                f"into {_item_name(mapping(group.get('primary')))}"
                for group in groups
            ),
            *lines,
        ),
    )


__all__ = ["PlexArtistsTool", "merge_preview", "repair_preview"]
