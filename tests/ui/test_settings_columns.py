"""0.8.58: the Settings columns.

"The Changed from profile tag and Reset often overwrite existing text. The setting description is
often cut off by the column width and does not wrap. On wider screens the settings choice often
takes most of the screen width, and there is no way to drag the column width." Now each part of
a row's name column has its own place (the mark and its Reset wrap under one another when narrow),
every description wraps and is never cut, the user can drag the divider between the names and the
controls (remembered across restarts), and each control is capped at a sensible width.

0.8.59: match each column to its widest description where space permits. Until the
divider is dragged (and after Reset column widths), each group's names column is as wide as its
widest name or description line, within the share bounds and what leaves the controls their
minimum width.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from time import monotonic
from typing import Any

import pytest
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QWidget,
)

from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.models import AppSettingModel
from beatneat.db.ui_state_repository import (
    SETTINGS_COLUMNS_KEY,
    SettingsColumnsState,
    SettingsColumnsStateRepository,
)
from beatneat.ui.appearance import apply_appearance
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.settings_columns import (
    COMBO_CAP_CHARACTERS,
    FIT_GAP,
    MAX_SHARE,
    MIN_SHARE,
    RESET_TEXT,
    STEP_PIXELS,
    ColumnDivider,
    control_cap,
    control_minimum,
    fitted_share,
)
from beatneat.ui.settings_layout import GROUP_KEYS
from beatneat.ui.settings_marks import ProfileMark
from beatneat.ui.settings_row_label import SettingsRowLabel
from beatneat.ui.settings_workspace import natural_label_width

# Settings changed from the Recommended profile, in five groups: each row shows the mark.
CHANGED: dict[str, Any] = {
    "scan_batch_size": 432,
    "library_rescan_after_rule_change": "automatic",
    "backup_retention_days": 60,
    "full_auto_moderate_evidence": "hold_track",
    "kept_release_follow_up": "audit_only",
    "album_change_track_numbers": "keep",
    "plex_empty_field_policy": "clear_plex",
}
MARKED_GROUPS = ("library", "albums", "automation", "plex", "safety")
WIDTHS = ((1366, 768), (1920, 1080), (2560, 1440))


def flush() -> None:
    for _ in range(4):
        QApplication.processEvents()


def _open(qtbot: Any, factory: SessionFactory, *, font_size: str = "medium") -> MainWindow:
    register_bundled_fonts()
    application = QApplication.instance()
    assert isinstance(application, QApplication)
    window = MainWindow(factory, user_settings=UserSettings(**CHANGED, font_size=font_size))
    qtbot.addWidget(window)
    apply_appearance(application, "light", font_size)
    window.show()
    window.navigation.setCurrentRow(Workspace.SETTINGS)
    workspace = window.settings_workspace
    workspace.set_show_advanced(True)
    workspace.install_info_buttons()
    window.settings_change_tracker.refresh()
    flush()
    return window


@pytest.fixture
def factory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[SessionFactory]:
    monkeypatch.setattr(TaskRunner, "start", lambda *_args, **_kwargs: False)
    engine = create_database(tmp_path / "inventory.sqlite3")
    yield create_session_factory(engine)
    engine.dispose()


def _shown_group(window: MainWindow, key: str, size: tuple[int, int]) -> QWidget:
    window.resize(*size)
    page = window.settings_workspace.open_group(key)
    assert page is not None
    flush()
    return page


def _in(widget: QWidget, root: QWidget) -> QRect:
    return QRect(widget.mapTo(root, QPoint(0, 0)), widget.size())


def _text_in(label: QLabel, root: QWidget) -> QRect:
    rect = label.contentsRect()
    return QRect(label.mapTo(root, rect.topLeft()), rect.size())


def _row_parts(label: SettingsRowLabel) -> tuple[list[QLabel], list[QWidget]]:
    texts = [label.title] + [
        child
        for child in label.findChildren(QLabel)
        if child.objectName()
        in {"settingsRowSummary", "settingsRowBadges", "settingsRowWriteBadge"}
        and child.isVisibleTo(label)
    ]
    buttons = [
        child
        for child in label.children()
        if isinstance(child, QPushButton) and child.isVisibleTo(label)
    ]
    return texts, buttons


def mark_problems(page: QWidget) -> tuple[int, list[str]]:
    """How many marks were checked, and each one that covers a text, a button or each other."""

    problems: list[str] = []
    checked = 0
    for label in page.findChildren(SettingsRowLabel):
        if not label.isVisibleTo(page):
            continue
        texts, buttons = _row_parts(label)
        bounds = label.rect()
        for mark in label.findChildren(ProfileMark):
            if not mark.isVisibleTo(page):
                continue
            checked += 1
            chip, reset = _in(mark.chip, label), _in(mark.reset_button, label)
            name = label.text()
            for part, area, widget in (
                ("chip", chip, mark.chip),
                ("Reset", reset, mark.reset_button),
            ):
                if not bounds.contains(area):
                    problems.append(f"{name}: {part} outside its row")
                if area.width() + 1 < widget.sizeHint().width():
                    problems.append(f"{name}: {part} cut to {area.width()} px")
                for text in texts:
                    if area.intersects(_text_in(text, label)):
                        problems.append(f"{name}: {part} over {text.objectName() or 'the title'}")
                for button in buttons:
                    if area.intersects(_in(button, label)):
                        problems.append(f"{name}: {part} over its info button")
            if chip.intersects(reset):
                problems.append(f"{name}: chip over Reset")
    return checked, problems


def clipped_texts(page: QWidget) -> list[str]:
    """Each name, description or badge cut by its row's height or by the column's width."""

    problems: list[str] = []
    for form_widget in page.findChildren(QWidget):
        form = form_widget.layout()
        if not isinstance(form, QFormLayout) or not form_widget.isVisibleTo(page):
            continue
        room = form.contentsRect()
        for row in range(form.rowCount()):
            item = form.itemAt(row, QFormLayout.ItemRole.LabelRole)
            label = item.widget() if item is not None else None
            if label is None or not label.isVisibleTo(page):
                continue
            name = label.text() if isinstance(label, QLabel) else label.objectName()
            if label.geometry().right() > room.right() + 1:
                problems.append(f"{name}: cut by the column ({label.geometry()} in {room})")
            if label.hasHeightForWidth() and label.heightForWidth(label.width()) > label.height():
                problems.append(
                    f"{name}: {label.height()} of {label.heightForWidth(label.width())}"
                )
            for text in label.findChildren(QLabel):
                if not text.isVisibleTo(page) or not text.wordWrap():
                    continue
                if text.heightForWidth(text.width()) > text.height():
                    problems.append(f"{name}: {text.objectName() or 'title'} cut")
                if not label.rect().contains(_in(text, label)):
                    problems.append(f"{name}: {text.objectName() or 'title'} outside its row")
    # The notes and statuses beside them, in the controls column, wrap whole too.
    for text in page.findChildren(QLabel):
        shown = text.isVisibleTo(page) and text.wordWrap() and text.text()
        if shown and text.heightForWidth(text.width()) > text.height() + 1:
            problems.append(f"{text.objectName() or text.text()[:30]}: cut")
    return problems


# -- (a) the mark and Reset never cover anything ---------------------------------------------


def test_a_marks_reset_goes_under_its_chip_when_the_column_is_narrow(qtbot: Any) -> None:
    holder = QWidget()
    qtbot.addWidget(holder)
    title = QLabel("Kept album after an identity-only write")
    label = SettingsRowLabel(title)
    label.setParent(holder)
    summary = QLabel("Send a better proposed album back to Review after Full Auto keeps the album.")
    summary.setObjectName("settingsRowSummary")
    label.add_caption(summary)
    mark = ProfileMark(label, ("kept_release_follow_up",), "Kept album")
    mark.show_profile_value("Send it back to Review")
    holder.resize(600, 300)
    holder.show()
    one_line = mark.chip.sizeHint().width() + mark.reset_button.sizeHint().width()
    for width in (one_line + 40, one_line, one_line - 30, mark.chip.sizeHint().width() + 2):
        height = label.heightForWidth(width)
        label.resize(width, height)
        flush()
        checked, problems = mark_problems(holder)
        assert checked == 1
        assert not problems, (width, problems)
        assert label.height() >= label.layout().totalHeightForWidth(width)
        chip, reset = mark.chip.geometry(), mark.reset_button.geometry()
        if width >= one_line + 4:
            assert reset.top() < chip.bottom()  # side by side
        else:
            assert reset.top() > chip.bottom()  # Reset on a line of its own


@pytest.mark.parametrize("font_size", ["medium", "large"])
@pytest.mark.parametrize("size", WIDTHS, ids=lambda size: str(size[0]))
def test_marks_and_reset_never_cover_the_names_or_descriptions(
    qtbot: Any, factory: SessionFactory, size: tuple[int, int], font_size: str
) -> None:
    window = _open(qtbot, factory, font_size=font_size)
    workspace = window.settings_workspace
    total = 0
    for share in (None, MIN_SHARE):  # the fitted default, and the divider at its narrowest
        workspace.set_description_share(share)
        for key in MARKED_GROUPS:
            page = _shown_group(window, key, size)
            checked, problems = mark_problems(page)
            total += checked
            assert not problems, (key, share, problems)
    assert total >= 2 * len(CHANGED)
    window.close()


# -- (b) every description wraps; none is cut ------------------------------------------------


def test_a_row_label_narrower_than_its_words_keeps_every_line(qtbot: Any) -> None:
    holder = QWidget()
    qtbot.addWidget(holder)
    form = QFormLayout(holder)
    title = QLabel(
        "Choose how many processes share work such as classifying tracks or reading tags"
    )
    label = SettingsRowLabel(title)
    summary = QLabel(
        "Choose how many processes share work such as classifying tracks or reading tags on "
        "this computer, a few at a time."
    )
    summary.setObjectName("settingsRowSummary")
    label.add_caption(summary)
    label.setFixedWidth(150)  # far narrower than the label's own preferred width
    form.addRow(label, QLineEdit())
    holder.resize(600, 400)
    holder.show()
    flush()
    assert label.width() == 150
    assert label.height() >= label.heightForWidth(150)
    assert summary.height() >= summary.heightForWidth(summary.width())
    assert label.rect().contains(summary.geometry())


@pytest.mark.parametrize(
    ("size", "help_open", "font_size"),
    [
        ((1366, 768), False, "large"),
        ((1920, 1080), False, "large"),
        ((2560, 1440), False, "large"),
        ((1366, 768), True, "large"),
        ((1024, 768), True, "medium"),
    ],
    ids=lambda value: str(value),
)
def test_every_description_wraps_and_is_never_cut(
    qtbot: Any, factory: SessionFactory, size: tuple[int, int], help_open: bool, font_size: str
) -> None:
    window = _open(qtbot, factory, font_size=font_size)
    if help_open:
        window.guidance.toggle_help()
    failures: dict[str, list[str]] = {}
    for key in GROUP_KEYS:
        page = _shown_group(window, key, size)
        if problems := _clipped_once_settled(page):
            failures[key] = problems[:5]
    assert not failures, failures
    window.close()


def _clipped_once_settled(page: QWidget, seconds: float = 3.0) -> list[str]:
    """``clipped_texts`` once the page's layout passes have finished. A long group opened after
    the others (Plugins at 1024 with Help open) takes two event turns more than ``flush`` gives
    before its rows reach their final heights. A text that stays cut is still a failure."""

    deadline = monotonic() + seconds
    while (problems := clipped_texts(page)) and monotonic() < deadline:
        QTest.qWait(20)
    return problems


# -- (c) controls at a sensible width --------------------------------------------------------


@pytest.mark.parametrize("font_size", ["medium", "large"])
def test_controls_stay_within_their_caps_at_2560(
    qtbot: Any, factory: SessionFactory, font_size: str
) -> None:
    window = _open(qtbot, factory, font_size=font_size)
    workspace = window.settings_workspace
    failures: list[str] = []
    checked = 0
    for key in GROUP_KEYS:
        page = _shown_group(window, key, (2560, 1440))
        names, controls = workspace.column_widths(key)
        assert names > 0 and controls > 0
        for form_widget in page.findChildren(QWidget):
            form = form_widget.layout()
            if not isinstance(form, QFormLayout) or not form_widget.isVisibleTo(page):
                continue
            for row in range(form.rowCount()):
                item = form.itemAt(row, QFormLayout.ItemRole.FieldRole)
                field = item.widget() if item is not None else None
                if not isinstance(field, QComboBox | QSpinBox | QLineEdit | QPlainTextEdit):
                    continue
                if not field.isVisibleTo(page):
                    continue
                checked += 1
                cap = control_cap(field)
                assert cap is not None
                if field.width() > max(cap, field.minimumWidth()) + 1:
                    failures.append(f"{key}/{field.objectName()}: {field.width()} > {cap}")
                if field.x() < names:
                    failures.append(f"{key}/{field.objectName()}: in the names column")
                if isinstance(field, QComboBox) and not field.isEditable():
                    average = field.fontMetrics().averageCharWidth()
                    assert field.width() <= average * COMBO_CAP_CHARACTERS + 48
                    # Short choices are not stretched across the controls column.
                    assert (
                        field.width() < controls * 0.75 or field.sizeHint().width() > field.width()
                    )
    assert checked > 100
    assert not failures, failures[:20]
    window.close()


# -- (d) the names column fits its widest description; the divider moves, is remembered -----


def _group_labels(page: QWidget) -> list[QWidget]:
    """Every name of the group's forms, Advanced included, shown or not (as the column counts)."""

    return [
        label
        for label in page.findChildren(QLabel)
        if isinstance(label.parentWidget().layout(), QFormLayout)
        and label.parentWidget().layout().getWidgetPosition(label)[1]
        == QFormLayout.ItemRole.LabelRole
    ]


def _fitted(page: QWidget, workspace: Any, key: str) -> tuple[int, int, int, int]:
    """(names, controls, the expected default names width, the controls' minimum)."""

    names, controls = workspace.column_widths(key)
    usable = names + controls
    widest = max(natural_label_width(label) for label in _group_labels(page))
    divider = next(item for item in workspace.column_dividers(key) if item.isVisible())
    room = control_minimum(divider.parentWidget())
    bounded = min(round(MAX_SHARE * usable), widest + FIT_GAP)  # no lower bound by default
    return names, controls, min(usable - room, bounded), room


@pytest.mark.parametrize("font_size", ["medium", "large"])
@pytest.mark.parametrize("size", WIDTHS, ids=lambda size: str(size[0]))
def test_the_names_column_ends_just_right_of_the_widest_description_by_default(
    qtbot: Any, factory: SessionFactory, size: tuple[int, int], font_size: str
) -> None:
    window = _open(qtbot, factory, font_size=font_size)
    workspace = window.settings_workspace
    assert workspace.remembered_description_share is None
    for key in ("library", "automation", "appearance"):
        page = _shown_group(window, key, size)
        names, controls, expected, room = _fitted(page, workspace, key)
        assert names > 0 and abs(names - expected) <= 1, (key, names, controls, expected)
        assert controls >= room - 1
        # Every name in the group takes the column; its divider sits in the gap after it.
        labels = [label for label in _group_labels(page) if label.isVisibleTo(page)]
        assert labels and all(label.width() == names for label in labels)
        dividers = [divider for divider in workspace.column_dividers(key) if divider.isVisible()]
        assert dividers
        for divider in dividers:
            form = divider.parentWidget().layout()
            assert isinstance(form, QFormLayout)
            gap_left = form.contentsRect().left() + names
            assert gap_left - 2 <= divider.geometry().center().x() <= gap_left + 12
        widest = max(natural_label_width(label) for label in _group_labels(page))
        if widest + FIT_GAP <= names:
            # Room for the widest line: no description wraps.
            summaries = [
                summary
                for summary in page.findChildren(QLabel, "settingsRowSummary")
                if summary.isVisibleTo(page)
            ]
            assert summaries
            for summary in summaries:
                assert summary.heightForWidth(summary.width()) == summary.heightForWidth(10_000)
        if font_size == "medium" and size[0] >= 1920:
            assert names < controls  # no longer half and half
    window.close()


def test_a_narrow_window_keeps_the_controls_their_minimum_and_the_column_follows(
    qtbot: Any, factory: SessionFactory
) -> None:
    window = _open(qtbot, factory, font_size="large")
    workspace = window.settings_workspace
    page = _shown_group(window, "automation", (1920, 1080))
    wide, _controls, expected, _room = _fitted(page, workspace, "automation")
    assert abs(wide - expected) <= 1
    # Too narrow for the widest line at 1366: the controls keep their minimum width.
    page = _shown_group(window, "automation", (1366, 768))
    names, controls, expected, room = _fitted(page, workspace, "automation")
    assert names < wide and abs(names - expected) <= 1
    assert abs(controls - room) <= 1
    # Smaller text also frees space in the controls, so the constrained column can
    # grow. Check both minima here, then compare the two fits at the same wide size.
    application = QApplication.instance()
    assert isinstance(application, QApplication)
    apply_appearance(application, "light", "medium")
    flush()
    fitted, controls, expected, smaller_room = _fitted(page, workspace, "automation")
    assert abs(fitted - expected) <= 1
    assert smaller_room < room and controls >= smaller_room - 1
    page = _shown_group(window, "automation", (1920, 1080))
    smaller, _controls, expected, _room = _fitted(page, workspace, "automation")
    assert smaller < wide and abs(smaller - expected) <= 1
    window.close()


def test_the_fitted_share_keeps_its_gap_and_only_the_upper_bound() -> None:
    assert fitted_share(1000, 400) == pytest.approx((400 + FIT_GAP) / 1000)
    # Short descriptions: just wider than the widest, not widened to the dragging floor.
    assert fitted_share(1000, 50) == pytest.approx((50 + FIT_GAP) / 1000)
    assert fitted_share(1000, 50) < MIN_SHARE
    assert fitted_share(1000, 990) == MAX_SHARE
    assert fitted_share(0, 400) == MIN_SHARE


def test_short_descriptions_on_a_wide_window_get_exactly_their_width_and_the_gap(
    qtbot: Any, factory: SessionFactory
) -> None:
    window = _open(qtbot, factory)
    workspace = window.settings_workspace
    # 0.8.60: at 3840 px (Updates gained the longer "Days to keep saved installer downloads",
    # past the floor at 2560 px).
    page = _shown_group(window, "updates", (3840, 2160))
    names, controls = workspace.column_widths("updates")
    widest = max(natural_label_width(label) for label in _group_labels(page))
    assert widest + FIT_GAP < MIN_SHARE * (names + controls)  # below the dragging floor
    assert names == widest + FIT_GAP
    # Dragging still keeps the floor: a share under it reads as the floor.
    workspace.set_description_share(MIN_SHARE)
    flush()
    assert workspace.column_widths("updates")[0] > names
    window.close()


def test_a_row_labels_natural_width_is_its_widest_line_without_the_profile_mark(
    qtbot: Any,
) -> None:
    holder = QWidget()
    qtbot.addWidget(holder)
    title = QLabel("Kept album after an identity-only write")
    label = SettingsRowLabel(title)
    label.setParent(holder)
    summary = QLabel("Send a better proposed album back to Review after Full Auto keeps the album.")
    summary.setObjectName("settingsRowSummary")
    label.add_caption(summary)
    holder.show()
    flush()
    one_line = summary.fontMetrics().horizontalAdvance(summary.text())
    natural = label.natural_width()
    assert one_line <= natural <= one_line + 8
    assert natural > title.fontMetrics().horizontalAdvance(title.text())
    assert natural_label_width(label) == natural
    mark = ProfileMark(label, ("kept_release_follow_up",), "Kept album")
    mark.show_profile_value("Send it back to Review, and then some more words to make it long")
    flush()
    assert label.natural_width() == natural  # the mark comes and goes; the column does not


def _saved_share(factory: SessionFactory) -> float | None:
    with factory() as session:
        return SettingsColumnsStateRepository(session).load().description_share


def test_the_divider_moves_is_remembered_and_comes_back(
    qtbot: Any, factory: SessionFactory
) -> None:
    window = _open(qtbot, factory)
    workspace = window.settings_workspace
    _shown_group(window, "library", (1920, 1080))
    names, controls = workspace.column_widths()
    divider = next(item for item in workspace.column_dividers() if item.isVisible())
    assert divider.cursor().shape() == Qt.CursorShape.SplitHCursor
    assert divider.toolTip() and divider.accessibleName() == "Column divider"
    # Drag it 120 px to the right: the names get wider in every form, the controls narrower.
    # (The divider follows the pointer: each move is given where the pointer is on screen.)
    start = QPoint(divider.width() // 2, 12)
    origin = divider.mapToGlobal(start)
    none = Qt.KeyboardModifier.NoModifier
    with qtbot.waitSignal(workspace.description_share_changed, timeout=3000) as saved:
        QTest.mousePress(divider, Qt.MouseButton.LeftButton, none, start)
        for step in (60, 120):
            QTest.mouseMove(divider, divider.mapFromGlobal(origin + QPoint(step, 0)))
        end = divider.mapFromGlobal(origin + QPoint(120, 0))
        QTest.mouseRelease(divider, Qt.MouseButton.LeftButton, none, end)
        flush()
    dragged, rest = workspace.column_widths()
    assert abs(dragged - (names + 120)) <= 2 and abs(rest - (controls - 120)) <= 2
    share = saved.args[0]
    assert isinstance(share, float) and share > names / (names + controls)
    assert _saved_share(factory) == pytest.approx(share)
    # Another group follows the same share.
    _shown_group(window, "automation", (1920, 1080))
    other, _rest = workspace.column_widths("automation")
    assert abs(other / (other + _rest) - share) < 0.01
    window.close()

    # A restart shows it where it was left.
    again = _open(qtbot, factory)
    assert again.settings_workspace.remembered_description_share == pytest.approx(share)
    _shown_group(again, "library", (1920, 1080))
    assert abs(again.settings_workspace.column_widths()[0] - dragged) <= 1
    again.close()


def test_the_divider_answers_the_keyboard_and_resets_to_the_fitted_default(
    qtbot: Any, factory: SessionFactory
) -> None:
    window = _open(qtbot, factory)
    workspace = window.settings_workspace
    page = _shown_group(window, "library", (1920, 1080))
    names, _controls = workspace.column_widths()
    # One keyboard stop a group: the first form's divider, just before its first info button.
    focusable = [
        divider
        for divider in workspace.column_dividers()
        if divider.focusPolicy() & Qt.FocusPolicy.TabFocus
    ]
    assert len(focusable) == 1
    divider = focusable[0]
    form_widget = divider.parentWidget()
    first_button = next(
        button
        for button in workspace.setting_info_buttons
        if form_widget.isAncestorOf(button) and page.isAncestorOf(button)
    )
    assert divider.nextInFocusChain() is first_button
    divider.setFocus()
    QTest.keyClick(divider, Qt.Key.Key_Right)
    flush()
    assert workspace.column_widths()[0] == names + STEP_PIXELS
    QTest.keyClick(divider, Qt.Key.Key_Left, Qt.KeyboardModifier.ShiftModifier)
    flush()
    assert workspace.column_widths()[0] == names + STEP_PIXELS - 64
    with qtbot.waitSignal(workspace.description_share_changed, timeout=3000) as saved:
        QTest.keyClick(divider, Qt.Key.Key_Home)
    assert saved.args == [None] and workspace.remembered_description_share is None
    assert workspace.column_widths()[0] == names
    assert _saved_share(factory) is None
    # A double-click (and the divider's menu, Reset column widths) does the same.
    workspace.set_description_share(0.3)
    flush()
    assert workspace.column_widths()[0] < names
    QTest.mouseDClick(divider, Qt.MouseButton.LeftButton)
    flush()
    assert workspace.column_widths()[0] == names
    assert RESET_TEXT == "Reset column widths"
    window.close()


def test_the_narrow_layout_has_no_divider(qtbot: Any, factory: SessionFactory) -> None:
    window = _open(qtbot, factory)
    window.guidance.toggle_help()
    _shown_group(window, "library", (1024, 768))
    workspace = window.settings_workspace
    assert workspace.narrow and workspace.column_widths() == (0, 0)
    assert not any(divider.isVisible() for divider in workspace.column_dividers())
    window.close()


def test_the_remembered_share_is_validated(factory: SessionFactory) -> None:
    with factory.begin() as session:
        SettingsColumnsStateRepository(session).save(SettingsColumnsState(0.35))
    assert _saved_share(factory) == pytest.approx(0.35)
    for value in ('{"description_share": 0.95}', '{"description_share": true}', "[]", "not json"):
        with factory.begin() as session:
            model = session.get(AppSettingModel, SETTINGS_COLUMNS_KEY)
            assert model is not None
            model.value = value
        assert _saved_share(factory) is None
    with pytest.raises(ValueError):
        SettingsColumnsState(0.05)


def test_a_divider_is_made_with_its_forms_info_buttons(qtbot: Any, factory: SessionFactory) -> None:
    window = MainWindow(factory)
    qtbot.addWidget(window)
    workspace = window.settings_workspace
    # Built lazily, as the row labels are: none before a group's info buttons.
    assert not window.findChildren(ColumnDivider)
    workspace.install_info_buttons("library")
    dividers = window.findChildren(ColumnDivider)
    page = workspace.group_page("library")
    assert dividers and page is not None
    assert all(page.isAncestorOf(divider) for divider in dividers)
    assert set(workspace.column_dividers("library")) == set(dividers)
    window.close()
