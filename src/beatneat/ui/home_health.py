"""Home's library health (0.8.6): how complete the library is and how it is changing.

The panel replaces 0.8.4's placeholder. From the latest library statistics snapshot
(``application/library_analytics.read_home_health``):

* three **meters**: Identified, With a cover and Fingerprinted, each with its change since the
  snapshot a week before ("up 2.1 points in 7 days"), or a plain line while there is not enough
  history yet (the snapshots started with 0.8.4);
* **Formats**: a thin segmented bar of the two largest formats and the rest, its figures in the
  legend beside it;
* **Changes per week**: columns of the last eight weeks, from the transaction journals (the same
  rules as the snapshots' change counts).

Every chart opens its tracks in Library (or Activity for the changes), **Table** shows the same
figures as a table, and **Open Analytics** opens the Analytics workspace. Home reads all of this
off the GUI thread with its other facts and hands it in (``set_health``).

Under the charts sit the checks Home reads with them: albums without a cover (Open Albums), paths
too long to write (Shorten names), older fingerprint failures (Preview retry…), unreadable files
and files that failed the full decode check (Show files), the saved check-up (Open the check-up),
albums Plex split after writes (Open Duplicate albums) and the recovery folder (Open Settings).
0.8.59 (``ui/home_quality.py``): they are grouped as **Needs you** (rows with an icon, a count and
the action) and then **All good** (folded green chips); each setter still takes Home's words.
"""

from __future__ import annotations

from collections.abc import Generator
from datetime import date
from typing import TYPE_CHECKING

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.library_analytics import (
    HealthShare,
    HomeHealth,
    MetricResult,
    MetricRow,
    MetricSeries,
    day_label,
    format_label,
    history_drill,
    library_drill,
)
from beatneat.messages import viewing_draft
from beatneat.ui import messages_home as home_words
from beatneat.ui import review_messages as msg
from beatneat.ui.action_icons import NO_ACTION_ICON, set_action_icon
from beatneat.ui.charts import (
    ChartLegend,
    ChartView,
    Meter,
    MeterList,
    SortItem,
    format_percent,
    legend_entries,
    prepare_table,
)
from beatneat.ui.deferred_layout import deferred_layout_timer
from beatneat.ui.home_quality import (
    QualityChip,
    QualityLines,
    QualityRow,
    albums_item,
    checkup_item,
    decode_item,
    paths_item,
    recovery_item,
    retry_item,
    splits_item,
    unreadable_item,
)
from beatneat.ui.table_widgets import (
    PersistentTableBehavior,
    fit_table_contents,
    remember_table_layout,
)
from beatneat.ui.tool_words import open_words

if TYPE_CHECKING:
    from beatneat.application.unreadable_files import HealthFingerprints

type Drill = dict[str, object]

# Below this card width a row's action drops under its detail (the board's narrow card).
WRAP_BELOW = 460

NO_SNAPSHOT = msg.HOME_NO_SNAPSHOT.text
# Each meter's drill-down: the tracks that have it.
_SHARE_DRILLS: dict[str, Drill] = {
    "identified": library_drill("identification", "identified", "Identified tracks"),
    "with_cover": library_drill("has_cover", "yes", "Tracks with a cover"),
    "fingerprinted": library_drill("fingerprint", "ready", "Fingerprinted tracks"),
}


def trend_text(share: HealthShare, health: HomeHealth) -> str:
    """The meter's caption: its change since the baseline, or why there is none yet."""

    if share.change_points is None:
        if health.snapshot_at is None:
            return ""
        return msg.HOME_TREND_MISSING()
    points = share.change_points
    if health.baseline_complete:
        span = msg.HOME_SPAN_DAYS(days=health.trend_days)
    elif health.baseline_at is not None:
        span = msg.HOME_SINCE(
            when=msg.HOME_DATE(date=health.baseline_at.astimezone().date())
            if viewing_draft()
            else day_label(health.baseline_at.astimezone().date().isoformat())
        )
    else:
        span = ""
    if abs(points) < 0.05:
        return f"{msg.HOME_STEADY()} {span}".strip() + "."
    direction = msg.HOME_TREND_UP if points > 0 else msg.HOME_TREND_DOWN
    change = direction(
        amount=msg.HOME_NUMBER(value=round(abs(points), 1))
        if viewing_draft()
        else f"{abs(points):.1f}"
    )
    return f"{change} {span}".strip() + "."


def _share_label(share: HealthShare) -> str:
    names = {
        "identified": msg.HOME_IDENTIFIED,
        "fingerprinted": msg.HOME_FINGERPRINTED,
        "with_cover": msg.HOME_COVER,
    }
    return names[share.key]() if viewing_draft() and share.key in names else share.label


def _percent(value: float) -> str:
    return msg.HOME_PERCENT(value=round(value, 1)) if viewing_draft() else format_percent(value)


def short_trend(share: HealthShare) -> str:
    """The table's change column: ``up 2.1 points``, ``no change`` or ``no history yet``."""

    points = share.change_points
    if points is None:
        return msg.HOME_NO_HISTORY()
    if abs(points) < 0.05:
        return msg.HOME_STEADY().lower()
    direction = msg.HOME_TREND_UP if points > 0 else msg.HOME_TREND_DOWN
    return direction(
        amount=msg.HOME_NUMBER(value=round(abs(points), 1))
        if viewing_draft()
        else f"{abs(points):.1f}"
    ).lower()


def formats_result(health: HomeHealth) -> MetricResult:
    """The formats bar as a figure (two largest formats and the rest)."""

    rows = tuple(
        MetricRow(
            name,
            msg.HOME_OTHER() if name == "other" else format_label(name),
            (float(count),),
            drill=None if name == "other" else library_drill("format", name, format_label(name)),
            other=name == "other",
        )
        for name, count in health.formats
    )
    total = float(sum(count for _name, count in health.formats)) or None
    return MetricResult(
        metric="home_formats",
        title=msg.HOME_FORMATS(),
        form="segmented",
        unit="tracks",
        source="snapshots",
        filtered=False,
        series=(MetricSeries("tracks", msg.HOME_TRACKS()),),
        rows=rows,
        total=total,
    )


def weekly_result(health: HomeHealth) -> MetricResult:
    """The changes per week as a figure (oldest week first)."""

    history = history_drill("file", "File transactions")
    rows = tuple(
        MetricRow(
            monday.isoformat(),
            _short_day(monday),
            (float(count),),
            drill=history,
            detail=msg.HOME_WEEK(
                label=msg.HOME_DATE(date=monday)
                if viewing_draft()
                else day_label(monday.isoformat())
            ),
        )
        for monday, count in health.weekly_changes
    )
    empty = not any(count for _monday, count in health.weekly_changes)
    return MetricResult(
        metric="home_changes_per_week",
        title=msg.HOME_WEEKLY(),
        form="columns",
        unit="changes",
        source="journals",
        filtered=False,
        series=(MetricSeries("changes", msg.HOME_CHANGES()),),
        rows=rows,
        drill=history,
        drill_label=msg.HOME_SEE_ACTIVITY(),
        note=msg.HOME_EMPTY_WEEKS(n=len(rows)) if empty else "",
    )


def age_words(seconds: float) -> str:
    """How long ago, in words ("just now", "12 min ago", "3 h ago", "2 days ago")."""

    seconds = max(0.0, seconds)
    if seconds < 60:
        return "just now"
    if seconds < 3600:
        return f"{int(seconds // 60)} min ago"
    if seconds < 2 * 86_400:
        return f"{int(seconds // 3600)} h ago"
    return f"{int(seconds // 86_400)} days ago"


def _short_day(day: date) -> str:
    return (
        msg.HOME_DATE(date=day) if viewing_draft() else day_label(day.isoformat()).rsplit(" ", 1)[0]
    )


class HomeHealthPanel(QFrame):
    """Home's library health: meters, formats and changes per week, with a table view, and the
    checks under them grouped as Needs you, then All good (``quality``)."""

    analytics_requested = Signal()
    checkup_requested = Signal()
    drill_requested = Signal(object)
    # The albums line's Open Albums (Library's Albums view on Needs attention).
    albums_requested = Signal()
    # 0.8.x (unreleased): the paths line's Shorten names.
    shorten_requested = Signal()
    # 0.8.x (unreleased; part Y): the fingerprint lines' Retry and Show files.
    retry_fingerprints_requested = Signal()
    unreadable_requested = Signal()
    # 0.8.37 (part RP): the full-decode line's Show files.
    decode_verify_requested = Signal()
    # 0.8.x (unreleased; part Y9): albums Plex split after writes, listed under ``ask``.
    split_albums_requested = Signal()
    # 0.8.37 (part LE): the recovery folder line's Open Settings.
    recovery_settings_requested = Signal()

    def __init__(
        self, parent: QWidget | None = None, *, show_meters: bool = True, defer_build: bool = False
    ) -> None:
        super().__init__(parent)
        self.setObjectName("homeHealthPanel")
        self.setAccessibleName(msg.HOME_QUALITY())
        self._width_timer = deferred_layout_timer(self, self._follow_width)
        self._wide_minimum = WRAP_BELOW
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        self._show_meters = show_meters
        self._widgets_ready = False
        if not defer_build:
            for _ in self.build_widgets():
                pass

    def build_widgets(self) -> Generator[None, None, None]:
        """Build the card's chart, table and checks before Home places it."""

        layout = QVBoxLayout(self)
        self._layout = layout
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(10)
        self._header = QGridLayout()
        self._header_title = QLabel(msg.HOME_QUALITY())
        self._header_title.setObjectName("homePanelHeading")
        self._header_title.setWordWrap(True)
        self._header.setColumnStretch(0, 1)
        self._compact_header: bool | None = None
        self.table_button = QPushButton(msg.HOME_TABLE())
        self.table_button.setObjectName("homeHealthTableButton")
        self.table_button.setProperty("kind", "quiet")
        self.table_button.setProperty("actionIcon", NO_ACTION_ICON)
        self.table_button.setCheckable(True)
        self.table_button.setAccessibleName(msg.HOME_SHOW_TABLE())
        self.table_button.setToolTip(msg.HOME_TABLE_TIP())
        self.table_button.toggled.connect(self.show_table)
        self.analytics_button = QPushButton(msg.HOME_OPEN_ANALYTICS())
        self.analytics_button.setObjectName("homeOpenAnalyticsButton")
        self.analytics_button.setProperty("kind", "quiet")
        self.analytics_button.setProperty("actionIcon", "chart")
        set_action_icon(self.analytics_button, "chart")
        self.analytics_button.setAccessibleName(msg.HOME_OPEN_ANALYTICS())
        self.analytics_button.setToolTip(msg.HOME_ANALYTICS_TIP())
        self.analytics_button.clicked.connect(self.analytics_requested)
        layout.addLayout(self._header)
        self.set_compact_header(False)
        yield

        self.body = QWidget()
        self.body.setObjectName("homeHealthBody")
        body_layout = QVBoxLayout(self.body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(0)
        charts = QWidget()
        charts.setObjectName("homeHealthCharts")
        charts_layout = QVBoxLayout(charts)
        charts_layout.setContentsMargins(0, 0, 0, 0)
        charts_layout.setSpacing(8)
        self.meters = MeterList()
        self.meters.setObjectName("homeHealthMeters")
        self.meters.setAccessibleName(msg.HOME_METERS())
        self.meters.activated.connect(self.open_share)
        charts_layout.addWidget(self.meters)
        self.formats_caption = _caption(msg.HOME_FORMATS().upper())
        charts_layout.addSpacing(4)
        self.lossless = QLabel(charts)
        self.lossless.setWordWrap(True)
        self.lossless.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.lossless.hide()
        formats_row = QHBoxLayout()
        formats_row.addWidget(self.formats_caption)
        formats_row.addWidget(self.lossless, 1)
        charts_layout.addLayout(formats_row)
        self.formats_chart = ChartView(thin=True)
        self.formats_chart.setObjectName("homeFormatsChart")
        self.formats_chart.activated.connect(self._formats_activated)
        charts_layout.addWidget(self.formats_chart)
        self.formats_legend = ChartLegend()
        self.formats_legend.setObjectName("homeFormatsLegend")
        charts_layout.addWidget(self.formats_legend)
        self.changes_caption = _caption(msg.HOME_WEEKLY().upper())
        charts_layout.addSpacing(4)
        self.written = QLabel(charts)
        self.written.setWordWrap(True)
        self.written.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.written.hide()
        changes_row = QHBoxLayout()
        changes_row.addWidget(self.changes_caption)
        changes_row.addWidget(self.written, 1)
        charts_layout.addLayout(changes_row)
        self.changes_chart = ChartView(compact_height=True)
        self.changes_chart.setObjectName("homeChangesChart")
        self.changes_chart.activated.connect(self._changes_activated)
        charts_layout.addWidget(self.changes_chart)
        body_layout.addWidget(charts)
        self.charts = charts
        yield
        self._list_layout: PersistentTableBehavior | None = None
        self.table = QTableWidget(self.body)
        yield
        self.table.setObjectName("homeHealthTable")
        self.table.setAccessibleName(msg.HOME_TABLE_NAME())
        self.table.setColumnCount(3)
        self.table.setHorizontalHeaderLabels(
            [msg.HOME_MEASURE(), msg.HOME_VALUE(), msg.HOME_CHANGE()]
        )
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        prepare_table(self.table)
        self.table.hide()
        body_layout.addWidget(self.table)
        yield
        layout.addWidget(self.body)
        self.note = QLabel(msg.HOME_READING_HEALTH())
        self.note.setObjectName("homeHealthNote")
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        self._quality_reading = QLabel(msg.HOME_READING_CHECKS())
        self._quality_reading.setObjectName("homeQualityReading")
        self._quality_reading.setWordWrap(True)
        layout.addWidget(self._quality_reading)
        yield
        # 0.8.59: the checks under the charts, Needs you first, then All good (home_quality).
        self.quality = QualityLines(self, defer_build=True)
        yield from self.quality.build_widgets()
        self.quality.action_requested.connect(self._quality_action)
        layout.addWidget(self.quality)
        rows, chips = self.quality.rows, self.quality.chips
        self.snapshot_label = self.quality.snapshot_label
        self.checkup_line, self.checkup_chip = rows["checkup"], chips["checkup"]
        self.albums_line, self.albums_chip = rows["albums"], chips["albums"]
        self.paths_line, self.paths_chip = rows["paths"], chips["paths"]
        self.retry_line, self.fingerprints_chip = rows["retry"], chips["retry"]
        self.unreadable_line, self.readable_chip = rows["unreadable"], chips["unreadable"]
        self.decode_line, self.decode_chip = rows["decode"], chips["decode"]
        self.splits_line, self.splits_chip = rows["splits"], chips["splits"]
        self.recovery_line, self.recovery_chip = rows["recovery"], chips["recovery"]
        self.checkup_button = self.checkup_line.button
        self.albums_button = self.albums_line.button
        self.shorten_button = self.paths_line.button
        self.retry_button = self.retry_line.button
        self.unreadable_button = self.unreadable_line.button
        self.decode_button = self.decode_line.button
        self.splits_button = self.splits_line.button
        self.recovery_button = self.recovery_line.button
        self.set_albums_line("Reading albums…")
        self._health: HomeHealth | None = None
        self._live_shares: dict[str, HealthShare] = {}
        self._formats = formats_result(HomeHealth(None, 0, (), (), ()))
        self._weekly = weekly_result(HomeHealth(None, 0, (), (), ()))
        self._set_charts_visible(False)
        self._widgets_ready = True

    @property
    def health(self) -> HomeHealth | None:
        return self._health

    def set_quality_reading(self, text: str) -> None:
        self._quality_reading.setText(text)
        self._quality_reading.setVisible(bool(text))

    def set_paths_line(self, text: str | None, *, checked: bool = False) -> None:
        """The paths line's words ("2 files have paths too long to write"); ``None`` when there
        is no such file. ``checked``: the check ran, so no line shows Paths under All good
        (otherwise nothing shows, as when the check could not run)."""

        self.quality.set_item("paths", paths_item(text, checked=checked))

    def set_fingerprint_lines(
        self,
        retry: str | None,
        unreadable: str | None,
        *,
        retry_checked: bool = False,
        unreadable_checked: bool = False,
        unreadable_detail: str = "",
        unreadable_left: str = "",
    ) -> None:
        """0.8.x (unreleased; part Y): the older-failures line ("210 files failed to
        fingerprint on an older version of BeatNeat") and the unreadable line ("61 files
        BeatNeat can't read"); ``None`` for nothing to say. ``*_checked``: the files were
        counted (and retries are on), so no line shows the check under All good.
        ``unreadable_left`` (0.9.9): how many files nobody could read yet, in words."""

        self.quality.set_item("retry", retry_item(retry, checked=retry_checked))
        self.quality.set_item(
            "unreadable",
            unreadable_item(
                unreadable,
                checked=unreadable_checked,
                detail=unreadable_detail,
                left=unreadable_left,
            ),
        )

    def set_fingerprint_facts(self, facts: HealthFingerprints | None) -> None:
        """Both fingerprint lines from the background read's facts (None: not read)."""

        if facts is None:
            self.set_fingerprint_lines(None, None)
            return
        self.set_fingerprint_lines(
            facts.outdated_line,
            facts.unreadable_line,
            # With retries off, older failures are not offered: no line and no chip, as before.
            retry_checked=not (facts.never or facts.unread)
            and (facts.retry_offered or not facts.outdated),
            unreadable_checked=True,
            unreadable_detail=facts.unreadable_detail,
            unreadable_left=open_words(facts.unread, 0, facts.never),
        )

    def set_decode_line(
        self,
        text: str | None,
        *,
        checked: bool = False,
        glitches: int = 0,
        verified: int = 0,
        in_scope: int = 0,
    ) -> None:
        """0.8.37 (part RP): the files the Full decode check found damaged ("12 files failed the
        full decode check (3 can't be decoded)"); ``None`` when none did. ``checked``: the check
        has results, so no line shows it under All good. 0.8.64: ``glitches``, the files that
        play with glitches."""

        self.quality.set_item(
            "decode",
            decode_item(
                text, checked=checked, glitches=glitches, verified=verified, in_scope=in_scope
            ),
        )

    def set_compact_header(self, compact: bool) -> None:
        if compact == self._compact_header:
            return
        self._compact_header = compact
        for widget in (self._header_title, self.table_button, self.analytics_button):
            self._header.removeWidget(widget)
        if compact:
            self._header.addWidget(self._header_title, 0, 0, 1, 3)
            self._header.addWidget(self.table_button, 1, 1)
            self._header.addWidget(self.analytics_button, 1, 2)
        else:
            self._header.addWidget(self._header_title, 0, 0)
            self._header.addWidget(self.table_button, 0, 1)
            self._header.addWidget(self.analytics_button, 0, 2)

    def set_checkup_line(self, text: str | None, *, clear: bool = True) -> None:
        """The saved check-up ("38 findings · 2 days ago · Genres, 14"); ``None`` before any.
        ``clear`` (0.9.9): without findings, whether every check covered everything."""

        self.quality.set_item("checkup", checkup_item(text, clear=clear))

    def set_splits_line(self, text: str | None, *, checked: bool = False) -> None:
        """0.8.x (unreleased; part Y9): the albums Plex split after writes ("3 albums are split
        in Plex after BeatNeat's writes"); ``None`` when none wait. ``checked``: Plex is set up
        and such splits are merged or listed, so no line shows Plex albums under All good."""

        self.quality.set_item("splits", splits_item(text, checked=checked))

    def set_recovery_line(self, text: str | None) -> None:
        """0.8.37 (part LE): the recovery folder line ("Recovery folder: 31,204 files ·
        182.4 GiB · 41% of its disk free · measured 12 min ago"); ``None`` hides it (no backup
        directory). It sits under All good: grey until it has been measured."""

        self.quality.set_item("recovery", recovery_item(text))

    def set_albums_line(self, text: str, *, counts: tuple[int, int, int] | None = None) -> None:
        """The albums line's words ("794 albums have no cover"), from the album index, with its
        counts (no cover, some tracks without one, all) for the row's detail."""

        self.quality.set_item("albums", albums_item(text, counts))

    def chip(self, key: str) -> QualityChip:
        return self.quality.chips[key]

    def row(self, key: str) -> QualityRow:
        return self.quality.rows[key]

    def _quality_action(self, key: str) -> None:
        signal = {
            "checkup": self.checkup_requested,
            "albums": self.albums_requested,
            "paths": self.shorten_requested,
            "retry": self.retry_fingerprints_requested,
            "unreadable": self.unreadable_requested,
            "decode": self.decode_verify_requested,
            "splits": self.split_albums_requested,
            "recovery": self.recovery_settings_requested,
        }.get(key)
        if signal is not None:
            signal.emit()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._width_timer.start()

    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.LayoutRequest:
            self._width_timer.start()
        return super().event(event)

    def _follow_width(self) -> None:
        if not self._widgets_ready:
            return
        if not self.quality.wrapped:
            margins = self._layout.contentsMargins()
            row_width = self.quality.minimumSizeHint().width() + margins.left() + margins.right()
            self._wide_minimum = max(WRAP_BELOW, row_width)
        self.quality.set_wrap(self.width() < self._wide_minimum)

    def set_health(self, health: HomeHealth | None, *, taken: str = "") -> None:
        """A background read's library health (None: it could not be read); ``taken`` is when
        its snapshot was taken, as Home writes times."""

        self._health = health
        if health is None:
            self._show_note(msg.HOME_HEALTH_ERROR())
            self._set_charts_visible(False)
            return
        lossless = health.lossless_share if health.has_snapshot else None
        self.lossless.setText(
            home_words.LOSSLESS_TRACKS(count=lossless.count, total=lossless.tracks)
            if lossless
            else ""
        )
        self.lossless.setVisible(bool(lossless and health.formats))
        self.written.setText(
            home_words.WRITTEN_PERIOD(count=health.recent_changes, days=health.trend_days)
            if health.recent_changes is not None
            else ""
        )
        self.written.setVisible(health.recent_changes is not None)
        self._formats = formats_result(health)
        self._weekly = weekly_result(health)
        self.changes_chart.set_result(self._weekly)
        self.changes_caption.setVisible(True)
        self.changes_chart.setVisible(True)
        if not health.has_snapshot:
            self.meters.set_meters(())
            self.meters.setVisible(False)
            self.formats_caption.setVisible(False)
            self.formats_chart.setVisible(False)
            self.formats_legend.setVisible(False)
            self._show_note(msg.HOME_NO_SNAPSHOT())
            self._fill_table(health)
            return
        meters = [
            Meter(share.key, _share_label(share), share.percent, trend_text(share, health))
            for share in health.shares
        ]
        self.meters.set_meters(meters)
        self.meters.setVisible(self._show_meters)
        self.formats_chart.set_result(self._formats)
        total = sum(count for _name, count in health.formats) or 1
        entries = legend_entries(self._formats)
        figures = {
            (msg.HOME_OTHER() if name == "other" else format_label(name)): count
            for name, count in health.formats
        }
        self.formats_legend.set_entries(
            [
                (f"{label} {_percent(figures.get(label, 0) / total * 100)}", token, line)
                for label, token, line in entries
            ]
        )
        has_formats = bool(health.formats)
        self.formats_caption.setVisible(has_formats)
        self.formats_chart.setVisible(has_formats)
        self.formats_legend.setVisible(has_formats)
        # 0.8.59: the snapshot time sits on the Needs you heading; the note is for the states
        # without a snapshot.
        self._show_note("")
        self.quality.set_snapshot(
            msg.HOME_SNAPSHOT_TAKEN(when=taken) if taken else msg.HOME_LATEST_SNAPSHOT(),
            (msg.HOME_SOURCE(when=taken) if taken else msg.HOME_LATEST())
            + " "
            + msg.HOME_REFRESH_NOTE(),
        )
        self._fill_table(health)

    def _show_note(self, text: str) -> None:
        """The note under the charts: while reading, before the first snapshot or when the read
        failed; hidden once the snapshot's time shows on the Needs you heading."""

        self.note.setText(text)
        self.note.setVisible(bool(text))
        if text:
            self.quality.set_snapshot("")

    def _set_charts_visible(self, visible: bool) -> None:
        for widget in (
            self.meters,
            self.formats_caption,
            self.lossless,
            self.written,
            self.formats_chart,
            self.formats_legend,
            self.changes_caption,
            self.changes_chart,
        ):
            widget.setVisible(visible)

    def set_pipeline(self, total: int, fingerprints: int | None, identified: int | None) -> None:
        if fingerprints is None or identified is None:
            return
        current = {
            "fingerprinted": HealthShare("fingerprinted", "", fingerprints, total),
            "identified": HealthShare("identified", "", identified, total),
        }
        if self._live_shares != current:
            self._live_shares = current
            if self._health is not None:
                self._fill_table(self._health)

    def _fill_table(self, health: HomeHealth) -> None:
        rows: list[tuple[str, str, str]] = []
        for snapshot in health.shares:
            # A historical trend is not a trend for today's live counts.
            share = self._live_shares.get(snapshot.key, snapshot)
            value = "" if share.percent is None else _percent(share.percent)
            rows.append(
                (
                    _share_label(snapshot),
                    msg.HOME_RATIO(amount=value, count=share.count, total=share.tracks),
                    short_trend(share),
                )
            )
        if not self.lossless.isHidden():
            rows.append((msg.HOME_LOSSLESS(), self.lossless.text(), ""))
        if not self.written.isHidden():
            rows.append((msg.HOME_CHANGES_WRITTEN(), self.written.text(), ""))
        self.table.setHorizontalHeaderLabels(
            [
                msg.HOME_MEASURE(),
                msg.HOME_VALUE(),
                msg.HOME_CHANGE_PERIOD(days=health.trend_days)
                if health.baseline_complete
                else msg.HOME_CHANGE(),
            ]
        )
        total = sum(count for _name, count in health.formats) or 1
        for name, count in health.formats:
            label = (
                msg.HOME_OTHER_FORMATS()
                if name == "other"
                else msg.HOME_FORMAT(name=format_label(name))
            )
            rows.append(
                (label, f"{_percent(count / total * 100)} ({msg.HOME_NUMBER(value=count)})", "")
            )
        for monday, count in health.weekly_changes:
            rows.append(
                (msg.HOME_WEEK(label=_short_day(monday)), msg.HOME_CHANGE_COUNT(n=count), "")
            )
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(rows))
        for index, (measure, value, change) in enumerate(rows):
            self.table.setItem(index, 0, SortItem(measure, index))
            cell = SortItem(value)
            cell.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.table.setItem(index, 1, cell)
            self.table.setItem(index, 2, SortItem(change))
        self.table.setSortingEnabled(True)
        fit_table_contents(self.table)
        if self._list_layout is None:
            self.table.horizontalHeader().setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
            self._list_layout = remember_table_layout(
                self.table,
                getattr(self.window(), "_session_factory", None),
                "home-health",
                column_ids=("measure", "value", "change"),
            )
        height = self.table.horizontalHeader().sizeHint().height() + 4
        height += sum(self.table.rowHeight(row) for row in range(min(len(rows), 14)))
        self.table.setFixedHeight(max(height, 60))

    def showing_table(self) -> bool:
        return not self.table.isHidden()

    def show_table(self, table: bool) -> None:
        self.charts.setVisible(not table)
        self.table.setVisible(table)
        self.table_button.setText(msg.HOME_CHARTS() if table else msg.HOME_TABLE())
        if self.table_button.isChecked() != table:
            self.table_button.setChecked(table)

    def open_share(self, key: str) -> None:
        drill = _SHARE_DRILLS.get(key)
        if drill is not None:
            self.drill_requested.emit(drill)

    def _formats_activated(self, row: int, _series: int) -> None:
        rows = self._formats.rows
        if 0 <= row < len(rows) and rows[row].drill is not None:
            self.drill_requested.emit(rows[row].drill)

    def _changes_activated(self, _row: int, _series: int) -> None:
        if self._weekly.drill is not None:
            self.drill_requested.emit(self._weekly.drill)


def _caption(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("homeHealthCaption")
    return label


__all__ = [
    "NO_SNAPSHOT",
    "HomeHealthPanel",
    "formats_result",
    "short_trend",
    "trend_text",
    "weekly_result",
]
