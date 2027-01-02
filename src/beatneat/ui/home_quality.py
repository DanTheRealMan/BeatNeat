"""Library quality's lines under Changes per week (0.8.59): Needs you, then All good.

The layout groups the lines Home has shown since 0.8.6 in
two parts instead of one even list:

* **Needs you**: each check that found something, as a row with its icon, a plain label and a
  count chip, an indented detail and its action at the right. Damaged files come first (a red
  icon and a solid red count); the rest need a look (a red-outline count). The heading counts
  the rows and carries the snapshot time. With none, one quiet line says nothing below needs you.
* **All good**: each check that ran and found nothing, folded into one line of green chips.
  A chip opens the same place as its action and its tooltip says what was checked; **Show N**
  unfolds them into rows with their details (0.8.59: remembered across restarts as
  interface state, ``ui/home_interface_state.py``). A check
  without a result yet (the recovery folder not measured, albums still being read) shows a grey
  chip instead of a green one; a check that could not run, or that does not apply (Plex off,
  retries off), shows nothing, as before.

Nothing is lost: every line keeps its words (each row's tooltip and accessible name), its numbers
and its action. Only Shorten names is amber, with the pencil, because it previews a rename of
files; every other action opens a place and is the usual quiet indigo.

The facts arrive as Home's words ("2 files have paths too long to write", ``None`` for nothing to
say) from the background read; the ``*_item`` functions turn them into a :class:`QualityItem`
(no I/O, so they are safe on the GUI thread and unit-tested on their own).
"""

from __future__ import annotations

import re
from collections.abc import Generator
from dataclasses import dataclass, replace
from itertools import pairwise
from typing import Final, Literal

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QKeyEvent, QMouseEvent, QPainter, QPainterPath, QPaintEvent, QPen
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLayoutItem,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from beatneat.messages import viewing_draft
from beatneat.ui import messages_home as home_words
from beatneat.ui import review_messages as msg
from beatneat.ui.action_icons import NO_ACTION_ICON, set_action_icon
from beatneat.ui.deferred_layout import deferred_layout_timer
from beatneat.ui.design_system import GlyphLabel
from beatneat.ui.layout_items import layout_widgets
from beatneat.ui.widget_paint import widget_painter

State = Literal["damaged", "needs", "ok", "unknown", "hidden"]
NEEDS_STATES: Final = frozenset({"damaged", "needs"})
GOOD_STATES: Final = frozenset({"ok", "unknown"})


@dataclass(frozen=True, slots=True)
class QualitySpec:
    """One check's fixed parts: its row, chip and action."""

    key: str
    row_name: str
    chip_name: str
    healthy: str  # the chip's and the healthy row's label ("Paths")
    icon: str  # the row's glyph while it needs you
    action: str
    button_name: str
    accessible: str
    tooltip: str
    writes: bool = False  # the action previews a change to files: amber, with the pencil


@dataclass(frozen=True, slots=True)
class QualityItem:
    """What one check says now. ``text`` is the line in Home's words (the row's tooltip and
    accessible name); ``title``, ``count`` and ``detail`` are the row's parts."""

    state: State = "hidden"
    text: str = ""
    title: str = ""
    count: int | None = None
    detail: str = ""
    checkup_age: str = ""
    # What the chip says after its name (0.9.9): a number that is open is on the screen.
    note: str = ""


SPECS: Final[dict[str, QualitySpec]] = {
    spec.key: spec
    for spec in (
        QualitySpec(
            "checkup",
            "homeCheckupLine",
            "homeCheckupChip",
            "Check-up",
            "checkup",
            "Open the check-up",
            "homeOpenCheckupButton",
            "Open the Library check-up",
            "Open the saved Library check-up results in Tools.",
        ),
        QualitySpec(
            "albums",
            "homeAlbumsLine",
            "homeAlbumCoversChip",
            "Album covers",
            "cover",
            "Open Albums",
            "homeOpenAlbumsButton",
            "Open Albums on Needs attention",
            "Open Library's Albums view on Needs attention: the albums whose covers need you.",
        ),
        QualitySpec(
            "paths",
            "homePathsLine",
            "homePathsChip",
            "Paths",
            "paths",
            "Shorten names",
            "homeShortenNamesButton",
            "Shorten the names of files whose path is too long",
            msg.HOME_SHORTEN_TIP.text,
            writes=True,
        ),
        QualitySpec(
            "retry",
            "homeFingerprintRetryLine",
            "homeFingerprintsChip",
            "Fingerprints",
            "fingerprint",
            "Preview retry…",
            "homeRetryFingerprintsButton",
            "Preview fingerprinting these files again",
            "Fingerprint exactly these files again with today's fingerprint tools (Pause, "
            "Continue and Cancel in the activity strip); each file that still fails says why.",
        ),
        QualitySpec(
            "unreadable",
            "homeUnreadableLine",
            "homeReadableFilesChip",
            "Readable files",
            "unreadable",
            "Show files",
            "homeShowUnreadableButton",
            "Show the files BeatNeat can't read",
            "Open the list of files whose audio can't be read, each with why and its readable "
            "copy; remove the ones you have another copy of (recoverable), or replace their "
            "audio from a backup.",
        ),
        QualitySpec(
            "decode",
            "homeDecodeVerifyLine",
            "homeDecodeCheckChip",
            "Full decode check",
            "decode",
            "Show files",
            "homeShowDecodeVerifyButton",
            "Show the files the full decode check found damaged",
            "Open the Full decode check: each damaged file with what the decode found, and "
            "Replace from backup for a damaged MP3 or FLAC.",
        ),
        QualitySpec(
            "splits",
            "homePlexSplitsLine",
            "homePlexAlbumsChip",
            "Plex albums",
            "splits",
            "Open Duplicate albums",
            "homeOpenDuplicateAlbumsButton",
            "Open Duplicate albums to merge the split albums",
            "Open Tools > Plex > Duplicate albums: each folder's album Plex split is merged into "
            "one after you confirm.",
        ),
        QualitySpec(
            "recovery",
            "homeRecoveryLine",
            "homeRecoveryChip",
            "Recovery folder",
            "check",
            "Open Settings",
            "homeOpenRecoverySettingsButton",
            "Open the recovery folder's settings",
            "Open Settings > Backups and recovery at Current backup usage: the recovery folder is "
            "measured again there in the background when a write may have changed it.",
        ),
    )
}


def _display_spec(spec: QualitySpec) -> QualitySpec:
    if not viewing_draft():
        return spec
    labels = {
        "checkup": (
            msg.HOME_CHECKUP,
            msg.HOME_OPEN_CHECKUP,
            msg.HOME_CHECKUP_ACTION,
            msg.HOME_CHECKUP_TIP,
        ),
        "albums": (msg.HOME_COVERS, msg.HOME_ALBUMS, msg.HOME_ALBUMS_ACTION, msg.HOME_ALBUMS_TIP),
        "paths": (msg.HOME_PATHS, msg.HOME_SHORTEN, msg.HOME_SHORTEN_ACTION, msg.HOME_SHORTEN_TIP),
        "retry": (
            msg.HOME_FINGERPRINTS,
            msg.HOME_RETRY_PREVIEW,
            msg.HOME_RETRY_ACTION,
            msg.HOME_RETRY_TIP,
        ),
        "unreadable": (
            msg.HOME_READABLE,
            msg.HOME_SHOW_FILES,
            msg.HOME_READABLE_ACTION,
            msg.HOME_READABLE_TIP,
        ),
        "decode": (
            msg.HOME_DECODE,
            msg.HOME_SHOW_FILES,
            msg.HOME_DECODE_ACTION,
            msg.HOME_DECODE_TIP,
        ),
        "splits": (
            msg.HOME_PLEX_ALBUMS,
            msg.HOME_DUPLICATE_ALBUMS,
            msg.HOME_SPLIT_ACTION,
            msg.HOME_SPLIT_TIP,
        ),
        "recovery": (
            msg.HOME_RECOVERY,
            msg.HOME_OPEN_SETTINGS,
            msg.HOME_RECOVERY_ACTION,
            msg.HOME_RECOVERY_TIP,
        ),
    }
    healthy, action, accessible, tooltip = labels[spec.key]
    return replace(
        spec, healthy=healthy(), action=action(), accessible=accessible(), tooltip=tooltip()
    )


# Damaged files first, then what needs a look (the board's order).
NEEDS_ORDER: Final = ("decode", "unreadable", "checkup", "albums", "paths", "retry", "splits")
GOOD_ORDER: Final = (
    "checkup",
    "albums",
    "paths",
    "retry",
    "unreadable",
    "decode",
    "splits",
    "recovery",
)

# A quiet button's words start this far inside it (the theme's 12 px padding and 1 px border).
_BUTTON_TEXT_INSET: Final = 13
_COUNT = re.compile(r"^(\d[\d,]*)\b")
_TRAILING_NOTE = re.compile(r"^(.*\S) \((.+)\)$")
_MEASURED = re.compile(r"^Recovery folder: \d[\d,]* files? · ")
_RECOVERY_PREFIX = "Recovery folder: "


def leading_count(text: str) -> int | None:
    """The number a line starts with ("1,204 findings" -> 1204), or None."""

    match = _COUNT.match(text.strip())
    return int(match.group(1).replace(",", "")) if match else None


def _trailing_note(text: str) -> tuple[str, str]:
    """A line and its closing note in brackets: ("61 files … can't read", "24 copy-protected")."""

    match = _TRAILING_NOTE.match(text.strip())
    return (match.group(1), match.group(2)) if match else (text.strip(), "")


def _lower_first(text: str) -> str:
    return text[:1].lower() + text[1:]


def checkup_item(text: str | None, *, clear: bool = True) -> QualityItem:
    """The check-up line ("38 findings · 2 days ago · Genres, 14"); None before any check-up.
    ``clear`` (0.9.9): without findings, whether every check covered everything."""

    if not text:
        return QualityItem()
    parts = text.split(" · ")
    count = leading_count(parts[0])
    age = _lower_first(parts[1]) if len(parts) > 1 else ""
    largest = " · ".join(parts[2:])
    if count == 0:
        said = msg.HOME_NO_FINDINGS if clear else msg.TOOLS_LIST_FOUND_SO_FAR
        detail = said() + (" · " + msg.HOME_CHECKED(age=age) if age else "")
        if not clear:
            return QualityItem("unknown", text, detail=detail)
        return QualityItem("ok", text, msg.HOME_FINDINGS(), 0, detail, checkup_age=age)
    if count is None:
        return QualityItem("needs", text, text)
    words = [msg.HOME_CHECKED(age=age).capitalize()] if age else []
    if largest:
        name, _comma, number = largest.rpartition(", ")
        words.append(msg.HOME_MOST(name=name, amount=number) if name and number else largest)
    return QualityItem("needs", text, msg.HOME_FINDINGS(), count, " · ".join(words))


def albums_item(text: str, counts: tuple[int, int, int] | None = None) -> QualityItem:
    """The albums line ("794 albums have no cover"), with the album index's counts (albums with
    no cover, with some tracks missing one, all) when Home has them."""

    original = text
    if counts is not None:
        no_cover, some, total = counts
        if viewing_draft():
            if not total:
                text = msg.HOME_NO_ALBUMS()
            elif no_cover:
                text = msg.HOME_MISSING_ALL(n=no_cover)
            elif some:
                text = msg.HOME_MISSING_SOME(n=some)
            else:
                text = msg.HOME_COVERED(albums=msg.HOME_ALBUM_COUNT(n=total))
        if total == 0:
            return QualityItem("unknown", text, detail=text)
        if no_cover:
            words = []
            if some:
                words.append(msg.HOME_SOME_MISSING(n=some))
            words.append(msg.HOME_ALBUM_COUNT(n=total))
            return QualityItem("needs", text, msg.HOME_NO_COVER(), no_cover, " · ".join(words))
        if some:
            title = msg.HOME_MISSING_COVER()
            return QualityItem("needs", text, title, some, msg.HOME_ALBUM_COUNT(n=total))
        return QualityItem("ok", text, detail=text)
    count = leading_count(original)
    if count is None:
        state: State = "ok" if original.startswith("Every album") else "unknown"
        if original == msg.HOME_READING_ALBUMS.text:
            text = msg.HOME_READING_ALBUMS()
        return QualityItem(state, text, detail=text)
    if "tracks without a cover" in original:
        return QualityItem("needs", text, msg.HOME_MISSING_COVER(), count)
    return QualityItem("needs", text, msg.HOME_NO_COVER(), count)


def paths_item(text: str | None, *, checked: bool = False) -> QualityItem:
    """The paths line ("2 files have paths too long to write"); ``checked`` when the check ran
    (so no line means no such file)."""

    if text:
        detail = msg.HOME_PATH_PREVIEW()
        return QualityItem("needs", text, msg.HOME_LONG_PATH(), leading_count(text), detail)
    if checked:
        return QualityItem("ok", detail=msg.HOME_NO_LONG())
    return QualityItem()


def retry_item(text: str | None, *, checked: bool = False) -> QualityItem:
    """The older fingerprint failures ("210 files failed to fingerprint on an older version of
    BeatNeat"); ``checked`` when they were counted and retries are on."""

    if text:
        title = msg.HOME_RETRY_TITLE()
        detail = msg.HOME_RETRY_DETAIL()
        return QualityItem("needs", text, title, leading_count(text), detail)
    if checked:
        return QualityItem("ok", detail=msg.HOME_RETRY_CLEAR())
    return QualityItem()


def unreadable_item(
    text: str | None, *, checked: bool = False, detail: str = "", left: str = ""
) -> QualityItem:
    """The unreadable files ("61 files BeatNeat can't read (24 copy-protected)"), with each
    kind's count when Home has them ("24 copy-protected (DRM) · 21 all zeros"). ``left`` (0.9.9):
    how many files nobody could read yet ("2 not checked"); then nothing says there are none."""

    if text:
        _line, note = _trailing_note(text)
        title = msg.HOME_UNREADABLE()
        said = " · ".join(filter(None, (detail or note, left)))
        return QualityItem("damaged", text, title, leading_count(text), said)
    if checked and left:
        said = f"{msg.TOOLS_LIST_FOUND_SO_FAR()} · {left}"
        return QualityItem("unknown", detail=said, note=left)
    if checked:
        return QualityItem("ok", detail=msg.HOME_NO_UNREADABLE())
    return QualityItem()


def decode_item(
    text: str | None,
    *,
    checked: bool = False,
    glitches: int = 0,
    verified: int = 0,
    in_scope: int = 0,
) -> QualityItem:
    """The full decode check ("12 files failed the full decode check (3 can't be decoded)");
    ``checked`` when the check has results (so no line means nothing failed). 0.8.64:
    ``glitches``, the files that play with glitches (the music jumps where MPEG frames are
    missing or damaged): information, so they need a look but are never counted as damaged;
    ``verified`` of ``in_scope`` files, the results window's numbers, said under All good."""

    glitch_words = ""
    if glitches:
        glitch_words = msg.HOME_GLITCH_COUNT(n=glitches)
    if text:
        line, note = _trailing_note(text)
        failed = leading_count(line)
        undecodable = leading_count(note) if note else 0
        words = [note] if note else []
        if viewing_draft() and undecodable and "can't be decoded" in note:
            words = [msg.HOME_BAD_AUDIO(n=undecodable)]
        if failed is not None and undecodable is not None and failed > undecodable:
            damaged = failed - undecodable
            words.append(msg.HOME_DAMAGED_AUDIO(n=damaged))
        if glitches:
            words.append(glitch_words)
        title = msg.HOME_FAILED_DECODE()
        return QualityItem("damaged", text, title, failed, " · ".join(words))
    if glitches:
        line = f"{glitches:,} {'file plays' if glitches == 1 else 'files play'} with glitches"
        detail = msg.HOME_GLITCHES_DETAIL()
        return QualityItem("needs", line, msg.HOME_GLITCHES(), glitches, detail)
    if checked:
        detail = msg.HOME_NO_DECODE_FAILED()
        if in_scope:
            note = msg.HOME_VERIFIED_COUNT(count=verified, total=in_scope)
            if verified < in_scope:
                return QualityItem("unknown", detail=note, note=note)
            detail += " · " + note
        return QualityItem("ok", detail=detail)
    return QualityItem()


def splits_item(text: str | None, *, checked: bool = False) -> QualityItem:
    """The albums Plex split after writes ("3 albums are split in Plex after BeatNeat's
    writes"); ``checked`` when Plex is set up and such splits are merged or listed."""

    if text:
        title = msg.HOME_SPLIT()
        detail = msg.HOME_SPLIT_DETAIL()
        return QualityItem("needs", text, title, leading_count(text), detail)
    if checked:
        return QualityItem("ok", detail=msg.HOME_NO_SPLIT())
    return QualityItem()


def recovery_item(text: str | None) -> QualityItem:
    """The recovery folder ("Recovery folder: 31,204 files · 182.4 GiB · … · measured 12 min
    ago"); it never needs you here, and it is grey until it has been measured."""

    if not text:
        return QualityItem()
    words = text.removeprefix(_RECOVERY_PREFIX)
    state: State = "ok" if _MEASURED.match(text) else "unknown"
    return QualityItem(state, text, detail=words[:1].upper() + words[1:])


# -- glyphs ----------------------------------------------------------------------------------


def paint_quality_glyph(painter: QPainter, key: str, box: QRectF) -> None:
    """One row glyph (the board's 24-unit drawings) in ``box``, in the painter's pen colour."""

    side = min(box.width(), box.height())
    scale = side / 24.0
    left = box.left() + (box.width() - side) / 2
    top = box.top() + (box.height() - side) / 2

    def q(x: float, y: float) -> QPointF:
        return QPointF(left + x * scale, top + y * scale)

    def r(x: float, y: float, width: float, height: float) -> QRectF:
        return QRectF(left + x * scale, top + y * scale, width * scale, height * scale)

    def lines(*points: tuple[float, float]) -> None:
        path = QPainterPath(q(*points[0]))
        for point in points[1:]:
            path.lineTo(q(*point))
        painter.drawPath(path)

    painter.setBrush(Qt.BrushStyle.NoBrush)
    if key == "unreadable":  # a page with a folded corner and a cross
        page = QPainterPath(q(14, 3.5))
        page.lineTo(q(7.5, 3.5))
        page.quadTo(q(5.5, 3.5), q(5.5, 5.5))
        page.lineTo(q(5.5, 18.5))
        page.quadTo(q(5.5, 20.5), q(7.5, 20.5))
        page.lineTo(q(16.5, 20.5))
        page.quadTo(q(18.5, 20.5), q(18.5, 18.5))
        page.lineTo(q(18.5, 8))
        page.closeSubpath()
        painter.drawPath(page)
        lines((14, 3.5), (14, 8), (18.5, 8))
        lines((10, 12.5), (14, 16.5))
        lines((14, 12.5), (10, 16.5))
    elif key == "checkup":  # a clipboard with a tick
        painter.drawRoundedRect(r(5, 4.5, 14, 16), 2 * scale, 2 * scale)
        painter.drawRect(r(9.5, 3.5, 5, 3))
        lines((9, 13), (11, 15), (15, 11))
    elif key == "cover":  # a picture
        painter.drawRoundedRect(r(3.5, 4.5, 17, 15), 2 * scale, 2 * scale)
        painter.drawEllipse(q(9, 10), 1.8 * scale, 1.8 * scale)
        lines((20.5, 15.5), (16, 11), (7, 19.5))
    elif key == "paths":  # scissors
        painter.drawEllipse(q(6.5, 7), 2.5 * scale, 2.5 * scale)
        painter.drawEllipse(q(6.5, 17), 2.5 * scale, 2.5 * scale)
        lines((8.6, 8.4), (19.5, 17))
        lines((8.6, 15.6), (19.5, 7))
    elif key == "fingerprint":  # ridges
        outer = QPainterPath(q(6.5, 7.5))
        outer.arcTo(r(5, 5, 14, 14), 140.7, -140.7)
        outer.lineTo(q(19, 13))
        painter.drawPath(outer)
        side_ridge = QPainterPath(q(5, 11.5))
        side_ridge.lineTo(q(5, 13))
        side_ridge.cubicTo(q(5, 14.6), q(4.7, 16), q(4, 17))
        painter.drawPath(side_ridge)
        inner = QPainterPath(q(9, 20))
        inner.cubicTo(q(9.8, 18.2), q(10.5, 16), q(10.5, 13))
        inner.arcTo(r(10.5, 11.5, 3, 3), 180, -180)
        inner.cubicTo(q(13.5, 16.3), q(12.9, 18.9), q(11.9, 21))
        painter.drawPath(inner)
        middle = QPainterPath(q(8, 13))
        middle.arcTo(r(8, 9, 8, 8), 180, -180)
        middle.cubicTo(q(16, 15.3), q(15.7, 17.3), q(15.2, 19))
        painter.drawPath(middle)
    elif key == "decode":  # a waveform and a cross
        lines((3, 12), (6, 12), (8, 7), (11, 17), (13, 12))
        lines((15.5, 9.5), (20.5, 14.5))
        lines((20.5, 9.5), (15.5, 14.5))
    elif key == "splits":  # two overlapping circles
        painter.drawEllipse(q(9, 12), 5.5 * scale, 5.5 * scale)
        painter.drawEllipse(q(15, 12), 5.5 * scale, 5.5 * scale)
    elif key == "check":
        lines((5, 12.5), (9.5, 17), (19, 7.5))
    elif key == "circle":
        painter.drawEllipse(q(12, 12), 6.5 * scale, 6.5 * scale)


class QualityIcon(QLabel):
    """A row's glyph, painted in the label's text colour (the theme's QSS ``color`` for its
    ``tone``), sized from the font so it follows the Text size."""

    def __init__(self, key: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("homeQualityIcon")
        self._key = key
        self._fit_timer = deferred_layout_timer(self, self._fit)
        self._fit()

    @property
    def key(self) -> str:
        return self._key

    def set_key(self, key: str) -> None:
        if key != self._key:
            self._key = key
            self.update()

    def _fit(self) -> None:
        side = max(14, round(self.fontMetrics().height() * 0.9))
        if self.minimumWidth() != side:
            self.setFixedSize(side, side)

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() in {QEvent.Type.FontChange, QEvent.Type.StyleChange}:
            self._fit_timer.start()

    def paintEvent(self, event: QPaintEvent) -> None:
        with widget_painter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            side = float(self.width())
            pen = QPen(self.palette().color(self.foregroundRole()), max(1.25, side * 0.09))
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            paint_quality_glyph(painter, self._key, QRectF(0.5, 0.5, side - 1, side - 1))


class _Title(QLabel):
    """A row's label: as wide as its words on one line when the row has room (its count chip
    follows right after it), wrapping only when it has not."""

    def sizeHint(self) -> QSize:
        hint = super().sizeHint()
        margins = self.contentsMargins()
        width = (
            self.fontMetrics().horizontalAdvance(self.text()) + margins.left() + margins.right() + 2
        )
        return QSize(width, max(hint.height(), self.heightForWidth(width)))


def _restyle(widget: QWidget, name: str, value: object) -> None:
    """Set a style property and repolish ``widget`` when it changed."""

    if widget.property(name) != value:
        widget.setProperty(name, value)
        style = widget.style()
        style.unpolish(widget)
        style.polish(widget)
        widget.update()


class QualityRow(QFrame):
    """One check as a row: glyph, label and count, the detail under the label, the action at the
    right (under the detail in a narrow card)."""

    def __init__(self, spec: QualitySpec, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.spec = spec
        self.setObjectName(spec.row_name)
        self.setProperty("qualityRow", True)
        self.setProperty("first", True)
        self._item = QualityItem()
        self._wrap = False
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(12, 8, 0, 8)
        self._grid.setHorizontalSpacing(10)
        self._grid.setVerticalSpacing(1)
        self.icon = QualityIcon(spec.icon, self)
        self.icon.setProperty("tone", "needs")
        self.title = _Title(self)
        self.title.setObjectName("homeQualityTitle")
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        self.title.setWordWrap(True)
        self.count = QLabel(self)
        self.count.setObjectName("homeQualityCount")
        self.count.setProperty("tone", "needs")
        self.count.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.count.hide()
        heading = QHBoxLayout()
        heading.setContentsMargins(0, 0, 0, 0)
        heading.setSpacing(8)
        heading.addWidget(self.title)
        heading.addWidget(self.count, 0, Qt.AlignmentFlag.AlignVCenter)
        heading.addStretch(1)
        self.detail = QLabel(self)
        self.detail.setObjectName("homeQualityDetail")
        self.detail.setTextFormat(Qt.TextFormat.PlainText)
        self.detail.setWordWrap(True)
        self.button = QPushButton(spec.action, self)
        self.button.setObjectName(spec.button_name)
        self.button.setProperty("kind", "quiet")
        self.button.setAccessibleName(spec.accessible)
        self.button.setToolTip(spec.tooltip)
        if spec.writes:
            # Amber marks only a control that changes files; this one previews a rename.
            self.button.setProperty("writes", True)
            self.button.setProperty("actionIcon", "rename")
            set_action_icon(self.button, "rename", size=14)
        else:
            self.button.setProperty("actionIcon", NO_ACTION_ICON)
        self._grid.addWidget(self.icon, 0, 0, 2, 1, Qt.AlignmentFlag.AlignTop)
        self._grid.addLayout(heading, 0, 1)
        self._grid.addWidget(self.detail, 1, 1)
        self._grid.setColumnStretch(1, 1)
        self._under = QHBoxLayout()
        self._under.setSpacing(0)
        self._under.setContentsMargins(0, 0, 0, 0)
        self._under.addStretch(1)
        self._grid.addLayout(self._under, 2, 0, 1, 2)
        self._place_button()
        self.hide()

    def text(self) -> str:
        """The line in Home's words ("2 files have paths too long to write"), or "" when the
        check has nothing to say."""

        return self._item.text

    @property
    def item(self) -> QualityItem:
        return self._item

    def set_wrap(self, wrap: bool) -> None:
        """Narrow card: the action drops under the detail, in line with the words."""

        if wrap != self._wrap:
            self._wrap = wrap
            self._place_button()

    def _place_button(self) -> None:
        if self._wrap:
            # Under the detail, its words in line with the label's: the button's padding and
            # border (13 px in the theme) sit in the icon's column.
            self._grid.removeWidget(self.button)
            inset = self.icon.width() + self._grid.horizontalSpacing() - _BUTTON_TEXT_INSET
            self._under.setContentsMargins(max(0, inset), 4, 0, 0)
            self._under.insertWidget(0, self.button, 0, Qt.AlignmentFlag.AlignLeft)
        else:
            self._under.removeWidget(self.button)
            self._under.setContentsMargins(0, 0, 0, 0)
            self._grid.addWidget(self.button, 0, 2, 2, 1, Qt.AlignmentFlag.AlignVCenter)

    def show_item(self, item: QualityItem, *, first: bool) -> None:
        self._item = item
        spec = self.spec
        needs = item.state in NEEDS_STATES
        if needs:
            self.title.setText(item.title or item.text)
            self.icon.set_key(spec.icon)
        else:
            self.title.setText(spec.healthy)
            self.icon.set_key("check" if item.state == "ok" else "circle")
        self.title.setToolTip(item.text if item.text and item.text != self.title.text() else "")
        count = item.count if needs else None
        self.count.setText("" if count is None else msg.HOME_NUMBER(value=count))
        self.count.setVisible(count is not None)
        self.detail.setText(item.detail)
        self.detail.setVisible(bool(item.detail))
        _restyle(self.icon, "tone", item.state)
        _restyle(self.count, "tone", item.state)
        _restyle(self, "first", first)
        words = item.text or f"{spec.healthy}: {item.detail}"
        self.setAccessibleName(f"{words}. {spec.action}")


class QualityChip(GlyphLabel):
    """A healthy check folded into a green chip (grey before it has a result). It takes focus
    and emits ``clicked`` on a click, Enter or Space: it opens the check's place."""

    clicked = Signal()

    def __init__(self, spec: QualitySpec, parent: QWidget | None = None) -> None:
        super().__init__("✓", spec.healthy, parent, gap=4)
        self.spec = spec
        self.setObjectName(spec.chip_name)
        self.setProperty("qualityChip", True)
        self.setProperty("state", "ok")
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.hide()

    def show_item(self, item: QualityItem) -> None:
        self.set_glyph("✓" if item.state == "ok" else "○")
        _restyle(self, "state", item.state)
        words = item.detail or item.text
        self.setText(" · ".join(filter(None, (self.spec.healthy, item.note))))
        self.setToolTip(f"{words}\n{self.spec.action}." if words else f"{self.spec.action}.")
        self.setAccessibleName(f"{self.spec.healthy}: {words}. {self.spec.action}")

    def click(self) -> None:
        """Open the check's place, as a click does (a button's ``click``)."""

        if self.isEnabled():
            self.clicked.emit()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(
            event.position().toPoint()
        ):
            self.clicked.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.clicked.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class _ChipFlow(QLayout):
    """The chips, left to right, wrapping onto another line when the card is narrow."""

    def __init__(self, parent: QWidget | None = None, spacing: int = 6) -> None:
        super().__init__(parent)
        self._items: list[QLayoutItem] = []
        self._spacing = spacing

    def addItem(self, item: QLayoutItem) -> None:
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int) -> QLayoutItem | None:
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index: int) -> QLayoutItem | None:
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self) -> Qt.Orientation:
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._arrange(QRect(0, 0, width, 0), apply=False)

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._arrange(rect, apply=True)

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def minimumSize(self) -> QSize:
        size = QSize()
        for item in self._items:
            if not item.isEmpty():
                size = size.expandedTo(item.sizeHint())
        margins = self.contentsMargins()
        return size + QSize(margins.left() + margins.right(), margins.top() + margins.bottom())

    def _arrange(self, rect: QRect, *, apply: bool) -> int:
        margins = self.contentsMargins()
        area = rect.adjusted(margins.left(), margins.top(), -margins.right(), -margins.bottom())
        x, y, line = area.x(), area.y(), 0
        for item in self._items:
            if item.isEmpty():
                continue
            hint = item.sizeHint()
            if x > area.x() and x + hint.width() > area.right() + 1:
                x, y, line = area.x(), y + line + self._spacing, 0
            if apply:
                item.setGeometry(QRect(QPoint(x, y), hint))
            x += hint.width() + self._spacing
            line = max(line, hint.height())
        return y + line - rect.y() + margins.bottom()


def _group_heading(
    name: str, label: str, accessible: str
) -> tuple[QFrame, QHBoxLayout, QLabel, QLabel]:
    heading = QFrame()
    heading.setObjectName(name)
    heading.setProperty("qualityHeading", True)
    heading.setAccessibleName(accessible)
    layout = QHBoxLayout(heading)
    layout.setContentsMargins(0, 12, 0, 2)
    layout.setSpacing(8)
    caption = QLabel(label)
    caption.setObjectName("homeQualityGroupLabel")
    layout.addWidget(caption)
    count = QLabel("0")
    count.setObjectName("homeQualityGroupCount")
    count.setAlignment(Qt.AlignmentFlag.AlignCenter)
    layout.addWidget(count, 0, Qt.AlignmentFlag.AlignVCenter)
    layout.addStretch(1)
    return heading, layout, count, caption


class QualityLines(QWidget):
    """The two groups under the charts: Needs you (rows), then All good (chips or rows)."""

    # The check whose action or chip was used (``SPECS`` key).
    action_requested = Signal(str)
    # Show or Hide details changed the card's height (Home fits Recent activity to it).
    details_toggled = Signal(bool)

    def __init__(self, parent: QWidget | None = None, *, defer_build: bool = False) -> None:
        super().__init__(parent)
        self.setObjectName("homeQualityLines")
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(0)
        self._items: dict[str, QualityItem] = {key: QualityItem() for key in SPECS}
        self._details_open = False
        self._wrap = False
        self._snapshot = ""
        self.rows: dict[str, QualityRow] = {}
        self.chips: dict[str, QualityChip] = {}
        if not defer_build:
            for _ in self.build_widgets():
                pass

    def build_widgets(self) -> Generator[None, None, None]:
        """Build the headings and each check's widgets in separate steps."""

        self.needs_heading, needs_layout, self.needs_count, _ = _group_heading(
            "homeNeedsYouHeading", home_words.LIBRARY_ISSUES().upper(), home_words.LIBRARY_ISSUES()
        )
        self.snapshot_label = QLabel(self.needs_heading)
        self.snapshot_label.setObjectName("homeQualitySnapshot")
        self.snapshot_label.setWordWrap(True)
        self.snapshot_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        needs_layout.addWidget(self.snapshot_label, 0)

        self.empty = QFrame(self)
        self.empty.hide()
        self.empty.setObjectName("homeNeedsYouEmpty")
        empty_layout = QGridLayout(self.empty)
        empty_layout.setContentsMargins(12, 8, 0, 6)
        empty_layout.setHorizontalSpacing(12)
        empty_layout.setVerticalSpacing(0)
        self.empty_icon = GlyphLabel("✓", "", self.empty)
        self.empty_icon.setObjectName("homeNeedsYouEmptyIcon")
        self.empty_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_icon.setFixedSize(28, 28)
        self.empty_title = QLabel(msg.HOME_NONE_BELOW(), self.empty)
        self.empty_title.setObjectName("homeNeedsYouEmptyTitle")
        self.empty_caption = QLabel(self.empty)
        self.empty_caption.setObjectName("homeQualitySnapshot")
        self.empty_caption.setWordWrap(True)
        empty_layout.addWidget(self.empty_icon, 0, 0, 2, 1, Qt.AlignmentFlag.AlignVCenter)
        empty_layout.addWidget(self.empty_title, 0, 1)
        empty_layout.addWidget(self.empty_caption, 1, 1)
        empty_layout.setColumnStretch(1, 1)

        self.good_heading, good_layout, self.good_count, self.good_caption = _group_heading(
            "homeAllGoodHeading", msg.HOME_ALL_GOOD().upper(), msg.HOME_ALL_GOOD()
        )
        self.good_count.setProperty("tone", "ok")
        self.toggle = QPushButton(self.good_heading)
        self.toggle.setObjectName("homeAllGoodToggle")
        self.toggle.setProperty("kind", "quiet")
        self.toggle.setProperty("actionIcon", "caret-down")
        self.toggle.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.toggle.clicked.connect(self.toggle_details)
        set_action_icon(self.toggle, "caret-down", size=14)
        good_layout.addWidget(self.toggle, 0, Qt.AlignmentFlag.AlignVCenter)

        self.chips_box = QWidget(self)
        self.chips_box.setObjectName("homeAllGoodChips")
        self.chips_box.setAccessibleName(msg.HOME_ALL_GOOD())
        self._chip_flow = _ChipFlow(self.chips_box)
        self._chip_flow.setContentsMargins(12, 6, 0, 2)

        # Any height beyond the rows' own stays below them (the rows keep their size).
        self._layout.addStretch(1)
        yield
        for key, spec in SPECS.items():
            row = QualityRow(_display_spec(spec), self)
            row.button.clicked.connect(lambda _checked=False, k=key: self.action_requested.emit(k))
            self.rows[key] = row
            yield
        for key in GOOD_ORDER:
            chip = QualityChip(self.rows[key].spec, self.chips_box)
            chip.clicked.connect(lambda k=key: self.action_requested.emit(k))
            self._chip_flow.addWidget(chip)
            self.chips[key] = chip
            yield
        self._render()

    # -- facts ----------------------------------------------------------------------------

    def item(self, key: str) -> QualityItem:
        return self._items[key]

    def set_item(self, key: str, item: QualityItem) -> None:
        if self._items.get(key) == item:
            return
        self._items[key] = item
        self._render()

    def set_snapshot(self, words: str, tooltip: str = "") -> None:
        """The snapshot time on the Needs you heading ("Snapshot yesterday 9:40 PM")."""

        self._snapshot = words
        self.snapshot_label.setToolTip(tooltip)
        self.empty_caption.setToolTip(tooltip)
        self._render()

    def needs(self) -> tuple[str, ...]:
        """The checks in Needs you, in their order."""

        return tuple(key for key in NEEDS_ORDER if self._items[key].state in NEEDS_STATES)

    def good(self) -> tuple[str, ...]:
        """The checks in All good, in their order."""

        return tuple(key for key in GOOD_ORDER if self._items[key].state in GOOD_STATES)

    # -- the fold and the width -------------------------------------------------------------

    @property
    def details_open(self) -> bool:
        return self._details_open

    def toggle_details(self) -> None:
        self.set_details_open(not self._details_open)

    def set_details_open(self, open_: bool) -> None:
        if open_ != self._details_open:
            self._details_open = open_
            self._render()
            self.details_toggled.emit(open_)

    @property
    def wrapped(self) -> bool:
        return self._wrap

    def set_wrap(self, wrap: bool) -> None:
        if wrap != self._wrap:
            self._wrap = wrap
            for row in self.rows.values():
                row.set_wrap(wrap)

    # -- layout -----------------------------------------------------------------------------

    def _render(self) -> None:
        needs = self.needs()
        good = self.good()
        sequence: list[QWidget] = [self.needs_heading]
        sequence.extend(self.rows[key] for key in needs)
        pending = any(self._items[key].state == "unknown" for key in good)
        if good and not needs and not pending:
            sequence.append(self.empty)
        if good:
            sequence.append(self.good_heading)
            if self._details_open:
                sequence.extend(self.rows[key] for key in good)
            else:
                sequence.append(self.chips_box)
        # Every row keeps its words, folded or not (its text and accessible name).
        firsts = {needs[0] if needs else "", good[0] if good else ""}
        for key, row in self.rows.items():
            row.show_item(self._items[key], first=key in firsts)
        for key, chip in self.chips.items():
            shown = key in good and not self._details_open
            if shown:
                chip.show_item(self._items[key])
            chip.setVisible(shown)
        self._show_headings(len(needs), good, pending=pending)
        placed = set(map(id, sequence))
        for widget in reversed(layout_widgets(self._layout)):
            if id(widget) not in placed:
                self._layout.removeWidget(widget)
                widget.hide()
        for index, widget in enumerate(sequence):
            if self._layout.indexOf(widget) != index:
                self._layout.removeWidget(widget)
                self._layout.insertWidget(index, widget)
            widget.show()
        self._order_focus(needs, good)

    def _order_focus(self, needs: tuple[str, ...], good: tuple[str, ...]) -> None:
        """Tab walks the card as it reads: Needs you's actions, Show, then the chips or rows."""

        chain: list[QWidget] = [self.rows[key].button for key in needs]
        if good:
            chain.append(self.toggle)
            if self._details_open:
                chain.extend(self.rows[key].button for key in good)
            else:
                chain.extend(self.chips[key] for key in good)
        for before, after in pairwise(chain):
            QWidget.setTabOrder(before, after)

    def _show_headings(self, needs: int, good: tuple[str, ...], *, pending: bool) -> None:
        self.needs_count.setText(msg.HOME_NUMBER(value=needs))
        _restyle(self.needs_count, "tone", "needs" if needs else "none")
        self.needs_heading.setAccessibleName(
            f"{home_words.LIBRARY_ISSUES()}: {msg.HOME_NUMBER(value=needs)}"
            + (f". {self._snapshot}" if self._snapshot else "")
        )
        self.snapshot_label.setText(self._snapshot)
        self.snapshot_label.setVisible(bool(needs and self._snapshot))
        checkup = self._items["checkup"]
        age = ""
        if checkup.state == "ok" and checkup.checkup_age:
            age = f"{msg.HOME_CHECKUP().lower()} {checkup.checkup_age}"
        caption = " · ".join(part for part in (self._snapshot, age) if part)
        self.empty_caption.setText(caption)
        self.empty_caption.setVisible(bool(caption))
        self.empty.setAccessibleName(msg.HOME_NONE_BELOW() + (f". {caption}" if caption else ""))
        heading = msg.HOME_OTHER_CHECKS() if pending else msg.HOME_ALL_GOOD()
        self.good_caption.setText(heading.upper())
        _restyle(self.good_count, "tone", "none" if pending else "ok")
        self.good_count.setText(msg.HOME_NUMBER(value=len(good)))
        if self._details_open:
            self.toggle.setText(msg.HOME_HIDE_DETAILS())
            self.toggle.setAccessibleName(msg.HOME_FOLD_HEALTHY())
        else:
            self.toggle.setText(msg.HOME_SHOW(count=len(good)))
            self.toggle.setAccessibleName(msg.HOME_SHOW_HEALTHY(n=len(good)))
        if pending:
            self.toggle.setAccessibleName(f"{heading} · {self.toggle.text()}")
        caret = "caret-up" if self._details_open else "caret-down"
        if self.toggle.property("actionIcon") != caret:
            self.toggle.setProperty("actionIcon", caret)
            set_action_icon(self.toggle, caret, size=14)
        self.good_heading.setAccessibleName(f"{heading}: {msg.HOME_NUMBER(value=len(good))}")


__all__ = [
    "GOOD_ORDER",
    "NEEDS_ORDER",
    "SPECS",
    "QualityChip",
    "QualityIcon",
    "QualityItem",
    "QualityLines",
    "QualityRow",
    "QualitySpec",
    "albums_item",
    "checkup_item",
    "decode_item",
    "leading_count",
    "paint_quality_glyph",
    "paths_item",
    "recovery_item",
    "retry_item",
    "splits_item",
    "unreadable_item",
]
