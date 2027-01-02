"""0.8.60: Settings groups as panels and branches, with C's status line.

Each section form holds a heading row per sub-group (``ui/settings_layout.py``) and paints the
sub-group's panel behind its rows; a setting that waits for another hangs from it on a connector
painted in the names column; the badges are chips (amber only on "Changes files"); notes and short
choice lists show as bullet lines; at most four status tiles under the group's title link to the
switches others wait for; search names the sub-group and tints the opened row. The Tab order, the
Advanced folds and every setting's key and value are unchanged.
"""

from __future__ import annotations

from collections.abc import Iterator
from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QColor, QFontDatabase, QKeyEvent
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QLabel,
    QMessageBox,
    QWidget,
)
from tests.ui.test_settings_text_reflow import layout_overlap_issues, text_layout_issues

from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.appearance import apply_appearance
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.setting_info import CHOICES_IN_HEADING_PROPERTY, SettingInfoButton
from beatneat.ui.settings_layout import GROUP_KEYS, PATH_SEPARATOR, subgroup_of
from beatneat.ui.settings_marks import ChipRow, SettingChip
from beatneat.ui.settings_row_label import (
    BRANCH_ELBOW,
    BRANCH_INDENT,
    BRANCH_X,
    SettingsRowLabel,
    branch_depth,
)
from beatneat.ui.settings_row_traits import GATED_BY, SUBGROUP_GATES
from beatneat.ui.settings_search import LINE_ROLE
from beatneat.ui.settings_subgroups import (
    GATE_UNMET_PROPERTY,
    GREYED_PROPERTY,
    STATUS_TILES,
    ChoiceBullets,
    GateHint,
    NoteBox,
    PanelForm,
    StatusStrip,
    StatusTile,
    SubgroupHeading,
)
from beatneat.ui.settings_workspace import SettingsWorkspace
from beatneat.ui.theme import DISPLAY_FAMILIES, THEME_TOKENS, type_sizes

SIZES = ((1366, 768), (1920, 1080), (1080, 680))


def flush() -> None:
    for _ in range(4):
        QApplication.processEvents()


def test_browser_apply_no_check_requires_an_explicit_desktop_confirmation(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    group = window.settings_controls.browser_review_settings
    assert not group.apply_enabled.isEnabled()
    group.mode.setCurrentIndex(group.mode.findData("decisions"))
    group.apply_enabled.setChecked(True)
    assert group.apply_verification.currentData() == "hello"
    assert (group.apply_preview_minutes.value(), group.apply_verified_minutes.value()) == (30, 15)
    group.apply_verification.setCurrentIndex(group.apply_verification.findData("no_check"))
    buttons = QMessageBox.StandardButton
    answers = iter((buttons.No, buttons.Yes))

    def warning(
        _parent: QWidget,
        _title: str,
        message: str,
        choices: QMessageBox.StandardButton,
        default: QMessageBox.StandardButton,
    ) -> QMessageBox.StandardButton:
        assert "browser extension" in message
        assert choices == buttons.Yes | buttons.No
        assert default == buttons.No
        return next(answers)

    monkeypatch.setattr(QMessageBox, "warning", warning)
    window.save_settings()
    with window._session_factory() as db:
        assert not UserSettingsRepository(db).load().browser_review_apply_enabled
    window.save_settings()
    with window._session_factory() as db:
        settings = UserSettingsRepository(db).load()
    assert settings.browser_review_apply_enabled
    assert settings.browser_review_apply_verification == "no_check"


@pytest.fixture
def window(
    qtbot: Any, qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[MainWindow]:
    monkeypatch.setattr(TaskRunner, "start", lambda *_args, **_kwargs: False)
    register_bundled_fonts()
    engine = create_database(tmp_path / "inventory.sqlite3")
    stylesheet = qapp.styleSheet()
    window = MainWindow(create_session_factory(engine), user_settings=UserSettings())
    qtbot.addWidget(window)
    window.resize(1366, 768)
    window.show()
    window.navigation.setCurrentRow(Workspace.SETTINGS)
    flush()
    try:
        yield window
    finally:
        window.close()
        qapp.setStyleSheet(stylesheet)
        engine.dispose()


def _open(workspace: SettingsWorkspace, key: str) -> QWidget:
    page = workspace.open_group(key)
    assert page is not None
    workspace.install_info_buttons(key)
    flush()
    return page


def _control(workspace: SettingsWorkspace, field: str) -> QWidget:
    control = workspace.find_control(SETTINGS_BY_FIELD[field].control)
    assert control is not None, field
    return control


def _panel_form(widget: QWidget) -> PanelForm:
    node: QWidget | None = widget
    while node is not None and not isinstance(node, PanelForm):
        node = node.parentWidget()
    assert isinstance(node, PanelForm), widget.objectName()
    return node


def _form_rows(form: PanelForm) -> list[tuple[QWidget | None, QWidget | None]]:
    layout = form.form
    rows: list[tuple[QWidget | None, QWidget | None]] = []
    for row in range(layout.rowCount()):
        label = layout.itemAt(row, QFormLayout.ItemRole.LabelRole)
        field = layout.itemAt(row, QFormLayout.ItemRole.FieldRole) or layout.itemAt(
            row, QFormLayout.ItemRole.SpanningRole
        )
        rows.append(
            (
                label.widget() if label is not None else None,
                field.widget() if field is not None else None,
            )
        )
    return rows


def test_every_form_has_a_heading_per_subgroup_in_table_order(window: MainWindow) -> None:
    workspace = window.settings_workspace
    workspace.set_show_advanced(True)
    seen = 0
    for key in GROUP_KEYS:
        page = _open(workspace, key)
        for form in page.findChildren(PanelForm):
            headings = form.headings()
            assert headings, form.objectName()
            # The form's first row is a heading, and each heading begins one sub-group's run.
            assert isinstance(_form_rows(form)[0][1], SubgroupHeading), form.objectName()
            assert len({heading.subgroup.key for heading in headings}) == len(headings)
            current = None
            for _label, field in _form_rows(form):
                if isinstance(field, SubgroupHeading):
                    current = field.subgroup
                    seen += 1
                    continue
                assert current is not None
                for reference in SETTINGS_BY_FIELD.values():
                    if field is not None and (
                        field.objectName() == reference.control
                        or field.findChild(QWidget, reference.control) is not None
                    ):
                        found = subgroup_of(reference.field)
                        if found is not None and reference.field in found.members:
                            assert found.key == current.key, (reference.field, current.key)
                        break
    assert seen >= 200


def test_gated_children_hang_under_their_parents(window: MainWindow) -> None:
    workspace = window.settings_workspace
    workspace.set_show_advanced(True)
    checked = 0
    for key in GROUP_KEYS:
        _open(workspace, key)
    for child, gate in GATED_BY.items():
        if child.startswith("@"):
            continue
        control = _control(workspace, child)
        parent = _control(workspace, gate.parent)
        form = _panel_form(control)
        assert form is _panel_form(parent), child
        rows = _form_rows(form)
        index = form.row_of(control)
        parent_index = form.row_of(parent)
        assert parent_index < index, child
        label = rows[index][0]
        assert label is not None and branch_depth(label) >= 1, child
        # Only dependents (and the "Used when" line) sit between a parent and its child.
        for between, field in rows[parent_index + 1 : index]:
            assert isinstance(field, GateHint) or branch_depth(between) >= 1, child
        checked += 1
    assert checked >= 40


@pytest.mark.parametrize("theme", ["light", "midnight"])
@pytest.mark.parametrize("size", SIZES, ids=[f"{w}x{h}" for w, h in SIZES])
def test_connector_and_indent_geometry(
    window: MainWindow, qapp: QApplication, theme: str, size: tuple[int, int]
) -> None:
    apply_appearance(qapp, theme, "medium")
    # 0.9.13: beside the wide menu; a small window's own menu is narrow and leaves more room.
    window.main_menu.set_choice("wide")
    window.resize(*size)
    workspace = window.settings_workspace
    page = _open(workspace, "identification")
    narrow = size[0] < 1366
    assert workspace.narrow is narrow
    key = _control(workspace, "acoustid_credential_ref")
    parent = _control(workspace, "acoustid_enabled")
    form = _panel_form(key)
    label = form.form.labelForField(
        form.form.itemAt(form.row_of(key), QFormLayout.ItemRole.FieldRole).widget()
    )
    assert isinstance(label, SettingsRowLabel)
    assert label.contentsMargins().left() == BRANCH_INDENT
    left = form.form.contentsMargins().left()
    panels = form.panels()
    panel = next(panel for panel in panels if panel.rect.top() <= label.y() <= panel.rect.bottom())
    assert any(row.depth == 1 for row in panel.branches)
    # The panel holds every row of its sub-group and the connector stays in the names column.
    assert panel.rect.left() == 0 and panel.rect.right() >= label.geometry().right()
    child_rows = [row for row in panel.branches if row.depth == 1]
    for row in child_rows:
        assert row.top <= row.elbow <= row.bottom
    elbow_x = left + BRANCH_X + BRANCH_ELBOW
    assert elbow_x < label.x() + BRANCH_INDENT + 4  # the elbow ends just before the name
    assert label.x() == left
    if not narrow:
        names, _controls = workspace.column_widths("identification")
        assert left + BRANCH_X < left + names
    # The parent's name is not indented; the hint line sits between parent and child.
    parent_label = form.form.labelForField(
        form.form.itemAt(form.row_of(parent), QFormLayout.ItemRole.FieldRole).widget()
    )
    assert parent_label is not None and parent_label.contentsMargins().left() == 0
    assert not (issues := layout_overlap_issues(page)), issues
    assert not (issues := text_layout_issues(page)), issues


def test_status_tiles_cap_at_four_link_and_turn_two_by_two(
    window: MainWindow, qtbot: Any, qapp: QApplication
) -> None:
    apply_appearance(qapp, "light", "medium")
    workspace = window.settings_workspace
    for key in GROUP_KEYS:
        page = _open(workspace, key)
        strip = page.findChild(StatusStrip)
        if strip is not None:
            assert 1 <= len(strip.tiles) <= STATUS_TILES
            for tile in strip.tiles:
                assert tile.focusPolicy() & Qt.FocusPolicy.TabFocus
    page = _open(workspace, "identification")
    strip = page.findChild(StatusStrip)
    assert strip is not None
    window.main_menu.set_choice("wide")  # see above
    window.resize(1080, 680)
    qtbot.waitUntil(lambda: workspace.narrow, timeout=5000)
    assert strip.columns == 2
    window.resize(1366, 768)
    qtbot.waitUntil(lambda: not workspace.narrow, timeout=5000)
    assert strip.columns == STATUS_TILES
    names = [tile.name for tile in strip.tiles]
    assert names[:2] == ["Network privacy", "AcoustID"]
    tile = strip.tiles[1]
    assert tile.value in {"On", "Off"}
    acoustid = _control(workspace, "acoustid_enabled")
    assert isinstance(acoustid, QCheckBox)
    acoustid.setChecked(not acoustid.isChecked())
    assert tile.value == ("On" if acoustid.isChecked() else "Off")
    assert tile.accessibleName() == f"AcoustID: {tile.value}"
    tile.setFocus()
    QApplication.sendEvent(
        tile, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier)
    )
    flush()
    assert QApplication.focusWidget() is acoustid
    assert _panel_form(acoustid).flashing


def test_search_names_the_subgroup_opens_it_and_tints_the_row(window: MainWindow) -> None:
    workspace = window.settings_workspace
    _open(workspace, "library")
    workspace.search_box.setText("AcoustID application API key")
    results = workspace.search_results
    item = next(
        results.item(index)
        for index in range(results.count())
        if results.item(index).text().endswith("→  AcoustID application API key")
    )
    path = PATH_SEPARATOR.join(
        ("Identification and research", "Online sources", "AcoustID fingerprint lookup")
    )
    assert item.data(LINE_ROLE) == f"AcoustID application API key  →  {path}"
    assert item.data(Qt.ItemDataRole.AccessibleTextRole) == item.data(LINE_ROLE)
    workspace._open_search_result(item)
    flush()
    assert workspace.current_group() == "identification"
    control = _control(workspace, "acoustid_credential_ref")
    assert _panel_form(control).flashing
    # An Advanced result opens its section's fold; its line says Advanced.
    workspace.search_box.setText("AcoustID contributions")
    item = next(
        results.item(index)
        for index in range(results.count())
        if results.item(index).text().endswith("→  AcoustID contributions")
    )
    assert item.data(LINE_ROLE) == f"AcoustID contributions  →  {path} · Advanced"
    workspace._open_search_result(item)
    flush()
    assert workspace.advanced_toggle("identification", "sources").isChecked()


def test_tab_order_reaches_tiles_after_the_header_then_rows_as_before(window: MainWindow) -> None:
    workspace = window.settings_workspace
    page = _open(workspace, "identification")
    strip = page.findChild(StatusStrip)
    assert strip is not None
    chain: list[QWidget] = []
    widget: QWidget = workspace.group_index
    for _step in range(45):
        widget = widget.nextInFocusChain()
        while not (widget.isVisible() and widget.focusPolicy() & Qt.FocusPolicy.TabFocus):
            widget = widget.nextInFocusChain()
        chain.append(widget)
    assert chain.pop(0) is workspace.try_rules_link
    tiles = len(strip.tiles)
    assert chain[:tiles] == strip.tiles
    divider = workspace.column_dividers("identification")
    assert chain[tiles] in divider
    first_button = chain[tiles + 1]
    assert isinstance(first_button, SettingInfoButton)
    assert first_button.references[0].field == "online_lookup_enabled"
    # Down the page from there, card by card, also once every Advanced field had its turn.
    rows = [
        widget.mapTo(page, widget.rect().center()).y()
        for widget in chain[tiles + 1 :]
        if page.isAncestorOf(widget)
    ]
    assert len(rows) > 20
    assert all(after > before - 60 for before, after in pairwise(rows))
    assert chain[tiles + 2] is _control(workspace, "online_lookup_enabled")
    # Headings, hints and notes add no Tab stops.
    assert not any(isinstance(item, (SubgroupHeading, GateHint, NoteBox, QLabel)) for item in chain)


def test_greyed_children_stay_editable_and_disabled_ones_stay_disabled(
    window: MainWindow,
) -> None:
    workspace = window.settings_workspace
    _open(workspace, "identification")
    privacy = _control(workspace, "online_lookup_enabled")
    musicbrainz = _control(workspace, "musicbrainz_enabled")
    assert isinstance(privacy, QCheckBox) and isinstance(musicbrainz, QCheckBox)
    privacy.setChecked(False)
    flush()
    assert musicbrainz.isEnabled()
    assert musicbrainz.focusPolicy() & Qt.FocusPolicy.TabFocus
    assert musicbrainz.property(GREYED_PROPERTY) is True
    assert "Used when Network privacy is on" in musicbrainz.accessibleDescription()
    form = _panel_form(musicbrainz)
    heading = next(heading for heading in form.headings() if heading.subgroup.key == "catalogs")
    assert heading.chip is not None and heading.chip.text() == "Uses Network privacy"
    assert heading.waiting
    label = form.form.labelForField(
        form.form.itemAt(form.row_of(musicbrainz), QFormLayout.ItemRole.FieldRole).widget()
    )
    assert isinstance(label, SettingsRowLabel)
    label = label.title
    assert label.property(GATE_UNMET_PROPERTY) is True
    privacy.setChecked(True)
    flush()
    assert musicbrainz.property(GREYED_PROPERTY) is False
    assert "Used when" not in musicbrainz.accessibleDescription()
    assert not heading.waiting
    assert label.property(GATE_UNMET_PROPERTY) is False
    # A child known from its form (DEPENDENT_SETTINGS) stays disabled while its parent is off.
    _open(workspace, "automation")
    enabled = _control(workspace, "automation_token_file_enabled")
    path = _control(workspace, "automation_token_file")
    assert isinstance(enabled, QCheckBox)
    enabled.setChecked(False)
    flush()
    assert not path.isEnabled()
    assert path.property(GREYED_PROPERTY) in (None, False)
    hint = next(
        widget
        for widget in _panel_form(path).findChildren(GateHint)
        if "API token file" in widget.text()
    )
    assert hint.isVisibleTo(_panel_form(path))
    enabled.setChecked(True)
    flush()
    assert path.isEnabled() and not hint.isVisibleTo(_panel_form(path))


def test_chips_replace_the_badge_words_and_amber_is_the_write_chip_alone(
    window: MainWindow,
) -> None:
    workspace = window.settings_workspace
    texts: set[str] = set()
    for key in ("identification", "names", "plex", "updates", "automation"):
        page = _open(workspace, key)
        assert page.findChild(QLabel, "settingsRowBadges") is None
        for row in page.findChildren(ChipRow):
            texts.update(row.texts())
    assert {"This computer only", "Online", "Changes files", "Restart needed"} <= texts
    assert "Machine-local" not in texts
    for theme, tokens in THEME_TOKENS.items():
        amber = {QColor(tokens[name]).name() for name in ("write_soft", "write_text")}
        for kind in ("local", "online", "restart", "uses", "files"):
            chip = SettingChip("x", kind)
            colours = {colour.name() for colour in chip.colours(tokens) if colour.alpha()}
            assert bool(colours & amber) == (kind == "files"), (theme, kind)


def test_notes_and_choice_lists_show_as_bullet_lines(window: MainWindow) -> None:
    workspace = window.settings_workspace
    page = _open(workspace, "identification")
    note = page.findChild(QLabel, "providerPrivacyNote")
    assert note is not None and not note.isVisibleTo(page)
    box = note.parentWidget()
    assert isinstance(box, NoteBox)
    assert box.bullets.text().count("<tr>") == 4
    page = _open(workspace, "plex")
    mode = _control(workspace, "plex_sync_mode")
    assert isinstance(mode, QComboBox)
    bullets = next(item for item in page.findChildren(ChoiceBullets) if item.combo is mode)
    assert bullets.text().count("<tr>") == mode.count() == 3
    current = bullets.current()
    mode.setCurrentIndex(1 - mode.currentIndex())
    assert bullets.current() != current
    page = _open(workspace, "names")
    title = _control(workspace, "field_policy_title")
    assert title.property(CHOICES_IN_HEADING_PROPERTY) is True
    assert not any(item.combo is title for item in page.findChildren(ChoiceBullets))
    legend = _panel_form(title).findChild(QLabel, "settingsSubgroupLegend")
    assert legend is not None and legend.text().count("<tr>") == 4


def _settled_group_title(qtbot: Any, heading: QLabel, font_size: str) -> int:
    """Wait for the group title to take the type scale's group title at ``font_size`` (26 px at
    Medium text) in the display face, and return its pixel size."""

    points = type_sizes(font_size)["group_title"]
    pixels = round(points * heading.logicalDpiY() / 72)
    qtbot.waitUntil(lambda: abs(heading.fontInfo().pixelSize() - pixels) <= 1, timeout=5_000)
    assert heading.font().pointSizeF() == pytest.approx(points)
    assert heading.font().family() == DISPLAY_FAMILIES[0]
    if DISPLAY_FAMILIES[0] in QFontDatabase.families():
        # The face resolves to the bundled font wherever it is registered (Linux too).
        assert DISPLAY_FAMILIES[0] in heading.fontInfo().family()
    return heading.fontInfo().pixelSize()


def test_group_title_and_large_text(window: MainWindow, qtbot: Any, qapp: QApplication) -> None:
    # The fixture builds the window without the desktop's application style sheet, so the title
    # had the platform's default font: DejaVu Sans 9 pt in Linux CI (on Windows the generic
    # family happened to resolve to the registered Barlow). The desktop starts at Medium text.
    apply_appearance(qapp, "light", "medium")
    workspace = window.settings_workspace
    page = _open(workspace, "plex")
    heading = page.findChild(QLabel, "settingsGroupHeading")
    assert heading is not None
    medium = _settled_group_title(qtbot, heading, "medium")
    form = page.findChild(PanelForm, "plexConnectionSettings")
    assert form is not None
    medium_left = form.form.contentsMargins().left()
    apply_appearance(qapp, "light", "large")
    window.settings_form.apply_display_scale("large", "standard")
    flush()
    assert _settled_group_title(qtbot, heading, "large") > medium
    assert form.form.contentsMargins().left() > medium_left
    for size in ((1366, 768), (1080, 680)):
        window.resize(*size)
        flush()
        assert not (issues := layout_overlap_issues(page)), issues
        assert not (issues := text_layout_issues(page)), issues


def test_subgroup_gates_dim_their_whole_panel(window: MainWindow) -> None:
    workspace = window.settings_workspace
    page = _open(workspace, "plex")
    plex = _control(workspace, "plex_enabled")
    assert isinstance(plex, QCheckBox)
    plex.setChecked(False)
    flush()
    gated = {key for (group, _section, key) in SUBGROUP_GATES if group == "plex"}
    waiting = [heading for heading in page.findChildren(SubgroupHeading) if heading.waiting]
    assert {heading.subgroup.key for heading in waiting} <= gated
    assert any(heading.subgroup.key == "mapping" for heading in waiting)
    root = _control(workspace, "plex_windows_root")
    assert root.isEnabled()
    plex.setChecked(True)
    flush()
    assert not any(heading.waiting for heading in page.findChildren(SubgroupHeading))
    tile = next(tile for tile in page.findChildren(StatusTile) if tile.name == "Plex integration")
    assert tile.value == "On"


def test_every_gate_reads_its_parents_real_control(window: MainWindow) -> None:
    """A gate on a choice list names values the list really holds (a switch needs none)."""

    workspace = window.settings_workspace
    workspace.forms()
    for gate in {*GATED_BY.values(), *SUBGROUP_GATES.values()}:
        control = _control(workspace, gate.parent)
        if isinstance(control, QComboBox):
            data = {control.itemData(index) for index in range(control.count())}
            assert set(gate.values) | set(gate.unless) <= data, gate.parent
            assert gate.values or gate.unless, gate.parent
        else:
            assert isinstance(control, QCheckBox), gate.parent
            assert not gate.values and not gate.unless, gate.parent
