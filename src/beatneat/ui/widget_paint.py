"""Keep exceptions from a widget's drawing code inside the Qt paint callback."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QWidget

_LOG = logging.getLogger(__name__)
# Stable diagnostic for support. Only the widget and exception types enter the log.
_PAINT_FAILURE = "Could not finish painting %s (%s)"
# Tests collect every failed frame, even if support already has a warning for this kind.
_on_paint_error: Callable[[str], None] | None = None


@contextmanager
def widget_painter(widget: QWidget) -> Iterator[QPainter]:
    """Finish even a partial frame before returning to Qt. Retry normally on the next paint."""

    painter = QPainter(widget)
    try:
        try:
            yield painter
        finally:
            painter.end()
    except Exception as error:
        # The exception and its traceback can contain track names or paths. Remember only
        # the kind on this instance, without keeping the widget alive in a global registry.
        reported = vars(widget).setdefault("_reported_paint_errors", set())
        kind = type(error)
        if kind not in reported:
            reported.add(kind)
            _LOG.warning(_PAINT_FAILURE, type(widget).__name__, kind.__name__)
        if _on_paint_error is not None:
            _on_paint_error(_PAINT_FAILURE % (type(widget).__name__, kind.__name__))
