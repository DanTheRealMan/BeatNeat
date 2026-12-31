"""What the four relationship views share: layouts off the GUI thread, hover, focus, selection.

A view (``RelationView``) takes its data with ``set_data``, asks for its layout with
``_request_layout`` and paints itself. The layout runs on a worker thread (``TaskRunner``) and is
kept in a small cache keyed by the view, the data version and the layout's own parameters, so a
second visit, a reload with the same data or a resize that needs no new layout costs nothing. The
GUI thread only turns the layout into pixels for the current size (``_build``) and paints; both
are timed (``timings``) so tests and measurements can hold them under 50 ms.

Every view works the same way:

* **hover** a mark: it and the marks related to it stay, the rest fades (``STYLE.fade_opacity``),
  and a tooltip gives its exact numbers;
* **click** a mark: it becomes the selection (``selection_changed`` with a ``RelationSelection``:
  the label, the number of tracks and the data layer's track query); click empty space or press
  Esc to clear it (``selection_changed(None)``);
* **double-click** or **Enter**: ``activated`` (the shell opens the tracks at once);
* **keyboard**: Tab focuses the view; the arrow keys move between marks in reading order (the
  focused mark is outlined in the focus colour and its tooltip shows); Space selects it.

Colours follow the widget's palette (Midnight or Daylight) unless ``set_theme`` fixes one.
"""

from __future__ import annotations

import time
from collections import OrderedDict
from collections.abc import Callable, Hashable
from dataclasses import dataclass
from typing import Final

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFocusEvent,
    QFontMetricsF,
    QImage,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QResizeEvent,
    QShowEvent,
)
from PySide6.QtWidgets import QToolTip, QWidget

from beatneat.messages import Message
from beatneat.ui import review_messages as words
from beatneat.ui.deferred_layout import deferred_layout_timer
from beatneat.ui.documentation_rendering import documentation_theme
from beatneat.ui.genre_relations.models import RelationSelection
from beatneat.ui.genre_relations.style import STYLE, caption_font, colour
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.thread_lifetime import (
    DestructionGuard,
    release_threads_before_destruction,
)
from beatneat.ui.widget_paint import widget_painter

type LayoutKey = tuple[Hashable, ...]
type LayoutWork = Callable[[], object]
type LayerWork = Callable[[], QImage]

CACHE_SIZE: Final = 24
DRAG_SLOP: Final = 4.0


class LayoutCache:
    """The most recent layouts by key (view, data version, parameters); GUI thread only."""

    def __init__(self, size: int = CACHE_SIZE) -> None:
        self._size = size
        self._entries: OrderedDict[LayoutKey, object] = OrderedDict()

    def get(self, key: LayoutKey) -> object | None:
        value = self._entries.get(key)
        if value is not None:
            self._entries.move_to_end(key)
        return value

    def put(self, key: LayoutKey, value: object) -> None:
        self._entries[key] = value
        self._entries.move_to_end(key)
        while len(self._entries) > self._size:
            self._entries.popitem(last=False)

    def clear(self) -> None:
        self._entries.clear()

    def __contains__(self, key: object) -> bool:
        return key in self._entries

    def __len__(self) -> int:
        return len(self._entries)


LAYOUTS: Final = LayoutCache()


@dataclass(slots=True)
class Mark:
    """A selectable or hoverable shape in widget coordinates."""

    key: str
    path: QPainterPath
    bounds: QRectF


def mark_from_rect(key: str, rect: QRectF, padding: float = 0.0) -> Mark:
    area = rect.adjusted(-padding, -padding, padding, padding)
    path = QPainterPath()
    path.addRect(area)
    return Mark(key, path, area)


def mark_from_path(key: str, path: QPainterPath) -> Mark:
    return Mark(key, path, path.boundingRect())


class RelationView(QWidget):
    """The base of the four views (see the module)."""

    selection_changed = Signal(object)
    picks_invalidated = Signal(object)
    activated = Signal(object)
    hovered = Signal(object)
    layout_pending = Signal()
    layout_ready = Signal()

    VIEW: str = "relation"
    TITLE: Message | None = None
    EMPTY_TEXT: Message = words.GRELATIONS_EMPTY

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setMinimumSize(320, 240)
        self.setObjectName("genreRelationView")
        self.setProperty("genreView", self.VIEW)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self.setAccessibleName(self.TITLE() if self.TITLE is not None else self.VIEW)
        self._theme: str | None = None
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._layout_done)
        self._runner.failed.connect(self._layout_failed)
        self._wanted: LayoutKey | None = None
        self._plan: object | None = None
        self._marks: dict[str, Mark] = {}
        self._order: list[str] = []
        self._hover: str | None = None
        self._focus_key: str | None = None
        self._selected: str | None = None
        self._arranging = False
        self._error = ""
        self._press: QPointF | None = None
        self._dragged = False
        self.timings: dict[str, float] = {}
        self._rebuild_timer = deferred_layout_timer(self, self._rebuild)
        # The many thin marks under everything (the wheel's links) are painted into an image off
        # the GUI thread (``_layer_job``), and the GUI thread only draws that image.
        self._layer_runner = TaskRunner(self)
        self._layer_runner.succeeded.connect(self._layer_done)
        self._layer_image: QImage | None = None
        self._layer_key: Hashable = None
        self._layer_wanted: Hashable = None
        # A job still running when the view is deleted is detached, never destroyed running:
        # the view's own deletion, and its window's (deleting a window deletes its children
        # without telling them first; ``showEvent`` watches the window the view is shown in).
        self._guard = DestructionGuard(self, self.release_threads)
        self._window_guard: DestructionGuard | None = None

    def release_threads(self) -> None:
        """Drop the running jobs' results and let their threads end on their own."""

        self._runner.discard()
        self._layer_runner.discard()
        release_threads_before_destruction(
            self, workers=(self._runner.worker, self._layer_runner.worker), wait_ms=0
        )

    def layout_busy(self) -> bool:
        """Whether a layout or layer thread is still running (even a dropped one)."""

        return self._runner.busy or self._layer_runner.busy or self._layer_pending()

    # ---- the image layer ------------------------------------------------------------------------
    def _layer_job(self) -> tuple[Hashable, LayerWork] | None:
        """The layer image this view needs now (key and work), or None without one."""

        return None

    def _request_layer(self) -> None:
        job = self._layer_job()
        if job is None:
            self._layer_wanted = None
            self._layer_image = None
            self._layer_key = None
            return
        key, work = job
        if key == self._layer_key and self._layer_image is not None:
            return
        if key == self._layer_wanted and self._layer_runner.busy:
            return
        self._layer_wanted = key

        def run(_progress: object) -> tuple[Hashable, QImage, float]:
            started = time.perf_counter()
            image = work()
            return key, image, time.perf_counter() - started

        def start() -> None:
            self._layer_runner.start("layer", run)

        self._layer_runner.replace_when_idle(start)

    def _layer_done(self, _phase: str, result: object) -> None:
        if not isinstance(result, tuple) or len(result) != 3 or result[0] != self._layer_wanted:
            return
        self._layer_key = result[0]
        self._layer_image = result[1] if isinstance(result[1], QImage) else None
        self.timings["layer_ms"] = float(result[2]) * 1000
        self.update()

    def _layer_pending(self) -> bool:
        return self._layer_wanted is not None and self._layer_wanted != self._layer_key

    def layer_image(self) -> QImage | None:
        """The current layer image (None while it is painted off the GUI thread)."""

        return self._layer_image if self._layer_key == self._layer_wanted else None

    def latest_layer(self) -> tuple[QImage | None, Hashable]:
        """The newest finished layer image and its key, current or not (a view that pans can
        shift an older image while the new one is painted)."""

        return self._layer_image, self._layer_key

    # ---- theme ----------------------------------------------------------------------------------
    def set_theme(self, theme: str | None) -> None:
        """Fix the colours to ``midnight`` or ``light``; None follows the widget's palette."""

        self._theme = theme
        self._rebuild()

    def theme(self) -> str:
        return self._theme or documentation_theme(self)

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() in {
            QEvent.Type.FontChange,
            QEvent.Type.PaletteChange,
            QEvent.Type.StyleChange,
        }:
            self._rebuild_timer.start()

    # ---- layout ---------------------------------------------------------------------------------
    def _layout_job(self) -> tuple[LayoutKey, LayoutWork] | None:
        """The layout this view needs now (key and work), or None with nothing to lay out."""

        return None

    def _on_plan(self, plan: object) -> None:
        """A new layout landed (reset view state that depends on it)."""

    def _build(self) -> None:
        """Turn the layout into marks for the current size (GUI thread; keep it cheap)."""

    def _reset_figure(self) -> None:
        """A different figure has different queries, even for identically named marks."""
        self._invalidate_picks()
        self._plan = None
        self._hover = None
        self._focus_key = None

    def _invalidate_picks(self, keys: frozenset[str] | None = None) -> None:
        """Discard obsolete picks in this view, not a user's picks in other views."""
        self.picks_invalidated.emit(keys)
        # A standalone panel has no explorer to synchronise its highlight.
        if self._selected is not None and (keys is None or self._selected in keys):
            self.clear_selection()

    def _request_layout(self) -> None:
        job = self._layout_job()
        if job is None:
            self._wanted = None
            self._plan = None
            self._error = ""
            self._arranging = False
            self._runner.discard()
            self._rebuild()
            self.layout_ready.emit()
            return
        key, work = job
        if key == self._wanted and self._plan is not None and not self._arranging:
            return
        self._wanted = key
        cached = LAYOUTS.get(key)
        if cached is not None:
            self.timings["layout_ms"] = 0.0
            self._runner.discard()
            self._accept(cached)
            return
        self._arranging = True
        if self._plan is None:
            self.layout_pending.emit()
        self._error = ""
        self.update()

        def run(_progress: object) -> tuple[LayoutKey, object, float]:
            started = time.perf_counter()
            plan = work()
            return key, plan, time.perf_counter() - started

        def start() -> None:
            self._runner.start("layout", run)

        self._runner.replace_when_idle(start)

    def arranging(self) -> bool:
        """Whether a layout is being computed off the GUI thread."""

        return self._arranging

    def plan(self) -> object | None:
        return self._plan

    def _layout_done(self, _phase: str, result: object) -> None:
        if not isinstance(result, tuple) or len(result) != 3:
            return
        key: LayoutKey = result[0]
        plan: object = result[1]
        seconds = float(result[2])
        LAYOUTS.put(key, plan)
        if key != self._wanted:
            return
        self.timings["layout_ms"] = seconds * 1000
        self._accept(plan)

    def _layout_failed(self, _phase: str, message: str) -> None:
        self._arranging = False
        self._error = words.GRELATIONS_DRAW_FAILED(reason=message)
        self.update()

    def _accept(self, plan: object) -> None:
        self._plan = plan
        self._error = ""
        self._arranging = False
        self._on_plan(plan)
        self._rebuild()
        self.layout_ready.emit()

    def _rebuild(self) -> None:
        started = time.perf_counter()
        self._marks = {}
        self._order = []
        if self._plan is not None and self.width() > 0 and self.height() > 0:
            self._build()
        self.timings["build_ms"] = (time.perf_counter() - started) * 1000
        self._request_layer()
        if self._hover not in self._marks:
            self._hover = None
        if self._focus_key is not None and self._focus_key not in self._marks:
            self._focus_key = None
        self._describe()
        self.update()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        window = self.window()
        if window is not self and (
            self._window_guard is None or self._window_guard.parent() is not window
        ):
            if self._window_guard is not None:
                self._window_guard.deleteLater()
            self._window_guard = DestructionGuard(window, self.release_threads)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._size_changed()

    def _size_changed(self) -> None:
        self._rebuild_timer.start()

    def sizeHint(self) -> QSize:
        return QSize(960, 620)

    # ---- marks, emphasis and selection -----------------------------------------------------------
    def marks(self) -> dict[str, Mark]:
        return dict(self._marks)

    def mark_order(self) -> list[str]:
        return list(self._order)

    def _add_mark(self, mark: Mark, *, focusable: bool = True) -> None:
        self._marks[mark.key] = mark
        if focusable:
            self._order.append(mark.key)

    def _related(self, key: str) -> set[str]:
        """The marks that stay with ``key`` when it is hovered or selected (itself included)."""

        return {key}

    def focal_key(self) -> str | None:
        """The mark the view is showing in context: the hovered one, else the selection."""

        # Rows beyond the drawing's limit have no mark to emphasise.
        return self._hover or (self._selected if self._selected in self._marks else None)

    def emphasis(self) -> set[str] | None:
        """The marks shown at full strength, or None when nothing is hovered or selected."""

        focal = self.focal_key()
        return None if focal is None else self._related(focal)

    def faded(self, key: str, emphasis: set[str] | None) -> bool:
        return emphasis is not None and key not in emphasis

    def fade(self) -> float:
        """How visible unrelated marks stay: dimmed to 45 % while a selection is shown and
        nothing is hovered (design system v7), faded further while a mark is hovered."""

        return STYLE.selection_dim if self._hover is None else STYLE.fade_opacity

    def _selection_for(self, key: str) -> RelationSelection | None:
        return None

    def _tooltip_for(self, key: str) -> str:
        return ""

    def selection(self) -> RelationSelection | None:
        return None if self._selected is None else self._selection_for(self._selected)

    def selected_key(self) -> str | None:
        return self._selected

    def hovered_key(self) -> str | None:
        return self._hover

    def focused_key(self) -> str | None:
        return self._focus_key

    def select_key(self, key: str | None) -> bool:
        """Select the mark ``key`` (None clears); False when it is not selectable."""

        if key is None:
            self.clear_selection()
            return True
        selection = self._selection_for(key)
        if selection is None:
            # A counted but unopenable row must not offer the previous mark's tracks.
            self.clear_selection()
            return False
        self._selected = key
        self.selection_changed.emit(selection)
        self._describe()
        self.update()
        return True

    def clear_selection(self) -> None:
        # A deliberate clear also dismisses picks carried over from another chart.
        self._selected = None
        self.selection_changed.emit(None)
        self._describe()
        self.update()

    def set_hover(self, key: str | None) -> None:
        if key == self._hover:
            return
        self._hover = key
        self.hovered.emit(key)
        self.update()

    # ---- hit testing -----------------------------------------------------------------------------
    def mark_at(self, position: QPointF) -> str | None:
        for key in reversed(list(self._marks)):
            mark = self._marks[key]
            if mark.bounds.contains(position) and mark.path.contains(position):
                return key
        return None

    def mark_centre(self, key: str) -> QPointF:
        mark = self._marks.get(key)
        return QPointF() if mark is None else mark.bounds.center()

    # ---- mouse -----------------------------------------------------------------------------------
    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        position = event.position()
        if self._press is not None and event.buttons() & Qt.MouseButton.LeftButton:
            if (position - self._press).manhattanLength() > DRAG_SLOP:
                self._dragged = True
            if self._dragged and self._drag(self._press, position):
                self._press = position
                return
        key = self.mark_at(position)
        self.set_hover(key)
        if key is None:
            QToolTip.hideText()
        else:
            tip = self._tooltip_for(key)
            if tip:
                QToolTip.showText(event.globalPosition().toPoint(), tip, self, self._tip_rect(key))
        super().mouseMoveEvent(event)

    def _tip_rect(self, key: str) -> QRect:
        mark = self._marks.get(key)
        return QRect() if mark is None else mark.bounds.toAlignedRect()

    def _drag(self, start: QPointF, end: QPointF) -> bool:
        """A drag from ``start`` to ``end`` (a view that pans returns True)."""

        return False

    def leaveEvent(self, event: QEvent) -> None:
        self.set_hover(None)
        QToolTip.hideText()
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._press = event.position()
            self._dragged = False
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._press is not None:
            dragged = self._dragged
            self._press = None
            self._dragged = False
            if not dragged:
                self.click(event.position())
        super().mouseReleaseEvent(event)

    def click(self, position: QPointF) -> None:
        """A plain click at ``position``: select the mark there, or clear the selection."""

        key = self.mark_at(position)
        if key is None:
            self.clear_selection()
            return
        self._focus_key = key
        if not self._handle_click(key):
            self.select_key(key)

    def _handle_click(self, key: str) -> bool:
        """A view-specific click (a tree's expand button); True when handled."""

        return False

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        key = self.mark_at(event.position())
        if key is not None and self.select_key(key):
            selection = self._selection_for(key)
            if selection is not None:
                self.activated.emit(selection)
        super().mouseDoubleClickEvent(event)

    # ---- keyboard -------------------------------------------------------------------------------
    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        if key in {Qt.Key.Key_Right, Qt.Key.Key_Down}:
            self.move_focus(1)
        elif key in {Qt.Key.Key_Left, Qt.Key.Key_Up}:
            self.move_focus(-1)
        elif key == Qt.Key.Key_Home:
            self.move_focus_to(0)
        elif key == Qt.Key.Key_End:
            self.move_focus_to(len(self._order) - 1)
        elif key == Qt.Key.Key_Space and self._focus_key is not None:
            if self._selected == self._focus_key and not (
                event.modifiers() & Qt.KeyboardModifier.ControlModifier
            ):
                self.clear_selection()
            else:
                self.select_key(self._focus_key)
        elif key in {Qt.Key.Key_Return, Qt.Key.Key_Enter} and self._focus_key is not None:
            if self.select_key(self._focus_key):
                selection = self._selection_for(self._focus_key)
                if selection is not None:
                    self.activated.emit(selection)
        elif key == Qt.Key.Key_Escape:
            self.clear_selection()
        else:
            super().keyPressEvent(event)
            return
        event.accept()

    def move_focus(self, step: int) -> None:
        if not self._order:
            return
        if self._focus_key is not None and self._focus_key in self._order:
            index = self._order.index(self._focus_key) + step
        else:
            index = 0 if step > 0 else len(self._order) - 1
        self.move_focus_to(max(0, min(len(self._order) - 1, index)))

    def move_focus_to(self, index: int) -> None:
        if not self._order:
            return
        self._focus_key = self._order[max(0, min(len(self._order) - 1, index))]
        self._hover = self._focus_key
        self._reveal(self._focus_key)
        self._show_focus_tip()
        self.update()

    def _reveal(self, key: str) -> None:
        """Bring ``key`` into view (a view that pans or scrolls overrides it)."""

    def _show_focus_tip(self) -> None:
        if self._focus_key is None or not self.isVisible():
            return
        tip = self._tooltip_for(self._focus_key)
        if tip:
            centre = self.mark_centre(self._focus_key)
            QToolTip.showText(
                self.mapToGlobal(QPoint(int(centre.x()), int(centre.y()))),
                tip,
                self,
                self._tip_rect(self._focus_key),
            )

    def focusInEvent(self, event: QFocusEvent) -> None:
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event: QFocusEvent) -> None:
        super().focusOutEvent(event)
        if self._hover == self._focus_key:
            self._hover = None
        QToolTip.hideText()
        self.update()

    def note(self) -> str:
        """A sentence on anything folded or left out of the picture (empty when nothing is)."""

        return ""

    def table(self) -> tuple[list[str], list[list[object]], list[str]]:
        """Every figure as table rows (headers, rows, each row's mark key or "")."""

        return [], [], []

    # ---- accessibility --------------------------------------------------------------------------
    def describe(self) -> str:
        """The view in a sentence or two for assistive technology."""

        return ""

    def _describe(self) -> None:
        text = self.describe()
        selection = self.selection()
        if selection is not None:
            selected = words.GRELATIONS_SELECTED(
                label=selection.display_label or selection.label, n=selection.count
            )
            text = f"{text} {selected}".strip()
        self.setAccessibleDescription(text)

    # ---- painting -------------------------------------------------------------------------------
    def paintEvent(self, event: QPaintEvent) -> None:
        started = time.perf_counter()
        with widget_painter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
            theme = self.theme()
            if self._error:
                self._paint_message(painter, theme, self._error)
            elif self._plan is None:
                self._paint_message(
                    painter,
                    theme,
                    words.GRELATIONS_ARRANGING() if self._arranging else self.EMPTY_TEXT(),
                )
            else:
                self._paint(painter, theme)
                if self._focus_key is not None and self.hasFocus():
                    self._paint_focus(painter, theme, self._focus_key)
        self.timings["paint_ms"] = (time.perf_counter() - started) * 1000

    def _paint(self, painter: QPainter, theme: str) -> None:
        """Paint the layout (subclasses)."""

    def _paint_focus(self, painter: QPainter, theme: str, key: str) -> None:
        mark = self._marks.get(key)
        if mark is None:
            return
        painter.save()
        pen = QPen(colour(theme, "focus"), STYLE.focus_width)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(mark.bounds.adjusted(-3, -3, 3, 3), 4, 4)
        painter.restore()

    def _paint_message(self, painter: QPainter, theme: str, text: str) -> None:
        painter.save()
        painter.setPen(colour(theme, "muted"))
        painter.setFont(caption_font(self.font(), 1.0))
        painter.drawText(
            QRectF(self.rect()).adjusted(16, 16, -16, -16),
            Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
            text,
        )
        painter.restore()

    def metrics(self) -> QFontMetricsF:
        return QFontMetricsF(self.font())


def faded_colour(base: QColor, faded: bool, opacity: float = STYLE.fade_opacity) -> QColor:
    if not faded:
        return base
    value = QColor(base)
    value.setAlphaF(base.alphaF() * opacity)
    return value


__all__ = [
    "LAYOUTS",
    "LayoutCache",
    "Mark",
    "RelationView",
    "faded_colour",
    "mark_from_path",
    "mark_from_rect",
]
