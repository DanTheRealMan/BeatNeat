"""Trial labels on backup cleanup dialogs leave their scopes and storage keys intact."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtWidgets import QFormLayout, QLabel, QWidget
from tests.ui.test_v08xh_free_recovery_space import _entry, _plan

from beatneat.messages import load_catalog, using_catalog
from beatneat.ui import backup_controls
from beatneat.ui import review_messages as msg
from beatneat.ui.backup_controls import BackupControls
from beatneat.ui.database_size import (
    DatabaseCompressionSettingsGroup,
    DatabaseSizeSettingsGroup,
    MakeDatabaseSmallerDialog,
)
from beatneat.ui.free_recovery_space import (
    CleanupPreview,
    FreeRecoverySpaceDialog,
    confirmation_spec,
)
from beatneat.ui.home_running import _progress
from beatneat.ui.interrupted_stage_dialog import InterruptedStageDialog
from beatneat.ui.recovery_count import STOPPED_DEPLOY, stopped_text
from beatneat.ui.window_text import format_bytes


class _Window(QWidget):
    _safe_mode = False
    _session_factory = SimpleNamespace(kw={})

    def register_tool_job(self, job: Any) -> None:
        pass


@pytest.mark.parametrize("lang", ["de", "fr", "es"])
def test_cleanup_scope_and_progress(qtbot: Any, tmp_path: Path, lang: str) -> None:
    parent = _Window()
    qtbot.addWidget(parent)
    with using_catalog(load_catalog(lang)):
        cleanup = FreeRecoverySpaceDialog(parent, tmp_path, 30)
        qtbot.addWidget(cleanup)
        assert cleanup.scope == "no_longer_needed"
        assert "Only backups" not in cleanup.safe.text()
        assert "Also the Undo" not in cleanup.undo.text()
        assert "Changes older than" not in [label.text() for label in cleanup.findChildren(QLabel)]
        assert cleanup.preview_button.text() == msg.TOOL_RUN_PREVIEW()
        size = 2 * 1024**3
        plan = _plan(entries=(_entry(1, size=size),))
        preview = CleanupPreview(plan, "recycle_bin", False)
        cleanup.show_preview(preview)
        assert cleanup.confirm_button.text() == msg.RECOVERY_FREE_SIZE(size=format_bytes(size))
        assert cleanup.confirm_button.isEnabled()
        assert confirmation_spec(preview, tmp_path).confirm_label == msg.RECOVERY_FREE_CONFIRM(
            size=format_bytes(size)
        )
        cleanup.undo.setChecked(True)
        assert not cleanup.confirm_button.isEnabled() and cleanup.preview is None
        assert cleanup.scope == "undo_copies"
        assert "Free space" not in cleanup.confirm_button.text()
        stage = InterruptedStageDialog(parent)
        qtbot.addWidget(stage)
        assert stage.preview_button.text() == msg.TOOL_RUN_PREVIEW()
        assert stage.pause_button.text() == msg.HOME_PAUSE()
        assert stage.continue_button.text() == msg.HOME_CONTINUE_OPEN()
        assert stage.cancel_button.text() == msg.HOME_CANCEL()
        assert stage.destination.currentData() == "recycle_bin"
        assert "Counting stopped" not in stopped_text(None)
        assert stopped_text(STOPPED_DEPLOY) == msg.RECOVERY_COUNT_DEPLOY()
        assert "backup folders" not in _progress(3, 11, "backup folders")
        saved = SimpleNamespace(done=3, total=11, details={}, unit="backup folders")
        caption = BackupControls._paused_retention_words(saved)
        assert "backup folders" not in caption and "11" in caption and "3" in caption
        controller = SimpleNamespace(_clear_shown=lambda item: (item.total, item.done))
        assert "backup folders" not in BackupControls._paused_words(controller, saved)
        saved.details = {"stage": "clear"}
        saved.left, saved.unit = 7, "files"
        clear = BackupControls._paused_words(controller, saved)
        assert "files done" not in clear and "7" in clear
        assert saved.unit == "files"


@pytest.mark.parametrize("lang", ["de", "fr", "es"])
def test_recovery_count_uses_both_units(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, lang: str
) -> None:
    label = QLabel()
    qtbot.addWidget(label)
    window = SimpleNamespace(settings_controls=SimpleNamespace(backup_usage_status=label))
    controller = SimpleNamespace(
        _window=window,
        _count_shown_root=tmp_path,
        _backup_usage_runner=SimpleNamespace(busy=True),
        _backup_usage_measurement=None,
    )
    monkeypatch.setattr(backup_controls, "recovery_walk_counts", lambda _root: (2000, 12400))
    BackupControls._show_count_so_far(controller)
    assert label.text() == "Counting the recovery folder… 12,400 files so far · 2,000 folders"
    with using_catalog(load_catalog(lang)):
        BackupControls._show_count_so_far(controller)
        assert label.text() == msg.RECOVERY_COUNT_ACTIVE(
            files=msg.ACTIVITY_JOBS_SCOPE(n=12400), folders=msg.LIBRARY_FOLDERS_COUNT(n=2000)
        )


@pytest.mark.parametrize(
    ("lang", "on"),
    [("de", "Ein · Empfohlen"), ("fr", "Activé · Recommandé"), ("es", "Activado · Recomendado")],
)
def test_database_labels_keep_the_stored_values(qtbot: Any, lang: str, on: str) -> None:
    window = _Window()
    qtbot.addWidget(window)
    with using_catalog(load_catalog(lang)):
        group = DatabaseCompressionSettingsGroup(SimpleNamespace(database_compression="off"))
        form = QFormLayout(window)
        group.add_rows(form)
        control = group.controls["database_compression"]
        assert form.labelForField(control).text() != "Database compression"
        assert control.itemText(0) == on and control.currentText() == msg.HOME_OFF()
        assert group.values() == {"database_compression": "off"}
        control.setCurrentIndex(0)
        assert group.values() == {"database_compression": "on"}
        size = DatabaseSizeSettingsGroup(lambda: None, lambda: None)
        qtbot.addWidget(size.actions)
        assert "Make the database smaller" not in size.make_smaller_button.text()
        dialog = MakeDatabaseSmallerDialog(window)
        qtbot.addWidget(dialog)
        assert dialog.pause_button.text() == msg.HOME_PAUSE()
        assert dialog.continue_button.text() == msg.HOME_CONTINUE()
        assert dialog.cancel_button.text() == msg.HOME_CANCEL()
        assert dialog.confirm_button.text() != "Make it smaller"
        assert not dialog.confirm_button.isEnabled()
        assert "Restart BeatNeat" not in " ".join(
            label.text() for label in dialog.findChildren(QLabel)
        )
