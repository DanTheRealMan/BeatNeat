"""Theme-aware widgets that render structured documentation blocks.

Every widget takes its colours from the application stylesheet (object names styled in
``theme.py``) or, for rich text and SVG artwork, from the Midnight/Daylight design tokens chosen
by the current palette. Switching theme at runtime therefore re-renders links and diagrams
without rebuilding the workspace.
"""

from __future__ import annotations

import html
import math
import re
import time
from collections.abc import Callable
from functools import cache
from pathlib import Path

from PySide6.QtCore import (
    QByteArray,
    QEvent,
    QPoint,
    QRect,
    QRectF,
    QSignalBlocker,
    QSize,
    Qt,
    QTimer,
    QUrl,
)
from PySide6.QtGui import (
    QContextMenuEvent,
    QGuiApplication,
    QIcon,
    QKeyEvent,
    QKeySequence,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPalette,
    QPixmap,
    QResizeEvent,
    QShowEvent,
    QTextDocument,
    QTextOption,
    QTransform,
    QWheelEvent,
)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractScrollArea,
    QComboBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLayoutItem,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTextEdit,
    QToolButton,
    QVBoxLayout,
    QWidget,
    QWidgetItem,
)

from beatneat.ui.action_icons import icon_key, set_action_icon
from beatneat.ui.documentation_estimates import LineScale, block_lines, paragraph_lines
from beatneat.ui.documentation_model import (
    CollapsibleBlock,
    DocCallout,
    DocCode,
    DocCollapsible,
    DocDiagram,
    DocHeading,
    DocItem,
    DocList,
    DocSettingsLinks,
    DocTable,
    DocText,
    SettingsLink,
)
from beatneat.ui.theme import THEME_TOKENS
from beatneat.ui.widget_paint import widget_painter
from beatneat.ui.window_text import BREAK_MARK, without_break_marks

ASSET_ROOT = Path(__file__).resolve().parents[1] / "assets"
ICON_DIRECTORY = ASSET_ROOT / "icons"
DIAGRAM_DIRECTORY = ASSET_ROOT / "docs"
_INLINE_FIGURE_WIDTH = 720

# Design tokens that documentation SVGs may use. Diagrams are authored in Midnight colours and
# every Midnight value maps one-to-one to its Daylight counterpart.
DIAGRAM_TOKENS: tuple[str, ...] = (
    "bg",
    "sunk",
    "surface",
    "raised",
    "raised2",
    "line",
    "text",
    "text2",
    "muted",
    "accent",
    "accent2",
    "accent_ink",
    "ok",
    "write_text",
    "danger",
    "write_danger",
    "write_danger_text",
)

_HEX_COLOUR = re.compile(r"#[0-9A-Fa-f]{6}\b")
_ICON_TOKEN = re.compile(r"\{icon:([a-z0-9-]+)\}")
_ANCHOR_OPEN = re.compile(r"<a\s+href=")
_CODE_OPEN = re.compile(r"<code>")
# 0.8.x (unreleased, part X): an operation chip, ``<code tone="read|write|review">``.
_CODE_TONE_OPEN = re.compile(r'<code tone="(read|write|review)">')
# A code span or chip and its closing tag, and where a long one may break: after a dot, a
# slash, a backslash or an underscore followed by more of the word.
_CODE_SPAN = re.compile(r'(<code(?: tone="(?:read|write|review)")?>)([^<]*)(</code>)')
_BREAK_AFTER = re.compile(r"([./\\_])(?=[^\s./\\_])")
# Words up to this long never get break marks.
BREAKABLE_LENGTH = 10
# Each chip tone's (background, text) design tokens.
CODE_TONE_TOKENS: dict[str, tuple[str, str]] = {
    "read": ("ok_bg", "ok"),
    "write": ("write_soft", "write_text"),
    "review": ("accent_bg", "accent2"),
}

LinkHandler = Callable[[str], None]


def documentation_theme(widget: QWidget) -> str:
    """Return the design-token family matching the widget's effective palette."""

    text = widget.palette().color(QPalette.ColorRole.WindowText)
    return "midnight" if text.lightnessF() >= 0.5 else "light"


def theme_tokens(widget: QWidget) -> dict[str, str]:
    return THEME_TOKENS[documentation_theme(widget)]


def themed_svg(source: str, theme: str) -> str:
    """Map a Midnight-authored SVG to ``theme`` using the shared design-token vocabulary."""

    if theme == "midnight":
        return source
    midnight = THEME_TOKENS["midnight"]
    target = THEME_TOKENS[theme]
    mapping = {midnight[token].upper(): target[token] for token in DIAGRAM_TOKENS}
    return _HEX_COLOUR.sub(
        lambda match: mapping.get(match.group(0).upper(), match.group(0)), source
    )


@cache
def _diagram_source(asset: str) -> str:
    path = DIAGRAM_DIRECTORY / f"{asset}.svg"
    if not path.is_file():
        raise RuntimeError(f"The packaged {asset} documentation diagram could not be loaded.")
    return path.read_text(encoding="utf-8")


def icon_path(name: str) -> Path:
    path = ICON_DIRECTORY / f"{name}.svg"
    if not path.is_file():
        raise RuntimeError(f"The packaged {name} icon could not be loaded.")
    return path


def navigation_icon(name: str) -> QIcon:
    # 0.8.37 (part UX): loaded once per name (Help's contents asked for 127 icons from 20
    # files on its first open: 49 ms of its 430 ms). A QIcon copy shares the loaded image.
    return QIcon(_navigation_icon(name))


@cache
def _navigation_icon(name: str) -> QIcon:
    icon = QIcon(str(ICON_DIRECTORY / f"{name}.svg"))
    if icon.isNull():
        raise RuntimeError(f"The packaged {name} navigation icon could not be loaded.")
    return icon


def render_rich_text(markup: str, tokens: dict[str, str]) -> str:
    """Resolve application rich-text conventions for one theme."""

    def icon(match: re.Match[str]) -> str:
        # A drive-letter path would parse as a URL scheme; use an explicit file URL. 0.8.62: 16 px
        # on the middle of the line (18 px stood above the words).
        source = html.escape(QUrl.fromLocalFile(str(icon_path(match.group(1)))).toString(), True)
        return f'<img src="{source}" width="16" height="16" style="vertical-align: middle;">'

    text = _ICON_TOKEN.sub(icon, markup)
    text = _ANCHOR_OPEN.sub(
        f'<a style="color: {tokens["accent2"]}; text-decoration: none; font-weight: 600;" href=',
        text,
    )
    # 0.8.x (unreleased, part X): a long name in code (an operation, a path, a file) breaks
    # after its dots, slashes and underscores in a narrow column (plex.playlists.duplicate_
    # removals.repair.preview is 49 characters); a copy leaves the break marks out (RichLabel).
    text = _CODE_SPAN.sub(
        lambda match: match.group(1) + breakable_words(match.group(2)) + match.group(3), text
    )
    text = _CODE_TONE_OPEN.sub(
        lambda match: (
            f'<code style="background-color: {tokens[CODE_TONE_TOKENS[match.group(1)][0]]}; '
            f'color: {tokens[CODE_TONE_TOKENS[match.group(1)][1]]};">'
        ),
        text,
    )
    return _CODE_OPEN.sub(
        f'<code style="background-color: {tokens["raised2"]}; color: {tokens["text"]};">', text
    )


def breakable_words(text: str) -> str:
    """``text`` with a break mark after the dots, slashes and underscores of each word longer
    than ``BREAKABLE_LENGTH`` (display only: copy the original, or ``without_break_marks``)."""

    return " ".join(
        _BREAK_AFTER.sub(lambda match: match.group(1) + BREAK_MARK, word)
        if len(word) > BREAKABLE_LENGTH
        else word
        for word in text.split(" ")
    )


class RichLabel(QLabel):
    """Word-wrapped, selectable rich text whose link and code colours follow the theme.

    0.8.34 (part SC): a theme change renders a label again when it is next painted, not when
    the change reaches it: Help's built guide holds thousands of these, and rendering every one
    on each switch blocked the window for 41-66 s (the synthetic library, the whole guide built).
    A label out of view keeps its old colours until it is scrolled to; ``sync_theme`` renders
    it now.
    """

    def __init__(self, markup: str, object_name: str, on_link: LinkHandler) -> None:
        super().__init__()
        self._markup = markup
        self.setObjectName(object_name)
        self.setWordWrap(True)
        self.setTextFormat(Qt.TextFormat.RichText)
        self.setOpenExternalLinks(False)
        self.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.LinksAccessibleByMouse
            | Qt.TextInteractionFlag.LinksAccessibleByKeyboard
        )
        self.linkActivated.connect(on_link)
        self._rendered_theme = ""
        self._render()
        # 0.8.x (unreleased, part X): long names in code carry break marks (render_rich_text).
        self._breakable = BREAK_MARK in self.text()

    @property
    def markup(self) -> str:
        return self._markup

    def copy_selection(self) -> None:
        """Put the selected words on the clipboard, without the break marks."""

        if self.hasSelectedText():
            QGuiApplication.clipboard().setText(without_break_marks(self.selectedText()))

    def select_all(self) -> None:
        document = QTextDocument()
        document.setHtml(self.text())
        self.setSelection(0, len(document.toPlainText()))

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if self._breakable and event.matches(QKeySequence.StandardKey.Copy):
            self.copy_selection()
            event.accept()
            return
        super().keyPressEvent(event)

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        if not self._breakable:
            super().contextMenuEvent(event)
            return
        menu = QMenu(self)
        menu.setObjectName("documentationTextMenu")
        copy = menu.addAction("Copy")
        copy.setEnabled(self.hasSelectedText())
        copy.triggered.connect(self.copy_selection)
        menu.addAction("Select all").triggered.connect(self.select_all)
        menu.exec(event.globalPos())

    def _render(self) -> None:
        theme = documentation_theme(self)
        if theme == self._rendered_theme:
            return
        self._rendered_theme = theme
        self.setText(render_rich_text(self._markup, THEME_TOKENS[theme]))

    def sync_theme(self) -> None:
        """Render the label for the theme its palette shows now (it renders when painted)."""

        self._render()

    def paintEvent(self, event: QPaintEvent) -> None:
        # 0.8.34 (part SC): a palette or style change repaints the label; only then is it
        # rendered for the new theme (one label in view, not every built one).
        self._render()
        super().paintEvent(event)


class DiagramWidget(QWidget):
    """Draw a packaged figure in logical pixels, painting SVG at the device's resolution."""

    def __init__(self, diagram: DocDiagram, *, inline: bool = True) -> None:
        super().__init__()
        self.setObjectName("documentationDiagram")
        self._diagram = diagram
        self._inline = inline
        self._renderers: dict[str, QSvgRenderer] = {}
        self._raster = (
            QPixmap(str(DIAGRAM_DIRECTORY / diagram.asset))
            if diagram.asset.endswith(".png")
            else None
        )
        self._natural = (
            self._raster.size()
            if self._raster is not None
            else self._renderer("midnight").defaultSize()
        )
        if self._natural.isEmpty():
            raise RuntimeError(f"The {diagram.asset} documentation figure could not be drawn.")
        policy = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(inline)
        self.setSizePolicy(policy)
        self.setAccessibleName(diagram.title)
        self.setAccessibleDescription(diagram.description)
        hint = " Double-click to enlarge." if inline else ""
        self.setToolTip(f"{diagram.title}.{hint}")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus if inline else Qt.FocusPolicy.NoFocus)

    @property
    def asset(self) -> str:
        return self._diagram.asset

    @property
    def natural_size(self) -> QSize:
        return QSize(self._natural)

    def _renderer(self, theme: str) -> QSvgRenderer:
        renderer = self._renderers.get(theme)
        if renderer is None:
            source = themed_svg(_diagram_source(self._diagram.asset), theme)
            renderer = QSvgRenderer(QByteArray(source.encode("utf-8")))
            self._renderers[theme] = renderer
        return renderer

    def _target(self) -> QRectF:
        aspect = self._natural.width() / self._natural.height()
        width = min(self.width(), self.height() * aspect)
        if self._inline:
            width = min(width, self._inline_width(self.width()))
            return QRectF(0.0, 0.0, width, width / aspect)
        height = width / aspect
        return QRectF((self.width() - width) / 2, (self.height() - height) / 2, width, height)

    def _inline_width(self, available: int) -> int:
        return min(available, self._natural.width(), _INLINE_FIGURE_WIDTH)

    # 0.8.34 (part SC): no hasHeightForWidth override; the size policy says so, and Qt asks it
    # without calling into Python (laying the guide out asked it tens of thousands of times).

    def heightForWidth(self, width: int) -> int:
        return math.ceil(self._inline_width(width) * self._natural.height() / self._natural.width())

    def sizeHint(self) -> QSize:
        if self._inline:
            width = self._inline_width(self._natural.width())
            return QSize(width, self.heightForWidth(width))
        return self.natural_size

    def minimumSizeHint(self) -> QSize:
        return QSize(1, 1)

    def paintEvent(self, _event: QPaintEvent) -> None:
        with widget_painter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
            if self._raster is None:
                self._renderer(documentation_theme(self)).render(painter, self._target())
            else:
                painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
                painter.drawPixmap(self._target(), self._raster, QRectF(self._raster.rect()))

    def changeEvent(self, event: QEvent) -> None:
        if event.type() in {QEvent.Type.PaletteChange, QEvent.Type.StyleChange}:
            self.update()
        super().changeEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if self._inline:
            self.open_enlarged()
            return
        super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if self._inline and event.key() in {
            Qt.Key.Key_Return,
            Qt.Key.Key_Enter,
            Qt.Key.Key_Space,
        }:
            self.open_enlarged()
            return
        super().keyPressEvent(event)

    def open_enlarged(self) -> QDialog:
        dialog = QDialog(self.window())
        dialog.setObjectName("documentationDiagramDialog")
        dialog.setWindowTitle(self._diagram.title)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(8)
        tools = QHBoxLayout()
        tools.setSpacing(8)
        zoom = QComboBox()
        zoom.setObjectName("documentationDiagramZoom")
        zoom.setAccessibleName("Figure zoom")
        zoom.setToolTip("Choose a zoom level for the figure.")
        zoom.addItem("Fit to window", 0)
        for percent in (50, 75, 100, 125, 150, 200, 300, 400):
            zoom.addItem(f"{percent}%", percent)
        zoom_label = QLabel("&Zoom")
        zoom_label.setBuddy(zoom)
        tools.addWidget(zoom_label)
        tools.addWidget(zoom)
        tools.addStretch()
        close = QPushButton("Close")
        close.setToolTip("Close the figure viewer.")
        close.clicked.connect(dialog.reject)
        tools.addWidget(close)
        layout.addLayout(tools)

        scroll = QScrollArea()
        scroll.setAccessibleName(f"Figure view: {self._diagram.title}")
        scroll.setAlignment(Qt.AlignmentFlag.AlignCenter)
        diagram = DiagramWidget(self._diagram, inline=False)
        scroll.setWidget(diagram)
        layout.addWidget(scroll, 1)
        maximum_size = diagram.maximumSize()

        def set_zoom(index: int) -> None:
            percent: int = zoom.itemData(index)
            scroll.setWidgetResizable(percent == 0)
            if percent:
                diagram.setFixedSize(self._natural * (percent / 100))
            else:
                diagram.setMinimumSize(1, 1)
                diagram.setMaximumSize(maximum_size)

        zoom.currentIndexChanged.connect(set_zoom)
        zoom.setCurrentIndex(zoom.findData(100))
        caption = QLabel(self._diagram.description)
        caption.setTextFormat(Qt.TextFormat.PlainText)
        caption.setObjectName("documentationDiagramCaption")
        caption.setWordWrap(True)
        layout.addWidget(caption)
        available = dialog.screen().availableGeometry()
        dialog.resize(
            min(1200, self._natural.width() + 48, available.width() - 48),
            min(900, self._natural.height() + 112, available.height() - 48),
        )
        dialog.show()
        zoom.setFocus()
        return dialog


class FlowLayout(QLayout):
    """Left-to-right wrapping layout for compact link chips.

    ``fit_width`` (0.8.x, unreleased, part X): an item wider than the layout gets the layout's
    width (a Settings chip then elides its words) instead of reaching past its right edge.

    ``center_rows`` keeps each visible control at its own height, centred on the other
    controls in its row. The Genre explorer uses this for labels among buttons.

    0.8.34 (part SC): the height at a width and the minimum size are kept until the layout is
    invalidated (an item added, removed or changing its size): laying the guide out asked each
    chip's size hint thousands of times.
    """

    def __init__(
        self,
        parent: QWidget | None = None,
        spacing: int = 8,
        *,
        fit_width: bool = False,
        center_rows: bool = False,
    ) -> None:
        super().__init__(parent)
        self._center_rows = center_rows
        self._items: list[QLayoutItem] = []
        self._spacing = spacing
        self._fit_width = fit_width
        self._heights: dict[int, int] = {}
        self._minimum: QSize | None = None
        self.setContentsMargins(0, 0, 0, 0)

    def invalidate(self) -> None:
        self._heights.clear()
        self._minimum = None
        super().invalidate()

    def addItem(self, item: QLayoutItem) -> None:
        self._items.append(item)
        self._heights.clear()
        self._minimum = None

    def addWidget(self, widget: QWidget) -> None:
        self.addChildWidget(widget)
        self.addItem(QWidgetItem(widget))

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int) -> QLayoutItem | None:
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index: int) -> QLayoutItem | None:
        self._heights.clear()
        self._minimum = None
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self) -> Qt.Orientation:
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        height = self._heights.get(width)
        if height is None:
            height = self._arrange(QRect(0, 0, width, 0), apply=False)
            self._heights[width] = height
        return height

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._arrange(rect, apply=True)

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def minimumSize(self) -> QSize:
        if self._minimum is None:
            size = QSize()
            for item in self._items:
                size = size.expandedTo(item.minimumSize())
            self._minimum = size
        return QSize(self._minimum)

    def _arrange(self, rect: QRect, *, apply: bool) -> int:
        left, top = rect.x(), rect.y()
        right, width = rect.right() + 1, rect.width()
        x, y = left, top
        line_height = 0
        row: list[tuple[QLayoutItem, QRect]] = []

        def center_row() -> None:
            for control, bounds in row:
                bounds.translate(0, (line_height - bounds.height()) // 2)
                control.setGeometry(bounds)
            row.clear()

        for item in self._items:
            if self._center_rows and item.isEmpty():
                continue
            hint = item.sizeHint()
            if self._fit_width and width > 0:
                hint.setWidth(max(item.minimumSize().width(), min(hint.width(), width)))
            if x > left and x + hint.width() > right:
                if row:
                    center_row()
                x = left
                y += line_height + self._spacing
                line_height = 0
            if apply:
                bounds = QRect(QPoint(x, y), hint)
                if self._center_rows:
                    row.append((item, bounds))
                else:
                    item.setGeometry(bounds)
            x += hint.width() + self._spacing
            line_height = max(line_height, hint.height())
        if row:
            center_row()
        return y + line_height - top


class SettingsLinkButton(QPushButton):
    """A chip that opens Settings on an exact tab and focuses the documented control.

    0.8.x (unreleased, part X): narrower than its words (a narrow window at Large text), it shows
    them elided and keeps them whole in its tooltip and accessible name, so a long chip never
    makes the guide wider than its column (Maintenance's did by 6 px at 1024 with Large text).
    """

    # The narrowest a chip gets: its icon and a few letters.
    MINIMUM_WIDTH = 120

    def __init__(self, link: SettingsLink, open_link: LinkHandler) -> None:
        # Qt reads a single "&" as a mnemonic and hides it ("Names & credits").
        self._words = link.display
        self._hint: tuple[str, QSize] | None = None
        super().__init__(link.display.replace("&", "&&"))
        self.link = link
        self.setObjectName("documentationSettingsLink")
        self.setProperty("documentationLink", True)
        self.setIcon(navigation_icon("settings"))
        self.setIconSize(QSize(16, 16))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(f"Open Settings {link.display}")
        self.setToolTip(f"Open Settings → {link.display} and focus that control.")
        self.clicked.connect(lambda: open_link(link.href))
        # It may get less than its words' width (QPushButton's Minimum policy never does).
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)

    def _shown_words(self) -> str:
        return self.text().replace("&&", "&")

    def sizeHint(self) -> QSize:
        """The width of the whole words, whatever is shown (0.8.34: kept for the font and the
        words shown; a theme change keeps both)."""

        key = self.text()
        cached = self._hint
        if cached is not None and cached[0] == key:
            return QSize(cached[1])
        hint = super().sizeHint()
        metrics = self.fontMetrics()
        extra = metrics.horizontalAdvance(self._words) - metrics.horizontalAdvance(
            self._shown_words()
        )
        size = QSize(hint.width() + max(0, extra), hint.height())
        self._hint = (key, QSize(size))
        return size

    def changeEvent(self, event: QEvent) -> None:
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self._hint = None  # Font metrics or styled padding changed.
        super().changeEvent(event)

    def minimumSizeHint(self) -> QSize:
        hint = self.sizeHint()
        return QSize(min(hint.width(), self.MINIMUM_WIDTH), hint.height())

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        metrics = self.fontMetrics()
        full_width = metrics.horizontalAdvance(self._words)
        room = self.width() - (self.sizeHint().width() - full_width)
        words = (
            self._words
            if room >= full_width
            else metrics.elidedText(self._words, Qt.TextElideMode.ElideRight, max(0, room))
        )
        if words != self._shown_words():
            self.setText(words.replace("&", "&&"))


def heading_widget(block: DocHeading) -> QWidget:
    row = QWidget()
    row.setObjectName("documentationHeadingRow")
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 12, 0, 0)
    layout.setSpacing(8)
    if block.icon_name:
        icon = QLabel()
        icon.setObjectName("documentationHeadingIcon")
        icon.setPixmap(navigation_icon(block.icon_name).pixmap(22, 22))
        icon.setAccessibleName(f"{block.text} icon")
        layout.addWidget(icon)
    text = QLabel(block.text)
    text.setObjectName("documentationHeading")
    text.setWordWrap(True)
    layout.addWidget(text, 1)
    return row


def list_widget(block: DocList, on_link: LinkHandler) -> QWidget:
    container = QWidget()
    container.setObjectName("documentationList")
    layout = QVBoxLayout(container)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(4)

    def add(items: tuple[DocItem, ...], level: int, ordered: bool) -> None:
        for index, item in enumerate(items, start=1):
            row = QHBoxLayout()
            row.setContentsMargins(4 + level * 22, 0, 0, 0)
            row.setSpacing(8)
            marker_text = f"{index}." if ordered and level == 0 else ("•" if level == 0 else "◦")
            marker = QLabel(marker_text)
            marker.setObjectName("documentationListMarker")
            marker.setProperty("level", level)
            marker.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop)
            marker.setMinimumWidth(18)
            row.addWidget(marker, 0, Qt.AlignmentFlag.AlignTop)
            row.addWidget(RichLabel(item.text, "documentationListText", on_link), 1)
            layout.addLayout(row)
            if item.children:
                add(item.children, level + 1, False)

    add(block.items, 0, block.ordered)
    return container


def table_widget(block: DocTable, on_link: LinkHandler) -> QWidget:
    wrapper = QWidget()
    wrapper.setObjectName("documentationTableBlock")
    wrapper_layout = QVBoxLayout(wrapper)
    wrapper_layout.setContentsMargins(0, 4, 0, 4)
    wrapper_layout.setSpacing(4)
    frame = QFrame()
    frame.setObjectName("documentationTable")
    frame.setAccessibleName(block.caption or "Documentation table")
    grid = QGridLayout(frame)
    grid.setContentsMargins(0, 0, 0, 0)
    grid.setHorizontalSpacing(0)
    grid.setVerticalSpacing(0)
    for column, header in enumerate(block.headers):
        cell = QLabel(header)
        cell.setObjectName("documentationTableHeader")
        cell.setWordWrap(True)
        grid.addWidget(cell, 0, column)
    for row_index, row in enumerate(block.rows, start=1):
        for column, value in enumerate(row):
            cell = RichLabel(value, "documentationTableCell", on_link)
            cell.setProperty("stripe", row_index % 2 == 0)
            cell.setProperty("lastRow", row_index == len(block.rows))
            cell.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
            grid.addWidget(cell, row_index, column)
    stretch = block.stretch or tuple(1 for _header in block.headers)
    for column, factor in enumerate(stretch):
        grid.setColumnStretch(column, factor)
    wrapper_layout.addWidget(frame)
    if block.caption:
        caption = QLabel(block.caption)
        caption.setObjectName("documentationCaption")
        caption.setWordWrap(True)
        wrapper_layout.addWidget(caption)
    return wrapper


# Each tone's glyph from the compact action vocabulary (ui/action_icons.py). 0.8.62 (owner,
# 2026-11-29): the callouts showed the left menu's boxed 26 px icons; they show a small unboxed
# glyph in the tone's colour (theme.py: QLabel#documentationCalloutIcon).
_CALLOUT_ICONS = {
    "info": "info",
    "safety": "shield",
    "warning": "warning",
    "tip": "tip",
}


def callout_icon_key(block: DocCallout) -> str:
    """The glyph a callout shows: its ``icon_name`` when the compact vocabulary draws one, else
    its tone's."""

    if block.icon_name:
        key = icon_key(block.icon_name)
        if key is not None:
            return key
    return _CALLOUT_ICONS[block.tone]


class CalloutIcon(QLabel):
    """A callout's glyph (0.8.62): ``SIZE`` px, one colour (the label's text colour, which the
    theme gives each tone), centred on the first line of the callout's title.

    It is as tall as a line of its font (the title's size at every Text size; a new size reaches
    it as a font change, which asks the layout for its size again), so with the title it sits
    at the top of the callout and its middle meets the title's first line.
    """

    SIZE = 16

    def __init__(self, key: str, tone: str) -> None:
        super().__init__()
        self.setObjectName("documentationCalloutIcon")
        self.setProperty("tone", tone)
        self.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        set_action_icon(self, key, size=self.SIZE)

    def sizeHint(self) -> QSize:
        return QSize(self.SIZE, max(self.SIZE, self.fontMetrics().height()))

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()


def callout_widget(block: DocCallout, on_link: LinkHandler) -> QWidget:
    frame = QFrame()
    frame.setObjectName("documentationCallout")
    frame.setProperty("tone", block.tone)
    layout = QHBoxLayout(frame)
    layout.setContentsMargins(12, 12, 12, 12)
    layout.setSpacing(8)
    layout.addWidget(CalloutIcon(callout_icon_key(block), block.tone), 0, Qt.AlignmentFlag.AlignTop)
    body = QVBoxLayout()
    body.setSpacing(4)
    title = QLabel(block.title)
    title.setObjectName("documentationCalloutTitle")
    title.setProperty("tone", block.tone)
    title.setWordWrap(True)
    body.addWidget(title)
    body.addWidget(RichLabel(block.text, "documentationCalloutText", on_link))
    layout.addLayout(body, 1)
    frame.setAccessibleName(f"{block.tone.title()} note: {block.title}")
    return frame


def diagram_widget(block: DocDiagram) -> QWidget:
    wrapper = QWidget()
    wrapper.setObjectName("documentationFigure")
    reading_row = QHBoxLayout(wrapper)
    reading_row.setContentsMargins(0, 0, 0, 0)
    reading_row.setSpacing(0)
    figure = QWidget()
    figure.setMaximumWidth(_INLINE_FIGURE_WIDTH)
    reading_row.addWidget(figure, 1)
    reading_row.addStretch()
    layout = QVBoxLayout(figure)
    layout.setContentsMargins(0, 4, 0, 4)
    layout.setSpacing(4)
    diagram = DiagramWidget(block)
    layout.addWidget(diagram)
    caption_row = QHBoxLayout()
    caption_row.setSpacing(8)
    caption = QLabel(block.caption)
    caption.setTextFormat(Qt.TextFormat.PlainText)
    caption.setObjectName("documentationCaption")
    caption.setWordWrap(True)
    policy = caption.sizePolicy()
    policy.setHorizontalPolicy(QSizePolicy.Policy.Ignored)
    caption.setSizePolicy(policy)
    caption.setToolTip(block.description)
    caption_row.addWidget(caption, 1)
    enlarge = QPushButton("Open full size")
    enlarge.setObjectName("documentationDiagramOpen")
    enlarge.setAccessibleName(f"Open full size: {block.title}")
    enlarge.setToolTip("Open the figure in a separate window with zoom controls.")
    enlarge.setMinimumHeight(24)
    enlarge.clicked.connect(diagram.open_enlarged)
    caption_row.addWidget(enlarge)
    layout.addLayout(caption_row)
    return wrapper


class CodeText(QTextEdit):
    """A code block's text (0.8.x, unreleased, part X): read-only, selectable, wrapping inside
    the reading width (at a word boundary, else anywhere, so a long path never widens the page)
    and exactly as tall as its wrapped lines (``heightForWidth``), with no scroll bar of its own.

    A selection copies the text as it is (no break marks); the wheel scrolls the guide.
    """

    MARGIN = 10

    def __init__(self, text: str) -> None:
        super().__init__()
        self.setObjectName("documentationCodeText")
        self.setReadOnly(True)
        self.setAcceptRichText(False)
        self.setUndoRedoEnabled(False)
        self.setPlainText(text)
        self.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
        self.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setTabChangesFocus(True)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.TextSelectableByKeyboard
        )
        self.document().setDocumentMargin(self.MARGIN)
        policy = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        # The wrapped height at a width, measured on a document of its own (the shown one is
        # laid out at the widget's current width only).
        self._measure = QTextDocument(self)
        self._measure.setDocumentMargin(self.MARGIN)
        option = QTextOption()
        option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self._measure.setDefaultTextOption(option)
        self._measure.setPlainText(text)
        self._measure.setDefaultFont(self.font())
        self._heights: dict[int, int] = {}

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() in {QEvent.Type.FontChange, QEvent.Type.StyleChange}:
            self._measure.setDefaultFont(self.font())
            self._heights.clear()
            self.updateGeometry()

    # 0.8.34 (part SC): hasHeightForWidth comes from the size policy (no Python call).

    def heightForWidth(self, width: int) -> int:
        inner = max(40, width - 2 * self.frameWidth())
        height = self._heights.get(inner)
        if height is None:
            self._measure.setTextWidth(inner)
            height = math.ceil(self._measure.size().height())
            self._heights[inner] = height
        return height + 2 * self.frameWidth()

    def sizeHint(self) -> QSize:
        width = self.width() if self.width() > 100 else 480
        return QSize(width, self.heightForWidth(width))

    def minimumSizeHint(self) -> QSize:
        return QSize(80, self.fontMetrics().lineSpacing() + 2 * self.MARGIN)

    def wheelEvent(self, event: QWheelEvent) -> None:
        """The whole block shows, so the wheel scrolls the guide around it (handed on at once:
        Qt passes no ignored wheel event a program sent on to the parents)."""

        parent = self.parentWidget()
        while parent is not None and not isinstance(parent, QAbstractScrollArea):
            parent = parent.parentWidget()
        if parent is None:
            event.ignore()
            return
        QGuiApplication.sendEvent(parent.viewport(), event)
        event.accept()


class CodeBlockWidget(QFrame):
    """A ``DocCode`` block: its label and a Copy button over the text (0.8.x, unreleased)."""

    COPIED_MS = 1500

    def __init__(self, block: DocCode) -> None:
        super().__init__()
        self.setObjectName("documentationCode")
        self._block = block
        label = block.language_label or "Code"
        layout = QVBoxLayout(self)
        layout.setContentsMargins(1, 1, 1, 1)
        layout.setSpacing(0)
        bar = QWidget()
        bar.setObjectName("documentationCodeBar")
        bar_layout = QHBoxLayout(bar)
        bar_layout.setContentsMargins(CodeText.MARGIN, 4, 4, 0)
        bar_layout.setSpacing(8)
        self.language = QLabel(breakable_words(label))
        self.language.setObjectName("documentationCodeLanguage")
        self.language.setWordWrap(True)
        bar_layout.addWidget(self.language, 1)
        self.copy_button = QPushButton("Copy")
        self.copy_button.setObjectName("documentationCodeCopy")
        # Styled as a link (no command icon): the Copy action of the block it sits on.
        self.copy_button.setProperty("documentationLink", True)
        self.copy_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.copy_button.setToolTip(f"Copy this {label} to the clipboard, exactly as shown.")
        self.copy_button.setAccessibleName(f"Copy the {label}")
        self.copy_button.clicked.connect(self.copy)
        bar_layout.addWidget(self.copy_button, 0, Qt.AlignmentFlag.AlignTop)
        layout.addWidget(bar)
        self.text_view = CodeText(block.text)
        self.text_view.setAccessibleName(f"{label}: {block.text.splitlines()[0]}")
        layout.addWidget(self.text_view)
        # Copied goes back to Copy after a moment (a child: it stops with the block).
        self._reset = QTimer(self)
        self._reset.setSingleShot(True)
        self._reset.setInterval(self.COPIED_MS)
        self._reset.timeout.connect(lambda: self.copy_button.setText("Copy"))

    @property
    def text(self) -> str:
        return self._block.text

    def copy(self) -> None:
        """Put the block's exact text on the clipboard."""

        QGuiApplication.clipboard().setText(self._block.text)
        self.copy_button.setText("Copied")
        self._reset.start()


def code_widget(block: DocCode) -> CodeBlockWidget:
    return CodeBlockWidget(block)


def collapsible_block_widget(block: CollapsibleBlock, on_link: LinkHandler) -> QWidget:
    """The widget of one block inside a Show/Hide group."""

    if isinstance(block, DocText):
        label = RichLabel(block.text, "documentationParagraph", on_link)
        if block.anchor:
            # 0.8.37 (part LE): a setting's own paragraph, reached by its anchor (``reveal``).
            label.setProperty("documentationAnchor", block.anchor)
        return label
    if isinstance(block, DocList):
        return list_widget(block, on_link)
    if isinstance(block, DocTable):
        return table_widget(block, on_link)
    if isinstance(block, DocCallout):
        return callout_widget(block, on_link)
    return code_widget(block)


def collapsible_block_lines(block: CollapsibleBlock, chars_per_line: float) -> float:
    """A group's block's estimated lines (a paragraph as Settings in detail counts it)."""

    if isinstance(block, DocText):
        return paragraph_lines(block.text, chars_per_line)
    return block_lines(block, chars_per_line) + 0.7


@cache
def _chevron_icons() -> tuple[QIcon, QIcon]:
    """The disclosure chevron pointing right (closed) and down (open)."""

    down = navigation_icon("chevron-down").pixmap(QSize(24, 16))
    right = down.transformed(QTransform().rotate(-90), Qt.TransformationMode.SmoothTransformation)
    return QIcon(right), QIcon(down)


class _DisclosureHeader(QWidget):
    """A card's title row: a click anywhere on it opens or closes the card."""

    def __init__(self, toggle: QAbstractButton) -> None:
        super().__init__()
        self.setObjectName("documentationDisclosureHeader")
        self._toggle = toggle
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        inside = self.rect().contains(event.position().toPoint())
        if event.button() == Qt.MouseButton.LeftButton and inside:
            self._toggle.toggle()
            event.accept()
            return
        super().mouseReleaseEvent(event)


class CollapsibleWidget(QWidget):
    """A Show/Hide button over paragraphs that are built when first shown (``DocCollapsible``).

    0.8.x (faster start-up): a group can hold 130 long paragraphs (Settings in detail: 420 KB of
    text for one group), several seconds to style and lay out at once. The first show builds the
    paragraphs that fill what the reader sees and the rest follows while the group is open
    (``built`` once they are all there; ``build_rest`` builds them now).

    0.8.x (unreleased, part U): such a group used to stream the content in over time: one
    paragraph per event-loop turn, the scroll range growing with each. Opening it now builds
    about ``AHEAD_SCREENS`` screens of paragraphs at once (``FIRST_SECONDS`` at most), and the
    paragraphs not built yet keep a placeholder of about their height below the built ones
    (``placeholder``), so the scroll range is close to its final size. The rest is built in
    batches of ``BATCH_SECONDS`` when scrolling brings the placeholder within ``AHEAD_SCREENS``
    screens of the view, before it is seen (each paragraph placed lays the whole group out
    again, so building all 130 at once would pause the window for seconds).
    """

    AHEAD_SCREENS = 2.0
    # 0.8.34 (part SC): 0.25 s and 0.1 s before; the window is held 0.1 s at most.
    FIRST_SECONDS = 0.06
    # The placeholder is sized again only when the pixels a line takes moved this much.
    RESCALE_SHARE = 0.4
    BATCH_SECONDS = 0.05
    # The rest is built a batch per event-loop turn, this many ms apart (input and paint first).
    BATCH_INTERVAL_MS = 40

    # A card's body starts under its title, past the chevron (its width and the gap after it).
    CARD_INDENT = 30

    def __init__(
        self,
        block: DocCollapsible,
        on_link: LinkHandler,
        *,
        layout_held: Callable[[], bool] | None = None,
    ) -> None:
        super().__init__()
        self._layout_held = layout_held
        self._incremental = False
        self._reflow_layout_changed: Callable[[], None] | None = None
        self.setObjectName("documentationCollapsible")
        self.setProperty("variant", block.style)
        self._block = block
        self._on_link = on_link
        self._card = block.style == "card"
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 4)
        layout.setSpacing(8)
        # 0.8.x (unreleased, part X): a card's toggle is the chevron before its title.
        self.toggle: QAbstractButton = QToolButton() if self._card else QPushButton()
        self.toggle.setObjectName("documentationCollapsibleToggle")
        self.toggle.setProperty("documentationLink", True)
        self.toggle.setCheckable(True)
        self.toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.toggle.setToolTip(f"Show or hide {block.title}.")
        self.toggle.toggled.connect(self.set_expanded)
        self.body = QWidget()
        self.body.setObjectName("documentationCollapsibleBody")
        self._body_layout = QVBoxLayout(self.body)
        self._body_layout.setContentsMargins(0, 0, 0, 0)
        self._body_layout.setSpacing(12)
        self.title_label: QLabel | None = None
        self.summary_label: QLabel | None = None
        if self._card:
            self._body_layout.setContentsMargins(self.CARD_INDENT, 4, 0, 4)
            self._body_layout.setSpacing(8)
            layout.addWidget(self._card_frame(block))
        else:
            layout.addWidget(self.toggle, 0, Qt.AlignmentFlag.AlignLeft)
        # 0.8.x (unreleased): what the paragraphs not built yet will take, below the built ones.
        self.placeholder = QWidget()
        self.placeholder.setObjectName("documentationCollapsiblePlaceholder")
        self.placeholder.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.placeholder.setFixedHeight(0)
        self._body_layout.addWidget(self.placeholder)
        self.body.hide()
        if not self._card:
            layout.addWidget(self.body)
        # How many blocks are built, each one's estimated lines, and the timer that builds the
        # rest while open.
        self._next = 0
        self._restore_blocks: list[tuple[int, Callable[[QWidget], None]]] = []
        self._following = False
        self._labels: list[tuple[QWidget, float]] = []
        self._scale = LineScale(float(self.fontMetrics().lineSpacing()))
        self._applied: float | None = None
        self._filler = QTimer(self)
        self._filler.setSingleShot(True)
        self._filler.setInterval(self.BATCH_INTERVAL_MS)
        self._filler.timeout.connect(self._build_batch)
        self._update_toggle()

    def _card_frame(self, block: DocCollapsible) -> QFrame:
        """A card: the chevron, the title and the summary on a row a click opens, the body
        under them (0.8.x, unreleased, part X)."""

        frame = QFrame()
        frame.setObjectName("documentationDisclosure")
        frame_layout = QVBoxLayout(frame)
        frame_layout.setContentsMargins(8, 8, 12, 8)
        frame_layout.setSpacing(8)
        header = _DisclosureHeader(self.toggle)
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(8)
        tool = self.toggle
        if isinstance(tool, QToolButton):
            tool.setAutoRaise(True)
            tool.setIconSize(QSize(12, 12))
            tool.setFixedSize(24, 24)
        header_layout.addWidget(self.toggle, 0, Qt.AlignmentFlag.AlignTop)
        text = QVBoxLayout()
        text.setContentsMargins(0, 4, 0, 0)
        text.setSpacing(4)
        self.title_label = QLabel(breakable_words(block.title))
        self.title_label.setObjectName("documentationDisclosureTitle")
        self.title_label.setWordWrap(True)
        self.title_label.setTextFormat(Qt.TextFormat.PlainText)
        text.addWidget(self.title_label)
        if block.summary:
            self.summary_label = QLabel(breakable_words(block.summary))
            self.summary_label.setObjectName("documentationDisclosureSummary")
            self.summary_label.setWordWrap(True)
            self.summary_label.setTextFormat(Qt.TextFormat.PlainText)
            text.addWidget(self.summary_label)
        header_layout.addLayout(text, 1)
        frame_layout.addWidget(header)
        frame_layout.addWidget(self.body)
        return frame

    @property
    def expanded(self) -> bool:
        return self.toggle.isChecked()

    @property
    def built(self) -> bool:
        """True once every paragraph of the group is built."""

        return self._next >= len(self._block.blocks)

    def build_rest(self) -> None:
        """Build every paragraph not built yet now (tests)."""

        self._build_some()

    def block_containing(self, widget: QWidget) -> tuple[int, QWidget] | None:
        """Locate a widget's block by its stable position in the group's content."""

        for position, (block, _lines) in enumerate(self._labels):
            if block is widget or block.isAncestorOf(widget):
                return position, block
        return None

    def block_at(self, y: int) -> tuple[int, QWidget] | None:
        """Find the built block at or just above a reading position in the group."""

        if not self.expanded:
            return None
        for position in range(self._next - 1, -1, -1):
            block, _lines = self._labels[position]
            top = block.mapTo(self, QPoint()).y()
            if top <= y:
                return (position, block) if y < top + block.height() else None
        return None

    def restore_block(self, position: int, restore: Callable[[QWidget], None]) -> None:
        """Build through the requested block in successive fill turns."""

        if position < self._next:
            restore(self._labels[position][0])
        else:
            self._restore_blocks.append((position, restore))
            self._filler.start()

    def cancel_block_restore(self) -> None:
        self._restore_blocks.clear()

    def anchor_index(self, anchor: str) -> int:
        """The position of the paragraph with ``anchor`` in the group (-1: none has it)."""

        return next(
            (
                position
                for position, block in enumerate(self._block.blocks)
                if isinstance(block, DocText) and block.anchor == anchor
            ),
            -1,
        )

    def reveal(self, anchor: str) -> QWidget | None:
        """Open the group and build it up to the paragraph with ``anchor``; that paragraph's
        widget (None: no paragraph has it). 0.8.37 (part LE): a setting's Help opens the full
        guide at the setting's own paragraph, not at its group's heading."""

        position = self.anchor_index(anchor)
        if position < 0:
            return None
        self.set_expanded(True)
        if self._next <= position:
            self._build_some(limit=position + 1 - self._next)
        return self._labels[position][0]

    def set_expanded(self, expanded: bool) -> None:
        if expanded and self._next == 0:
            self._build_first()
            self._follow_scrolling()
        if self.toggle.isChecked() != expanded:
            self.toggle.setChecked(expanded)  # toggled calls back with the same value
            return
        self.body.setVisible(expanded)
        if expanded and not self.built:
            self._filler.start()
        elif not expanded:
            self._incremental = False
            self._filler.stop()
        self._update_toggle()

    def expand_incrementally(self, layout_changed: Callable[[], None]) -> None:
        """Restore a group during a resize using its height estimate before building its body."""

        self._incremental = True
        self._reflow_layout_changed = layout_changed
        with QSignalBlocker(self.toggle):
            self.toggle.setChecked(True)
        self._follow_scrolling()
        self._update_placeholder()
        self.body.show()
        self._filler.start()
        self._update_toggle()

    def reflow_layout_pending(self) -> bool:
        pending = (
            self._incremental
            and self.expanded
            and self.body.isVisible()
            and not self.built
            and (bool(self._restore_blocks) or self._rest_needed())
        )
        if pending and not self._filler.isActive():
            self._filler.start()
        return pending

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if self.expanded and not self.built:
            self._filler.start()  # the guide was left before the group was complete

    # -- building (0.8.x unreleased: the view first, then the rest in batches) ---------------

    def _text_width(self) -> int:
        """The paragraphs' width: the group's, or before it is laid out, the view's less the
        guide's margins around a section's blocks (42 + 32 + 50); a card's body less its
        indent and the card's margins."""

        inset = self.CARD_INDENT + 20 if self._card else 0
        if self.isVisible() and self.width() > 200:
            return max(120, self.width() - inset)
        area = self._scroll_area()
        if area is not None and area.viewport().width() >= 300:
            return area.viewport().width() - 124 - inset
        window = self.window()
        return max(400, (window.width() if window is not None else 1200) - 700 - inset)

    def _chars_per_line(self) -> float:
        return max(20.0, self._text_width() / max(1, self.fontMetrics().averageCharWidth()))

    def _scroll_area(self) -> QAbstractScrollArea | None:
        parent = self.parentWidget()
        while parent is not None:
            if isinstance(parent, QAbstractScrollArea):
                return parent
            parent = parent.parentWidget()
        return None

    def _screen_height(self) -> int:
        """The height of what the reader sees: the scroll area's view that holds the group."""

        area = self._scroll_area()
        if area is not None and area.viewport().height() >= 200:
            return area.viewport().height()
        window = self.window()
        return max(200, window.height() if window is not None else 800)

    def _follow_scrolling(self) -> None:
        """Scrolling the view that holds the group builds what comes near (once connected)."""

        area = self._scroll_area()
        if area is not None and not self._following:
            self._following = True
            area.verticalScrollBar().valueChanged.connect(self._scrolled)

    def _scrolled(self, _value: int) -> None:
        if self.expanded and not self.built and not self._filler.isActive():
            self._filler.start()

    def _rest_needed(self) -> bool:
        """Whether the placeholder is within ``AHEAD_SCREENS`` screens below the view's top (or
        the group is not in a scroll area)."""

        area = self._scroll_area()
        if area is None or not self.placeholder.isVisible():
            return True
        viewport = area.viewport()
        top = self.placeholder.mapTo(viewport, QPoint(0, 0)).y()
        reach = viewport.height() * self.AHEAD_SCREENS
        return top <= reach and top + self.placeholder.height() >= -viewport.height()

    def _build_first(self) -> None:
        """The paragraphs that fill about ``AHEAD_SCREENS`` screens, at most ``FIRST_SECONDS``."""

        screen = self._screen_height()
        wanted = screen * self.AHEAD_SCREENS
        deadline = time.perf_counter() + self.FIRST_SECONDS
        built = 0.0
        while not self.built and built < wanted:
            # 0.8.34: a screen always; the screen below it only within FIRST_SECONDS.
            if self._next and built >= screen and time.perf_counter() >= deadline:
                break
            built += self._scale.to_pixels(self._add_next())
        self._learn(measured=True)
        self._update_placeholder()

    def _build_batch(self) -> None:
        if (
            not self.expanded
            or not self.body.isVisible()
            or (not self._restore_blocks and not self._rest_needed())
        ):
            return
        if self._layout_held is not None and self._layout_held():
            self._filler.start()
            return
        self._learn()
        deadline = time.perf_counter() + (0 if self._incremental else self.BATCH_SECONDS)
        while not self.built:
            self._add_next()
            if time.perf_counter() >= deadline:
                break
        self._update_placeholder()
        if self._restore_blocks:
            requests, self._restore_blocks = self._restore_blocks, []
            for position, restore in requests:
                if position < self._next:
                    restore(self._labels[position][0])
                else:
                    self._restore_blocks.append((position, restore))
        if self._reflow_layout_changed is not None:
            self._reflow_layout_changed()
        if not self.built:
            self._filler.start()

    def _build_some(self, *, limit: int | None = None) -> None:
        """Build the next ``limit`` paragraphs (``None``: all of them)."""

        blocks = self._block.blocks
        end = len(blocks) if limit is None else min(len(blocks), self._next + limit)
        # 0.8.35 (part QA): many at once with the body hidden, then shown once. Shown, each
        # paragraph placed laid the whole group out again: building a 133-paragraph group took
        # 60 s in a test (80 s on a loaded machine, more under coverage).
        hold = self.body.isVisible() and end - self._next > 1
        if hold:
            self.body.hide()
        while self._next < end:
            self._add_next()
        if hold:
            self.body.show()
        self._update_placeholder()
        if not self.built and self.expanded and self.body.isVisible():
            self._filler.start()

    def _add_next(self) -> float:
        """Build the next block (before the placeholder); its estimated lines."""

        block = self._block.blocks[self._next]
        widget = collapsible_block_widget(block, self._on_link)
        self._body_layout.insertWidget(self._body_layout.count() - 1, widget)
        if self.body.isVisible():
            widget.show()  # added to a group already open: Qt shows it only when asked
        lines = collapsible_block_lines(block, self._chars_per_line())
        self._labels.append((widget, lines))
        self._next += 1
        return lines

    def _learn(self, *, measured: bool = False) -> None:
        """Pixels per line from the paragraphs laid out so far (``measured``: from their own
        heights at the paragraphs' width, before they are laid out)."""

        self._scale.reset()
        spacing = self._body_layout.spacing()
        width = self._text_width()
        for label, lines in self._labels:
            if measured:
                label.ensurePolished()
                self._scale.observe(lines, label.heightForWidth(width) + spacing)
            elif label.isVisible() and label.height() > 0:
                self._scale.observe(lines, label.height() + spacing)

    def _update_placeholder(self) -> None:
        if self.built:
            self.placeholder.setFixedHeight(0)
            self.placeholder.hide()
            return
        learnt = self._scale.per_line
        if (
            self._applied is None
            or abs(learnt - self._applied) > self.RESCALE_SHARE * self._applied
        ):
            self._applied = learnt
        per_line = self._chars_per_line()
        left = sum(
            collapsible_block_lines(block, per_line) for block in self._block.blocks[self._next :]
        )
        height = max(0, round(left * self._applied))
        if self.placeholder.height() != height or self.placeholder.minimumHeight() != height:
            self.placeholder.setFixedHeight(height)

    def _update_toggle(self) -> None:
        verb = "Hide" if self.expanded else "Show"
        if self._card:
            # The chevron points down while open; the title beside it says what it is.
            self.toggle.setIcon(_chevron_icons()[1 if self.expanded else 0])
        else:
            self.toggle.setText(f"{verb} {self._block.title}".replace("&", "&&"))
        self.toggle.setAccessibleName(f"{verb} {self._block.title}")
        self.toggle.setAccessibleDescription(
            "Expanded" if self.expanded else f"Collapsed: {len(self._block.blocks)} entries"
        )


def collapsible_widget(
    block: DocCollapsible, on_link: LinkHandler, *, layout_held: Callable[[], bool]
) -> CollapsibleWidget:
    return CollapsibleWidget(block, on_link, layout_held=layout_held)


def settings_links_widget(block: DocSettingsLinks, on_link: LinkHandler) -> QWidget:
    wrapper = QWidget()
    wrapper.setObjectName("documentationSettingsLinks")
    layout = QVBoxLayout(wrapper)
    layout.setContentsMargins(0, 4, 0, 4)
    layout.setSpacing(8)
    title = QLabel(block.title)
    title.setObjectName("documentationSettingsLinksTitle")
    layout.addWidget(title)
    chips = QWidget()
    flow = FlowLayout(chips, fit_width=True)
    for link in block.links:
        flow.addWidget(SettingsLinkButton(link, on_link))
    layout.addWidget(chips)
    return wrapper
