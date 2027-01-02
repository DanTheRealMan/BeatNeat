"""The one write confirmation (0.8.5): every change before → after, problems first, one button.

Every write the desktop starts from Review asks here, once: Apply (one track, a batch or the
approved batch of the apply bar), Approve and apply now, a rename, a cover embed, a move to the
Recycle Bin and every Undo. Later workspaces call the same component. In order:

1. the title naming the action and its count ("Apply 3 changes") and, on its line, the chip
   ("Changes files"; 0.8.65), with the writing time on the right when the journal has a pace;
2. **problems first** on the danger surface: what was left out and why (a file that changed on
   disk, a destination that already exists, little room for backups). Left-out changes are not
   in the table and not in the count;
3. the write summary on the write surface: what is written, that each file is backed up and
   verified first, and that Undo is in Activity;
4. **one table** of every change, tags and paths together: track, field, now (struck through),
   after (strong);
5. the transaction steps, folded under "How this is done", with how Undo works;
6. the footer: what stays unchanged, Cancel, and the one button whose words match the title.

A cover write that the user pre-reviews (0.8.17: Use the album's main cover) adds **cover
sections** (``CoverSection``) in place of the table: each album's cover drawn large with its size
and source, and every track it would be written to with its current cover's thumbnail and a
checkbox (problem rows first, unchecked when the spec says so). The button counts the checked
tracks (``count_label``) and is disabled while none is checked; ``confirm_cover_choices`` returns
the checked keys.

0.8.19 (Cover ties): a section whose album has no clear main cover (``CoverSection.tie``)
shows its tied pictures (``CoverCandidateOption``) side by side, large, each with its size, how
many tracks carry it and from which folders, and a "Use this cover" choice. Nothing is
preselected: the section lists its tracks only once a picture is picked, and picking another
recomputes them (each with its own default check, so a reviewed, kept, waiting or stand-in cover
starts unchecked again). The button counts only the checked tracks of albums that have a cover
(an unpicked tied album counts nothing and is skipped, which the confirmation says), and stays
disabled until one track is checked. ``confirm_cover_picks`` returns the checked keys and the
picks (``CoverDecision``).

Keyboard: ``Ctrl+Enter`` presses the write button, ``Enter`` never does, ``Esc`` cancels.

0.8.62: a disabled write button always says why, in one line beside it and in its tooltip
("Tick “Leave these playlists unchanged” to continue", "Pick at least one cover to
continue"; :meth:`WriteConfirmationPanel.blocked_reason`). In the dialog everything above the
footer scrolls (``WriteConfirmationPanel(scroll_body=True)``), so the required choice and the
buttons stay on the screen at 1366 x 768 and Large text however long the problems are, and the
dialog never grows past the screen. A problem that the More list explains (``details_problem``)
links to that list. On 2026-11-29 a Bulk Apply's "Apply 32 changes" was greyed out with no word
why: its required "Leave these playlists unchanged" waited unticked.

``WriteConfirmationPanel`` is the content without a window, so the guided tour can show an example
whose buttons are disabled and connected to nothing (``interactive=False``). ``confirm_write``
shows the dialog; an older ``write_dialog.WriteDialogSpec`` converts with ``spec_from_legacy``.
Tests that replace ``QMessageBox.question`` keep answering for it (the same adapter as
``WriteConfirmationDialog.confirm``), and the question carries ``plain_text()``.

0.8.65 ("Summary first"): the write summary is a band with the files and
the changes as figures; a batch whose rows name their files opens on its summary
(``ui/apply_summary.py``, ``ui/apply_summary_view.py``: Changes by kind, Fields changed most, Most
changes, Needs care), and "Show every change" opens the table under it, a page of 50 at a time
with a search and kind filters; one file shows its changes at once; any other confirmation keeps
the plain table, a page at a time. The dialog takes its width first, then the height its content
needs at that width (no band above the title, no After value cut off at 640 px).

Styles come from the theme tokens (``ui/review_theme.py``): amber only on the write surface and
the write button, red only on problems and on the button of a removal. A confirmation of the
``change`` kind changes no file (a model, a stored value): it uses the normal accent, never amber
(amber is only for controls that change files).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from html import escape
from itertools import batched
from typing import Final, Literal

from PySide6.QtCore import (
    QModelIndex,
    QPersistentModelIndex,
    QRect,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import QKeySequence, QPixmap, QResizeEvent, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.ui import review_messages as words
from beatneat.ui.action_icons import set_action_icon
from beatneat.ui.apply_summary import (
    ApplySummary,
    ChangeDetail,
    build_summary,
    estimate_text,
    track_files,
    write_pace_seconds,
)
from beatneat.ui.apply_summary_view import (
    CHART_FOLD_FILES,
    PAGE_SIZE,
    ApplySummaryView,
    CareList,
    ChangeList,
    fill_change_table,
    fit_table_height,
)
from beatneat.ui.change_names import file_names
from beatneat.ui.closing import accepted, window_closing
from beatneat.ui.deferred_layout import deferred_layout_timer
from beatneat.ui.duplicate_approval import RemovalCards, add_figures, show_cards
from beatneat.ui.filename_path_table import fill_paths
from beatneat.ui.help_panel import KeyHint
from beatneat.ui.help_topics import KeyHintSpec
from beatneat.ui.image_decode import decode_image
from beatneat.ui.notices import show_notice
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.table_fit import explain_cut_titles
from beatneat.ui.thread_lifetime import DestructionGuard, release_threads_before_destruction
from beatneat.ui.wrapping_check_box import WrappingCheckBox
from beatneat.ui.write_dialog import _ORIGINAL_QUESTION, WriteDialogSpec

EMPTY_VALUE: Final = "—"
CONFIRM_KEYS: Final = ("Ctrl+Return", "Ctrl+Enter")
# The table shows at most this many rows before it scrolls.
_VISIBLE_ROWS: Final = 12
# 0.8.62: the link after a problem that the More list explains.
SHOW_THE_LIST: Final = words.DIALOG_SHOW_LIST.text
_MORE_LINK: Final = "more"
# How short (px) the scrolling part of the dialog may become before the footer would move.
_BODY_MINIMUM_HEIGHT: Final = 160
# 0.8.65: a summary of up to this many rows is counted in place; a larger one off the window's
# thread (a 2,000-file Apply has about 6,000 rows).
_SUMMARY_IN_PLACE_ROWS: Final = 400
# The dialog's width (the design's 900 px), within the screen.
DIALOG_WIDTH: Final = 900
DIALOG_MIN_WIDTH: Final = 720
_LEGACY_CHANGE = re.compile(r"^(?P<field>[^:→]{1,60}): (?P<before>.*?) → (?P<after>.*)$", re.DOTALL)


# The list of an album's other files, closed until the person opens it.
OTHER_FILES: Final = "All other files that move along or stay"


@dataclass(frozen=True, slots=True)
class ChangeRow:
    """One change of the table: a field of a track, now and after."""

    track: str
    field: str
    before: str | None
    after: str | None
    # The complete text (a full path) shown when the pointer rests on the row.
    tooltip: str = ""
    # 0.8.65 (the Apply Changes window's summary, ``ui/apply_summary.py``): what kind of change
    # it is ("tags", "names", "covers", "genres", "removals", "playlists", "companions"; empty:
    # from the field's name), the file it changes (empty: the track's words) and the album and
    # artist it counts under in Most changes (empty: not grouped).
    kind: str = ""
    file: str = ""
    album: str = ""
    artist: str = ""
    # A fixed preview row number for confirmations that let the user untick fields.
    choice_id: str = ""


@dataclass(frozen=True, slots=True)
class CoverPicture:
    """A picture a cover confirmation draws: its bytes (None: no picture) and its words.
    ``tooltip`` (0.8.19): the complete words (whole paths) when the caption is short."""

    data: bytes | None
    caption: str
    tooltip: str = ""


@dataclass(frozen=True, slots=True)
class CoverChoice:
    """One track a cover would be written to: checked or not, with its current cover."""

    key: str
    track: str
    detail: str
    picture: CoverPicture | None = None
    checked: bool = True
    # A problem row (a reviewed or stand-in cover, say): shown first, its detail on the danger
    # surface.
    flagged: bool = False


@dataclass(frozen=True, slots=True)
class CoverCandidateOption:
    """0.8.19: one tied picture the user may pick for an album. ``picture`` is drawn
    large (its size, how many tracks carry it and from which folders in its caption); ``choices``
    are the tracks it would be written to once picked, each with its default check; ``note``
    says why it cannot be picked (it is small, say), empty when it can."""

    key: str
    picture: CoverPicture
    choices: tuple[CoverChoice, ...] = ()
    note: str = ""

    @property
    def selectable(self) -> bool:
        return not self.note

    def ordered(self) -> tuple[CoverChoice, ...]:
        """Problem rows first, then the rest, each in the given order."""

        return tuple(sorted(self.choices, key=lambda choice: not choice.flagged))


@dataclass(frozen=True, slots=True)
class CoverSection:
    """One cover drawn large (its size and source in ``cover.caption``) and its tracks.

    0.8.19: a tied album's section has ``candidates`` (its tied pictures, side by side,
    none preselected) and no ``choices`` until one is picked; ``key`` names the album in the
    picks; ``cover.caption`` says why it is a tie."""

    title: str
    cover: CoverPicture
    choices: tuple[CoverChoice, ...]
    key: str = ""
    candidates: tuple[CoverCandidateOption, ...] = ()

    @property
    def tie(self) -> bool:
        return bool(self.candidates)

    def ordered(self) -> tuple[CoverChoice, ...]:
        """Problem rows first, then the rest, each in the given order."""

        return tuple(sorted(self.choices, key=lambda choice: not choice.flagged))


@dataclass(frozen=True, slots=True)
class CoverDecision:
    """What a pre-reviewed cover confirmation returns (0.8.19): the checked tracks' keys
    and, for each tied album that has one, the picked picture (section key -> option key)."""

    keys: frozenset[str]
    picks: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ConfirmationCredit:
    attribution: str
    links: tuple[tuple[str, str], ...]
    notice: str = ""


@dataclass(frozen=True, slots=True)
class PreviewChoice:
    """A choice that changes what is listed, and why it is off or what to look at."""

    key: str
    text: str
    on: bool
    note: str = ""


@dataclass(frozen=True, slots=True)
class WriteConfirmationSpec:
    """Everything one write confirmation says, in the order it says it."""

    title: str
    summary: str
    rows: tuple[ChangeRow, ...]
    steps: tuple[str, ...]
    # The write button's words; the title's when empty (they should match).
    confirm_label: str = ""
    problems: tuple[str, ...] = ()
    unchanged: tuple[str, ...] = ()
    reversibility: str = ""
    # 0.9.8: the change, or a part of it, has no automatic Undo (a Plex merge): ``reversibility``
    # is said in view, above How this is done, instead of only inside it.
    no_undo: bool = False
    # 0.9.9: all of it can be undone: a badge beside the chip says so, with ``reversibility`` as
    # its explanation.
    can_undo: bool = False
    eyebrow: str = field(default_factory=words.CHIP)
    # "write" changes files (amber), "remove" removes them (red), "change" changes no file
    # (the normal accent).
    kind: Literal["write", "remove", "change"] = "write"
    # A path or a short scope line under the title (selectable).
    scope: str = ""
    # 0.8.17: covers the user pre-reviews, each with its checkable tracks, and the
    # button's words for a number of checked tracks.
    cover_sections: tuple[CoverSection, ...] = ()
    count_label: Callable[[int], str] | None = None
    extra_details: str = ""
    extra_details_name: str = field(default_factory=words.DIALOG_DETAILS)
    required_acknowledgement: str = ""
    # 0.8.67: a choice that is off unless the person ticks it (``confirm_write``'s ``on_choice``).
    optional_choice: str = ""
    # 0.9.2: choices that change what is listed. Once one of them differs from what is listed, the
    # write button asks for a new preview (``confirm_write``'s ``on_preview_again``).
    preview_choices: tuple[PreviewChoice, ...] = ()
    # 0.9.2: every file of an album that moves along or stays. A list to open, below the rows.
    other_files: str = ""
    credit: ConfirmationCredit | None = None
    # 0.8.62: the problem line (one of ``problems``) that the More list explains: it is shown
    # with a link that opens that list.
    details_problem: str = ""
    # A file replacement compares two pictures. Neither is a selectable cover candidate.
    picture_comparison: tuple[CoverPicture, CoverPicture] | None = None
    # None for other confirmations. Rename and Undo compare paths and show notes below.
    filename_notes: tuple[str, ...] | None = None
    # List every omission in an open, scrollable panel for a creation with no before/after rows.
    show_details: bool = False
    removal_cards: RemovalCards | None = None
    revise_label: str = ""
    revise: Callable[[], None] | None = None
    # 0.9.9: the heading over what each row names, when that is no track ("Artist").
    item_heading: str = ""
    other_files_name: str = OTHER_FILES

    def for_files(self, paths: Iterable[object], *, undo: bool = False) -> WriteConfirmationSpec:
        """Keep the before/after rows, warnings and decisions. Name each affected file once."""

        files = tuple(dict.fromkeys(str(path) for path in paths if path))
        listed = len(files) > 5 and not self.other_files
        return replace(
            self,
            scope=" · ".join(filter(None, (self.scope, file_names(files, count=True)))),
            other_files="\n".join(files) if listed else self.other_files,
            other_files_name=words.CHANGE_FILE_LIST() if listed else self.other_files_name,
            unchanged=self.unchanged or ((words.CHANGE_OTHERS(),) if undo else ()),
            reversibility=self.reversibility or (words.CHANGE_NO_REDO() if undo else ""),
            no_undo=self.no_undo or (undo and not self.reversibility),
        )

    @property
    def button_label(self) -> str:
        return self.confirm_label or self.title

    def default_keys(self) -> frozenset[str]:
        """The keys of the cover choices checked when the confirmation opens."""

        return frozenset(
            choice.key
            for section in self.cover_sections
            for choice in section.choices
            if choice.checked
        )

    def plain_text(self, *, exact_rows: int | None = None) -> str:
        """The same facts as text, for assistive technology and the test adapters.

        ``exact_rows`` (0.8.65): list only that many changes and say how many more there are
        (a large batch's window describes itself without formatting every change)."""

        def section(title: str, values: Sequence[str]) -> str:
            return f"{title}:\n" + "\n".join(f"- {value}" for value in values)

        listed = self.rows if exact_rows is None else self.rows[:exact_rows]
        changes = tuple(_row_text(row) for row in listed)
        if len(listed) < len(self.rows):
            more = len(self.rows) - len(listed)
            changes += (
                f"And {more:,} more change{'' if more == 1 else 's'}: the list shows every "
                "change a page at a time.",
            )
        parts = [
            self.summary if not self.scope else f"{self.summary}\n{words.SCOPE()}: {self.scope}"
        ]
        if self.problems:
            parts.append(section(words.DIALOG_PROBLEMS(), self.problems))
        if self.extra_details:
            parts.append(f"{self.extra_details_name}\n{self.extra_details}")
        if self.required_acknowledgement:
            parts.append(f"Required choice\n{self.required_acknowledgement}")
        if self.optional_choice:
            parts.append(f"Optional\n{self.optional_choice}")
        for choice in self.preview_choices:
            state = "on" if choice.on else "off"
            parts.append(
                f"Needs a new preview when changed ({state})\n{choice.text}"
                + (f"\n{choice.note}" if choice.note else "")
            )
        if self.other_files:
            parts.append(f"{self.other_files_name}\n{self.other_files}")
        if self.picture_comparison:
            parts.extend(picture.caption for picture in self.picture_comparison)
        if self.credit is not None:
            links = tuple(f"{title} ({url})" for title, url in self.credit.links)
            parts.append(
                "\n".join(filter(None, (self.credit.attribution, *links, self.credit.notice)))
            )
        for cover in self.cover_sections:
            if cover.tie:
                options = tuple(
                    f"( ) Use this cover: {option.picture.caption}"
                    + (f" · Cannot be picked: {option.note}" if option.note else "")
                    for option in cover.candidates
                )
                parts.append(
                    section(
                        f"{cover.title}: {cover.cover.caption} Pick one; nothing is preselected "
                        "and an album left unpicked is skipped",
                        options,
                    )
                )
                continue
            lines = tuple(
                f"[{'x' if choice.checked else ' '}] {choice.track} · {choice.detail}"
                for choice in cover.ordered()
            )
            parts.append(section(f"{cover.title}: {cover.cover.caption}", lines))
        if changes:
            parts.append(section(words.EXACT(), changes))
        if self.filename_notes:
            parts.extend(self.filename_notes)
        if self.unchanged:
            parts.append(section(words.SAME(), self.unchanged))
        parts.append(
            section(
                words.SEQUENCE(),
                tuple(f"{index}. {step}" for index, step in enumerate(self.steps, start=1)),
            )
        )
        if self.reversibility:
            parts.append(f"{words.UNDO_INFO()}: {self.reversibility}")
        return "\n\n".join(parts)


def _row_text(row: ChangeRow) -> str:
    if row.tooltip:
        # The complete text (whole paths, every identifier) is the row's plain text.
        return f"{row.track} · {row.tooltip}" if row.track else row.tooltip
    field = f"{row.track} · {row.field}" if row.track and row.field else row.track or row.field
    if row.before is None and row.after is not None and not field:
        return row.after
    return f"{field}: {row.before or EMPTY_VALUE} → {row.after or EMPTY_VALUE}"


def change_count_title(count: int, *, verb: str | None = None) -> str:
    """'Apply 1 change', 'Apply 12 changes': the title and button of an Apply."""

    if verb is None:
        return words.APPLY_TITLE(n=count)
    return f"{verb} {count:,} change{'' if count == 1 else 's'}"


def spec_from_legacy(spec: WriteDialogSpec) -> WriteConfirmationSpec:
    """An older ``WriteDialogSpec`` in the one confirmation: each "Field: before → after" change
    becomes a table row, any other line a row of its own."""

    rows = []
    notes = None
    if spec.filename_paths:
        count = len(spec.filename_paths)
        rows = [
            ChangeRow("", "", before, after, tooltip=description)
            for (before, after), description in zip(
                spec.filename_paths, spec.changes[:count], strict=True
            )
        ]
        notes = spec.changes[count:]
    for change in () if spec.filename_paths else spec.changes:
        match = _LEGACY_CHANGE.match(change)
        if match is None:
            rows.append(ChangeRow("", "", None, change))
        else:
            rows.append(
                ChangeRow(
                    "",
                    match.group("field").strip(),
                    _value_or_none(match.group("before")),
                    _value_or_none(match.group("after")),
                    tooltip=change,
                )
            )
    return WriteConfirmationSpec(
        title=spec.title,
        summary=spec.operation,
        scope=spec.scope,
        rows=tuple(rows),
        steps=spec.sequence,
        filename_notes=notes,
        confirm_label=spec.confirm_label,
        unchanged=spec.unchanged,
        reversibility=spec.reversibility,
    )


ConfirmationMode = Literal["covers", "summary", "single", "list"]


def _confirmation_mode(spec: WriteConfirmationSpec) -> ConfirmationMode:
    """0.8.65: how the confirmation shows its changes: cover sections; a batch's summary (two
    files or more); one file's changes directly; or the plain list, as before.

    The summary counts files, so it needs rows that name their file (``ChangeRow.file``, which
    Review's rows set); a row without one may join only for a track that names exactly one file
    (a repair row of that track; ``apply_summary.track_files``). When two copies share the
    track's label the repair can't be told apart, and the confirmation keeps the plain list. Any
    other confirmation (a tool's lines, a capped sample of rows, an Undo's restorations) keeps
    the plain list and shows its rows as they come."""

    if spec.cover_sections:
        return "covers"
    named = track_files(spec.rows)
    if not named or any(not row.file and not named.get(row.track) for row in spec.rows):
        return "list"
    files = {row.file or named[row.track] for row in spec.rows}
    return "summary" if len(files) >= 2 else "single"


def _provisional_mode(spec: WriteConfirmationSpec) -> ConfirmationMode:
    """0.8.65: a large batch's layout before its changes are counted, from its first page of
    rows (nothing walks every row on the window's thread): a summary when they name their files,
    else the plain list. The count (``_count_changes``) settles the mode; a summary that turns
    out to be a plain list (or one file) steps aside then."""

    return "summary" if any(row.file for row in spec.rows[:PAGE_SIZE]) else "list"


@dataclass(frozen=True, slots=True)
class _Counted:
    """What the count of a large batch brings back to the window: its mode, its summary, or
    the plain list's rows and why counting failed."""

    mode: ConfirmationMode
    summary: ApplySummary | None
    fallback: tuple[ChangeDetail, ...] = ()
    problem: str = ""


def _count_changes(spec: WriteConfirmationSpec, *, plex_after_write: bool) -> _Counted:
    """Off the window's thread: the mode, the summary, and the plain list if counting fails."""

    mode = _confirmation_mode(spec)
    try:
        summary = build_summary(spec, plex_after_write=plex_after_write)
    except Exception as exc:  # the window still lists every change
        return _Counted(mode, None, _details_of(spec.rows), str(exc) or type(exc).__name__)
    return _Counted(mode, summary)


def _accessible_text(spec: WriteConfirmationSpec, summary: ApplySummary | None = None) -> str:
    """The panel's accessible description: the spec's plain text, every change listed; for a
    large batch its first page only (the list's table reads each shown page), with the summary's
    figures once counted."""

    if len(spec.rows) <= _SUMMARY_IN_PLACE_ROWS:
        return spec.plain_text()
    text = spec.plain_text(exact_rows=PAGE_SIZE)
    if summary is None:
        return text
    kinds = ", ".join(f"{item.label} {item.count:,}" for item in summary.by_kind if item.count)
    fields = ", ".join(f"{item.label} {item.count:,}" for item in summary.by_field)
    figures = f"{summary.files:,} files change, {summary.changes:,} changes in all."
    if kinds:
        figures += f" Files by kind: {kinds}."
    if fields:
        figures += f" Fields changed most: {fields}."
    return f"{figures}\n\n{text}"


def _has_track(spec: WriteConfirmationSpec) -> bool:
    return any(row.track for row in spec.rows)


def _details_of(rows: Sequence[ChangeRow]) -> tuple[ChangeDetail, ...]:
    return tuple(
        ChangeDetail(
            file=row.file or row.track,
            track=row.track,
            field=row.field,
            kind="other",
            before=row.before,
            after=row.after,
            tooltip=row.tooltip,
            search="",
            choice_id=row.choice_id,
        )
        for row in rows
    )


def _value_or_none(text: str) -> str | None:
    value = text.strip()
    return None if value in {"", EMPTY_VALUE} else value


def _label(text: str, object_name: str, type_style: str | None = None) -> QLabel:
    label = QLabel(text)
    label.setObjectName(object_name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    if type_style is not None:
        label.setProperty("typeStyle", type_style)
    return label


def _show_filename_notes(parent: QWidget, notes: tuple[str, ...]) -> None:
    """The full list scrolls independently of the confirmation and its buttons."""
    view = QDialog(parent)
    view.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    view.setObjectName("allFilenameNotes")
    view.setWindowTitle(words.DIALOG_FILENAME_NOTES())
    layout = QVBoxLayout(view)
    text = QPlainTextEdit(view)
    text.setReadOnly(True)
    text.setAccessibleName(view.windowTitle())
    text.setPlainText("\n".join(notes))
    layout.addWidget(text)
    close = QPushButton(words.DIALOG_FILENAME_NOTES_CLOSE(), view)
    close.setMinimumHeight(24)
    close.clicked.connect(view.reject)
    layout.addWidget(close, 0, Qt.AlignmentFlag.AlignRight)
    view.resize(min(660, parent.window().width()), min(460, parent.window().height()))
    view.open()


class _WholeTextDelegate(QStyledItemDelegate):
    """Rows tall enough for their wrapped text. Qt counts the style sheet's padding as room for
    it: a value a few pixels too wide for its cell got no second line and lost its last word."""

    def sizeHint(
        self, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex
    ) -> QSize:
        shown = QStyleOptionViewItem(option)
        self.initStyleOption(shown, index)
        widget = shown.widget
        style = widget.style() if widget is not None else QApplication.style()
        text = style.subElementRect(QStyle.SubElement.SE_ItemViewItemText, shown, widget)
        inner = QStyleOptionViewItem(option)
        if 0 < text.width() < option.rect.width():
            inner.rect.setWidth(text.width())
        return super().sizeHint(inner, index)


class _ChangeTable(QTableWidget):
    """The change table: its columns share the width until the user drags one. 0.8.65: the
    shown page's rows follow a change of width (a narrower After wraps onto more lines), as when
    a page is filled."""

    _SHARES: Final[dict[int, tuple[float, ...]]] = {
        2: (0.5,),
        4: (0.3, 0.16, 0.27),
        3: (0.22, 0.39),
    }

    def __init__(self, rows: int, columns: int) -> None:
        super().__init__(rows, columns)
        self.setItemDelegate(_WholeTextDelegate(self))
        self._fitting = False
        self._user_sized = False
        # Once per change of width (fitting sets several columns, a drag many times).
        self._refit_timer = QTimer(self)
        self._refit_timer.setSingleShot(True)
        self._refit_timer.setInterval(0)
        self._refit_timer.timeout.connect(self.refit_rows)
        explain_cut_titles(self.horizontalHeader())
        self.horizontalHeader().sectionResized.connect(self._section_resized)

    def _section_resized(self, column: int, *_sizes: object) -> None:
        # The last column stretches: the header sizes it, never the user (a drag on its left
        # edge sizes the column before it). Counting it as the user's stopped the sharing at the
        # first layout, and a narrower window then scrolled sideways.
        if not self._fitting and column != self.columnCount() - 1:
            self._user_sized = True
        self._refit_timer.start()

    def refit_rows(self) -> None:
        """The rows (one page) as tall as their wrapped text, and the table as tall as its rows:
        the height calculation of a page being filled (``fill_change_table``)."""

        self.resizeRowsToContents()
        if self.columnCount() == 2:
            self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
            self.setMinimumHeight(
                self.horizontalHeader().height()
                + sum(self.rowHeight(i) for i in range(min(3, self.rowCount())))
                + 4
            )
        else:
            fit_table_height(self)

    def fit_columns(self) -> None:
        """Share the width: Track, Field and Now by proportion, After takes the rest.

        0.8.65: a Field wider than its share (up to 40 %) takes the extra from Track and Now,
        never from After, so After keeps its share at every width (before, Track 30 %, Field
        40 % and Now 27 % left After 3 %, and the table scrolled sideways once the shares were
        applied again at a new width)."""

        width = max(self.viewport().width(), 560)
        # 0.8.36 (part RD, V-04): the Field column fits its longest name, up to 40 % of the
        # width ("MusicBrainz recording ID" was cut to "MusicBrainz …").
        field = 1 if self.columnCount() == 4 else 0
        metrics = self.fontMetrics()
        needed = max(
            (
                metrics.horizontalAdvance(item.text()) + 24
                for row in range(min(self.rowCount(), 200))
                if (item := self.item(row, field)) is not None
            ),
            default=0,
        )
        shares = self._SHARES.get(self.columnCount(), ())
        widths = [width * share for share in shares]
        if self.columnCount() != 2 and field < len(widths):
            extra = max(0.0, min(needed, width * 0.4) - widths[field])
            others = [column for column in range(len(widths)) if column != field]
            given = sum(shares[column] for column in others)
            widths[field] += extra
            for column in others:
                widths[column] -= extra * shares[column] / given
        self._fitting = True
        try:
            for column, wanted in enumerate(widths):
                self.setColumnWidth(column, max(90, int(wanted)))
        finally:
            self._fitting = False

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if not self._user_sized:
            self.fit_columns()


class _BodyScroll(QScrollArea):
    """0.8.62: the dialog's scrolling part. It asks for its whole content (a plain scroll area
    asks for at most 24 lines), so the dialog is as tall as before when the screen has room, and
    it may shrink to ``_BODY_MINIMUM_HEIGHT`` so the footer stays on a small screen."""

    def sizeHint(self) -> QSize:
        content = self.widget()
        if content is None:
            return super().sizeHint()
        hint = content.sizeHint()
        frame = 2 * self.frameWidth()
        return QSize(hint.width() + frame, hint.height() + frame)

    def minimumSizeHint(self) -> QSize:
        content = self.widget()
        if content is None:
            return super().minimumSizeHint()
        minimum = content.minimumSizeHint()
        return QSize(minimum.width(), min(minimum.height(), _BODY_MINIMUM_HEIGHT))


def _cover_pages(sections: Sequence[CoverSection]) -> list[tuple[CoverSection, ...]]:
    """Bound the number of live widgets independently of the confirmed selection."""
    pages: list[tuple[CoverSection, ...]] = []
    page: list[CoverSection] = []
    size = 0
    for section in sections:
        parts = (
            (section,)
            if section.tie or len(section.choices) <= 64
            else tuple(replace(section, choices=group) for group in batched(section.ordered(), 64))
        )
        for part in parts:
            weight = max(1, len(part.choices), sum(len(c.choices) for c in part.candidates))
            if page and size + weight > 64:
                pages.append(tuple(page))
                page, size = [], 0
            page.append(part)
            size += weight
    if page:
        pages.append(tuple(page))
    return pages


class WriteConfirmationPanel(QFrame):
    """The confirmation's content: problems, summary, the change table, steps, buttons."""

    # 0.8.65: the summary is shown (a large batch's arrives after the window opened).
    summary_shown = Signal()

    def __init__(
        self,
        spec: WriteConfirmationSpec,
        parent: QWidget | None = None,
        *,
        interactive: bool = True,
        scroll_body: bool = False,
        plex_after_write: bool = False,
    ) -> None:
        super().__init__(parent)
        self.spec = spec
        self.setObjectName("writeConfirmationPanel")
        self.setProperty("confirmKind", spec.kind)
        self.setAccessibleName(spec.title)
        # 0.8.65: a large batch's description lists its first page, not every change.
        self.setAccessibleDescription(_accessible_text(spec))
        # 0.8.62: ``scroll_body`` (the dialog): everything above the footer scrolls; the
        # required choice, the reason a disabled button gives and the buttons stay in view.
        self.body_scroll: QScrollArea | None = None
        panel_layout = QVBoxLayout(self)
        footer_box: QVBoxLayout
        if scroll_body:
            panel_layout.setContentsMargins(0, 0, 0, 0)
            panel_layout.setSpacing(0)
            body = QWidget()
            body.setObjectName("writeConfirmationBody")
            outer = QVBoxLayout(body)
            outer.setContentsMargins(24, 20, 24, 8)
            outer.setSpacing(12)
            scroll = _BodyScroll(self)
            scroll.setObjectName("writeConfirmationBodyScroll")
            scroll.setAccessibleName(spec.title)
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            scroll.setWidgetResizable(True)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            scroll.setWidget(body)
            panel_layout.addWidget(scroll, 1)
            self.body_scroll = scroll
            footer_box = QVBoxLayout()
            footer_box.setContentsMargins(24, 8, 24, 16)
            footer_box.setSpacing(8)
            panel_layout.addLayout(footer_box)
        else:
            outer = panel_layout
            outer.setContentsMargins(24, 20, 24, 16)
            outer.setSpacing(12)
            footer_box = outer

        # 0.8.65 (design A, "Summary first"): the title and the chip ("Changes files") share
        # one line, the writing time on its right; no band above them.
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(12)
        self.title_label = _label(spec.title, "writeConfirmationTitle", "title")
        # A wrapping label's size hint can be much narrower than a single line.
        # Give it the space left by the fixed chip and the estimate before it wraps.
        header.addWidget(self.title_label, 1, Qt.AlignmentFlag.AlignVCenter)
        self.chip = _label(spec.eyebrow, "writeConfirmationChip")
        self.chip.setWordWrap(False)
        self.chip.setProperty("confirmKind", spec.kind)
        self.chip.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        header.addWidget(self.chip, 0, Qt.AlignmentFlag.AlignVCenter)
        self.undo_chip: QLabel | None = None
        if spec.can_undo and not spec.no_undo:
            self.undo_chip = _label(words.TOOL_PAGE_CAN_UNDO(), "writeConfirmationUndo")
            self.undo_chip.setWordWrap(False)
            self.undo_chip.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            self.undo_chip.setToolTip(spec.reversibility)
            self.undo_chip.setAccessibleDescription(spec.reversibility)
            header.addWidget(self.undo_chip, 0, Qt.AlignmentFlag.AlignVCenter)
        self.estimate_box = QWidget()
        self.estimate_box.setObjectName("writeConfirmationEstimate")
        estimate = QVBoxLayout(self.estimate_box)
        estimate.setContentsMargins(0, 0, 0, 0)
        estimate.setSpacing(0)
        self.estimate_caption = _label("Writing should take", "writeConfirmationEstimateCaption")
        self.estimate_caption.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.estimate_label = _label("", "writeConfirmationEstimateValue")
        self.estimate_label.setAlignment(Qt.AlignmentFlag.AlignRight)
        estimate.addWidget(self.estimate_caption)
        estimate.addWidget(self.estimate_label)
        header.addWidget(self.estimate_box, 0, Qt.AlignmentFlag.AlignVCenter)
        outer.addLayout(header)
        self.estimate_box.hide()
        owner = parent
        while owner is not None and not hasattr(owner, "_user_settings"):
            owner = owner.parentWidget()
        saved = getattr(owner, "_user_settings", None)
        response = getattr(saved, "full_auto_recovery_response", "current")
        if response != "current" and spec.kind in ("write", "remove"):
            from beatneat.ui import messages_write_safety as safety

            note = {
                "secondary": safety.ROOM_NOTICE,
                "pause": safety.ROOM_RETRY,
                "cleanup": safety.ROOM_CLEANUP,
            }[response]
            outer.addWidget(_label(note(), "recoveryResponse", "caption"))
        if spec.scope:
            scope = _label(spec.scope, "writeConfirmationScope", "caption")
            scope.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            outer.addWidget(scope)

        # Problems first: what is left out, and why.
        self.problems_label = _label("\n".join(spec.problems), "writeConfirmationProblems", "body")
        self.problems_label.setAccessibleName(words.DIALOG_PROBLEMS())
        self.problems_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        if spec.details_problem and spec.extra_details and spec.details_problem in spec.problems:
            # 0.8.62: the problem the More list explains links to it.
            self.problems_label.setTextFormat(Qt.TextFormat.RichText)
            self.problems_label.setText(
                "<br>".join(
                    escape(problem)
                    + (
                        f' <a href="{_MORE_LINK}">{escape(words.DIALOG_SHOW_LIST())}</a>'
                        if problem == spec.details_problem
                        else ""
                    )
                    for problem in spec.problems
                )
            )
            self.problems_label.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextSelectableByMouse
                | Qt.TextInteractionFlag.LinksAccessibleByMouse
                | Qt.TextInteractionFlag.LinksAccessibleByKeyboard
            )
            self.problems_label.linkActivated.connect(self._open_details)
        # Shown or hidden once it has a parent (0.8.x: shown before, it was a window of its own
        # for a moment, which took the main window's focus).
        outer.addWidget(self.problems_label)
        self.problems_label.setVisible(bool(spec.problems))

        # 0.8.65: the write band: how many files change, how many changes, and what is written.
        # 0.8.65: a large batch's mode is settled by its count, off the window's thread.
        self.mode: ConfirmationMode = (
            _confirmation_mode(spec)
            if len(spec.rows) <= _SUMMARY_IN_PLACE_ROWS or spec.cover_sections
            else _provisional_mode(spec)
        )
        self.summary: ApplySummary | None = None
        self._pace: float | None = None
        self.band = QFrame()
        self.band.setObjectName("writeConfirmationBand")
        self.band.setProperty("confirmKind", "write" if spec.removal_cards else spec.kind)
        band = QHBoxLayout(self.band)
        band.setContentsMargins(16, 12, 16, 12)
        band.setSpacing(16)
        self.figures: list[tuple[QLabel, QLabel]] = []
        self.figure_boxes: list[QWidget] = []
        if self.mode in {"summary", "single"}:
            for _index in range(2):
                figure = QWidget()
                figure.setObjectName("writeConfirmationFigure")
                column = QVBoxLayout(figure)
                column.setContentsMargins(0, 0, 0, 0)
                column.setSpacing(2)
                value = _label("", "writeConfirmationFigureValue")
                value.setWordWrap(False)
                caption = _label("", "writeConfirmationFigureCaption", "caption")
                caption.setWordWrap(False)
                column.addWidget(value)
                column.addWidget(caption)
                band.addWidget(figure, 0, Qt.AlignmentFlag.AlignVCenter)
                self.figures.append((value, caption))
                self.figure_boxes.append(figure)
        if spec.removal_cards:
            add_figures(band, spec.removal_cards)
        self.summary_label = _label(spec.summary, "writeConfirmationSummary", "body")
        self.summary_label.setProperty("confirmKind", spec.kind)
        self.summary_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        band.addWidget(self.summary_label, 1)
        outer.addWidget(self.band)

        self._picture_missing = False
        if spec.picture_comparison:
            pictures = QGridLayout()
            for picture_column, picture in enumerate(spec.picture_comparison):
                name = "writeCurrentPicture" if picture_column == 0 else "writeNewPicture"
                image = _picture_label(picture, 144, name)
                image.setAccessibleName(picture.caption)
                if image.pixmap().isNull():
                    self._picture_missing = True
                pictures.addWidget(image, 0, picture_column, Qt.AlignmentFlag.AlignHCenter)
                caption = _label(picture.caption, f"{name}Caption")
                caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
                pictures.addWidget(caption, 1, picture_column)
            outer.addLayout(pictures)

        if spec.credit is not None:
            links = " · ".join(
                f'<a href="{escape(url, quote=True)}">{escape(title)}</a>'
                for title, url in spec.credit.links
            )
            text = "<br>".join(
                filter(None, (escape(spec.credit.attribution), links, escape(spec.credit.notice)))
            )
            credit = _label(text, "writeConfirmationCredit", "body")
            credit.setAccessibleName("Artwork credit")
            credit.setTextFormat(Qt.TextFormat.RichText)
            credit.setMinimumHeight(24)
            if interactive:
                credit.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
                credit.setOpenExternalLinks(True)
            outer.addWidget(credit)

        # The changes. 0.8.65: one page of the list at a time (``ChangeList``); a batch opens on
        # its summary, and "Show every change" opens the list under it.
        self.table = _ChangeTable(0, 4)
        self.table.setObjectName("writeConfirmationTable")
        self.table.setAccessibleName(words.HEADING())
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.table.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.table.setWordWrap(True)
        self.table.setShowGrid(False)
        self.table.verticalHeader().hide()
        self.table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        table_header = self.table.horizontalHeader()
        table_header.setStretchLastSection(True)
        table_header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.summary_view: ApplySummaryView | None = None
        self.change_list: ChangeList | None = None
        self.show_all_button: QToolButton | None = None
        self.care_list: CareList | None = None
        self._list_box = QVBoxLayout()
        self._list_box.setContentsMargins(0, 0, 0, 0)
        self._list_box.setSpacing(8)
        self._toggles = QHBoxLayout()
        self._toggles.setContentsMargins(0, 0, 0, 0)
        self._toggles.setSpacing(8)
        self._plex_after_write = plex_after_write
        self._runner: TaskRunner | None = None
        # 0.8.65: a large batch's changes are counted off the window's thread; until they can be
        # looked at (the summary, or the plain list when counting fails) nothing confirms.
        self._counting = False
        # The list's top is brought up under the summary once laid out. The timer is the
        # panel's own, so it goes (and never fires) with the panel; the dialog stops it when
        # it closes. A zero-delay call without an owner ran on a deleted panel.
        self._scroll_timer = QTimer(self)
        self._scroll_timer.setSingleShot(True)
        self._scroll_timer.setInterval(0)
        self._scroll_timer.timeout.connect(self._scroll_to_list)
        if self.mode == "summary":
            self.summary_view = ApplySummaryView()
            outer.addWidget(self.summary_view)
            button = QToolButton()
            button.setObjectName("writeConfirmationShowAll")
            button.setCheckable(True)
            button.setEnabled(False)
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            button.setArrowType(Qt.ArrowType.RightArrow)
            self._set_disclosure_label(button, shown=False)
            button.toggled.connect(self._show_every_change)
            self.show_all_button = button
            self._toggles.addWidget(button)
        outer.addLayout(self._toggles)
        if spec.removal_cards:
            show_cards(outer, spec.removal_cards)
            self.duplicate_details = QWidget()
            self.duplicate_details.setLayout(self._list_box)
            self.duplicate_details.hide()
        else:
            outer.addLayout(self._list_box, int(spec.filename_notes is not None))
        if self.mode == "single":
            self.care_list = CareList()
        # 0.8.17: the covers the user pre-reviews, with a checkbox per track.
        self.choice_boxes: dict[str, QCheckBox] = {}
        self._checked_covers = set(spec.default_keys())
        self.cover_review: QScrollArea | None = None
        # 0.8.19: the tied albums' pictures (album key -> option key -> its choice),
        # the picks so far and each tied album's track rows.
        self.candidate_buttons: dict[str, dict[str, QRadioButton]] = {}
        self.candidate_cards: dict[str, dict[str, QFrame]] = {}
        self.picks: dict[str, str] = {}
        self._tie_groups: dict[str, QButtonGroup] = {}
        self._tie_rows: dict[str, QVBoxLayout] = {}
        self._tie_keys: dict[str, set[str]] = {}
        self._tie_sections = {
            section.key or section.title: section for section in spec.cover_sections if section.tie
        }
        self.tie_pending_label = _label("", "coverTiePending", "body")
        self.tie_pending_label.setParent(self)  # 0.9.9: shown or not, it goes with its panel
        self.tie_pending_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.tie_pending_label.hide()
        if spec.cover_sections:
            if spec.rows:
                self._list_box.addWidget(self.table)
                fill_change_table(
                    self.table,
                    _details_of(spec.rows),
                    show_track=_has_track(spec),
                    heading=spec.item_heading,
                )
            else:
                self.table.setParent(self)
                self.table.hide()
            self._cover_pages = _cover_pages(spec.cover_sections)
            self.cover_page = QSpinBox()
            self.cover_page.setRange(1, len(self._cover_pages))
            self.cover_page.setMinimumHeight(24)
            self.cover_page.setAccessibleName(words.LIBRARY_PAGE_CONTROLS())
            self.cover_page.setEnabled(interactive)
            self.cover_position = QLabel(
                words.LIBRARY_PAGE_KNOWN(page=1, pages=len(self._cover_pages))
            )
            self.cover_position.setBuddy(self.cover_page)
            paging = QHBoxLayout()
            paging.addWidget(self.cover_position)
            paging.addWidget(self.cover_page)
            paging.addStretch()
            outer.addLayout(paging)
            self.cover_page.setVisible(len(self._cover_pages) > 1)
            self.cover_position.setVisible(len(self._cover_pages) > 1)
            self.cover_review = self._build_cover_review(self._cover_pages[0])
            self.cover_page.valueChanged.connect(self._show_cover_page)
            outer.addWidget(self.cover_review, 3)
            outer.addWidget(self.tie_pending_label)
        elif spec.filename_notes is not None:
            self._list_box.addWidget(self.table, 1)
            fill_paths(
                self.table,
                tuple((row.before or "", row.after or "", row.tooltip) for row in spec.rows),
            )
            self.table.fit_columns()
            self.table.refit_rows()
            if spec.filename_notes:
                lines = spec.filename_notes
                notes = _label("\n".join(lines[:4]), "filenameChangeNotes", "body")
                notes.setTextInteractionFlags(
                    Qt.TextInteractionFlag.TextSelectableByMouse
                    | Qt.TextInteractionFlag.TextSelectableByKeyboard
                )
                self._list_box.addWidget(notes)
                if len(lines) > 4:
                    show_notes = QPushButton(
                        words.DIALOG_FILENAME_NOTES_SHOW(count=len(lines)), self
                    )
                    show_notes.setObjectName("showFilenameNotes")
                    show_notes.setMinimumHeight(24)
                    show_notes.setAutoDefault(False)
                    show_notes.clicked.connect(lambda: _show_filename_notes(self, lines))
                    self._list_box.addWidget(show_notes, 0, Qt.AlignmentFlag.AlignLeft)
        elif not spec.rows:
            # 0.9.9: nothing to list, so no empty list either ("No change matches.").
            self.table.setParent(self)
            self.table.hide()
        else:
            self._start_summary()

        self.more_button: QToolButton | None = None
        self.extra_details: QPlainTextEdit | None = None
        if spec.show_details and spec.extra_details:
            self.extra_details = QPlainTextEdit(self)
            self.extra_details.setAccessibleName(spec.extra_details_name)
            self.extra_details.setReadOnly(True)
            self.extra_details.setPlainText(spec.extra_details)
            line_height = self.extra_details.fontMetrics().lineSpacing()
            line_count = self.extra_details.blockCount()
            self.extra_details.setMaximumHeight(min(200, (line_count + 1) * line_height + 16))
            outer.addWidget(self.extra_details)
        elif spec.extra_details:
            self.more_button = QToolButton(self)
            self.more_button.setObjectName("writeConfirmationMoreToggle")
            self.more_button.setProperty("actionIcon", "none")
            self.more_button.setText(words.DIALOG_MORE())
            self.more_button.setAccessibleName(
                words.DIALOG_MORE_A11Y(details=spec.extra_details_name)
            )
            self.more_button.setCheckable(True)
            self.more_button.setMinimumHeight(24)
            self.more_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            self.more_button.setArrowType(Qt.ArrowType.RightArrow)
            self.extra_details = QPlainTextEdit(self)
            self.extra_details.setAccessibleName(spec.extra_details_name)
            self.extra_details.setReadOnly(True)
            self.extra_details.setPlainText(spec.extra_details)
            self.extra_details.setMaximumHeight(150)
            self.extra_details.hide()
            outer.addWidget(self.more_button, 0, Qt.AlignmentFlag.AlignLeft)
            outer.addWidget(self.extra_details)
            self.more_button.toggled.connect(self._show_more)

        self.files_toggle: QToolButton | None = None
        self.files_list: QPlainTextEdit | None = None
        if spec.other_files:
            self.files_toggle = QToolButton(self)
            self.files_toggle.setObjectName("writeConfirmationFilesToggle")
            self.files_toggle.setText(spec.other_files_name)
            self.files_toggle.setCheckable(True)
            self.files_toggle.setProperty("actionIcon", "none")
            self.files_toggle.setMinimumHeight(24)
            self.files_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            self.files_toggle.setArrowType(Qt.ArrowType.RightArrow)
            self.files_list = QPlainTextEdit(self)
            self.files_list.setObjectName("writeConfirmationFiles")
            self.files_list.setAccessibleName(spec.other_files_name)
            self.files_list.setReadOnly(True)
            self.files_list.setPlainText(spec.other_files)
            self.files_list.setFixedHeight(180)
            self.files_list.hide()
            outer.addWidget(self.files_toggle, 0, Qt.AlignmentFlag.AlignLeft)
            outer.addWidget(self.files_list)
            self.files_toggle.toggled.connect(self._show_files)

        self.steps_toggle = QToolButton()
        self.steps_toggle.setObjectName("writeConfirmationStepsToggle")
        self.steps_toggle.setText(words.HOW())
        self.steps_toggle.setCheckable(True)
        self.steps_toggle.setProperty("actionIcon", "none")
        self.steps_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.steps_toggle.setArrowType(Qt.ArrowType.RightArrow)
        self.steps_toggle.setAccessibleName(words.HOW_A11Y())
        if self.mode == "summary":
            self._toggles.addWidget(self.steps_toggle)
            self._toggles.addStretch(1)
        else:
            outer.addWidget(self.steps_toggle, 0, Qt.AlignmentFlag.AlignLeft)
        steps_text = "\n".join(f"{index}. {step}" for index, step in enumerate(spec.steps, 1))
        self.no_undo_label: QLabel | None = None
        if spec.no_undo and spec.reversibility:
            # 0.9.8: no Undo is said in view (it hid in the folded How this is done).
            self.no_undo_label = _label(spec.reversibility, "writeConfirmationNoUndo", "bodyStrong")
            self.no_undo_label.setAccessibleName(spec.reversibility)
            anchor = outer.indexOf(self._toggles if self.mode == "summary" else self.steps_toggle)
            outer.insertWidget(anchor if anchor >= 0 else outer.count(), self.no_undo_label)
        elif spec.reversibility:
            steps_text += f"\n\n{spec.reversibility}"
        self.steps_label = _label(steps_text, "writeConfirmationSteps", "caption")
        self.steps_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.steps_label.hide()
        outer.addWidget(self.steps_label)
        self.steps_toggle.toggled.connect(self._show_steps)
        if spec.removal_cards:
            self.duplicate_toggle = self.steps_toggle
            self.steps_toggle.toggled.connect(self.duplicate_details.setVisible)
            outer.addWidget(self.duplicate_details)
        if scroll_body and spec.filename_notes is None:
            # 0.8.65: extra height goes below the content, never above the title.
            outer.addStretch(1)

        self.acknowledgement_box: QCheckBox | None = None
        if spec.required_acknowledgement:
            acknowledgement = QCheckBox(spec.required_acknowledgement, self)
            acknowledgement.setObjectName("writeRequiredAcknowledgement")
            acknowledgement.setAccessibleName(spec.required_acknowledgement)
            acknowledgement.setMinimumHeight(24)
            acknowledgement.setEnabled(interactive)
            acknowledgement.toggled.connect(self._update_confirmation_enabled)
            # 0.8.62: in the footer (it does not scroll), right above the buttons it unlocks.
            footer_box.addWidget(acknowledgement)
            self.acknowledgement_box = acknowledgement
        self.option_box: QCheckBox | None = None
        if spec.optional_choice:
            self.option_box = QCheckBox(spec.optional_choice, self)
            self.option_box.setObjectName("writeOptionalChoice")
            self.option_box.setAccessibleName(spec.optional_choice)
            self.option_box.setMinimumHeight(24)
            self.option_box.setEnabled(interactive)
            footer_box.addWidget(self.option_box)
        self.preview_boxes: dict[str, QCheckBox] = {}
        for choice in spec.preview_choices:
            choice_box = WrappingCheckBox(choice.text, self)
            choice_box.setObjectName("writePreviewChoice")
            choice_box.setAccessibleName(choice.text)
            choice_box.setAccessibleDescription(choice.note)
            choice_box.setMinimumHeight(24)
            choice_box.setChecked(choice.on)
            choice_box.setEnabled(interactive)
            choice_box.toggled.connect(self._preview_choice_changed)
            footer_box.addWidget(choice_box)
            if choice.note:
                footer_box.addWidget(_label(choice.note, "writePreviewChoiceNote", "caption"))
            self.preview_boxes[choice.key] = choice_box

        footer = QHBoxLayout()
        footer.setSpacing(12)
        unchanged_text = words.UNCHANGED(items="; ".join(spec.unchanged)) if spec.unchanged else ""
        self.unchanged_label = _label(unchanged_text, "writeConfirmationUnchanged", "caption")
        self.unchanged_label.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        self.revise_button = QPushButton(spec.revise_label, self)
        self.revise_button.setAutoDefault(False)
        self.revise_button.setVisible(spec.revise is not None and interactive)
        footer.addWidget(self.revise_button)
        footer.addWidget(self.unchanged_label, 1)
        self.key_hint = KeyHint(KeyHintSpec(("Ctrl", "Enter"), spec.button_label))
        self.key_hint.setObjectName("writeConfirmationKeyHint")
        footer.addWidget(self.key_hint, 0, Qt.AlignmentFlag.AlignVCenter)
        # 0.8.62: why the write button is disabled, beside it (in the key hint's place: the
        # keys do nothing then); hidden while it can be pressed. One line where there is room;
        # it wraps rather than widen the dialog past a small screen at Large text.
        self.blocked_reason_label = _label("", "writeConfirmationBlockedReason", "caption")
        self.blocked_reason_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        self.blocked_reason_label.setAccessibleName(words.DIALOG_BLOCKED())
        footer.addWidget(self.blocked_reason_label, 1, Qt.AlignmentFlag.AlignVCenter)
        self.cancel_button = QPushButton(words.CANCEL())
        self.cancel_button.setObjectName("cancelWriteButton")
        self.cancel_button.setAutoDefault(False)
        footer.addWidget(self.cancel_button)
        self.confirm_button = QPushButton(spec.button_label)
        self.confirm_button.setObjectName("confirmWriteButton")
        self.confirm_button.setProperty("kind", "primary" if spec.kind == "change" else spec.kind)
        if spec.removal_cards:
            self.confirm_button.setProperty("writeAction", spec.kind == "remove")
            set_action_icon(self.revise_button, "back", size=14)
        self.confirm_button.setAutoDefault(False)
        self.confirm_button.setDefault(False)
        self.confirm_button.setAccessibleName(spec.button_label)
        footer.addWidget(self.confirm_button)
        footer_box.addLayout(footer)
        # Shown or hidden once it has a parent (see the problems above).
        self.unchanged_label.setVisible(bool(unchanged_text))
        self._interactive = interactive
        if spec.cover_sections:
            self._choices_changed()
        else:
            self._update_confirmation_enabled()
        if not interactive:
            # The tour's example: shown, never pressed.
            self.cancel_button.setEnabled(False)
            self.confirm_button.setEnabled(False)
            self.confirm_button.setToolTip(words.DIALOG_EXAMPLE())
            self.blocked_reason_label.hide()
            for box in self.choice_boxes.values():
                box.setEnabled(False)
            for buttons in self.candidate_buttons.values():
                for radio in buttons.values():
                    radio.setEnabled(False)

    @property
    def wants_new_preview(self) -> bool:
        return any(
            self.preview_boxes[choice.key].isChecked() != choice.on
            for choice in self.spec.preview_choices
        )

    def _preview_choice_changed(self) -> None:
        """The list no longer fits the choice: the button previews again instead of writing."""

        again = self.wants_new_preview
        label = "Preview again" if again else self.spec.button_label
        self.confirm_button.setText(label)
        self.confirm_button.setAccessibleName(label)

    # -- cover sections (0.8.17) ------------------------------------------------------

    def _show_cover_page(self, number: int) -> None:
        if self.cover_review is None:
            return
        self.cover_position.setText(
            words.LIBRARY_PAGE_KNOWN(page=number, pages=len(self._cover_pages))
        )
        self.choice_boxes.clear()
        self.candidate_buttons.clear()
        self.candidate_cards.clear()
        self._tie_groups.clear()
        self._tie_rows.clear()
        self._tie_keys.clear()
        self._fill_cover_page(self.cover_review, self._cover_pages[number - 1])
        self.cover_review.verticalScrollBar().setValue(0)

    def _build_cover_review(self, sections: tuple[CoverSection, ...]) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setObjectName("coverReviewScroll")
        scroll.setAccessibleName("The covers and the tracks they are written to")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._fill_cover_page(scroll, sections)
        return scroll

    def _fill_cover_page(self, scroll: QScrollArea, sections: tuple[CoverSection, ...]) -> None:
        # Off for an album's own cover; a tied album's pictures scroll sideways rather than
        # being cut when the screen is too narrow for them side by side (0.8.19).
        scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
            if any(section.tie for section in sections)
            else Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        body = QWidget()
        body.setObjectName("coverReviewBody")
        column = QVBoxLayout(body)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(12)
        large = 220 if len(sections) == 1 else 140
        for section in sections:
            if section.tie:
                column.addWidget(self._tie_section(section, 200 if len(sections) == 1 else 150))
                key = section.key or section.title
                if key in self.picks:
                    self.pick(key, self.picks[key])
            else:
                column.addWidget(self._cover_section(section, large))
        column.addStretch(1)
        scroll.setWidget(body)
        scroll.setMinimumHeight(min(large + 140, 380))

    def _cover_section(self, section: CoverSection, large: int) -> QFrame:
        frame = QFrame()
        frame.setObjectName("coverReviewSection")
        frame.setAccessibleName(section.title)
        grid = QGridLayout(frame)
        grid.setContentsMargins(12, 12, 12, 12)
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(8)
        title = _label(section.title, "coverReviewTitle", "heading")
        grid.addWidget(title, 0, 0, 1, 2)
        picture = _picture_label(section.cover, large, "coverReviewPicture")
        picture.setAccessibleName(f"The cover to write: {section.cover.caption}")
        grid.addWidget(picture, 1, 0, Qt.AlignmentFlag.AlignTop)
        side = QVBoxLayout()
        side.setSpacing(4)
        caption = _label(section.cover.caption, "coverReviewCaption", "caption")
        caption.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        side.addWidget(caption)
        for choice in section.ordered():
            side.addWidget(self._choice_row(choice))
        side.addStretch(1)
        grid.addLayout(side, 1, 1)
        grid.setColumnStretch(1, 1)
        return frame

    # -- tied albums (0.8.19) ---------------------------------------------------

    def _tie_section(self, section: CoverSection, large: int) -> QFrame:
        """A tied album: its pictures side by side, none picked; its tracks once one is."""

        key = section.key or section.title
        self._tie_sections[key] = section
        frame = QFrame()
        frame.setObjectName("coverTieSection")
        frame.setAccessibleName(f"{section.title}: choose the album's main cover")
        column = QVBoxLayout(frame)
        column.setContentsMargins(12, 12, 12, 12)
        column.setSpacing(8)
        column.addWidget(_label(section.title, "coverReviewTitle", "heading"))
        note = _label(
            f"{section.cover.caption} Pick the cover to write: nothing is preselected, and an "
            "album left unpicked is skipped.",
            "coverTieNote",
            "body",
        )
        note.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        column.addWidget(note)
        cards = QGridLayout()
        cards.setHorizontalSpacing(16)
        cards.setVerticalSpacing(12)
        group = QButtonGroup(frame)
        group.setExclusive(True)
        self._tie_groups[key] = group
        self.candidate_buttons[key] = {}
        self.candidate_cards[key] = {}
        per_row = min(3, max(1, len(section.candidates)))
        for index, option in enumerate(section.candidates):
            card = self._candidate_card(key, option, large, group, index + 1)
            cards.addWidget(card, index // per_row, index % per_row)
        for index in range(per_row):
            cards.setColumnStretch(index, 1)
        column.addLayout(cards)
        rows = QVBoxLayout()
        rows.setSpacing(4)
        hint = _label(
            "Pick a cover above to see the tracks it would be written to.",
            "coverTieTracksHint",
            "caption",
        )
        rows.addWidget(hint)
        self._tie_rows[key] = rows
        self._tie_keys[key] = set()
        column.addLayout(rows)
        return frame

    def _candidate_card(
        self,
        album: str,
        option: CoverCandidateOption,
        large: int,
        group: QButtonGroup,
        number: int,
    ) -> QFrame:
        card = QFrame()
        card.setObjectName("coverCandidateCard")
        card.setProperty("picked", False)
        card.setProperty("selectable", option.selectable)
        card.setAccessibleName(f"Tied picture {number}: {option.picture.caption}")
        stack = QVBoxLayout(card)
        stack.setContentsMargins(8, 8, 8, 8)
        stack.setSpacing(8)
        picture = _picture_label(option.picture, large, "coverCandidatePicture")
        picture.setAccessibleName(f"Tied picture {number}: {option.picture.caption}")
        stack.addWidget(picture, 0, Qt.AlignmentFlag.AlignHCenter)
        caption = _label(option.picture.caption, "coverCandidateCaption", "caption")
        caption.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        caption.setToolTip(option.picture.tooltip or option.picture.caption)
        # A wrapped label asks for a wide minimum of its own; the card's picture sets the width,
        # so three cards fit side by side in the confirmation.
        caption.setMinimumWidth(min(large, 140))
        card.setToolTip(option.picture.tooltip or option.picture.caption)
        stack.addWidget(caption)
        radio = QRadioButton("Use this cover")
        radio.setObjectName("coverCandidateRadio")
        radio.setProperty("albumKey", album)
        radio.setProperty("candidateKey", option.key)
        radio.setAccessibleName(f"Use tied picture {number}: {option.picture.caption}")
        radio.setEnabled(option.selectable)
        group.addButton(radio)
        radio.toggled.connect(
            lambda checked, chosen=option: self._pick(album, chosen) if checked else None
        )
        stack.addWidget(radio)
        if option.note:
            reason = _label(option.note, "coverCandidateNote", "caption")
            reason.setProperty("flagged", True)
            stack.addWidget(reason)
        stack.addStretch(1)
        self.candidate_buttons[album][option.key] = radio
        self.candidate_cards[album][option.key] = card
        return card

    def pick(self, album: str, option_key: str) -> bool:
        """Pick a tied album's picture (as a click on its "Use this cover" does)."""

        radio = self.candidate_buttons.get(album, {}).get(option_key)
        if radio is None or not radio.isEnabled():
            return False
        radio.setChecked(True)
        return True

    def _pick(self, album: str, option: CoverCandidateOption) -> None:
        """A tied album's picture was picked: list the tracks it would be written to."""

        if self.picks.get(album) != option.key:
            self._checked_covers.difference_update(self._tie_keys[album])
            self._checked_covers.update(choice.key for choice in option.choices if choice.checked)
        self.picks[album] = option.key
        for key, card in self.candidate_cards.get(album, {}).items():
            card.setProperty("picked", key == option.key)
            style = card.style()
            style.unpolish(card)
            style.polish(card)
        rows = self._tie_rows[album]
        while rows.count():
            item = rows.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.hide()
                widget.deleteLater()
        for key in self._tie_keys[album]:
            self.choice_boxes.pop(key, None)
        self._tie_keys[album] = set()
        rows.addWidget(
            _label(
                f"Written with this cover: {option.picture.caption}",
                "coverReviewCaption",
                "caption",
            )
        )
        for choice in option.ordered():
            rows.addWidget(self._choice_row(choice))
            self._tie_keys[album].add(choice.key)
        if not option.choices:
            rows.addWidget(
                _label("No track would change with this cover.", "coverTieTracksHint", "caption")
            )
        self._choices_changed()

    def chosen_picks(self) -> dict[str, str]:
        """The tied albums' picks so far (album key -> option key)."""

        return dict(self.picks)

    def _choice_row(self, choice: CoverChoice) -> QFrame:
        row = QFrame()
        row.setObjectName("coverChoiceRow")
        row.setProperty("flagged", choice.flagged)
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 4, 0, 4)
        line.setSpacing(8)
        box = QCheckBox()
        box.setObjectName("coverChoiceCheck")
        box.setProperty("choiceKey", choice.key)
        box.setChecked(choice.key in self._checked_covers)
        box.setAccessibleName(f"Write the cover to {choice.track}")
        box.setAccessibleDescription(choice.detail)

        def toggle(checked: bool) -> None:
            if checked:
                self._checked_covers.add(choice.key)
            else:
                self._checked_covers.discard(choice.key)
            self._choices_changed()

        box.toggled.connect(toggle)
        self.choice_boxes[choice.key] = box
        line.addWidget(box, 0, Qt.AlignmentFlag.AlignTop)
        thumbnail = _picture_label(choice.picture, 48, "coverChoiceThumbnail")
        line.addWidget(thumbnail, 0, Qt.AlignmentFlag.AlignTop)
        words = QVBoxLayout()
        words.setSpacing(0)
        track = _label(choice.track, "coverChoiceTrack", "body")
        track.setToolTip(choice.detail)
        words.addWidget(track)
        detail = _label(choice.detail, "coverChoiceDetail", "caption")
        detail.setProperty("flagged", choice.flagged)
        detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        words.addWidget(detail)
        line.addLayout(words, 1)
        row.setAccessibleName(f"{choice.track}: {choice.detail}")
        return row

    def chosen_keys(self) -> frozenset[str]:
        """The keys of the checked tracks."""

        return frozenset(self._checked_covers)

    def _choices_changed(self) -> None:
        count = len(self._checked_covers)
        unpicked = [
            section.title for key, section in self._tie_sections.items() if key not in self.picks
        ]
        if unpicked:
            names = "; ".join(unpicked[:3]) + (
                f" and {len(unpicked) - 3:,} more" if len(unpicked) > 3 else ""
            )
            verb = "it is" if len(unpicked) == 1 else "they are"
            self.tie_pending_label.setText(
                f"No cover picked yet for {names}: {verb} skipped unless you pick one."
            )
        self.tie_pending_label.setVisible(bool(unpicked))
        label = self.spec.count_label
        text = label(count) if label is not None else self.spec.button_label
        self.confirm_button.setText(text)
        self.confirm_button.setAccessibleName(text)
        self.title_label.setText(text if label is not None else self.spec.title)
        self._update_confirmation_enabled()

    def blocked_reason(self) -> str:
        """0.8.62: why the write button cannot be pressed now, in one line ("" when it can)."""

        blocker = self._write_blocker()
        return blocker() if blocker is not None else ""

    def _write_blocker(self) -> Callable[[], str] | None:
        """Decide from the controls before rendering a reason in any language."""

        if self._counting:
            return words.DIALOG_COUNTING
        if self._picture_missing:
            return words.DIALOG_NEED_PICTURES
        if self.acknowledgement_box is not None and not self.acknowledgement_box.isChecked():
            return lambda: words.DIALOG_ACKNOWLEDGE(choice=self.spec.required_acknowledgement)
        if self.spec.cover_sections and not self._checked_covers:
            untied = any(not section.tie for section in self.spec.cover_sections)
            if self._tie_sections and not self.picks and not untied:
                return words.DIALOG_PICK_COVER
            return words.DIALOG_CHECK_TRACK
        return None

    def _update_confirmation_enabled(self) -> None:
        blocker = self._write_blocker()
        self.confirm_button.setEnabled(self._interactive and blocker is None)
        if not self._interactive:
            return
        # 0.8.62: the reason beside the button and in its tooltip.
        reason = blocker() if blocker is not None else ""
        self.blocked_reason_label.setText(reason)
        self.blocked_reason_label.setVisible(blocker is not None)
        self.key_hint.setVisible(blocker is None)
        self.confirm_button.setToolTip(reason)

    def _open_details(self, _link: str = "") -> None:
        """0.8.62: the problems line's link: open the More list and bring it into view."""

        if self.more_button is None or self.extra_details is None:
            return
        self.more_button.setChecked(True)
        if self.body_scroll is not None:
            self.body_scroll.ensureWidgetVisible(self.extra_details)
        self.extra_details.setFocus()

    # -- the summary and the list (0.8.65) ---------------------------------------------------

    def _start_summary(self) -> None:
        """Build the summary (off the window's thread for a large batch), then show it."""

        spec = self.spec
        plex = self._plex_after_write
        if len(spec.rows) <= _SUMMARY_IN_PLACE_ROWS:
            self._show_summary(build_summary(spec, plex_after_write=plex))
            return
        self._counting = True
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(lambda _phase, result: self._show_counted(result))
        self._runner.failed.connect(lambda _phase, message: self._summary_failed(message))
        self._runner.start("summary", lambda _progress: _count_changes(spec, plex_after_write=plex))

    def _show_counted(self, counted: _Counted) -> None:
        """A large batch's count: its mode settled, then its summary (or the plain list)."""

        if counted.mode != self.mode and self.mode == "summary":
            self._step_aside(counted.mode)
        if counted.summary is None:
            self._summary_failed(counted.problem, counted.fallback)
            return
        self.setAccessibleDescription(_accessible_text(self.spec, counted.summary))
        self._show_summary(counted.summary)

    def _step_aside(self, mode: ConfirmationMode) -> None:
        """The provisional summary of a large batch turns out to be a plain list (a row whose
        file can't be told) or one file: the charts and their toggle step aside."""

        self.mode = mode
        if self.summary_view is not None:
            self.summary_view.hide()
        if self.show_all_button is not None:
            self.show_all_button.hide()
        for index, box in enumerate(self.figure_boxes):
            box.setVisible(mode == "single" and index == 0)
        if mode == "single" and self.care_list is None:
            self.care_list = CareList()

    def _summary_failed(
        self, message: str, details: tuple[ChangeDetail, ...] | None = None
    ) -> None:
        # The confirmation still lists every change, without the charts: the plain list, a page
        # at a time, open at once (there is no summary to open it from). Its rows come from the
        # count's worker; only an unexpected failure of the worker itself builds them here.
        if self.summary_view is not None:
            self.summary_view.counting_label.setText(
                f"The summary could not be counted ({message}); every change is listed below."
            )
        if self.show_all_button is not None:
            self.show_all_button.hide()
        rows = details if details is not None else _details_of(self.spec.rows)
        self.change_list = ChangeList(
            self.table, rows, (), searchable=False, heading=self.spec.item_heading
        )
        self._list_box.addWidget(self.change_list)
        self._counted()

    def _counted(self) -> None:
        """The changes can be looked at now: the write button follows its other conditions."""

        if self._counting:
            self._counting = False
            self._update_confirmation_enabled()

    def _show_summary(self, summary: ApplySummary) -> None:
        self.summary = summary
        if self.figures:
            changes = "change" if summary.changes == 1 else "changes"
            values = (
                [
                    (f"{summary.files:,}", "files change"),
                    (f"{summary.changes:,}", f"{changes} in all"),
                ]
                if self.mode == "summary"
                else [(f"{summary.changes:,}", words.CHANGES(n=summary.changes))]
            )
            for (value, caption), (number, description) in zip(self.figures, values, strict=False):
                value.setText(number)
                caption.setText(description)
            if self.mode == "single" and len(self.figures) > 1:
                self.figure_boxes[1].hide()
        self.change_list = ChangeList(
            self.table,
            summary.details,
            summary.kind_changes,
            searchable=self.mode == "summary" or len(summary.details) > PAGE_SIZE,
            # One file: its track is the title's, not a column (the design).
            show_track=self.mode != "single",
            heading=self.spec.item_heading,
        )
        self._list_box.addWidget(self.change_list)
        if self.mode == "summary" and self.summary_view is not None:
            self.summary_view.set_summary(summary)
            self.change_list.hide()
            if self.show_all_button is not None:
                self.show_all_button.setEnabled(True)
        if self.care_list is not None:
            self.care_list.set_lines(summary.care, compact=True)
            self._list_box.addWidget(self.care_list)
        self._show_estimate()
        self._counted()
        self.summary_shown.emit()

    def set_write_pace(self, seconds_per_file: float | None) -> None:
        """The recorded pace of past applies (``apply_summary.write_pace_seconds``)."""

        self._pace = seconds_per_file
        self._show_estimate()

    def _show_estimate(self) -> None:
        summary = self.summary
        pace = self._pace
        if summary is None or self.spec.kind != "write":
            return
        text = estimate_text(summary.files, pace)
        if self.mode == "single" and len(self.figures) > 1:
            # One file: the time is a figure of the band ("a few seconds · to write").
            value, caption = self.figures[1]
            value.setText(text)
            caption.setText("to write")
            self.figure_boxes[1].setVisible(bool(text))
            return
        self.estimate_label.setText(text)
        self.estimate_box.setVisible(bool(text) and self.mode != "list")

    def _set_disclosure_label(self, button: QToolButton, *, shown: bool) -> None:
        action = words.DIALOG_HIDE_ALL() if shown else words.DIALOG_SHOW_ALL()
        button.setText(words.DIALOG_TOGGLE_COUNT(action=action, count=len(self.spec.rows)))
        button.setAccessibleName(action)

    def _show_every_change(self, shown: bool) -> None:
        if self.change_list is None or self.show_all_button is None:
            return
        self.change_list.setVisible(shown)
        self._set_disclosure_label(self.show_all_button, shown=shown)
        self.show_all_button.setArrowType(
            Qt.ArrowType.DownArrow if shown else Qt.ArrowType.RightArrow
        )
        summary = self.summary
        if self.summary_view is not None and summary is not None:
            # A large batch: the charts fold while the list is open; their counts are the
            # list's kind filters.
            self.summary_view.fold_charts(shown and summary.files >= CHART_FOLD_FILES)
        if shown and self.body_scroll is not None:
            # Once laid out, the list's top comes up under the summary (not just its first row).
            self._scroll_timer.start()

    def stop_deferred(self) -> None:
        """The confirmation closes: what was waiting for the next layout does nothing, and an
        unfinished count's or search's answer is dropped."""

        self._scroll_timer.stop()
        if self._runner is not None:
            self._runner.close(wait_ms=0)
        if self.change_list is not None:
            self.change_list.close_workers()

    def _scroll_to_list(self) -> None:
        scroll, changes = self.body_scroll, self.change_list
        body = scroll.widget() if scroll is not None else None
        if scroll is None or body is None or changes is None or changes.isHidden():
            return
        anchor: QWidget = self.show_all_button or changes
        top = anchor.mapTo(body, anchor.rect().topLeft()).y()
        scroll.verticalScrollBar().setValue(max(0, top - 8))

    def height_for_width(self, width: int) -> int:
        """0.8.65: the height the panel needs at ``width``: its scrolling body's content laid out
        at that width, and the footer."""

        scroll = self.body_scroll
        if scroll is None:
            return (
                self.heightForWidth(width) if self.hasHeightForWidth() else self.sizeHint().height()
            )
        body = scroll.widget()
        inner = width - 2 * scroll.frameWidth()
        content = (
            body.heightForWidth(inner) if body is not None and body.hasHeightForWidth() else -1
        )
        if content < 0 and body is not None:
            content = body.sizeHint().height()
        footer = self.sizeHint().height() - scroll.sizeHint().height()
        return max(content, 0) + max(footer, 0) + 2 * scroll.frameWidth()

    def _show_steps(self, shown: bool) -> None:
        self.steps_label.setVisible(shown)
        if shown and self.body_scroll is not None:
            QTimer.singleShot(0, self, self._scroll_to_steps)
        self.steps_toggle.setArrowType(Qt.ArrowType.DownArrow if shown else Qt.ArrowType.RightArrow)
        self.steps_toggle.setAccessibleName(words.DIALOG_HIDE_HOW() if shown else words.HOW_A11Y())

    def _scroll_to_steps(self) -> None:
        if self.body_scroll is not None and self.steps_label.isVisible():
            self.body_scroll.ensureWidgetVisible(self.steps_label)

    def _show_files(self, shown: bool) -> None:
        if self.files_list is not None and self.files_toggle is not None:
            self.files_list.setVisible(shown)
            self.files_toggle.setArrowType(
                Qt.ArrowType.DownArrow if shown else Qt.ArrowType.RightArrow
            )

    def _show_more(self, shown: bool) -> None:
        if self.extra_details is not None and self.more_button is not None:
            self.extra_details.setVisible(shown)
            self.more_button.setArrowType(
                Qt.ArrowType.DownArrow if shown else Qt.ArrowType.RightArrow
            )


class StructuredWriteDialog(QDialog):
    """The modal confirmation: the panel in a dialog that only Ctrl+Enter or a click confirms.

    0.8.65: the dialog takes its width first (the design's 900 px, at least 720, within the
    screen), then the height its content needs at that width, within 85 % of the screen. Before,
    it took its size from a hint measured at a narrow wrap width, which left 51-57 px empty above
    the title, and its 640 px cut off the After values. The Plex line of Needs care follows
    Settings (an automatic Plex sync after writes), and the writing time is read from the journal
    off the window's thread (``apply_summary.write_pace_seconds``)."""

    def __init__(self, spec: WriteConfirmationSpec, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.spec = spec
        self.setObjectName("writeConfirmationDialog")
        self.setWindowTitle(spec.title)
        self.setModal(True)
        window = parent.window() if parent is not None else None
        settings = getattr(window, "_user_settings", None)
        plex = bool(
            getattr(settings, "plex_enabled", False)
            and getattr(settings, "plex_sync_mode", "") == "automatic"
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.panel = WriteConfirmationPanel(spec, self, scroll_body=True, plex_after_write=plex)
        layout.addWidget(self.panel)
        self.panel.cancel_button.clicked.connect(self.reject)
        if spec.revise is not None:
            self.panel.revise_button.clicked.connect(self.reject)
            self.panel.revise_button.clicked.connect(spec.revise)
        self.panel.confirm_button.clicked.connect(self.accept)
        self._shortcuts = []
        for sequence in CONFIRM_KEYS:
            shortcut = QShortcut(QKeySequence(sequence), self)
            shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
            shortcut.activated.connect(self._confirm_from_keyboard)
            self._shortcuts.append(shortcut)
        self._pace_runner: TaskRunner | None = None
        # A worker still counting when the dialog is deleted is released first (never a
        # running QThread deleted with its window).
        self._guard = DestructionGuard(self, self._release_threads)
        self._parent = parent
        # 0.9.9: once the list is laid out; measured at once, the window of a list of more than
        # 400 changes stayed as low as before its rows came, and none could be read.
        self._grow = deferred_layout_timer(self, self._grow_to_content)
        self.panel.summary_shown.connect(self._grow.start)
        factory = getattr(window, "_session_factory", None)
        if spec.kind == "write" and factory is not None:
            self._read_pace(factory)
        self.resize(*self._wanted_size(parent))

    def _wanted_size(self, parent: QWidget | None) -> tuple[int, int]:
        available = screen_geometry(self, parent)
        cards = self.spec.removal_cards
        width = (900 if cards.groups > 1 else 860) if cards else DIALOG_WIDTH
        review = self.panel.cover_review
        content = review.widget() if review is not None else None
        if review is not None and content is not None and self.panel.candidate_cards:
            # 0.8.19: wide enough for a tied album's pictures side by side (a scroll area does not
            # ask for its content's width), within the screen.
            body = content.sizeHint().width() + review.verticalScrollBar().sizeHint().width()
            width = max(width, body + 2 * 24 + 8)
            width = min(width, 1080)
        if available is not None:
            width = min(width, int(available.width() * 0.95))
        width = max(min(DIALOG_MIN_WIDTH, available.width() if available else width), width)
        height = self.panel.height_for_width(width)
        if available is not None:
            # 0.8.62: never larger than the screen allows: the part above the footer scrolls.
            height = min(height, int(available.height() * 0.85))
        if parent is not None and parent.window().isVisible():
            height = min(height, max(320, parent.window().height() - 56))
        return width, height

    def _grow_to_content(self) -> None:
        """A summary counted after the window opened: grow to its height (within the screen),
        around the middle, so the buttons stay on the screen."""

        _width, height = self._wanted_size(self._parent)
        grown = height - self.height()
        if grown <= 0:
            return
        self.resize(self.width(), height)
        available = screen_geometry(self, self._parent)
        top = self.y() - grown // 2
        self.move(self.x(), top if available is None else max(available.top(), top))

    def _read_pace(self, factory: Callable[[], object]) -> None:
        database = _database_key(factory)
        cached = _cached_pace(database)
        if cached is not _NO_PACE:
            self.panel.set_write_pace(cached)  # type: ignore[arg-type]
            return
        runner = TaskRunner(self)
        runner.succeeded.connect(lambda _phase, pace: self._pace_read(database, pace))
        runner.failed.connect(lambda _phase, _message: None)
        runner.start("pace", lambda _progress: write_pace_seconds(factory))
        self._pace_runner = runner

    def _pace_read(self, database: str, pace: object) -> None:
        value = pace if isinstance(pace, float) else None
        _remember_pace(database, value)
        self.panel.set_write_pace(value)

    def _confirm_from_keyboard(self) -> None:
        if self.panel.confirm_button.isEnabled():
            self.accept()

    def done(self, result: int) -> None:
        self.panel.stop_deferred()
        if self._pace_runner is not None:
            self._pace_runner.close(wait_ms=0)
        super().done(result)

    def _release_threads(self) -> None:
        self.panel.stop_deferred()
        release_threads_before_destruction(self, wait_ms=0)


def screen_geometry(dialog: QWidget, parent: QWidget | None) -> QRect | None:
    """The available part of the screen the confirmation opens on (tests stand in a 1366 x 768
    screen here; the offscreen platform's is 800 x 600)."""

    screen = dialog.screen() if parent is None else parent.screen()
    return screen.availableGeometry() if screen is not None else None


# 0.8.65: the pace read once is reused for a minute (a confirmation opens often in a session),
# for the database it was read from: a process that opens another database (a test, a second
# library) reads that one's own pace, and "no estimate" for one is not the other's.
_NO_PACE: Final = object()
_PACE_LIFETIME_S: Final = 60.0
_pace_cache: dict[str, tuple[float, float | None]] = {}


def _database_key(factory: Callable[[], object]) -> str:
    """The database a session factory opens: its file, or the factory itself (in memory)."""

    from beatneat.db.engine import database_path_of

    try:
        path = database_path_of(factory)  # type: ignore[arg-type]
    except Exception:  # an unusual factory: keyed by itself
        path = None
    return str(path) if path is not None else f"factory:{id(factory)}"


def _cached_pace(database: str) -> float | object | None:
    import time

    cached = _pace_cache.get(database)
    if cached is not None and time.monotonic() - cached[0] < _PACE_LIFETIME_S:
        return cached[1]
    return _NO_PACE


def _remember_pace(database: str, pace: float | None) -> None:
    import time

    _pace_cache[database] = (time.monotonic(), pace)


def _picture_label(picture: CoverPicture | None, side: int, name: str) -> QLabel:
    """A square picture of ``side`` logical pixels (high-DPI safe), or its words."""

    label = QLabel()
    label.setObjectName(name)
    label.setFixedSize(side, side)
    label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    # 0.8.65: decoded without the interpreter lock in Qt's image locks (ui/image_decode).
    pixmap = (
        QPixmap.fromImage(decode_image(picture.data))
        if picture is not None and picture.data
        else QPixmap()
    )
    if not pixmap.isNull():
        ratio = max(1.0, label.devicePixelRatioF())
        target = max(1, round(side * ratio))
        scaled = pixmap.scaled(
            QSize(target, target),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        scaled.setDevicePixelRatio(ratio)
        label.setPixmap(scaled)
    else:
        label.setText("No cover" if picture is None or not picture.data else "Not drawn")
        label.setWordWrap(True)
    if picture is not None:
        label.setToolTip(picture.tooltip or picture.caption)
    return label


def confirm_write(
    parent: QWidget,
    spec: WriteConfirmationSpec | WriteDialogSpec,
    *,
    on_choice: Callable[[bool], None] | None = None,
    on_preview_again: Callable[[frozenset[str]], None] | None = None,
) -> bool:
    """Ask once; True when the user pressed the write button (or Ctrl+Enter). ``on_choice`` then
    gets whether the optional choice was ticked. After a changed preview choice nothing is written:
    ``on_preview_again`` gets the keys of those that are ticked, and the caller shows a new
    preview."""

    if window_closing(parent):
        return False
    structured = spec_from_legacy(spec) if isinstance(spec, WriteDialogSpec) else spec
    if not structured.required_acknowledgement and QMessageBox.question is not _ORIGINAL_QUESTION:
        # Lightweight test adapters answer for the dialog.
        answer = show_notice(
            "question",
            parent,
            structured.title,
            structured.plain_text(),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes
    dialog = StructuredWriteDialog(structured, parent)
    try:
        confirmed = accepted(dialog)
        if confirmed and dialog.panel.wants_new_preview:
            if on_preview_again is not None:
                boxes = dialog.panel.preview_boxes
                on_preview_again(frozenset(key for key, box in boxes.items() if box.isChecked()))
            return False
        option = dialog.panel.option_box
        if confirmed and on_choice is not None and option is not None:
            on_choice(option.isChecked())
        return confirmed
    finally:
        # 0.8.65: the dialog goes once answered (before, each stayed hidden under its parent,
        # with its rows, until the window closed).
        dialog.deleteLater()


def confirm_cover_picks(parent: QWidget, spec: WriteConfirmationSpec) -> CoverDecision | None:
    """Ask once for a pre-reviewed cover write with tied albums (0.8.19): the checked
    keys and the picks, or None when cancelled.

    The test adapters answering ``QMessageBox.question`` choose the spec's defaults and pick
    nothing (a tied album is skipped)."""

    if QMessageBox.question is not _ORIGINAL_QUESTION:
        answer = show_notice(
            "question",
            parent,
            spec.title,
            spec.plain_text(),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return None
        return CoverDecision(spec.default_keys())
    dialog = StructuredWriteDialog(spec, parent)
    if not accepted(dialog):
        return None
    return CoverDecision(dialog.panel.chosen_keys(), dialog.panel.chosen_picks())


def confirm_cover_choices(parent: QWidget, spec: WriteConfirmationSpec) -> frozenset[str] | None:
    """Ask once for a pre-reviewed cover write: the checked keys, or None when cancelled.

    The test adapters answering ``QMessageBox.question`` choose the spec's defaults."""

    if QMessageBox.question is not _ORIGINAL_QUESTION:
        answer = show_notice(
            "question",
            parent,
            spec.title,
            spec.plain_text(),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return spec.default_keys() if answer == QMessageBox.StandardButton.Yes else None
    dialog = StructuredWriteDialog(spec, parent)
    if not accepted(dialog):
        return None
    return dialog.panel.chosen_keys()


# The tour's example confirmation (``ui/tour_steps.py``): clearly an example, never pressed.
SAMPLE_CONFIRMATION: Final = WriteConfirmationSpec(
    title="Example: Apply 2 changes",
    summary=(
        "Tags change in 2 files and 1 file moves to its album folder. Each file is backed up "
        "and verified first, and Activity can undo the whole batch."
    ),
    rows=(
        ChangeRow("Afterglow · Neon Atlas", "Album", "Summer Drive Hits Vol. 3", "Afterglow"),
        ChangeRow("Afterglow · Neon Atlas", "Location", "Various Artists", "Neon Atlas"),
        ChangeRow("Back Roads · The Copper Foxes", "Album date", "2003", "1978"),
    ),
    steps=(
        "Check each file is exactly as it was when you approved it.",
        "Back up each file and verify the copy.",
        "Write the new tags into a copy and verify it.",
        "Put the verified copy in place.",
        "Record the batch in Activity so Undo can restore it.",
    ),
    problems=("1 left out: Estuary changed on disk after you approved it.",),
    unchanged=("titles", "artists", "audio"),
    confirm_label="Apply 2 changes",
)


__all__ = [
    "CONFIRM_KEYS",
    "EMPTY_VALUE",
    "SAMPLE_CONFIRMATION",
    "ChangeRow",
    "ConfirmationCredit",
    "CoverCandidateOption",
    "CoverChoice",
    "CoverDecision",
    "CoverPicture",
    "CoverSection",
    "StructuredWriteDialog",
    "WriteConfirmationPanel",
    "WriteConfirmationSpec",
    "change_count_title",
    "confirm_cover_choices",
    "confirm_cover_picks",
    "confirm_write",
    "spec_from_legacy",
]
