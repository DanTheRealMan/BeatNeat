"""The two BeatNeat status drawings, on a 16-unit grid. Only static paths enter Qt SVG."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from functools import lru_cache

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QGuiApplication, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

from beatneat.application.service_control import State, View

_TILE = (
    "M4 .5H12A3.5 3.5 0 0 1 15.5 4V12A3.5 3.5 0 0 1 12 15.5H4"
    "A3.5 3.5 0 0 1 .5 12V4A3.5 3.5 0 0 1 4 .5Z"
)
_N = "M2.5 11L5 11L5 5L11 11L11 5L13 5"
_RAISED_N = "M2.5 9L5 9L5 3L11 9L11 3L13 3"

type Stroke = tuple[str, float]


@dataclass(frozen=True)
class _Drawing:
    circle: str
    cut: str
    square: str
    square_cut: str
    ring: Stroke
    open_square: Stroke
    bang: Stroke
    cross: Stroke
    up: Stroke


_SMALL = _Drawing(
    "M12 8A4 4 0 1 1 11.99 8Z",
    "M12 7A5 5 0 1 1 11.99 7Z",
    "M9 8H15A1 1 0 0 1 16 9V15A1 1 0 0 1 15 16H9A1 1 0 0 1 8 15V9A1 1 0 0 1 9 8Z",
    "M7 7H17V17H7Z",
    ("M12 9A3 3 0 1 1 9 12", 2),
    ("M9 9H15V15H9Z", 2),
    ("M12 9V12M12 13V15", 2),
    ("M9 9.5H11M13 9.5H15M10 10.5H14M11 11.5H13M11 12.5H13M10 13.5H14M9 14.5H11M13 14.5H15", 1),
    ("M11 9.5H13M10 10.5H14M9 11.5H15M11 12.5H13M11 13.5H13M11 14.5H13", 1),
)
_LARGE = _Drawing(
    "M12.4 8.8A3.6 3.6 0 1 1 12.39 8.8Z",
    "M12.4 7.9A4.5 4.5 0 1 1 12.39 7.9Z",
    "M9.8 8.9H15A1 1 0 0 1 16 9.9V15A1 1 0 0 1 15 16H9.8A1 1 0 0 1 8.8 15V9.9A1 1 0 0 1 9.8 8.9Z",
    "M8 8H17V17H8Z",
    ("M12.5 9.8A2.7 2.7 0 1 1 9.8 12.5", 1.6),
    ("M9.7 9.7H15.1V15.1H9.7Z", 1.6),
    ("M12.4 10V12.9M12.4 13.7V15", 1.3),
    ("M10.6 10.6L14.2 14.2M14.2 10.6L10.6 14.2", 1.3),
    ("M12.4 14.8V10.6M10.4 12.3L12.4 10.3L14.4 12.3", 1.2),
)


def taskbar_dark() -> bool:
    """Windows has separate settings for the shell and app windows."""
    if sys.platform == "win32" and QGuiApplication.platformName() == "windows":
        import winreg

        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
            ) as key:
                value, kind = winreg.QueryValueEx(key, "SystemUsesLightTheme")
            if kind == winreg.REG_DWORD and value in (0, 1):
                return bool(value == 0)
        except OSError:
            pass
    return QGuiApplication.styleHints().colorScheme() != Qt.ColorScheme.Light


def icon_state(view: View) -> tuple[State, int]:
    """Badge priority is independent of the permissions and commands of the current view."""
    state = view.state
    if state in ("occupied", "unreachable"):
        return "attention", 0
    if state == "down" or view.observation is None:
        return state, 0
    status = view.observation.status
    if status.attention:
        return "attention", 0
    if status.starting:
        return "starting", 0
    if status.stopping or view.observation.exiting:
        return "stopping", 0
    if (view.facts is not None and view.facts.space_level == 2) or (
        view.health is not None and view.health.space_level == 2
    ):
        return "attention", 0
    if status.busy:
        job = status.work
        step = 8 * (job.done or 0) // job.total if job.total else 0
        return "working", min(8, max(0, step))
    return state, 0


def _paint(state: State, size: int, dark: bool, mono: bool, step: int) -> QPixmap:
    drawing = _SMALL if size == 16 else _LARGE
    stopped = state == "stopped"
    working = state == "working"
    plain = "#F2F4F8" if dark else "#171A22"
    on = "#0A0C11" if dark else "#FFFFFF"
    ink = "#7C8CF8"
    tile = "#0E1020"
    outline = "#2A2F55"
    if stopped:
        tile = "#232938" if dark else "#FFFFFF"
        outline = "#6A7691" if dark else "#7A8396"
        ink = "#8C97AC" if dark else "#5F697C"

    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    def render(source: str, *, erase: bool = False) -> None:
        svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16">{source}</svg>'
        painter.save()
        if erase:
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationOut)
        QSvgRenderer(QByteArray(svg.encode("ascii"))).render(painter, QRectF(0, 0, size, size))
        painter.restore()

    if not mono:
        render(f'<path d="{_TILE}" fill="{tile}" stroke="{outline}" stroke-width=".6"/>')
    dot = plain if mono else "none" if stopped else "#B7A6FF"
    render(
        f'<g opacity="{0.5 if mono and stopped else 1}">'
        f'<path d="{_RAISED_N if working else _N}" stroke="{plain if mono else ink}" '
        'fill="none" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>'
        f'<circle cx="13" cy="{3 if working else 5}" r="1.5" fill="{dot}"/></g>'
    )
    if state != "ready":
        square = state in ("stopped", "stopping", "down")
        cut = drawing.square_cut if square else drawing.cut
        if working:
            cut = "M0 12H16V16H0Z"
        gap = "#161A24" if dark else "#EDF0F5"
        render(f'<path d="{cut}" fill="{gap}"/>', erase=mono)

    mark: Stroke | None = None
    mark_ink = plain
    if state == "working":
        track = "#6A7691" if dark else "#A3ABBA"
        render(
            f'<path d="M0 13H16V16H0Z" fill="{plain if mono else track}" '
            f'fill-opacity="{1 / 3 if mono else 1}"/>'
        )
        if step:
            mark = f"M0 14.5H{2 * step}", 3
    elif state == "starting":
        mark = drawing.ring
    elif state == "stopping":
        mark = drawing.open_square
    elif state != "ready":
        shape = drawing.square if state in ("stopped", "down") else drawing.circle
        color = plain
        mark_ink = on
        if state == "down":
            color = "#EE7B73" if dark else "#B8352B"
            mark = drawing.cross
        elif state == "update":
            mark = drawing.up
        elif not stopped:
            color = "#AAB4FF" if dark else "#3644C4"
            mark = drawing.bang
        render(f'<path d="{shape}" fill="{plain if mono else color}"/>')
    if mark:
        path, width = mark
        render(
            f'<path d="{path}" fill="none" stroke="{mark_ink}" stroke-width="{width}"/>',
            erase=mono and mark_ink == on,
        )
    painter.end()
    return pixmap


@lru_cache(maxsize=48)
def badge(
    state: State,
    writing: bool = False,
    *,
    dark: bool = True,
    step: int = 0,
    monochrome: bool = sys.platform == "darwin",
) -> QIcon:
    """Writing is announced in words. Its progress uses the same mark as other work."""
    icon = QIcon()
    for size in (16, 18, 20, 22, 24, 32, 36, 40, 48, 64):
        icon.addPixmap(_paint(state, size, dark, monochrome, step))
    icon.setIsMask(monochrome)
    return icon
