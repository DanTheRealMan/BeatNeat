"""Tools renders its draft wording without turning that wording into actions or user data."""

from datetime import UTC, datetime, timedelta
from itertools import zip_longest
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QComboBox, QPushButton, QWidget
from pytestqt.qtbot import QtBot
from tests.ui.test_v08x_tools_workspace import FakeTool, _wait_idle

from beatneat.db.engine import create_database, create_session_factory
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui import review_messages as words
from beatneat.ui.backup_compare_tool import BackupCompareTool
from beatneat.ui.earlier_writes_tools import CreditsTool
from beatneat.ui.tool_adapters_folder_art import FolderArtworkTool
from beatneat.ui.tool_chips import CountChips
from beatneat.ui.tool_form_page import ToolFormPage
from beatneat.ui.tool_run import (
    READ_ONLY_STEP_NAMES,
    STEP_APPLY,
    STEP_NAMES,
    StepIndicator,
    ToolRunPage,
    ago,
)


@pytest.mark.parametrize("language", ["de", "fr", "es", "pseudo"])
def test_steps_and_form_shell_keep_step_keys_and_custom_text(qtbot: QtBot, language: str) -> None:
    with using_catalog(load_catalog(language)):
        form = ToolFormPage("My tool", "help-id", QWidget(), write_step="Apply")
        qtbot.addWidget(form)
        assert form.accessibleName() == "My tool"
        assert form.back_button.text() != "Back to Tools"
        assert form.back_button.accessibleName() == form.back_button.text()
        form.set_origin("Custom & {name}")
        assert "Custom & {name}" in form.back_button.text()
        help_button = form.findChild(QPushButton, "toolRunHelpButton")
        assert help_button.text() != "More about this tool"
        with qtbot.waitSignal(form.help_requested) as signal:
            help_button.click()
        assert signal.args == ["help-id"]
        steps = form.steps
        assert steps.names == STEP_NAMES
        steps.set_current(STEP_APPLY)
        assert [i for i, c in enumerate(steps._cards) if c.property("writes")] == [STEP_APPLY]
        for label, source in zip(steps.labels, STEP_NAMES, strict=True):
            assert label.text() != source
            assert label.text() in label.accessibleName()
        assert steps.labels[STEP_APPLY].text() in steps.accessibleDescription()
        assert "Changes files" not in steps.labels[STEP_APPLY].accessibleName()
        steps.set_names(READ_ONLY_STEP_NAMES)
        assert all(not c.property("writes") for c in steps._cards)
        assert steps.names == READ_ONLY_STEP_NAMES
        custom = StepIndicator(names=("Alpha", "Beta"), write_step="Beta", write_description="XYZ")
        qtbot.addWidget(custom)
        assert custom.labels[0].text() == "Alpha"
        assert "XYZ" in custom.labels[1].accessibleName()


@pytest.mark.parametrize("language", ["de", "fr", "es", "pseudo"])
def test_shared_controls_do_not_rewrite_service_results_or_authorize_stale_previews(
    qtbot: QtBot, language: str
) -> None:
    with using_catalog(load_catalog(language)):
        tool = FakeTool()
        page = ToolRunPage(object, confirm=lambda *_: True)
        qtbot.addWidget(page)
        page.open_tool(tool, last_audit=None)
        assert page.title_label.text() == tool.name
        assert page.description_label.text() == tool.description
        assert page.audit_button.text() != "Audit"
        assert page.undo_button.text() != "Undo…"
        assert page.apply_button.text() != "Apply…"
        assert page.help_button.text() != "More about this tool"
        assert page.selection_label.text() != "Run the audit to begin"
        reported = []
        page.audited.connect(lambda *args: reported.append(args))
        page.audit()
        _wait_idle(qtbot, page)
        assert reported == [("fake", 2, "2 artists spelled more than one way")]
        assert page.table.item(0, 1).text() == "Neon Atlas"
        assert page.table.item(1, 4).text().endswith("two artists may share it")
        assert not page.table.item(1, 4).text().startswith("Needs your choice")
        assert page.preview_button.text() != "Preview 1 artist"
        page.preview()
        _wait_idle(qtbot, page)
        assert page.apply_button.isEnabled()
        page.set_checked(["b"])
        assert not page.apply_button.isEnabled()
        page.apply()
        assert "apply" not in tool.calls
        assert "preview again" not in page.message_label.text()


def test_adapter_controls_and_column_ids_are_independent_of_display(
    qtbot: QtBot, tmp_path: Path
) -> None:
    factory = create_session_factory(create_database(tmp_path / "tools.sqlite3"))
    with using_catalog(load_catalog("es")):
        page = ToolRunPage(object, session_factory=factory)
        qtbot.addWidget(page)
        for tool in (FolderArtworkTool(), BackupCompareTool()):
            page.open_tool(tool, last_audit=None)
            assert page.description_label.text() != tool.description
            original = tuple(name for name in (*tool.columns, tool.why_column) if name)
            headings = tuple(
                page.table.horizontalHeaderItem(i).text() for i in range(1, len(original) + 1)
            )
            assert all(a != b for a, b in zip(original, headings, strict=True))
            assert page._result_layout._column_ids == ("#0", *original)
            for spec in tool.filters:
                widget = page._filter_widgets[spec.key]
                assert widget.accessibleName() != spec.label
                if isinstance(widget, CountChips):
                    # Each chip has its own hint, "All" at the end none; nor has the row of chips.
                    for (label, value), note in zip_longest(spec.choices, spec.notes, fillvalue=""):
                        chip = widget.buttons[value]
                        assert chip.text() != label
                        assert chip.toolTip() != note if note else not chip.toolTip()
                        chip.click()
                        assert page.filter_value(spec.key) == value
                    continue
                assert widget.toolTip() != spec.tooltip
                if isinstance(widget, QComboBox):
                    for index, (label, value) in enumerate(spec.choices):
                        assert widget.itemText(index) != label
                        widget.setCurrentIndex(index)
                        assert page.filter_value(spec.key) == value
                else:
                    assert widget.placeholderText() != spec.placeholder
                    widget.setText("Files {name}")
                    assert page.filter_value(spec.key) == "Files {name}"
            for option in tool.options:
                box = page.option_checkbox(option.key)
                assert box.text() != option.label
                assert box.isChecked() == option.default
                box.click()
                assert page.option(option.key) != option.default
            # 0.9.8: a write action is drawn after a separator line.
            listed = [action for action in page.more_menu.actions() if not action.isSeparator()]
            for action, command in zip(listed, getattr(tool, "actions", ()), strict=True):
                assert action.text() != command.label
                assert action.property("toolActionKey") == command.key


def test_relative_time_uses_the_viewers_language() -> None:
    now = datetime(2025, 3, 31, 12, 0, tzinfo=UTC)
    with using_catalog(load_catalog("de")):
        assert ago(now, now) == "gerade eben"
        assert ago(now - timedelta(days=1), now) == "vor 1 Tag"
        assert ago(now - timedelta(days=3), now) == "vor 3 Tagen"
        assert ago(now - timedelta(days=14), now) == "vor 2 Wochen"


def test_tool_checkpoints_and_errors_preserve_the_support_record(qtbot: QtBot) -> None:
    service = SimpleNamespace(
        audit_credits=lambda **kwargs: {
            "items": [],
            "scanned": 20,
            "written_files_total": 20,
            "next_offset": None,
        }
    )
    with using_catalog(load_catalog("fr")):
        page = ToolRunPage(lambda: service)
        qtbot.addWidget(page)
        tool = CreditsTool()
        page.open_tool(tool, last_audit=None)
        reported = []
        page.audited.connect(lambda *args: reported.append(args))
        page.audit()
        _wait_idle(qtbot, page)
        assert reported == [("credits", 0, "Nothing to repair")]
        assert page.headline_label.text() == words.CREDITS_NONE()
        assert words.RELEASE_IDS_READ(n=20) in page.note_label.text()
        assert "Read more results" not in page.note_label.text()
        page.show_waiting("Original {name}")
        assert "Original {name}" in page.waiting_label.text()
        assert "One tool runs" not in page.waiting_label.text()
        page._on_failed("preview", "Original {message}")
        assert "Original {message}" in page.message_label.text()
        assert "did not finish" not in page.message_label.text()
        assert (
            "The preview did not finish: Original {message} Nothing was written."
            in page.log.toPlainText()
        )
        page._on_failed("apply", "Original {message}")
        assert "aucune écriture" not in page.message_label.text().lower()
