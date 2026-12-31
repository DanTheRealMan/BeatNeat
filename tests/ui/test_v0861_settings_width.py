"""0.8.61: Settings' width steps and Library's first open, held by counts, not times.

A quiet 300k timing gate measured each Settings width step at about twice 0.8.59's time in
0.8.60 and 0.8.61, and Library's first open at about twice 0.8.60's in 0.8.61. The causes:

* since 0.8.60 each step aligned the shown group's names column twice (the group's own resize
  and the workspace's deferred fit), each time measuring every row's text, laying every form
  out again and settling the group, though the column kept its width (the widest description
  and its gap);
* since 0.8.61 Library counts its views when it is first shown, and Recently changed decodes
  the verified journals: on the desktop's worker thread that Python took turns with the window
  on the interpreter lock.

Now a step that leaves the names column at its width measures nothing and lays nothing out
beyond Qt's own resize, a row's measures are kept until a part of it changes, and the view
counts are read in a worker process on a large library. Synthetic data only.
"""

from __future__ import annotations

import pickle  # nosec B403: round-trips this test's own values
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QObject
from PySide6.QtWidgets import QApplication, QFormLayout, QLabel, QWidget

import beatneat.ui.settings_workspace as settings_workspace
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.ui.appearance import apply_appearance
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.settings_columns import FIT_GAP
from beatneat.ui.settings_row_label import SettingsRowLabel, _LabelLayout
from beatneat.ui.settings_workspace import natural_label_width

# Wide steps: the names column of the group keeps the widest description and its gap.
WIDE_STEPS = (1700, 1760, 1820, 1880, 1940)


def _flush(turns: int = 6) -> None:
    for _ in range(turns):
        QApplication.processEvents()


class _Requests(QObject):
    """Counts the layout requests delivered to the widgets inside ``root``."""

    def __init__(self, root: QWidget) -> None:
        super().__init__()
        self.root = root
        self.count = 0
        self.receivers: list[str] = []

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if (
            event.type() == QEvent.Type.LayoutRequest
            and isinstance(watched, QWidget)
            and (watched is self.root or self.root.isAncestorOf(watched))
        ):
            self.count += 1
            self.receivers.append(f"{type(watched).__name__}:{watched.objectName()}")
        return False


class _Calls:
    """How often each wrapped function ran."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.counts: dict[str, int] = {}
        self._monkeypatch = monkeypatch

    def wrap(self, owner: Any, name: str) -> None:
        real = getattr(owner, name)

        def counted(*args: Any, **kwargs: Any) -> Any:
            self.counts[name] = self.counts.get(name, 0) + 1
            return real(*args, **kwargs)

        self._monkeypatch.setattr(owner, name, counted)

    def reset(self) -> None:
        self.counts.clear()

    def __getitem__(self, name: str) -> int:
        return self.counts.get(name, 0)


@pytest.fixture
def factory(tmp_path: Path) -> Iterator[SessionFactory]:
    engine = create_database(tmp_path / "inventory.sqlite3")
    yield create_session_factory(engine)
    engine.dispose()


def _settings_group(qtbot: Any, factory: SessionFactory, key: str, width: int) -> Any:
    from beatneat.ui.main_window import MainWindow

    register_bundled_fonts()  # the desktop's fonts: the same measures on every machine
    application = QApplication.instance()
    assert isinstance(application, QApplication)
    window = MainWindow(factory, user_settings=UserSettings())
    qtbot.addWidget(window)
    apply_appearance(application, "light", "medium")
    window.resize(width, 900)
    window.show()
    qtbot.waitExposed(window)
    window.navigation.setCurrentRow(int(Workspace.SETTINGS))
    workspace = window.settings_workspace
    workspace.set_show_advanced(True)
    workspace.install_info_buttons()
    workspace.open_group(key)
    _flush()
    return window


def _labels(page: QWidget) -> list[QWidget]:
    """Every name of the group's forms, Advanced included, shown or not (as the column counts)."""

    return [
        label
        for label in page.findChildren(QLabel)
        if isinstance(form := label.parentWidget().layout(), QFormLayout)
        and form.getWidgetPosition(label)[1] == QFormLayout.ItemRole.LabelRole
    ]


@pytest.mark.parametrize("key", ["library", "identification"])
def test_a_width_step_that_keeps_the_names_column_measures_and_lays_out_nothing_again(
    qtbot: Any, factory: SessionFactory, monkeypatch: pytest.MonkeyPatch, key: str
) -> None:
    window = _settings_group(qtbot, factory, key, WIDE_STEPS[0])
    workspace = window.settings_workspace
    page = workspace.group_page(key)
    assert page is not None and not workspace.narrow
    names, _controls = workspace.column_widths(key)
    widest = max(natural_label_width(label) for label in _labels(page))
    assert names == widest + FIT_GAP  # the widest description and 8 px
    calls = _Calls(monkeypatch)
    calls.wrap(settings_workspace, "align_label_column")
    calls.wrap(settings_workspace, "settle_layout_requests")
    calls.wrap(_LabelLayout, "_measure_natural_width")
    requests = _Requests(page)
    application = QCoreApplication.instance()
    assert application is not None
    application.installEventFilter(requests)
    try:
        for width in WIDE_STEPS[1:]:
            calls.reset()
            requests.count = 0
            requests.receivers.clear()
            window.resize(width, 900)
            _flush()
            # 0.8.60/0.8.61: two alignments a step, each measuring every row's text (one
            # QFontMetrics call a line), re-laying every form out and settling the group.
            assert calls["align_label_column"] == 0, width
            assert calls["settle_layout_requests"] == 0, width
            assert calls["_measure_natural_width"] == 0, width
            # Qt's own resize: each form and its card laid out once at most.
            group = workspace._groups[workspace.group_stack.currentIndex()]
            forms = len(group.forms) + len(group.advanced_forms) + len(group.sections)
            # (The group itself hears once more from the last card.)
            inside = [name for name in requests.receivers if name != f"QWidget:{key}SettingsGroup"]
            assert len(set(inside)) == len(inside), requests.receivers
            assert requests.count <= forms + 2, (width, forms, requests.receivers)
            assert workspace.column_widths(key)[0] == names, width
    finally:
        application.removeEventFilter(requests)
    # Every name still takes the column, as a full alignment would lay it out.
    assert all(label.width() == names for label in _labels(page))
    rows = {id(label): label.geometry() for label in _labels(page)}
    workspace._realign_current()
    _flush()
    assert {id(label): label.geometry() for label in _labels(page)} == rows
    window.close()


def test_a_step_that_changes_the_names_column_aligns_the_group_once(
    qtbot: Any, factory: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = _settings_group(qtbot, factory, "identification", 1600)
    workspace = window.settings_workspace
    page = workspace.group_page("identification")
    assert page is not None
    wide, _controls = workspace.column_widths("identification")
    calls = _Calls(monkeypatch)
    calls.wrap(settings_workspace, "align_label_column")
    calls.wrap(settings_workspace, "settle_layout_requests")
    calls.wrap(_LabelLayout, "_measure_natural_width")
    for width in (1100, 1140):
        calls.reset()
        window.resize(width, 900)
        _flush()
        names, controls = workspace.column_widths("identification")
        if workspace.narrow:
            pytest.skip("this font takes the narrow layout here")
        assert names < wide  # the controls keep their minimum: the column gives way
        # Once a step, not twice: the group's resize and the workspace's fit ask together.
        assert calls["align_label_column"] == 1, width
        assert calls["settle_layout_requests"] == 1, width
        assert calls["_measure_natural_width"] == 0, width  # the rows' measures are kept
        assert all(label.width() == names for label in _labels(page))
        assert controls > 0
    calls.reset()
    window.resize(1700, 900)
    _flush()
    assert workspace.column_widths("identification")[0] == wide  # back to the widest and the gap
    window.close()


def test_a_row_labels_measures_are_kept_until_a_part_changes(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    holder = QWidget()
    qtbot.addWidget(holder)
    label = SettingsRowLabel(QLabel("Kept album after an identity-only write"))
    label.setParent(holder)
    summary = QLabel("Send a better proposed album back to Review.")
    summary.setObjectName("settingsRowSummary")
    label.add_caption(summary)
    holder.show()
    _flush()
    calls = _Calls(monkeypatch)
    calls.wrap(_LabelLayout, "_measure_natural_width")
    calls.wrap(_LabelLayout, "_intrinsic_size")
    natural = label.natural_width()
    minimum = label.minimumSizeHint()
    for _ in range(5):
        assert label.natural_width() == natural
        assert label.minimumSizeHint() == minimum
    assert calls["_measure_natural_width"] <= 1
    assert calls["_intrinsic_size"] <= 1
    # A longer description: measured again, at its new width.
    summary.setText(summary.text() + " After Full Auto keeps the album, and a few more words.")
    _flush()
    assert label.natural_width() > natural
    hidden = label.natural_width()
    summary.hide()
    _flush()
    assert label.natural_width() < hidden  # a hidden part takes no width


def test_library_reads_its_view_counts_in_a_worker_process_on_a_large_library(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from test_v0834a_library_selection import _insert_tracks

    from beatneat.db.repositories import read_track_view_counts
    from beatneat.ui import library_page
    from beatneat.ui.main_window import MainWindow

    reads: list[tuple[Any, int | None]] = []

    def in_worker(
        function: Any, factory: Any, args: tuple[Any, ...] = (), keywords: Any = None, **kw: Any
    ) -> Any:
        # What crosses to a worker process: a module-level function and plain values.
        assert pickle.loads(pickle.dumps(function)) is function  # nosec B301: own values
        assert pickle.loads(pickle.dumps(args)) == args  # nosec B301: own values
        reads.append((function, kw.get("rows")))
        return function(factory, *args, **(keywords or {}))

    monkeypatch.setattr(library_page, "read_in_worker", in_worker)
    factory = _insert_tracks(tmp_path / "inventory.sqlite3", 60)
    window = MainWindow(factory, user_settings=UserSettings(), defer_startup_work=True)
    qtbot.addWidget(window)
    window.resize(1366, 768)
    window.show()
    qtbot.waitExposed(window)
    model = window.inventory_model
    qtbot.waitUntil(lambda: model.rowCount() == 60 and not model.reloading, timeout=30_000)
    _flush()
    assert reads == []  # Home is shown: the counts wait for Library (0.8.61)
    window.navigation.setCurrentRow(int(Workspace.LIBRARY))
    qtbot.waitUntil(lambda: bool(reads), timeout=10_000)
    qtbot.waitUntil(
        lambda: window.library_page.inventory_filter_count.text().endswith("60 tracks"),
        timeout=10_000,
    )
    assert [function for function, _rows in reads] == [read_track_view_counts]
    assert reads[0][1] is not None and reads[0][1] >= 60  # how large the read is
    # Opened again: nothing is read or built again.
    built = len(window.library_workspace.findChildren(QWidget))
    window.navigation.setCurrentRow(int(Workspace.HOME))
    _flush()
    window.navigation.setCurrentRow(int(Workspace.LIBRARY))
    _flush()
    assert len(reads) == 1
    assert len(window.library_workspace.findChildren(QWidget)) == built
    window.close()
