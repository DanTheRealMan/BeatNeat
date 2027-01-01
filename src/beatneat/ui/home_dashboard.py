"""The figures and configuration facts on the Home dashboard (0.8.59: the Waiting for you
strip of decision shortcuts is gone; Your decisions carries them).

0.8.59: the Configuration and health card itself is ``ui/home_configuration_panel.py``. 0.8.62:
Home's "needs you" badges are gone; the other workspaces'
title rows have the Needs you button (``ui/needs_you.py``)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import (
    QGridLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.library_analytics import HomeHealth
from beatneat.messages import viewing_draft
from beatneat.ui import messages_home as first
from beatneat.ui import review_messages as msg
from beatneat.ui.deferred_layout import deferred_layout_timer
from beatneat.ui.home_health import trend_text

Tone = Literal["neutral", "ok", "attention"]


# The groups of Configuration and health's checks, in their order (0.8.59).
STATUS_GROUPS: tuple[str, ...] = (
    "Library & storage",
    "Identification",
    "Media servers",
    "This computer",
)


@dataclass(frozen=True, slots=True)
class StatusRow:
    label: str
    detail: str
    state: str
    tone: Tone = "neutral"
    checked_at: datetime | None = None
    destination: str = ""
    # What the user needs to do or know, as a short sentence without a full stop
    # ("Database backup is overdue"). Home's needs strip and the Needs you list show it, not the
    # label.
    need: str = ""
    # 0.8.59 (Configuration and health, needs first then grouped). The need's second line, in
    # full sentences: what happened or why it matters.
    why: str = ""
    # The need's age or deadline ("9 days old", "36 days left", "since 09:12"), a quieter line
    # under it ("due since 24 Nov"), and when it fell or falls due (it orders the needs, and
    # picks a calendar for a deadline still ahead or a clock for an age).
    due: str = ""
    due_note: str = ""
    due_at: datetime | None = None
    # The Fix button's words ("Create backup…"); the button opens ``destination``.
    action: str = ""
    # A check that fails (it did not answer), rather than one that waits on you: it leads the
    # needs with a solid red tile and a cross.
    failing: bool = False
    # Where the check is listed (one of STATUS_GROUPS; "" is This computer) and its icon
    # (ui/home_health_icons.ICON_SHAPES).
    group: str = ""
    icon: str = ""
    # A neutral check that is off or not checked yet (a muted dash), rather than one shown
    # for information (an accent "i").
    off: bool = False
    # A share of a limit drawn as a small meter after the detail (0 to 100), and a short
    # accent tag after it ("3 updates waiting").
    share: float | None = None
    tag: str = ""
    # 0.8.62: the key of the notice (``ui/shell_banners``) the row stands for on Home ("" for a
    # check of its own). The Needs you list shows that notice itself, with its actions.
    banner: str = ""


def ordered_needs(rows: tuple[StatusRow, ...]) -> tuple[StatusRow, ...]:
    """The rows that need the user, in the order Home lists them: failing checks first, then the
    most overdue or the soonest deadline, then the rest in their list order."""

    far = datetime.max.replace(tzinfo=UTC)
    needs = [row for row in rows if row.tone == "attention"]
    return tuple(
        sorted(
            needs,
            key=lambda row: (not row.failing, row.due_at is None, row.due_at or far),
        )
    )


def freshness(checked_at: datetime, *, now: datetime | None = None) -> str:
    elapsed = max(0, int(((now or datetime.now(UTC)) - checked_at).total_seconds()))
    if elapsed < 60:
        return msg.HOME_NOW()
    if elapsed < 3600:
        return msg.HOME_MINUTES_AGO(count=elapsed // 60)
    if elapsed < 86400:
        return msg.HOME_HOURS_AGO(count=elapsed // 3600)
    days = elapsed // 86400
    if not viewing_draft():
        return f"{days} day{'s' if days != 1 else ''} ago"
    return msg.HOME_DAYS_AGO(n=days)


class FigureCard(QPushButton):
    def __init__(self, key: str, title: str, *, has_share: bool) -> None:
        super().__init__()
        self.setProperty("homeFigure", True)
        self.setProperty("actionIcon", "none")
        self.setAccessibleName(title)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(3)
        self.name = QLabel(title)
        self.name.setWordWrap(viewing_draft())
        self.name.setObjectName(f"homeFigureName{key.title()}")
        layout.addWidget(self.name)
        self.figure = QLabel("—")
        self.figure.setObjectName("homeFigureNumber")
        layout.addWidget(self.figure)
        # Parented at once (0.8.61): shown without a parent, the bar was a window for a moment.
        self.bar = QProgressBar(self)
        self.bar.setObjectName("homeFigureProgress")
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        # 0.9.11: a card without a bar keeps its line free, so every card's words line up.
        kept = self.bar.sizePolicy()
        kept.setRetainSizeWhenHidden(True)
        self.bar.setSizePolicy(kept)
        self.bar.setVisible(has_share)
        self.bar.setAccessibleName(msg.HOME_SHARE(name=title))
        layout.addWidget(self.bar)
        self.detail = QLabel(msg.HOME_READING())
        self.detail.setObjectName("homeFigureDetail")
        self.detail.setWordWrap(True)
        self.detail.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.detail)
        layout.addStretch(1)

    def set_figure(self, figure: str, detail: str, *, percent: float | None = None) -> None:
        self.figure.setText(figure)
        self.detail.setText(detail)
        self.bar.setValue(round((percent or 0) * 10))
        self.setAccessibleName(f"{self.name.text()}. {figure}. {detail}")
        self.setToolTip(f"{self.name.text()} · {figure} · {detail}")


class LibraryFigures(QWidget):
    activated = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("homeLibraryFigures")
        self.setAccessibleName(msg.HOME_FIGURES())
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setSpacing(8)
        self._cards: dict[str, FigureCard] = {}
        self._columns = 0
        self._tracks: tuple[int, int] | None = None
        self._health: HomeHealth | None = None
        self._pipeline: tuple[int, int, int] | None = None
        self._received_health = False
        self._pending_render = False
        # 0.8.60: the cards a hidden Home deferred are built after the show event (a layout
        # change inside it can re-enter the parent layout).
        self._render_timer = deferred_layout_timer(self, self._render_pending)
        self._loading = QLabel(msg.HOME_READING_FIGURES())
        self._loading.setObjectName("homeFigureDetail")
        self._grid.addWidget(self._loading, 0, 0)
        self.arrange(3)

    def _ensure_cards(self) -> None:
        if self._cards:
            return
        self._grid.removeWidget(self._loading)
        self._loading.hide()
        for key, label, share in (
            ("library", msg.HOME_TRACKS(), False),
            ("identified", msg.HOME_IDENTIFIED(), True),
            ("with_cover", msg.HOME_COVER(), True),
            ("fingerprinted", msg.HOME_FINGERPRINTED(), True),
            ("lossless", msg.HOME_LOSSLESS(), True),
            ("changes", msg.HOME_CHANGES_WRITTEN(), False),
        ):
            card = FigureCard(key, label, has_share=share)
            card.clicked.connect(lambda _checked=False, k=key: self.activated.emit(k))
            self._cards[key] = card
        columns, self._columns = self._columns, 0
        self.arrange(columns or 3)

    def arrange(self, columns: int) -> None:
        if columns == self._columns:
            return
        self._columns = columns
        for index, card in enumerate(self._cards.values()):
            self._grid.removeWidget(card)
            self._grid.addWidget(card, index // columns, index % columns)
        for index in range(len(self._cards)):
            self._grid.setColumnStretch(index, int(index < columns))

    def clear_totals(self, message: str) -> None:
        self._tracks = None
        self._health = None
        self._received_health = False
        self._pending_render = False
        self._loading.setText(message)
        for card in self._cards.values():
            card.set_figure("—", message)

    def set_pipeline(self, total: int, fingerprints: int | None, identified: int | None) -> None:
        if fingerprints is None or identified is None:
            return
        self._pipeline = total, fingerprints, identified
        if not self._defer_render():
            self._render_pipeline()

    def _render_pipeline(self) -> None:
        if self._pipeline is None:
            return
        self._ensure_cards()
        total, fingerprints, identified = self._pipeline
        for key, count in (("fingerprinted", fingerprints), ("identified", identified)):
            percent = count * 100 / total if total else None
            self._cards[key].set_figure(
                "—" if percent is None else msg.HOME_PERCENT(value=round(percent, 1)),
                first.TOTAL(done=count, total=total),
                percent=percent,
            )

    def set_tracks(self, count: int, intake: int) -> None:
        self._tracks = (count, intake)
        if not self._defer_render():
            self._render_tracks()

    def _defer_render(self) -> bool:
        if self.window().isVisible() and not self.isVisible():
            self._pending_render = True
            return True
        return False

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if self._pending_render:
            self._render_timer.start()

    def _render_pending(self) -> None:
        if not self._pending_render or not self.isVisible():
            return
        self._pending_render = False
        if self._received_health:
            self._render_health()
        else:
            self._render_tracks()
            self._render_pipeline()

    def _render_tracks(self) -> None:
        if self._tracks is None:
            return
        self._ensure_cards()
        count, intake = self._tracks
        detail = msg.HOME_INTAKE(count=intake) if intake else msg.HOME_INDEXED()
        health = self._health
        if health is not None and health.baseline_tracks is not None:
            change = count - health.baseline_tracks
            if change:
                span = (
                    msg.HOME_SPAN_DAYS(days=health.trend_days)
                    if health.baseline_complete
                    else msg.HOME_OLD_SNAPSHOT()
                )
                detail = f"{'+' if change > 0 else ''}{msg.HOME_NUMBER(value=change)} {span}" + (
                    " · " + msg.HOME_INTAKE(count=intake) if intake else ""
                )
        self._cards["library"].set_figure(msg.HOME_NUMBER(value=count), detail)

    def set_health(self, health: HomeHealth | None) -> None:
        self._health = health
        self._received_health = True
        if not self._defer_render():
            self._render_health()

    def _render_health(self) -> None:
        health = self._health
        self._ensure_cards()
        self._render_tracks()
        if health is None or not health.has_snapshot:
            for key in ("identified", "with_cover", "fingerprinted", "lossless"):
                self._cards[key].set_figure("—", msg.HOME_WAITING_SNAPSHOT())
        self._render_pipeline()
        if health is None:
            self._cards["changes"].set_figure("—", msg.HOME_JOURNAL_ERROR())
            return
        for share in health.shares:
            if self._pipeline is not None and share.key in {"identified", "fingerprinted"}:
                continue
            percent = share.percent
            self._cards[share.key].set_figure(
                "—" if percent is None else msg.HOME_PERCENT(value=round(percent, 1)),
                trend_text(share, health) or msg.HOME_SNAPSHOT(),
                percent=percent,
            )
        if health.has_snapshot:
            lossless = health.lossless_share
            percent = None if lossless is None else lossless.percent
            self._cards["lossless"].set_figure(
                "—" if percent is None else msg.HOME_PERCENT(value=round(percent, 1)),
                trend_text(lossless, health)
                if lossless is not None
                else msg.HOME_SNAPSHOT_MISSING(),
                percent=percent,
            )
        if health.recent_changes is not None:
            self._cards["changes"].set_figure(
                msg.HOME_NUMBER(value=health.recent_changes),
                msg.HOME_LAST_PERIOD(days=health.trend_days),
            )
        else:
            count = health.weekly_changes[-1][1] if health.weekly_changes else 0
            self._cards["changes"].set_figure(msg.HOME_NUMBER(value=count), msg.HOME_THIS_WEEK())
