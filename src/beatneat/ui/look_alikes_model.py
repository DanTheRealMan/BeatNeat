"""The groups of Fingerprint look-alikes as a table: what differs, how sure, and what you chose.

0.9.10. ``LookAlikesModel`` holds every group a check found, the person's choices and what was
removed this session. Its filter is one of the page's chips. Choices only mark copies: nothing
here removes a file.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, Literal

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QObject, QPersistentModelIndex, Qt

from beatneat.application.look_alikes import Doubt, LookAlike, same_copies
from beatneat.messages import display_number
from beatneat.ui import review_messages as msg
from beatneat.ui.design_system import STATE_KEY_ROLE

Filter = Literal["open", "sure", "ear", "decided", "removed"]
FILTERS: Final[tuple[Filter, ...]] = ("open", "sure", "ear", "decided", "removed")

SONG, COPIES, DIFFERS, SURE, DECISION = range(5)
_HEADERS: Final = (
    msg.LOOK_ALIKES_SONG,
    msg.LOOK_ALIKES_COPIES,
    msg.LOOK_ALIKES_DIFFERS,
    msg.LOOK_ALIKES_HOW_SURE,
    msg.LOOK_ALIKES_DECISION,
)
FACT_NAMES: Final = {
    "quality": msg.DUP_CARD_QUALITY,
    "check": msg.LOOK_ALIKES_CHECK_FACT,
    "length": msg.DUP_CARD_LENGTH,
    "size": msg.DUP_CARD_SIZE,
    "identified": msg.LOOK_ALIKES_IDENTIFIED,
    "tags": msg.DUP_CARD_TAGS,
    "cover": msg.DUP_CARD_COVER,
}
# A tooltip names this many files of a group.
_TIP_FILES: Final = 8


@dataclass(slots=True)
class GroupRow:
    """One group: what the check found, what the person chose, and what went."""

    found: LookAlike
    # The copies marked for removal. None: not decided, so every copy stays.
    remove: frozenset[Path] | None = None
    # The copies moved away this session, with the removal that Undo takes back ("": the
    # Recycle Bin has the file, and only Windows can bring it back).
    removed: dict[Path, str] = field(default_factory=dict)
    # Fewer than two of its copies are left: it is no group any more.
    gone: bool = False
    # Why the last removal left this group out, or could not finish it.
    note: str = ""
    # That removal ended with an error after which one of its files was not in its place. The
    # group stays listed under Removed, even when it is no group any more.
    unsure: bool = False

    @property
    def key(self) -> str:
        return self.found.key

    @property
    def marked(self) -> frozenset[Path]:
        """The copies that a removal would take now."""

        if self.gone or self.remove is None:
            return frozenset()
        return self.remove.difference(self.removed)

    def under(self, chip: str) -> bool:
        if chip == "removed":
            return bool(self.removed) or self.unsure
        if self.gone:
            return False
        if chip == "decided":
            return self.remove is not None
        undecided = self.remove is None
        if chip == "sure":
            return undecided and self.found.sure
        if chip == "ear":
            return undecided and not self.found.sure
        return undecided


def _read_again(groups: dict[str, GroupRow], key: str, each: LookAlike | None) -> None:
    row = groups[key]
    if each is None:
        if row.removed or row.unsure:
            row.gone, row.remove = True, None
        else:
            del groups[key]
        return
    if row.gone or not same_copies(row.found, each):
        # After a removal the copies that stayed were chosen to stay. Any other change needs a
        # new decision, and the group's line says so.
        if row.removed and row.remove is not None and not row.gone:
            row.remove &= {member.path for member in each.members}
        else:
            if row.marked:
                row.note = msg.LOOK_ALIKES_DECIDE_AGAIN()
            row.remove = None
    row.found, row.gone = each, False


def doubt_words(doubt: Doubt) -> str:
    if doubt.kind == "length":
        return msg.LOOK_ALIKES_DOUBT_LENGTH(seconds=round(doubt.seconds, 1))
    return {
        "damaged": msg.LOOK_ALIKES_DOUBT_DAMAGED,
        "format": msg.LOOK_ALIKES_DOUBT_FORMAT,
        "held": msg.LOOK_ALIKES_DOUBT_HELD,
        "length_unknown": msg.LOOK_ALIKES_DOUBT_UNKNOWN,
        "title": msg.LOOK_ALIKES_DOUBT_TITLE,
        "artist": msg.LOOK_ALIKES_DOUBT_ARTIST,
        "album": msg.LOOK_ALIKES_DOUBT_ALBUM,
        "too_many": msg.LOOK_ALIKES_DOUBT_MANY,
    }[doubt.kind]()


def sure_words(found: LookAlike) -> str:
    """Why a group is sure, or what to listen for."""

    if found.sure:
        return msg.LOOK_ALIKES_SURE_WHY()
    if found.held == "own_copies":
        return msg.LOOK_ALIKES_OWN_WHY()
    return msg.LOOK_ALIKES_EAR_WHY(reasons="; ".join(doubt_words(doubt) for doubt in found.doubts))


def differs_words(found: LookAlike) -> str:
    names = [FACT_NAMES[fact]() for fact in found.differs]
    return ", ".join(names) or msg.LOOK_ALIKES_DIFFERS_NOTHING()


def decision_words(row: GroupRow) -> str:
    parts: list[str] = []
    if row.removed:
        parts.append(msg.LOOK_ALIKES_WENT(n=len(row.removed)))
    if row.note:
        parts.insert(0, row.note)  # a narrow column shows the start only
    elif not row.gone:
        if row.remove is None:
            parts.append(msg.LOOK_ALIKES_UNDECIDED())
        elif not row.remove:
            parts.append(msg.LOOK_ALIKES_ALL_STAY())
        else:
            parts.append(
                msg.LOOK_ALIKES_PART_GOES(
                    stay=row.found.group.total_members - len(row.remove), n=len(row.remove)
                )
            )
    return " · ".join(parts)


class LookAlikesModel(QAbstractTableModel):
    """The groups under the chosen chip, in the chosen order."""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._groups: dict[str, GroupRow] = {}
        # The tool's own groups, while the copies of one Library track are shown.
        self._aside: dict[str, GroupRow] | None = None
        self._shown: list[GroupRow] = []
        self._chip: str = "open"
        self._column = SURE
        self._descending = False

    # The groups --------------------------------------------------------------------------------

    def decided(self) -> dict[str, LookAlike]:
        """The groups with a choice, as they were when it was made. A check compares them with
        what it finds (:func:`application.look_alikes.same_copies`), off the window's thread."""

        return {key: row.found for key, row in self._groups.items() if row.remove is not None}

    def show(
        self,
        found: Iterable[LookAlike],
        *,
        keep_removed: bool = True,
        same: Mapping[str, LookAlike] | None = None,
    ) -> int:
        """A check's result. A choice stays with a group whose copies are still the same, and
        what was removed stays listed. ``same``: the groups of :meth:`decided` that the check
        compared and found the same. How many marks this took off."""

        compared = same or {}
        before = self._groups
        groups: dict[str, GroupRow] = {}
        for each in found:
            old = before.get(each.key)
            row = GroupRow(each)
            if old is not None:
                row.removed = old.removed
                if old.remove is None or old.gone:
                    pass  # no choice to keep
                elif compared.get(each.key) is old.found or same_copies(old.found, each):
                    row.remove = old.remove
                elif old.marked:
                    row.note = msg.LOOK_ALIKES_DECIDE_AGAIN()
            groups[each.key] = row
        lost = sum(
            len(old.marked)
            for key, old in before.items()
            if key not in groups or groups[key].remove is None
        )
        if keep_removed:
            for key, old in before.items():
                if (old.removed or old.unsure) and key not in groups:
                    old.gone, old.remove = True, None
                    groups[key] = old
        self._groups = groups
        self._refresh()
        return lost

    def put_aside(self) -> None:
        """Keep the groups while the copies of one Library track are shown. A removal or an Undo
        reaches them there too."""

        self._aside, self._groups = self._groups, {}
        self._refresh()

    def bring_back(self) -> None:
        if self._aside is not None:
            self._groups, self._aside = self._aside, None
            self._refresh()

    def _every(self) -> tuple[dict[str, GroupRow], ...]:
        return (self._groups,) if self._aside is None else (self._groups, self._aside)

    def read_again(self, keys: Iterable[str], found: Iterable[LookAlike]) -> None:
        """What a removal or its Undo left of these groups."""

        now = {each.key: each for each in found}
        for key in keys:
            each = now.get(key)
            for groups in self._every():
                if key in groups:
                    _read_again(groups, key, each)
                elif each is not None and groups is self._groups:
                    groups[key] = GroupRow(each)
        self._refresh()

    def took(self, moved: Mapping[Path, str]) -> tuple[str, ...]:
        """These copies are gone (with the operation that Undo takes back). Their groups."""

        touched: dict[str, None] = {}
        for groups in self._every():
            for row in groups.values():
                went = {
                    path: moved[path]
                    for path in (member.path for member in row.found.members)
                    if path in moved
                }
                if went:
                    row.removed |= went
                    touched[row.key] = None
                    if groups is self._aside:
                        # The group was decided in the other view.
                        row.remove = frozenset(row.removed)
        self.changed()
        return tuple(touched)

    def came_back(self, operation: str) -> tuple[str, ...]:
        """One removal was undone. The groups it belongs to."""

        touched: dict[str, None] = {}
        for groups in self._every():
            for row in groups.values():
                back = [path for path, each in row.removed.items() if each == operation]
                for path in back:
                    del row.removed[path]
                if back:
                    row.remove = None
                    touched[row.key] = None
        return tuple(touched)

    def leave_out(self, notes: Mapping[str, str], *, unsure: bool = False) -> None:
        """A removal left these groups out or could not finish them: nothing in them is marked
        any more, and their line says why."""

        for key, note in notes.items():
            for groups in self._every():
                if (row := groups.get(key)) is not None:
                    row.remove, row.note, row.unsure = None, note, unsure
        self._refresh()

    def note(self, notes: Mapping[str, str]) -> None:
        """A removal could not take these groups now. Their marks stay, and their line says why."""

        for key, note in notes.items():
            if (row := self._groups.get(key)) is not None:
                row.note = note
        self._refresh()

    def decide(self, key: str, remove: frozenset[Path] | None) -> None:
        """Remember a choice. The list follows with :meth:`changed`, so a group that was just
        decided does not jump away."""

        row = self._groups[key]
        row.remove, row.note, row.unsure = remove, "", False

    def group(self, key: str) -> GroupRow | None:
        return self._groups.get(key)

    def groups(self) -> tuple[GroupRow, ...]:
        return tuple(self._groups.values())

    def marks(self) -> tuple[GroupRow, ...]:
        """The groups with copies marked for removal, in the order they were found."""

        return tuple(row for row in self._groups.values() if row.marked)

    def counts(self) -> dict[str, int]:
        """How many groups are under each chip (:meth:`GroupRow.under`), in one pass."""

        undecided = sure = decided = removed = 0
        for row in self._groups.values():
            removed += bool(row.removed) or row.unsure
            if row.gone:
                continue
            if row.remove is not None:
                decided += 1
                continue
            undecided += 1
            sure += row.found.sure
        return {
            "open": undecided,
            "sure": sure,
            "ear": undecided - sure,
            "decided": decided,
            "removed": removed,
        }

    # What is listed ----------------------------------------------------------------------------

    def set_chip(self, chip: str) -> None:
        if chip != self._chip:
            self._chip = chip
            self._refresh()

    @property
    def chip(self) -> str:
        return self._chip

    def listed(self) -> tuple[str, ...]:
        """The groups as listed: the order in which the page steps through them."""

        return tuple(row.key for row in self._shown)

    def key_at(self, index: QModelIndex | QPersistentModelIndex) -> str:
        return self._shown[index.row()].key if index.isValid() else ""

    def place(self, key: str) -> int:
        """The row that shows ``key``, or -1."""

        return next((at for at, row in enumerate(self._shown) if row.key == key), -1)

    def changed(self) -> None:
        """A choice changed: list the groups anew."""

        self._refresh()

    def _refresh(self) -> None:
        self.beginResetModel()
        self._shown = [row for row in self._groups.values() if row.under(self._chip)]
        self._order()
        self.endResetModel()

    def _order(self) -> None:
        # The song decides between equal rows, in both directions.
        self._shown.sort(key=lambda row: row.found.song.casefold())
        if self._column == SONG:
            if self._descending:
                self._shown.reverse()
            return
        self._shown.sort(key=self._key, reverse=self._descending)

    def _key(self, row: GroupRow) -> Any:
        if self._column == COPIES:
            return row.found.group.total_members
        if self._column == DIFFERS:
            return (len(row.found.differs), differs_words(row.found))
        if self._column == SURE:
            return (len(row.found.doubts), *(doubt.kind for doubt in row.found.doubts))
        return (len(row.marked), decision_words(row))

    def sort_by(self, column: int, descending: bool) -> None:
        self._column, self._descending = column, descending
        self._refresh()

    # Qt ----------------------------------------------------------------------------------------

    def rowCount(self, parent: QModelIndex | QPersistentModelIndex | None = None) -> int:
        return 0 if parent is not None and parent.isValid() else len(self._shown)

    def columnCount(self, parent: QModelIndex | QPersistentModelIndex | None = None) -> int:
        return 0 if parent is not None and parent.isValid() else len(_HEADERS)

    def headerData(
        self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole
    ) -> Any:
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return _HEADERS[section]()
        return None

    def data(
        self, index: QModelIndex | QPersistentModelIndex, role: int = Qt.ItemDataRole.DisplayRole
    ) -> Any:
        if not index.isValid():
            return None
        row, column = self._shown[index.row()], index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            return self._text(row, column)
        if role == Qt.ItemDataRole.ToolTipRole:
            return self._tip(row, column)
        if role == Qt.ItemDataRole.TextAlignmentRole and column == COPIES:
            return Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        if role == STATE_KEY_ROLE and column == SURE:
            return "applied" if row.found.sure else "unresolved"
        return None

    def _text(self, row: GroupRow, column: int) -> str:
        if column == SONG:
            return row.found.song
        if column == COPIES:
            return display_number(row.found.group.total_members)
        if column == DIFFERS:
            return differs_words(row.found)
        if column == SURE:
            return msg.LOOK_ALIKES_SURE() if row.found.sure else msg.LOOK_ALIKES_EAR()
        return decision_words(row)

    def _tip(self, row: GroupRow, column: int) -> str:
        if column == SURE:
            return sure_words(row.found)
        if column == DECISION:
            return decision_words(row)
        files = [str(member.path) for member in row.found.members]
        if len(files) > _TIP_FILES:
            files = [*files[:_TIP_FILES], msg.LOOK_ALIKES_MORE_FILES(n=len(files) - _TIP_FILES)]
        return "\n".join(files)


__all__ = [
    "COPIES",
    "DECISION",
    "DIFFERS",
    "FACT_NAMES",
    "FILTERS",
    "SONG",
    "SURE",
    "Filter",
    "GroupRow",
    "LookAlikesModel",
    "decision_words",
    "differs_words",
    "doubt_words",
    "sure_words",
]
