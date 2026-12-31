"""The results of Files that changed by themselves: their words, their list and their pane.

``ResultsTable`` shows one page of saved comparisons. ``ResultPane`` shows the selected file with
what to do about it, each in a card of its own: compare it with a backup copy first, use the
present file from now on, or take such a decision back. The cards only show words and buttons;
the page (``changed_files_page``) asks and starts the runs.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any, Final, cast

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon, QResizeEvent, QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (
    QAbstractItemView,
    QBoxLayout,
    QFrame,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from beatneat.automation.changed_files import FINDINGS, SAVES, SOURCES, UNHEARD
from beatneat.messages import Message, display_date, display_number, display_time
from beatneat.ui import review_messages as w
from beatneat.ui.action_icons import state_glyph_pixmap
from beatneat.ui.table_fit import explain_cut_titles
from beatneat.ui.tool_inspector import WhyInspector
from beatneat.ui.tool_left_open import UNREACHABLE, LeftOpen
from beatneat.ui.tool_model import Why

RESULT_WORDS: Final[Mapping[str, Message]] = {
    "different": w.CHANGED_DIFFERENT,
    "sound": w.CHANGED_SOUND,
    "conflict": w.CHANGED_CONFLICT,
    "saved": w.CHANGED_FILES_UNHEARD_ROW,
    "tags": w.CHANGED_TAGS_ROW,
    "sound_saved": w.CHANGED_SOUND_ROW,
    "sound_lost": w.CHANGED_SOUND_LOST_ROW,
    "sound_uncertain": w.CHANGED_SOUND_UNCERTAIN_ROW,
    "written": w.CHANGED_WRITTEN,
    "missing": w.CHANGED_MISSING,
    "unreadable": w.CHANGED_UNREADABLE,
    "unstable": w.CHANGED_UNSTABLE,
    "audio_unknown": w.CHANGED_AUDIO_UNKNOWN,
    "uncovered": w.CHANGED_UNCOVERED,
    "remembered": w.CHANGED_REMEMBERED,
    "accepted": w.CHANGED_ACCEPTED,
    "audio_same": w.CHANGED_AUDIO_SAME,
    "same": w.CHANGED_SAME,
}
_SOURCES: Final[Mapping[str, Message]] = {
    SOURCES["duplicates"]: w.CHANGED_DUPLICATES,
    SOURCES["manifest"]: w.CHANGED_MANIFEST,
    SOURCES["remembered"]: w.CHANGED_THIS_PAGE,
    SOURCES["beatneat"]: w.CHANGED_BEATNEAT,
    SOURCES["accepted"]: w.CHANGED_ACCEPTED_SAVE,
}
# What a result means, where its few words in the list don't say it all.
_MEANING: Final[Mapping[str, Message]] = {
    "saved": w.CHANGED_FILES_UNHEARD_MEANING,
    "sound": w.CHANGED_SOUND_DETAIL,
    "tags": w.CHANGED_TAGS,
    "sound_saved": w.CHANGED_SOUND_SAVED,
    "sound_lost": w.CHANGED_SOUND_LOST,
    "sound_uncertain": w.CHANGED_SOUND_UNCERTAIN,
}
_REASONS: Final[Mapping[str, Message]] = {
    "already_undone": w.CHANGED_UNDO_ALREADY,
    "gone": w.CHANGED_UNDO_GONE,
    "newer_result": w.CHANGED_UNDO_NEWER,
    "file_changed": w.CHANGED_UNDO_SAVED,
    "not_scanned": w.CHANGED_FILES_NOT_SCANNED,
    "unreadable": w.CHANGED_UNDO_UNREADABLE,
}
# The chips above the list: the group of results each shows, its words and its tip.
CHIPS: Final = (
    ("needs_look", w.CHANGED_FILES_LOOK, w.CHANGED_FILES_LOOK_TIP),
    ("sound_not_compared", w.CHANGED_FILES_UNHEARD, w.CHANGED_FILES_UNHEARD_TIP),
    ("saved_since", w.CHANGED_SAVED, w.CHANGED_FILES_SAVED_TIP),
    ("unchanged", w.CHANGED_FILES_SAME, w.CHANGED_FILES_SAME_TIP),
    ("remembered", w.CHANGED_FILES_FIRST, w.CHANGED_FILES_FIRST_TIP),
    ("could_not_read", w.CHANGED_FILES_UNREAD, w.CHANGED_FILES_UNREAD_TIP),
    ("everything", w.CHANGED_FILES_ALL, w.CHANGED_FILES_ALL_TIP),
)
# Why nothing compared a file, with the heading's words.
_LEFT_OPEN: Final[Mapping[str, Message]] = {
    UNHEARD[0]: w.CHANGED_FILES_UNHEARD_COUNT,
    "unreadable": w.TOOL_PAGE_UNREAD_UNREADABLE,
    "unstable": w.CHANGED_FILES_UNSTABLE_COUNT,
    "audio_unknown": w.CHANGED_FILES_NO_SOUND_COUNT,
}
# The chips that ask something of the person, the most urgent first.
OPEN: Final = ("needs_look", "sound_not_compared", "could_not_read")
# Results with a warning sign in the list.
_WARNED: Final = frozenset({*FINDINGS, *UNHEARD, "missing"})
# The refused files of an Undo that are named on the page.
_NAMED: Final = 8


def chip_counts(preview: Mapping[str, Any]) -> dict[str, int]:
    """The files of each chip, over the whole choice of files (never the page shown)."""

    groups, counts = preview["groups"], preview["counts"]
    return {key: int(groups.get(key, counts.get(key, 0))) for key, _text, _tip in CHIPS}


def review_fact(values: Mapping[str, Any], completed: bool) -> str:
    """The line under the step Review: how many files need a look, and how many nothing
    compared. "" while there are only first records."""

    look = chip_counts(values)["needs_look"]
    remaining = left_open(values)
    left = (
        remaining.words(_LEFT_OPEN)
        if remaining.unread_reasons.get(UNREACHABLE)
        else remaining.short()
    )
    if look or left:
        words = w.CHANGED_CHECK_SOUND_COUNT(n=look) if look else ""
        return " · ".join(part for part in (words, left) if part)
    if values["counts"].get("remembered", 0) == values["total"]:
        return ""
    return w.TOOL_PAGE_FACT_NOTHING() if completed else w.TOOL_PAGE_FACT_UNFINISHED()


def left_open(values: Mapping[str, Any]) -> LeftOpen:
    """The chosen files that nothing compared, by reason (``tool_left_open``)."""

    counts = values["counts"]
    # 0.9.10: no check reads what the last scan could not reach. It is in no other number.
    away = int(values.get("out_of_reach_count") or 0)
    reasons = {UNREACHABLE: away} if away else {}
    reasons.update((kind, counts[kind]) for kind in _LEFT_OPEN if counts.get(kind))
    # Nobody checked these yet, or an earlier version listed them without a record.
    never = max(0, values["total"] - values["groups"]["everything"]) + counts.get("uncovered", 0)
    return LeftOpen(sum(reasons.values()) + never, unread_reasons=reasons)


def headline(values: Mapping[str, Any], completed: bool) -> str:
    """What the last check found, in one line. Never an all-clear while a file is missing, was
    not compared or is left. ``completed``: the latest check of every chosen folder ended."""

    groups, counts, total = values["groups"], values["counts"], values["total"]
    changed = counts.get("different", 0) + counts.get("sound", 0)
    # What stands against an all-clear, in words.
    rest = left_open(values).words(_LEFT_OPEN)
    if not completed:
        rest = " · ".join(part for part in (rest, w.CHANGED_FILES_UNFINISHED()) if part)
    sound_saved = counts.get("sound_saved", 0)
    look = sum(counts.get(kind, 0) for kind in ("sound_lost", "sound_uncertain", "conflict"))
    missing = counts.get("missing", 0)
    if changed or missing or sound_saved or look:
        parts = [w.CHANGED_FILES_MISSING_COUNT(n=missing)] if missing else []
        if changed:
            parts.append(w.CHANGED_CHANGED_COUNT(n=changed))
        if sound_saved:
            parts.append(w.CHANGED_SOUND_SAVED_COUNT(n=sound_saved))
        if look:
            parts.append(w.CHANGED_CHECK_SOUND_COUNT(n=look))
        if rest:
            parts.append(rest)
        if groups["saved_since"]:
            parts.append(w.CHANGED_SAVED_COUNT(n=groups["saved_since"]))
        if groups["unchanged"]:
            parts.append(w.CHANGED_UNCHANGED_COUNT(count=groups["unchanged"]))
        if counts.get("remembered"):
            parts.append(w.CHANGED_FILES_FIRST_COUNT(n=counts["remembered"]))
        return " · ".join(parts)
    if counts.get("remembered"):
        compared = groups["unchanged"] or groups["saved_since"]
        said = [w.CHANGED_NONE()] if compared and not rest else []
        said.append(w.CHANGED_REMEMBERED_COUNT(n=counts["remembered"]))
        return " ".join((*said, rest) if rest else said)
    if rest:
        if groups["unchanged"]:
            rest += " · " + w.CHANGED_UNCHANGED_COUNT(count=groups["unchanged"])
        return rest
    if groups["unchanged"] == total:
        return w.CHANGED_NONE() + " " + w.CHANGED_COMPARED(n=total)
    return w.CHANGED_NONE()


def when(value: str | None) -> str:
    if not value:
        return "—"
    local = datetime.fromisoformat(value).astimezone()
    return f"{display_date(local.date())} {display_time(local)}"


def checked_text(values: Mapping[str, Any]) -> str:
    """When the files were checked. Days apart, both ends are said: a check of one folder does
    not make the others new."""

    first, last = values.get("checked_since"), values.get("checked_at")
    if first and last:
        days = [datetime.fromisoformat(value).astimezone().date() for value in (first, last)]
        if days[0] != days[1]:
            return w.CHANGED_FILES_CHECKED_SPAN(first=when(first), last=when(last))
    return w.CHANGED_CHECKED(when=when(last))


def size_change(row: Mapping[str, Any]) -> str:
    """ "8.2 MB, now 3.1 MB" ("": the same, or not known)."""

    before, now = row.get("recorded_size"), row.get("size")
    if before is None or now is None or before == now:
        return ""
    return w.CHANGED_FILES_SIZE_CHANGE(before=size_text(before), now=size_text(now))


def size_text(size: int) -> str:
    for unit, divisor in (("TB", 10**12), ("GB", 10**9), ("MB", 10**6), ("KB", 10**3)):
        if size >= divisor:
            return f"{display_number(size / divisor, decimals=1)} {unit}"
    return f"{display_number(size)} B"


def source_text(row: Mapping[str, Any]) -> str:
    source = _SOURCES.get(row["source"])
    return source() if source else ""


def recorded_text(row: Mapping[str, Any]) -> str:
    """When the earlier record was made, and by what: "2 Nov 2026 14:10 · Duplicates"."""

    parts = (when(row["recorded_at"]) if row["recorded_at"] else "", source_text(row))
    return " · ".join(part for part in parts if part) or "—"


def not_undone(document: Mapping[str, Any]) -> list[str]:
    """The files an Undo leaves as they are: how many for each reason, then the first by name."""

    reasons = document.get("refused_reasons") or {}
    lines = [
        w.CHANGED_UNDO_STAYS(n=count, reason=_REASONS[code]()) for code, count in reasons.items()
    ]
    items = document.get("refused") or []
    named = items[:_NAMED]
    lines += [
        w.CHANGED_FILES_UNDO_ROW(file=Path(item["path"]).name, reason=_REASONS[item["code"]]())
        for item in named
    ]
    total = int(document.get("refused_count") or 0)
    if total > len(named):
        lines.append(w.CHANGED_FILES_UNDO_MORE(n=total - len(named)))
    return lines


def why(row: Mapping[str, Any]) -> Why:
    """The selected file for the pane."""

    compared = {
        "Whole file": w.CHANGED_WHOLE,
        "Sound only": w.CHANGED_AUDIO,
    }.get(str(row["comparison"]))
    facts = [(w.CHANGED_FILES_FOUND(), RESULT_WORDS[row["outcome"]]())]
    if compared:
        facts.append((w.CHANGED_FILES_COMPARED(), compared()))
    if sizes := size_change(row):
        facts.append((w.CHANGED_FILES_SIZE_NAME(), sizes))
    facts.append((w.CHANGED_FILES_RECORDED(), recorded_text(row)))
    facts.append((w.CHANGED_FILES_CHECKED(), when(row["checked_at"])))
    notes = []
    if row.get("sound_recorded") is False and row["comparison"] == "Whole file":
        notes.append(w.CHANGED_WHOLE_ONLY())
    if row.get("last_problem"):
        notes.append(w.CHANGED_RETAINED())
    meaning = _MEANING.get(row["outcome"])
    return Why(
        title=Path(row["path"]).name,
        path=row["path"],
        text=meaning() if meaning else "",
        facts=tuple(facts),
        note="\n".join(notes),
    )


class ResultsTable(QTableView):
    """One page of results. A narrow window drops the album folder, then the record: the pane
    has both."""

    RESULT, FILE, ALBUM, RECORDED = range(4)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("changedFilesTable")
        self.setAccessibleName(w.CHANGED_ALL())
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.setWordWrap(False)
        self.rows: list[dict[str, Any]] = []
        self.items = QStandardItemModel(0, 4, self)
        self.items.setHorizontalHeaderLabels(
            [
                w.CHANGED_RESULT(),
                w.ACTIVITY_FILE_FIELD(),
                w.CHANGED_ALBUM(),
                w.CHANGED_FILES_RECORDED(),
            ]
        )
        self.setModel(self.items)
        self.verticalHeader().hide()
        header = self.horizontalHeader()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        for column in (self.FILE, self.ALBUM):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)
        explain_cut_titles(header)

    def show_rows(self, rows: Sequence[dict[str, Any]]) -> None:
        self.rows = list(rows)
        self.items.removeRows(0, self.items.rowCount())
        warning = QIcon(state_glyph_pixmap("warning", self.palette().windowText().color(), 16))
        for row in self.rows:
            path = Path(row["path"])
            cells = [
                QStandardItem(text)
                for text in (
                    RESULT_WORDS[row["outcome"]](),
                    path.name,
                    str(Path(*path.parent.parts[-2:])),
                    recorded_text(row),
                )
            ]
            if row["outcome"] in _WARNED:
                cells[self.RESULT].setIcon(warning)
            for cell in cells:
                cell.setToolTip(row["path"])
            self.items.appendRow(cells)
        # The header does not measure its columns again by itself when rows come and go.
        for column in (self.RESULT, self.RECORDED):
            self.resizeColumnToContents(column)
        if self.rows:
            self.selectRow(0)

    def chosen(self) -> list[dict[str, Any]]:
        """The selected rows, from the top."""

        indexes = sorted(index.row() for index in self.selectionModel().selectedRows())
        return [self.rows[number] for number in indexes if number < len(self.rows)]

    def current(self) -> dict[str, Any] | None:
        """The row the pane shows: the current one while it is selected, else the first."""

        chosen, number = self.chosen(), self.currentIndex().row()
        if 0 <= number < len(self.rows) and self.rows[number] in chosen:
            return self.rows[number]
        return chosen[0] if chosen else None

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        letters = event.size().width() / max(1, self.fontMetrics().averageCharWidth())
        self.setColumnHidden(self.ALBUM, letters < 104)
        self.setColumnHidden(self.RECORDED, letters < 74)


class DecisionCard(QFrame):
    """A heading, a sentence and one button in the pane."""

    def __init__(self, name: str, *, write: bool) -> None:
        super().__init__()
        self.setObjectName("toolPageSummary")
        column = QVBoxLayout(self)
        column.setContentsMargins(10, 8, 10, 10)
        column.setSpacing(6)
        self.heading, self.text = QLabel(), QLabel()
        self.heading.setProperty("typeStyle", "bodyStrong")
        self.text.setObjectName("toolPageWhyText")
        for label in (self.heading, self.text):
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
            column.addWidget(label)
        self.button = QPushButton()
        self.button.setObjectName(name)
        self.button.setProperty("actionIcon", "none")
        if write:
            self.button.setProperty("kind", "write")
            self.button.setProperty("writeAction", True)
        column.addWidget(self.button, 0, Qt.AlignmentFlag.AlignLeft)
        self.hide()

    def show_words(self, heading: str, text: str, button: str) -> None:
        """An empty ``button`` leaves the sentence alone: it says why there is no action."""

        self.heading.setText(heading)
        self.text.setText(text)
        self.button.setText(button)
        self.button.setVisible(bool(button))
        self.show()


class ResultPane(WhyInspector):
    """The selected file, and under it what can be done about it."""

    def __init__(self) -> None:
        super().__init__()
        self.decide = DecisionCard("changedFilesBackups", write=False)
        self.trust = DecisionCard("changedFilesTrust", write=True)
        self.trusted = DecisionCard("changedFilesUndo", write=True)
        body = self.findChild(QWidget, "toolPageWhyBody")
        # The body of ``WhyInspector`` stacks its parts from top to bottom.
        column = cast(QBoxLayout, cast(QWidget, body).layout())
        for card in (self.decide, self.trust, self.trusted):
            column.insertWidget(column.count() - 1, card)

    def show_decisions(self, rows: Sequence[Mapping[str, Any]]) -> None:
        """The cards for the selected ``rows``."""

        outcomes = {row["outcome"] for row in rows}
        count = len(rows)
        if outcomes == {"missing"}:
            self.decide.show_words(
                w.CHANGED_FILES_GONE(n=count),
                w.CHANGED_FILES_GONE_TEXT(n=count),
                w.CHANGED_FILES_OPEN_BACKUPS(),
            )
        elif outcomes and outcomes <= {*FINDINGS, *SAVES, *UNHEARD}:
            self.decide.show_words(
                w.CHANGED_FILES_DECIDE(),
                w.CHANGED_FILES_DECIDE_TEXT(),
                w.CHANGED_FILES_OPEN_BACKUPS(),
            )
        else:
            self.decide.hide()
        use = w.CHANGED_FILES_USE_ONE() if count == 1 else w.CHANGED_FILES_USE(n=count)
        if findings(rows):
            self.trust.show_words(
                w.CHANGED_FILES_TRUST(n=count), w.CHANGED_FILES_TRUST_TEXT(n=count), use
            )
        elif saved := saved_row(rows):
            text = (
                w.CHANGED_FILES_TRUST_UNHEARD
                if saved["outcome"] in UNHEARD
                else w.CHANGED_FILES_TRUST_SAVE
            )
            self.trust.show_words(w.CHANGED_FILES_TRUST(n=count), text(), use)
        else:
            self.trust.hide()
        decided = [row["undo"] for row in rows if row.get("undo")]
        if not decided or len(decided) != count:
            self.trusted.hide()
        elif all(undo["decision"] for undo in decided):
            self.trusted.show_words(
                w.CHANGED_FILES_TRUSTED(n=count),
                w.CHANGED_FILES_TRUSTED_TEXT(n=count),
                w.CHANGED_FILES_UNDO_ONE() if count == 1 else w.CHANGED_FILES_UNDO(n=count),
            )
        elif any(undo["decision"] for undo in decided):
            self.trusted.hide()  # one selected file at a time says whether it has an Undo
        else:
            self.trusted.show_words(w.CHANGED_FILES_TRUSTED(n=count), w.CHANGED_NO_UNDO(), "")


def findings(rows: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """``rows`` when each of them needs a look and can be decided, else none."""

    return list(rows) if all(r.get("accept") and r["outcome"] in FINDINGS for r in rows) else []


def saved_row(rows: Sequence[Mapping[str, Any]]) -> Mapping[str, Any] | None:
    """The one selected file that was saved since its record, when it can be decided."""

    only = rows[0] if len(rows) == 1 else None
    known = only is not None and only["outcome"] in (*SAVES, *UNHEARD)
    return only if only and known and only.get("accept") else None


def undoable(rows: Sequence[Mapping[str, Any]]) -> list[int]:
    """The decisions behind ``rows``, when every one of them has an Undo."""

    found = [(row.get("undo") or {}).get("decision") for row in rows]
    return [int(number) for number in found if number] if all(found) else []


__all__ = [
    "CHIPS",
    "OPEN",
    "RESULT_WORDS",
    "DecisionCard",
    "ResultPane",
    "ResultsTable",
    "checked_text",
    "chip_counts",
    "findings",
    "headline",
    "left_open",
    "not_undone",
    "recorded_text",
    "review_fact",
    "saved_row",
    "size_change",
    "size_text",
    "undoable",
    "when",
    "why",
]
